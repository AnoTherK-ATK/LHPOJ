#!/usr/bin/env python3
"""Explicit, phase-based tools for the approved LHPOJ New Year rollout."""

import argparse
import ast
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
from contextlib import ExitStack, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    import fcntl
    import pwd
except ImportError:  # Allow pure-function tests and plan-only mode on Windows.
    fcntl = None
    pwd = None


BASE = Path('/home/lhpoj')
REVISION = '3ab554c501a7fa97f9490ff2e6b25531db39f06e'
RELEASE = BASE / 'releases/site-2027-01-01'
CURRENT = BASE / 'current'
LEGACY = BASE / 'site'
STATE = BASE / 'deploy-state/site-2027-01-01'
NODE = BASE / 'tools/node24'
NGINX = Path('/etc/nginx/conf.d/nginx.conf')
SCHOOL_HOST = 'lhpoj.lehongphong.edu.vn'
SCHOOL_CERTIFICATE_DIR = Path('/etc/letsencrypt/live') / SCHOOL_HOST
MAINTENANCE = Path('/var/lib/lhpoj/maintenance')
TOOLS = Path(__file__).resolve().parent
OLD_PYTHON = BASE / 'venv/bin/python'
PYTHON = RELEASE / 'venv/bin/python'
VIETNAM = timezone(timedelta(hours=7))
CUTOVER = datetime(2027, 1, 1, 0, 0, tzinfo=VIETNAM)
EARLY_CUTOVER = False
SERVICES = ('bridged', 'wsevent', 'celery', 'site')


def run(args, **kwargs):
    """Commands never contain passwords. Secret environment values are not logged."""
    return subprocess.run([str(value) for value in args], check=True, **kwargs)


def json_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.new')
    temporary.write_text(json.dumps(data, indent=2) + '\n')
    temporary.chmod(0o600)
    temporary.replace(path)


def read_state(name):
    return json.loads((STATE / (name + '.json')).read_text())


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def require_root():
    require(os.geteuid() == 0, 'This phase needs sudo.')


def operator(args, **kwargs):
    if os.geteuid() == 0:
        return run(['runuser', '-u', 'lhpoj', '--', *args], **kwargs)
    require(pwd.getpwuid(os.geteuid()).pw_name == 'lhpoj', 'Run as lhpoj or root.')
    return run(args, **kwargs)


def assert_time(now=None):
    now = now or datetime.now(timezone.utc)
    require(now >= CUTOVER or EARLY_CUTOVER, 'Cutover is not permitted before 2027-01-01 00:00 +07:00.')


@contextmanager
def operation_lock(phase, allow_backup_in_progress=False):
    STATE.mkdir(parents=True, exist_ok=True)
    # Offline staging and the streaming backup touch separate files. Switching
    # services requires exclusive ownership of both operations.
    with ExitStack() as stack:
        for name in ('operation.lock', 'stage.lock'):
            skip_backup = phase == 'stage' or (phase != 'backup' and allow_backup_in_progress)
            if (skip_backup and name == 'operation.lock') or (phase == 'backup' and name == 'stage.lock'):
                continue
            lock = stack.enter_context((STATE / name).open('a'))
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def db_config():
    for node in ast.parse((LEGACY / 'dmoj/local_settings.py').read_text()).body:
        if isinstance(node, ast.Assign):
            if any(isinstance(target, ast.Name) and target.id == 'DATABASES' for target in node.targets):
                return ast.literal_eval(node.value)['default']
    raise RuntimeError('DATABASES must be reviewed manually; no literal configuration found.')


def database_snapshot():
    """Upload and validate a final SQL snapshot without storing the SQL locally."""
    config = db_config()
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    destination = 'gdrive:Backup_DB/lhpoj_predeploy_' + stamp + '.sql.gz'
    partial = destination + '.partial'
    environment = os.environ.copy()
    environment['MYSQL_PWD'] = config.get('PASSWORD', '')
    commands = [
        ['mysqldump', '--single-transaction', '--quick', '--routines', '--triggers', '--events',
         '--host=' + (config.get('HOST') or 'localhost'), '--port=' + str(config.get('PORT') or 3306),
         '--user=' + config['USER'], '--databases', config['NAME']],
        ['gzip', '-6'], ['rclone', 'rcat', partial],
    ]
    processes = []
    previous = None
    for command in commands:
        process = subprocess.Popen(command, stdin=previous,
                                   stdout=subprocess.PIPE if command != commands[-1] else None,
                                   env=environment if command == commands[0] else None)
        if previous is not None:
            previous.close()
        previous = process.stdout
        processes.append(process)
    codes = [process.wait() for process in reversed(processes)]
    require(all(code == 0 for code in codes), 'Final SQL upload failed; partial file is not a valid backup.')
    producer = subprocess.Popen(['rclone', 'cat', partial], stdout=subprocess.PIPE)
    result = subprocess.run(['gzip', '-t'], stdin=producer.stdout)
    producer.stdout.close()
    require(result.returncode == 0 and producer.wait() == 0, 'Final SQL gzip verification failed.')
    run(['rclone', 'moveto', partial, destination])
    json_write(STATE / 'final-sql.json', {'remote': destination, 'verified': True, 'revision': REVISION})


def database_counts():
    """Invoked with the existing venv to use its installed MySQL client."""
    import MySQLdb

    config = db_config()
    connection = MySQLdb.connect(host=config.get('HOST') or 'localhost', user=config['USER'],
                                 passwd=config.get('PASSWORD', ''), db=config['NAME'],
                                 port=int(config.get('PORT') or 3306), charset='utf8mb4')
    try:
        cursor = connection.cursor()
        cursor.execute('START TRANSACTION READ ONLY')
        cursor.execute("SELECT COUNT(*) FROM judge_submission WHERE status IN ('QU','P','G')")
        pending = cursor.fetchone()[0]
        cursor.execute('SELECT COUNT(*) FROM judge_contest WHERE start_time <= UTC_TIMESTAMP() '
                       'AND end_time >= UTC_TIMESTAMP()')
        contests = cursor.fetchone()[0]
        cursor.execute("SELECT name FROM django_migrations WHERE app='judge' ORDER BY name DESC LIMIT 1")
        latest = cursor.fetchone()[0]
        return {'pending_submissions': pending, 'open_contests': contests, 'latest_judge_migration': latest}
    finally:
        connection.rollback()
        connection.close()


def counts():
    executable = OLD_PYTHON if OLD_PYTHON.exists() else PYTHON
    result = run([executable, '-B', TOOLS / 'deploy.py', '_counts'], capture_output=True, text=True)
    return json.loads(result.stdout)


def migration_plan():
    code = ('import json; from django.db import connection; '
            'from django.db.migrations.executor import MigrationExecutor; '
            'executor=MigrationExecutor(connection); '
            'print(json.dumps([(migration.app_label,migration.name,backwards) '
            'for migration,backwards in executor.migration_plan(executor.loader.graph.leaf_nodes())]))')
    result = run([PYTHON, 'manage.py', 'shell', '-c', code], cwd=RELEASE / 'site',
                 capture_output=True, text=True)
    return json.loads(result.stdout.splitlines()[-1])


def validate_migration_plan(plan):
    expected = [['judge', '0234_contest_full_rejudge_after_end', False]]
    require(plan == expected, 'The migration plan differs from the single reviewed judge.0234 change.')


def nginx_text(original, switch_static=False, school_certificate_dir=None):
    guard = """
    # LHPOJ rollout maintenance guard; local probes remain available.
    set $lhpoj_maintenance 0;
    if (-f /var/lib/lhpoj/maintenance) { set $lhpoj_maintenance 1; }
    if ($remote_addr = "127.0.0.1") { set $lhpoj_maintenance 0; }
    if ($remote_addr = "::1") { set $lhpoj_maintenance 0; }
    if ($lhpoj_maintenance = 1) { return 503; }
"""
    if '# LHPOJ rollout maintenance guard' not in original:
        original, number = re.subn(r'(server_name\s+lhpoj\.io\.vn\s*;)',
                                   lambda match: match[0] + guard, original)
        require(number == 2, 'Expected the reviewed HTTP and HTTPS server_name entries.')
    if switch_static:
        original, number = re.subn(r'(location\s+/static\s*\{[^{}]*?\broot\s+)[^;]+;',
                                   lambda match: match[1] + '/home/lhpoj/current/;', original)
        require(number == 1, 'Expected exactly one reviewed /static root mapping.')
        original = re.sub(r'(^\s*root\s+)/home/lhpoj/site/resources/icons/?\s*;',
                          r'\g<1>/home/lhpoj/current/static/icons;', original, flags=re.M)
        original = re.sub(r'(^\s*root\s+)/home/lhpoj/site/?\s*;',
                          r'\g<1>/home/lhpoj/current/static/;', original, flags=re.M)
        if '# LHPOJ host filter' not in original:
            host_filter = r"""
    # LHPOJ host filter
    if ($http_host !~* "^lhpoj\.io\.vn\.?(?::[0-9]+)?$") { return 444; }
"""
            original, number = re.subn(r'(server_name\s+lhpoj\.io\.vn\s*;)',
                                       lambda match: match[0] + host_filter, original)
            require(number == 2, 'Expected the reviewed HTTP and HTTPS server_name entries.')
        if '# LHPOJ default TLS server' not in original:
            # The package's existing port 80 default server has no uWSGI upstream.
            original += """
# LHPOJ default TLS server
server {
    listen 443 ssl default_server;
    listen [::]:443 ssl default_server;
    ssl_reject_handshake on;
}
"""
        if school_certificate_dir is not None and '# LHPOJ school domain redirect' not in original:
            original += f"""
# LHPOJ school domain redirect
server {{
    listen 80;
    listen [::]:80;
    server_name {SCHOOL_HOST};
    return 301 https://lhpoj.io.vn$request_uri;
}}
server {{
    listen 443 ssl http2;
    listen [::]:443 ssl http2;
    server_name {SCHOOL_HOST};
    ssl_certificate {school_certificate_dir / 'fullchain.pem'};
    ssl_certificate_key {school_certificate_dir / 'privkey.pem'};
    return 301 https://lhpoj.io.vn$request_uri;
}}
"""
    original = re.sub(r'^[ \t]*ssl\s+on\s*;[^\S\n]*\n', '', original, flags=re.M)
    return original


def school_redirect_certificate_dir():
    certificate = SCHOOL_CERTIFICATE_DIR / 'fullchain.pem'
    if not certificate.is_file() or not (SCHOOL_CERTIFICATE_DIR / 'privkey.pem').is_file():
        return None
    try:
        run(['openssl', 'verify', '-purpose', 'sslserver', '-verify_hostname', SCHOOL_HOST,
             '-untrusted', certificate, certificate], capture_output=True)
    except subprocess.CalledProcessError:
        return None
    return SCHOOL_CERTIFICATE_DIR


def install_nginx(text):
    previous = NGINX.read_bytes()
    NGINX.write_text(text)
    try:
        run(['nginx', '-t'])
    except Exception:
        NGINX.write_bytes(previous)
        raise
    run(['systemctl', 'reload', 'nginx'])


def render_program(name, beat_autostart=False, ink=True):
    app = (CURRENT / 'site').as_posix()
    binary = (CURRENT / 'venv/bin').as_posix()
    programs = {
        'site': (f'{binary}/uwsgi --ini {app}/uwsgi.ini', None, 60),
        'bridged': (f'{binary}/python manage.py runbridged', 'lhpojbridged', 60),
        'celery': (f'{binary}/celery -A dmoj_celery worker --loglevel=INFO', 'lhpojcelery', 600),
        'beat': (f'{binary}/celery -A lhpoj_beat beat --schedule /home/lhpoj/state/beat/schedule '
                 '--pidfile /home/lhpoj/state/beat/beat.pid --loglevel=INFO', 'lhpojcelery', 60),
        'wsevent': (f'{NODE.as_posix()}/bin/node {app}/websocket/daemon.js', 'lhpojwsevent', 60),
    }
    command, user, wait = programs[name]
    node_path = f',NODE_PATH="{app}/node_modules"' if name == 'wsevent' else ''
    signal = 'INT' if name == 'bridged' else 'TERM'
    return ''.join([
        f'[program:{name}]\ncommand={command}\ndirectory={app}\n',
        f'user={user}\n' if user else '',
        f'environment=LHPOJ_INK_ENABLED="{int(ink)}",LHPOJ_INK_HMR="0"{node_path}\n',
        f'autostart={str(name != "beat" or beat_autostart).lower()}\nautorestart=true\n',
        f'stopsignal={signal}\nstopwaitsecs={wait}\nstopasgroup=false\nkillasgroup=true\n',
        f'redirect_stderr=true\nstdout_logfile=/var/log/lhpoj/{name}.log\n',
        'stdout_logfile_maxbytes=10MB\nstdout_logfile_backups=3\n',
    ])


def extract_artifact(artifact, expected):
    with artifact.open('rb') as handle:
        actual = hashlib.file_digest(handle, 'sha256').hexdigest()
    require(actual == expected, 'Artifact checksum mismatch.')
    if RELEASE.exists():
        manifest = json.loads((RELEASE / 'manifest.json').read_text())
        require(manifest['revision'] == REVISION, 'Existing staging directory has a different revision.')
        return manifest
    RELEASE.mkdir(parents=True, mode=0o755)
    with tarfile.open(artifact) as archive:
        for entry in archive.getmembers():
            target = (RELEASE / entry.name).resolve()
            require(target.is_relative_to(RELEASE.resolve()), 'Artifact path escapes release directory.')
        archive.extractall(RELEASE, filter='data')
    manifest = json.loads((RELEASE / 'manifest.json').read_text())
    require(manifest['revision'] == REVISION, 'Unexpected source revision.')
    require(re.fullmatch(r'v24\.\d+\.\d+', manifest['node_version']), 'Expected a pinned Node 24 release.')
    return manifest


def prepare_runtime(app):
    # django-recaptcha2 1.4.1 still imports the pre-Django 4 translation alias.
    packages = RELEASE / 'venv/lib/python3.12/site-packages'
    package = packages / 'snowpenguin/django/recaptcha2'
    for relative in ('fields.py', 'templatetags/recaptcha2.py'):
        path = package / relative
        source = path.read_text()
        old = 'from django.utils.translation import ugettext_lazy as _'
        if old in source:
            path.write_text(source.replace(old, old.replace('ugettext_lazy', 'gettext_lazy')))
    # wpadmin still uses a non-raw regex literal, which Python 3.12 warns about.
    menu = packages / 'wpadmin/menu/items.py'
    if menu.is_file():
        source = menu.read_text(encoding='utf-8')
        old = r"re.match('^%s\d+/$'"
        if old in source:
            menu.write_text(source.replace(old, old.replace("match('", "match(r'")), encoding='utf-8')
    # Keep existing soft-deleted problems available for recovery. Only this
    # scheduler entry point changes; workers keep the normal application.
    (app / 'lhpoj_beat.py').write_text(
        'from dmoj_celery import app\n'
        "app.conf.beat_schedule.pop('problem-garbage-collector', None)\n",
    )


def stage(args):
    require(os.geteuid() != 0, 'Stage as lhpoj, not root.')
    require(sys.version_info >= (3, 12), 'Stage requires Python 3.12.')
    require(not CURRENT.exists(), 'Do not stage over an active release.')
    require(shutil.disk_usage(BASE).free >= 2 * 1024**3, 'Less than 2 GiB free before staging.')
    RELEASE.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
    RELEASE.parent.chmod(0o755)
    manifest = extract_artifact(Path(args.artifact), args.sha256)
    if NODE.exists():
        version = run([NODE / 'bin/node', '--version'], capture_output=True, text=True).stdout.strip()
        require(version == manifest['node_version'], 'Existing Node runtime differs from the artifact.')
    else:
        NODE.parent.mkdir(parents=True, exist_ok=True)
        NODE.parent.chmod(0o755)
        shutil.move(str(RELEASE / 'node'), NODE)
    run(['chmod', '-R', 'a+rX', NODE])
    run(['python3.12', '-m', 'venv', RELEASE / 'venv'])
    environment = os.environ.copy()
    environment['PATH'] = str(NODE / 'bin') + ':' + environment['PATH']
    environment['PIP_NO_CACHE_DIR'] = '1'
    environment.update(LHPOJ_INK_ENABLED='1', LHPOJ_INK_HMR='0', UWSGI_BUILD_CORES='1')
    app = RELEASE / 'site'
    run([PYTHON, '-m', 'pip', 'install', '-r', 'requirements.txt', '-r', 'additional_requirements.txt'],
        cwd=app, env=environment)
    prepare_runtime(app)
    settings = app / 'dmoj/local_settings.py'
    for relative in ('dmoj/local_settings.py', 'websocket/config.js'):
        destination = app / relative
        require(not destination.is_symlink(), 'Unexpected configuration symlink.')
        shutil.copyfile(LEGACY / relative, destination)
        destination.chmod(0o600)
    run([NODE / 'bin/node', '--check', 'websocket/config.js'], cwd=app)
    with settings.open('a') as handle:
        handle.write('\n# Approved production release overrides.\nDEBUG = False\n'
                     'import os as _release_os\n'
                     "LHPOJ_INK_ENABLED = _release_os.environ.get('LHPOJ_INK_ENABLED', '1') == '1'\n"
                     '# Supervisor captures stderr and rotates the per-service log.\n'
                     "_bridge = LOGGING['handlers']['bridge']\n"
                     "LOGGING['handlers']['bridge'] = {'level': _bridge['level'], "
                     "'formatter': _bridge['formatter'], 'class': 'logging.StreamHandler'}\n"
                     "LOGGING['loggers']['judge.bridge']['propagate'] = False\n"
                     "LOGGING['loggers']['django.request'] = {'handlers': ['console'], "
                     "'level': 'ERROR', 'propagate': False}\n"
                     "LOGGING['loggers']['django.security.DisallowedHost'] = {'handlers': [], 'propagate': False}\n"
                     "if 'DEFAULT_FROM_EMAIL' not in globals() and globals().get('EMAIL_HOST_USER'):\n"
                     '    DEFAULT_FROM_EMAIL = EMAIL_HOST_USER\n'
                     "ALLOWED_HOSTS = ['lhpoj.io.vn']\n"
                     'SESSION_COOKIE_SECURE = True\nCSRF_COOKIE_SECURE = True\n'
                     "COMPRESS_CSS_FILTERS = ['compressor.filters.css_default.CssAbsoluteFilter', "
                     "'compressor.filters.cssmin.rCSSMinFilter']\n"
                     "COMPRESS_JS_FILTERS = ['compressor.filters.jsmin.rJSMinFilter']\n"
                     "COMPRESS_STORAGE = 'compressor.storage.CompressorFileStorage'\n"
                     f"STATIC_ROOT = {str(RELEASE / 'static')!r}\n")
    settings.chmod(0o600)
    ini = (LEGACY / 'uwsgi.ini').read_text()
    for key, value in [('chdir', app), ('pythonpath', app), ('virtualenv', RELEASE / 'venv')]:
        ini, number = re.subn(r'^' + key + r'\s*=.*$', key + ' = ' + str(value), ini, flags=re.M)
        require(number == 1, 'Unexpected uWSGI configuration for ' + key)
    ini += '\ndie-on-term = true\n'
    for key, value in [('cheaper-rss-limit-soft', 805306368), ('cheaper-rss-limit-hard', 1073741824)]:
        ini, number = re.subn(r'^' + key + r'\s*=.*$', key + ' = ' + str(value), ini, flags=re.M)
        require(number == 1, 'Unexpected uWSGI RSS limit configuration.')
    (app / 'uwsgi.ini').write_text(ini)
    for command in [('check',), ('check_ink_assets',), ('compilemessages',), ('compilejsi18n',),
                    ('collectstatic', '--noinput')]:
        run([PYTHON, 'manage.py', *command], cwd=app, env=environment)
    for source in (app / '502.html', app / 'robots.txt', RELEASE / 'static/icons/logo.png'):
        shutil.copyfile(source, RELEASE / 'static' / source.name)
    run([PYTHON, 'manage.py', 'shell', '-c', 'import importlib; '
         'importlib.import_module("compressor.filters.cssmin").rCSSMinFilter; '
         'importlib.import_module("compressor.filters.jsmin").rJSMinFilter'], cwd=app)
    validate_migration_plan(migration_plan())
    with (RELEASE / 'requirements-installed.txt').open('w') as output:
        run([PYTHON, '-m', 'pip', 'freeze'], stdout=output)
    json_write(STATE / 'stage.json', manifest)


def backup():
    require(pwd.getpwuid(os.geteuid()).pw_name == 'lhpoj', 'Run backup as lhpoj.')
    (STATE / 'backup.json').unlink(missing_ok=True)
    destination = STATE / 'full-backup.log'
    with destination.open('w') as output:
        run(['/usr/local/bin/auto_backup_gdrive.sh'], stdout=output, stderr=subprocess.STDOUT)
    text = destination.read_text()
    require('SUCCESS MySQL:' in text and 'SUCCESS folder:' in text, 'Expected verified backup success records.')
    json_write(STATE / 'backup.json', {
        'verified': True, 'completed': datetime.now(timezone.utc).isoformat(),
        'success_records': [line for line in text.splitlines() if 'SUCCESS ' in line],
    })


def service_access():
    run(['groupadd', '-f', 'lhpojapp'])
    for user in ('lhpoj', 'lhpojuwsgi', 'lhpojbridged', 'lhpojcelery', 'lhpojwsevent'):
        run(['usermod', '-a', '-G', 'lhpojapp', user])
    run(['usermod', '-a', '-G', 'www-data', 'lhpojuwsgi'])
    for directory, children, files in os.walk(RELEASE, followlinks=False):
        path = Path(directory)
        shutil.chown(path, group='lhpojapp')
        path.chmod(0o755)
        for name in files:
            file = path / name
            if file.is_symlink():
                continue
            executable = bool(file.stat().st_mode & 0o111)
            shutil.chown(file, group='lhpojapp')
            file.chmod(0o750 if executable else 0o640)
    static = RELEASE / 'static'
    for directory, children, files in os.walk(static):
        shutil.chown(directory, group='www-data')
        Path(directory).chmod(0o2775)
        for name in files:
            file = Path(directory) / name
            if not file.is_symlink():
                file.chmod(0o644)
    run(['install', '-d', '-m', '2775', '-o', 'lhpojuwsgi', '-g', 'www-data', static / 'cache'])
    run(['install', '-d', '-m', '2750', '-o', 'root', '-g', 'lhpoj', '/var/log/lhpoj'])
    run(['install', '-d', '-m', '700', '-o', 'lhpojcelery', '-g', 'lhpojcelery', BASE / 'state/beat'])


def probe():
    for route in ('/', '/problems/', '/contests/', '/submissions/'):
        run(['curl', '--fail', '--silent', '--show-error', '--max-time', '30', '--resolve',
             'lhpoj.io.vn:443:127.0.0.1', '-o', '/dev/null', 'https://lhpoj.io.vn' + route])
    run(['supervisorctl', 'status', *SERVICES])


def beat_counts():
    code = ('import json; from judge.models import Problem,Contest; from lhpoj_beat import app; '
            'from django.utils import timezone; '
            "print(json.dumps({'expired_problems':Problem.expired_deletion.count(),"
            "'full_rejudge_contests':Contest.objects.filter(run_pretests_only=True,"
            'full_rejudge_after_end=True,full_rejudge_done=False,end_time__lte=timezone.now()).count(),'
            '"timezone":str(app.conf.timezone),"schedules":{name:{"task":value["task"],'
            '"schedule":str(value["schedule"])} for name,value in app.conf.beat_schedule.items()}}))')
    result = run([PYTHON, 'manage.py', 'shell', '-c', code], cwd=RELEASE / 'site',
                 capture_output=True, text=True)
    return json.loads(result.stdout.splitlines()[-1])


def cutover(args):
    require_root()
    assert_time()
    require(shutil.disk_usage(BASE).free >= 1536 * 1024**2, 'Keep at least 1.5 GiB free at cutover.')
    require(not CURRENT.exists() and not CURRENT.is_symlink(), 'The active-release pointer needs manual review.')
    require(read_state('stage')['revision'] == REVISION, 'Stage revision mismatch.')
    if args.allow_backup_in_progress:
        log = (STATE / 'full-backup.log').read_text()
        require('SUCCESS MySQL:' in log, 'The predeployment SQL backup must be verified.')
        json_write(STATE / 'backup-override.json', {
            'reason': 'Operator authorized proceeding while the full backup continues.',
            'time': datetime.now(timezone.utc).isoformat(),
            'full_problem_backup_verified': False,
        })
    else:
        saved_backup = read_state('backup')
        completed = datetime.fromisoformat(saved_backup['completed'])
        require(saved_backup['verified'] and completed >= CUTOVER - timedelta(days=1),
                'Complete and verified rollout backup is required.')
    require(not (STATE / 'cutover.json').exists(), 'Cutover already completed; use restart/verify.')
    inventory = counts()
    require(not inventory['open_contests'] or args.allow_active_contests, 'Review open contests before cutover.')
    require(inventory['latest_judge_migration'].startswith('0233_'),
            'Unexpected production schema; review migration plan.')
    validate_migration_plan(migration_plan())
    saved = STATE / 'original'
    require(not saved.exists(), 'Recovery files exist. Inspect recovery state before retrying cutover.')
    for relative in ('dmoj/local_settings.py', 'websocket/config.js'):
        require((LEGACY / relative).read_bytes() == (RELEASE / 'site' / relative).read_bytes().split(
            b'\n# Approved production release overrides.\n', 1)[0], 'Production settings changed. Restage first.')
    saved.mkdir(mode=0o700)
    shutil.copy2(NGINX, saved / 'nginx.conf')
    for name in (*SERVICES, 'beat'):
        old = Path('/etc/supervisor/conf.d') / (name + '.conf')
        if old.exists():
            shutil.copy2(old, saved / old.name)
    shutil.copy2(LEGACY / 'restart.sh', saved / 'restart.sh')
    shutil.copy2(LEGACY / 'websocket/config.js', saved / 'websocket-config.js')
    shutil.copy2(LEGACY / 'uwsgi.ini', saved / 'uwsgi.ini')
    shutil.copy2(LEGACY / 'dmoj/local_settings.py', saved / 'local_settings.py')
    (saved / 'local_settings.py').chmod(0o600)
    # Keep Supervisor configuration writable only by root before any reload.
    for item in (Path('/etc/supervisor'), Path('/etc/supervisor/conf.d'),
                 Path('/etc/supervisor/supervisord.conf'),
                 *(Path('/etc/supervisor/conf.d') / (name + '.conf') for name in SERVICES)):
        require(item.stat().st_uid == 0 and not item.is_symlink(), 'Check Supervisor ownership.')
        item.chmod(0o755 if item.is_dir() else 0o644)
    with (saved / 'requirements-old.txt').open('w') as output:
        run([OLD_PYTHON, '-m', 'pip', 'freeze'], stdout=output)
    run(['install', '-d', '-m', '755', '/var/lib/lhpoj'])
    MAINTENANCE.touch(mode=0o644)
    install_nginx(nginx_text(NGINX.read_text()))
    deadline = time.monotonic() + 600
    while counts()['pending_submissions']:
        require(time.monotonic() < deadline, 'Submissions did not drain. Maintenance is retained.')
        time.sleep(5)
    active = run([OLD_PYTHON.parent / 'celery', '-A', 'dmoj_celery', 'inspect', 'active', '--json'],
                 cwd=LEGACY, capture_output=True, text=True)
    require(not any(json.loads(active.stdout).values()), 'Celery jobs are still active; do not stop them.')
    status = subprocess.run(['supervisorctl', 'status', 'beat'], capture_output=True, text=True)
    require('RUNNING' not in status.stdout, 'A Beat scheduler is already running; review ownership.')
    run(['supervisorctl', 'stop', 'site', 'celery', 'bridged', 'wsevent'])
    operator(['python3', '-B', TOOLS / 'deploy.py', '_snapshot', '--execute'])
    run([PYTHON, 'manage.py', 'migrate', '--plan'], cwd=RELEASE / 'site')
    validate_migration_plan(migration_plan())
    run([PYTHON, 'manage.py', 'migrate', 'judge', '0234', '--noinput'], cwd=RELEASE / 'site')
    activate_release(args)


def activate_release(args):
    require_root()
    assert_time()
    require(read_state('stage')['revision'] == REVISION, 'Stage revision mismatch.')
    require(read_state('final-sql')['verified'], 'Final SQL snapshot must be recorded.')
    require(counts()['latest_judge_migration'].startswith('0234_'), 'Expected the reviewed 0234 schema.')
    service_access()
    if CURRENT.exists() or CURRENT.is_symlink():
        require(CURRENT.is_symlink() and CURRENT.resolve() == RELEASE.resolve(), 'Unexpected active release.')
    else:
        CURRENT.symlink_to(RELEASE, target_is_directory=True)
    for name in (*SERVICES, 'beat'):
        (Path('/etc/supervisor/conf.d') / (name + '.conf')).write_text(render_program(name))
    install_nginx(nginx_text(NGINX.read_text(), switch_static=True,
                             school_certificate_dir=school_redirect_certificate_dir()))
    run(['supervisorctl', 'reread'])
    run(['supervisorctl', 'update', *SERVICES, 'beat'])
    finish_cutover(args)


def finish_cutover(args):
    require_root()
    assert_time()
    require(CURRENT.resolve() == RELEASE.resolve(), 'Active release does not match this rollout.')
    require(counts()['latest_judge_migration'].startswith('0234_'), 'Expected the reviewed 0234 schema.')
    require(read_state('final-sql')['verified'], 'Final SQL snapshot must be recorded.')
    probe()
    backlog = beat_counts()
    json_write(STATE / 'beat-backlog.json', backlog)
    require(all(job['task'] != 'judge.tasks.problem.problem_garbage_collect'
                for job in backlog['schedules'].values()), 'Unexpected permanent deletion schedule.')
    pending = backlog['full_rejudge_contests']
    require(not pending or args.allow_beat_backlog,
            'Beat backlog needs review. Core services are started; maintenance remains enabled.')
    (Path('/etc/supervisor/conf.d/beat.conf')).write_text(render_program('beat', beat_autostart=True))
    run(['supervisorctl', 'reread'])
    run(['supervisorctl', 'update', 'beat'])
    run(['supervisorctl', 'status', *SERVICES, 'beat'])
    run(['install', '-m', '750', '-o', 'lhpoj', '-g', 'lhpoj', TOOLS / 'restart.sh', LEGACY / 'restart.sh'])
    for name in ('node', 'npm', 'npx'):
        link = Path('/usr/local/bin') / name
        if link.exists() or link.is_symlink():
            require(link.is_symlink() and link.resolve() == (NODE / 'bin' / name).resolve(),
                    'Review existing local runtime link ' + str(link))
        else:
            link.symlink_to(NODE / 'bin' / name)
    json_write(STATE / 'cutover.json', {'revision': REVISION, 'completed': datetime.now(timezone.utc).isoformat()})


def verify():
    require_root()
    probe()
    run(['supervisorctl', 'status', 'beat'])
    run(['runuser', '-u', 'lhpoj', '--', str(NODE / 'bin/node'), '--version'])
    run(['redis-cli', 'PING'])
    run([CURRENT / 'venv/bin/celery', '-A', 'dmoj_celery', 'inspect', 'ping', '--json'],
        cwd=RELEASE / 'site')
    run([PYTHON, 'manage.py', 'check'], cwd=RELEASE / 'site')
    json_write(STATE / 'verify.json', {'revision': REVISION, 'automated_checks_passed': True})


def accept(args):
    require_root()
    require(args.functional_tests_passed, 'Explicit functional-test confirmation is required.')
    require(read_state('cutover')['revision'] == REVISION, 'Cutover has not completed.')
    verify()
    MAINTENANCE.unlink(missing_ok=True)
    json_write(STATE / 'accepted.json', {
        'revision': REVISION, 'functional_tests_confirmed': True,
        'completed': datetime.now(timezone.utc).isoformat(),
    })


def environment_references(target):
    references = []
    for entry in Path('/proc').iterdir():
        if not entry.name.isdigit():
            continue
        try:
            command = (entry / 'cmdline').read_bytes().decode(errors='replace')
        except (FileNotFoundError, PermissionError, ProcessLookupError):
            continue
        try:
            executable = os.readlink(entry / 'exe')
        except OSError:
            executable = ''
        try:
            maps = (entry / 'maps').read_text(errors='replace')
        except OSError:
            maps = ''
        try:
            environment = (entry / 'environ').read_bytes().split(b'\0')
            env_reference = any(
                item == ('VIRTUAL_ENV=' + str(target)).encode() or
                (item.startswith(b'PATH=') and (str(target) + '/bin').encode() in item[5:].split(b':'))
                for item in environment
            )
        except OSError:
            env_reference = False
        if (str(target) in command or str(target) in maps or env_reference or
                executable.startswith(str(target) + '/')):
            references.append('process ' + entry.name)
    files = list(Path('/etc/supervisor/conf.d').glob('*.conf')) + list(BASE.glob('*.sh')) + [
        CURRENT / 'site/uwsgi.ini', LEGACY / 'restart.sh', BASE / '.profile', BASE / '.bashrc',
    ]
    for file in files:
        if file.exists() and str(target) in file.read_text(errors='replace'):
            references.append(str(file))
    cron = subprocess.run(['crontab', '-u', 'lhpoj', '-l'], capture_output=True, text=True)
    if str(target) in cron.stdout:
        references.append('lhpoj crontab')
    return references


def cleanup():
    require_root()
    require(read_state('accepted')['revision'] == REVISION, 'Acceptance must be recorded before cleanup.')
    verify()
    for target in (BASE / 'venv', BASE / 'lhpojsite2'):
        require(target.is_dir() and not target.is_symlink() and target.resolve().parent == BASE,
                'Unexpected old environment path.')
        require((target / 'pyvenv.cfg').is_file(), 'Not a verified virtualenv: ' + str(target))
        refs = environment_references(target)
        require(not refs, 'Environment is still referenced: ' + ', '.join(refs))
        shutil.rmtree(target)
        print('Removed unused environment', target)


def classic():
    require_root()
    path = Path('/etc/supervisor/conf.d/site.conf')
    previous = path.read_text()
    updated, count = re.subn(r'(^environment\s*=[^\r\n]*?\bLHPOJ_INK_ENABLED=)"[01]"',
                             r'\g<1>"0"', previous, flags=re.M)
    require(count == 1, 'Expected a single LHPOJ_INK_ENABLED setting in site.conf.')
    if updated != previous:
        path.write_text(updated)
        run(['supervisorctl', 'reread'])
        run(['supervisorctl', 'update', 'site'])
    probe()
    print('Classic interface selected on the new code/schema. Maintenance has not been removed.')


def restore_baseline():
    require_root()
    require(counts()['latest_judge_migration'].startswith('0233_'),
            'Baseline recovery is permitted only before the schema changed. No reverse migration is automatic.')
    saved = STATE / 'original'
    require((saved / 'nginx.conf').is_file(), 'Original configuration snapshot is missing.')
    for name in SERVICES:
        require((saved / (name + '.conf')).is_file(), 'An original service configuration is missing.')
    for name in SERVICES:
        shutil.copy2(saved / (name + '.conf'), Path('/etc/supervisor/conf.d') / (name + '.conf'))
        (Path('/etc/supervisor/conf.d') / (name + '.conf')).chmod(0o644)
    run(['supervisorctl', 'reread'])
    run(['supervisorctl', 'update', *SERVICES])
    for name in SERVICES:
        status = subprocess.run(['supervisorctl', 'status', name], capture_output=True, text=True)
        if 'RUNNING' not in status.stdout:
            run(['supervisorctl', 'start', name])
    probe()
    install_nginx((saved / 'nginx.conf').read_text())
    MAINTENANCE.unlink(missing_ok=True)
    print('Original application configuration restored on the unchanged 0233 schema.')


def main():
    global EARLY_CUTOVER
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase', choices=[
        'audit', 'stage', 'backup', 'cutover', 'verify', 'accept',
        'resume', 'cleanup', 'classic', 'restore-baseline', '_counts', '_snapshot',
    ])
    parser.add_argument('--execute', action='store_true', help='Required for every mutating phase.')
    parser.add_argument('--artifact')
    parser.add_argument('--sha256')
    parser.add_argument('--allow-active-contests', action='store_true')
    parser.add_argument('--allow-beat-backlog', action='store_true')
    parser.add_argument('--allow-backup-in-progress', action='store_true')
    parser.add_argument('--allow-early-cutover', action='store_true')
    parser.add_argument('--functional-tests-passed', action='store_true')
    args = parser.parse_args()
    EARLY_CUTOVER = args.allow_early_cutover
    if args.phase == '_counts':
        print(json.dumps(database_counts()))
        return
    if args.phase == '_snapshot':
        require(args.execute and MAINTENANCE.exists(), 'Final SQL snapshot requires explicit execution in maintenance.')
        database_snapshot()
        return
    if args.phase == 'audit':
        print(json.dumps({'revision': REVISION, 'cutover_not_before': CUTOVER.isoformat(),
                          'free_bytes': shutil.disk_usage(BASE).free, 'database': counts()}, indent=2))
        return
    if not args.execute:
        print('PLAN ONLY', args.phase, 'for revision', REVISION, '; no changes were made.')
        return
    os.umask(0o027)
    with operation_lock(args.phase, args.allow_backup_in_progress):
        if EARLY_CUTOVER:
            json_write(STATE / 'time-override.json', {
                'reason': 'Operator explicitly authorized switching immediately before midnight.',
                'time': datetime.now(timezone.utc).isoformat(),
            })
        functions = {'stage': lambda: stage(args), 'backup': backup, 'cutover': lambda: cutover(args),
                     'resume': lambda: activate_release(args), 'verify': verify,
                     'accept': lambda: accept(args), 'cleanup': cleanup, 'classic': classic,
                     'restore-baseline': restore_baseline}
        functions[args.phase]()


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print('FAILED:', str(error), file=sys.stderr)
        print('No automatic database restore or maintenance removal was performed.', file=sys.stderr)
        sys.exit(1)
