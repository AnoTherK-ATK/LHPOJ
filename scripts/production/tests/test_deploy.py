import configparser
import hashlib
import importlib.util
import io
import json
import subprocess
import sys
import tarfile
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch


SCRIPT = Path(__file__).resolve().parents[1] / 'deploy.py'
SPEC = importlib.util.spec_from_file_location('lhpoj_deployment', SCRIPT)
deployment = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(deployment)

NGINX = """server {
    listen 443 ssl;
    server_name lhpoj.io.vn;
    ssl_certificate_key /private/key.pem;
    location /static { root /tmp/; }
    location / { try_files $uri @uwsgi; }
}
server {
    listen 80;
    server_name lhpoj.io.vn;
    return 301 https://$host$request_uri;
}
"""


class CutoverTimeTest(unittest.TestCase):
    def test_early_switch_requires_explicit_override(self):
        before = datetime(2026, 12, 31, 16, 0, tzinfo=timezone.utc)
        with patch.object(deployment, 'EARLY_CUTOVER', True):
            deployment.assert_time(before)
        with self.assertRaises(RuntimeError):
            deployment.assert_time(before)

    def test_blocks_before_vietnam_midnight(self):
        with self.assertRaisesRegex(RuntimeError, 'not permitted'):
            deployment.assert_time(datetime(2026, 12, 31, 16, 59, 59, tzinfo=timezone.utc))

    def test_allows_exact_vietnam_midnight(self):
        deployment.assert_time(datetime(2026, 12, 31, 17, 0, 0, tzinfo=timezone.utc))


class MigrationPlanTest(unittest.TestCase):
    def test_only_the_reviewed_forward_migration_is_allowed(self):
        deployment.validate_migration_plan([['judge', '0234_contest_full_rejudge_after_end', False]])

    def test_additional_or_backward_changes_are_rejected(self):
        for plan in ([], [['judge', '0234_contest_full_rejudge_after_end', True]],
                     [['other_app', 'new_schema', False]]):
            with self.subTest(plan=plan), self.assertRaises(RuntimeError):
                deployment.validate_migration_plan(plan)


class NginxConfigurationTest(unittest.TestCase):
    def test_initial_maintenance_keeps_existing_assets_and_tls(self):
        result = deployment.nginx_text(NGINX)
        self.assertEqual(result.count('# LHPOJ rollout maintenance guard'), 2)
        self.assertIn('location /static { root /tmp/; }', result)
        self.assertIn('ssl_certificate_key /private/key.pem;', result)
        self.assertIn('return 301 https://$host$request_uri;', result)

    def test_static_switch_is_scoped_to_static_location(self):
        result = deployment.nginx_text(NGINX, switch_static=True)
        self.assertIn('root /home/lhpoj/current/;', result)
        self.assertIn('location / { try_files $uri @uwsgi; }', result)

    def test_release_assets_and_host_filter_are_idempotent(self):
        original = NGINX.replace('    listen 443 ssl;\n', '    listen 443 ssl;\n    ssl on;\n').replace(
            '    location / {',
            '    location = /robots.txt {\n        root /home/lhpoj/site/;\n    }\n'
            '    location @icons {\n        root /home/lhpoj/site/resources/icons;\n    }\n'
            '    location / {',
        )
        result = deployment.nginx_text(original, switch_static=True)
        self.assertNotIn('ssl on;', result)
        self.assertIn('root /home/lhpoj/current/static/;', result)
        self.assertIn('root /home/lhpoj/current/static/icons;', result)
        self.assertEqual(result.count('return 444;'), 2)
        self.assertEqual(result.count('ssl_reject_handshake on;'), 1)
        self.assertEqual(deployment.nginx_text(result, switch_static=True), result)

    def test_school_redirect_is_only_generated_with_a_verified_certificate(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(deployment, 'run') as runner:
            certificates = Path(directory)
            with patch.object(deployment, 'SCHOOL_CERTIFICATE_DIR', certificates):
                self.assertIsNone(deployment.school_redirect_certificate_dir())
                (certificates / 'fullchain.pem').touch()
                (certificates / 'privkey.pem').touch()
                runner.side_effect = subprocess.CalledProcessError(2, ['openssl', 'verify'])
                self.assertIsNone(deployment.school_redirect_certificate_dir())
                runner.side_effect = None
                option = deployment.school_redirect_certificate_dir()
            self.assertEqual(option, certificates)
            options = {'switch_static': True, 'school_certificate_dir': option}
            result = deployment.nginx_text(NGINX, **options)
            self.assertEqual(result.count('server_name lhpoj.lehongphong.edu.vn;'), 2)
            self.assertEqual(result.count('return 301 https://lhpoj.io.vn$request_uri;'), 2)
            self.assertEqual(deployment.nginx_text(result, **options), result)
            self.assertNotIn(deployment.SCHOOL_HOST, deployment.nginx_text(NGINX, switch_static=True))

    def test_maintenance_guard_is_idempotent(self):
        result = deployment.nginx_text(NGINX)
        self.assertEqual(deployment.nginx_text(result), result)

    def test_unreviewed_server_layout_is_rejected(self):
        with self.assertRaises(RuntimeError):
            deployment.nginx_text('server { server_name another.example; }')

    def test_invalid_candidate_restores_file_without_reloading(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / 'nginx.conf'
            file.write_text(NGINX)
            runner = Mock(side_effect=subprocess.CalledProcessError(1, ['nginx', '-t']))
            with patch.object(deployment, 'NGINX', file), patch.object(deployment, 'run', runner):
                with self.assertRaises(subprocess.CalledProcessError):
                    deployment.install_nginx('invalid candidate')
            self.assertEqual(file.read_text(), NGINX)
            self.assertEqual(runner.call_count, 1)


class SupervisorConfigurationTest(unittest.TestCase):
    def config(self, name, **kwargs):
        config = configparser.ConfigParser(interpolation=None)
        config.read_string(deployment.render_program(name, **kwargs))
        return config['program:' + name]

    def test_all_programs_have_bounded_combined_logs(self):
        for name in ('site', 'bridged', 'celery', 'beat', 'wsevent'):
            with self.subTest(name=name):
                config = self.config(name)
                self.assertEqual(config['stdout_logfile'], '/var/log/lhpoj/' + name + '.log')
                self.assertEqual(config['stdout_logfile_maxbytes'], '10MB')
                self.assertEqual(config.getint('stdout_logfile_backups'), 3)
                self.assertTrue(config.getboolean('redirect_stderr'))

    def test_beat_stays_stopped_until_explicit_activation(self):
        self.assertFalse(self.config('beat').getboolean('autostart'))
        self.assertTrue(self.config('beat', beat_autostart=True).getboolean('autostart'))

    def test_worker_has_warm_shutdown_budget(self):
        config = self.config('celery')
        self.assertEqual(config.getint('stopwaitsecs'), 600)
        self.assertFalse(config.getboolean('stopasgroup'))
        self.assertTrue(config.getboolean('killasgroup'))

    def test_event_server_uses_new_node(self):
        self.assertTrue(self.config('wsevent')['command'].startswith('/home/lhpoj/tools/node24/bin/node '))
        self.assertIn('NODE_PATH="/home/lhpoj/current/site/node_modules"', self.config('wsevent')['environment'])

    def test_bridge_preserves_shutdown_signal(self):
        self.assertEqual(self.config('bridged')['stopsignal'], 'INT')

    def test_classic_recovery_changes_only_interface_flag(self):
        original = self.config('site')
        classic = self.config('site', ink=False)
        self.assertIn('LHPOJ_INK_ENABLED="0"', classic['environment'])
        self.assertEqual(original['command'], classic['command'])

    def test_classic_updates_only_the_site_program(self):
        path = Mock()
        previous = '[program:site]\nenvironment=CUSTOM="kept",LHPOJ_INK_ENABLED="1"\n'
        path.read_text.return_value = previous
        with (patch.object(deployment, 'require_root'), patch.object(deployment, 'Path', return_value=path),
              patch.object(deployment, 'run') as run, patch.object(deployment, 'probe') as probe):
            deployment.classic()
        path.write_text.assert_called_once_with(previous.replace('LHPOJ_INK_ENABLED="1"', 'LHPOJ_INK_ENABLED="0"'))
        self.assertEqual([call.args[0] for call in run.call_args_list], [
            ['supervisorctl', 'reread'], ['supervisorctl', 'update', 'site'],
        ])
        probe.assert_called_once_with()


class ArtifactTest(unittest.TestCase):
    def archive(self, root, members):
        archive = root / 'artifact.tar.gz'
        with tarfile.open(archive, 'w:gz') as handle:
            for name, content in members.items():
                data = content.encode()
                info = tarfile.TarInfo(name)
                info.size = len(data)
                handle.addfile(info, io.BytesIO(data))
        return archive, hashlib.sha256(archive.read_bytes()).hexdigest()

    def test_wrong_checksum_cannot_create_release(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive, digest = self.archive(root, {'manifest.json': '{}'})
            target = root / 'release'
            with patch.object(deployment, 'RELEASE', target):
                with self.assertRaisesRegex(RuntimeError, 'checksum'):
                    deployment.extract_artifact(archive, '0' * 64)
            self.assertFalse(target.exists())

    def test_parent_path_cannot_escape_release(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive, digest = self.archive(root, {'../escaped': 'unexpected'})
            with patch.object(deployment, 'RELEASE', root / 'release'):
                with self.assertRaisesRegex(RuntimeError, 'escapes'):
                    deployment.extract_artifact(archive, digest)
            self.assertFalse((root / 'escaped').exists())

    def test_wrong_source_revision_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive, digest = self.archive(root, {'manifest.json': json.dumps({'revision': 'other'})})
            with patch.object(deployment, 'RELEASE', root / 'release'):
                with self.assertRaisesRegex(RuntimeError, 'revision'):
                    deployment.extract_artifact(archive, digest)

    def test_valid_artifact_records_pinned_runtime(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = {'revision': deployment.REVISION, 'node_version': 'v24.22.3'}
            archive, digest = self.archive(root, {'manifest.json': json.dumps(manifest)})
            with patch.object(deployment, 'RELEASE', root / 'release'):
                self.assertEqual(deployment.extract_artifact(archive, digest), manifest)


class DatabaseReadTest(unittest.TestCase):
    def test_inventory_rolls_back_and_uses_only_read_queries(self):
        cursor = Mock()
        cursor.fetchone.side_effect = [(0,), (0,), ('0233_example',)]
        connection = Mock()
        connection.cursor.return_value = cursor
        mysql = SimpleNamespace(connect=Mock(return_value=connection))
        config = {'HOST': 'localhost', 'USER': 'dmoj', 'PASSWORD': 'not-a-real-secret', 'NAME': 'dmoj'}
        with patch.dict(sys.modules, {'MySQLdb': mysql}), patch.object(deployment, 'db_config', return_value=config):
            result = deployment.database_counts()
        self.assertEqual(result['pending_submissions'], 0)
        queries = [call.args[0] for call in cursor.execute.call_args_list]
        self.assertEqual(queries[0], 'START TRANSACTION READ ONLY')
        self.assertTrue(all(query.startswith('SELECT ') for query in queries[1:]))
        connection.rollback.assert_called_once()
        connection.close.assert_called_once()


class CleanupTest(unittest.TestCase):
    def test_no_acceptance_means_no_deletion(self):
        with patch.object(deployment, 'require_root'), \
                patch.object(deployment, 'read_state', return_value={'revision': 'wrong'}), \
                patch.object(deployment.shutil, 'rmtree') as remove:
            with self.assertRaises(RuntimeError):
                deployment.cleanup()
            remove.assert_not_called()

    def test_referenced_environment_cannot_be_deleted(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            for name in ('venv', 'lhpojsite2'):
                (base / name).mkdir()
                (base / name / 'pyvenv.cfg').write_text('version = test')
            with patch.object(deployment, 'BASE', base), patch.object(deployment, 'require_root'), \
                    patch.object(deployment, 'verify'), \
                    patch.object(deployment, 'read_state', return_value={'revision': deployment.REVISION}), \
                    patch.object(deployment, 'environment_references', return_value=['process 123']):
                with self.assertRaisesRegex(RuntimeError, 'referenced'):
                    deployment.cleanup()
            self.assertTrue((base / 'venv').exists())
            self.assertTrue((base / 'lhpojsite2').exists())

    def test_only_the_two_accepted_unused_environments_are_removed(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            for name in ('venv', 'lhpojsite2'):
                (base / name).mkdir()
                (base / name / 'pyvenv.cfg').write_text('version = test')
            (base / 'problem_data').mkdir()
            protected = base / 'problem_data/keep.txt'
            protected.write_text('keep')
            with patch.object(deployment, 'BASE', base), patch.object(deployment, 'require_root'), \
                    patch.object(deployment, 'verify'), \
                    patch.object(deployment, 'read_state', return_value={'revision': deployment.REVISION}), \
                    patch.object(deployment, 'environment_references', return_value=[]):
                deployment.cleanup()
            self.assertFalse((base / 'venv').exists())
            self.assertFalse((base / 'lhpojsite2').exists())
            self.assertEqual(protected.read_text(), 'keep')


class RecoveryGuardTest(unittest.TestCase):
    @unittest.skipUnless(deployment.fcntl, 'Requires POSIX locks')
    def test_switch_excludes_both_backup_and_stage(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(deployment, 'STATE', Path(directory)):
            with deployment.operation_lock('stage'):
                with deployment.operation_lock('backup'):
                    with self.assertRaises(BlockingIOError), deployment.operation_lock('cutover'):
                        self.fail('Switched during backup')
                with self.assertRaises(BlockingIOError), deployment.operation_lock('cutover'):
                    self.fail('Switched during staging')
            with deployment.operation_lock('cutover'):
                for phase in ('backup', 'stage'):
                    with self.assertRaises(BlockingIOError), deployment.operation_lock(phase):
                        self.fail('Started ' + phase + ' during cutover')

    @unittest.skipUnless(deployment.fcntl, 'Requires POSIX locks')
    def test_authorized_switch_can_coexist_with_backup_but_not_stage(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(deployment, 'STATE', Path(directory)):
            with deployment.operation_lock('backup'):
                with deployment.operation_lock('cutover', allow_backup_in_progress=True):
                    with self.assertRaises(BlockingIOError), deployment.operation_lock('stage'):
                        self.fail('Staged over an active switch')
                    with self.assertRaises(BlockingIOError), deployment.operation_lock('verify', True):
                        self.fail('Started another operation during cutover')

    def test_cutover_time_failure_cannot_mutate_configuration(self):
        with patch.object(deployment, 'require_root'), \
                patch.object(deployment, 'assert_time', side_effect=RuntimeError('too early')), \
                patch.object(deployment, 'run') as runner, \
                patch.object(deployment, 'install_nginx') as install:
            with self.assertRaisesRegex(RuntimeError, 'too early'):
                deployment.cutover(SimpleNamespace())
            runner.assert_not_called()
            install.assert_not_called()

    def test_baseline_restore_refuses_a_changed_schema(self):
        with patch.object(deployment, 'require_root'), \
                patch.object(deployment, 'counts', return_value={'latest_judge_migration': '0234_example'}), \
                patch.object(deployment, 'run') as runner:
            with self.assertRaisesRegex(RuntimeError, 'before the schema changed'):
                deployment.restore_baseline()
            runner.assert_not_called()

    def test_acceptance_requires_functional_test_confirmation(self):
        with patch.object(deployment, 'require_root'), patch.object(deployment, 'verify') as verify:
            with self.assertRaisesRegex(RuntimeError, 'functional-test'):
                deployment.accept(SimpleNamespace(functional_tests_passed=False))
            verify.assert_not_called()


class CommandLineTest(unittest.TestCase):
    def test_mutating_phases_are_plan_only_without_execute(self):
        for phase in ('stage', 'backup', 'cutover', 'resume', 'verify', 'accept', 'cleanup', 'classic'):
            with self.subTest(phase=phase):
                result = subprocess.run([sys.executable, '-B', str(SCRIPT), phase],
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('PLAN ONLY', result.stdout)

    def test_unknown_phase_is_rejected(self):
        result = subprocess.run([sys.executable, '-B', str(SCRIPT), 'restart-all'],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)


if __name__ == '__main__':
    unittest.main()
