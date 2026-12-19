import base64
import io
import os
import shutil
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from django.conf import settings
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from examintegrity.audit_wire import AuditIntegrityError
from examintegrity.models import ExamArtifactDisposition, ExamArtifactEvidence, ExamAuditEvent, ExamPrintJob, \
    ExamPrintPackage
from examintegrity.print_jobs import pending_print_job_ids
from examintegrity.print_worker import _claim, package_print_job
from examintegrity.test_print_jobs import PrintJobRequests, _TEST_PROVIDER

_SIGNING_KEY = None


def sign_manifest(data):
    return _SIGNING_KEY.sign(data)


def publish_package(stream, *, job_id, zip_sha256):
    directory = Path(settings.TEST_PRINT_PACKAGE_DIRECTORY)
    ref = f'{job_id}.{zip_sha256}'
    target = directory / ref
    tmp = NamedTemporaryFile(dir=directory, prefix=f'.{ref}.', delete=False)
    try:
        try:
            shutil.copyfileobj(stream, tmp)
            tmp.flush()
        finally:
            tmp.close()
        try:
            os.link(tmp.name, target)
        except FileExistsError:
            pass
    finally:
        Path(tmp.name).unlink(missing_ok=True)
    return ref


@contextmanager
def open_package(ref):
    with (Path(settings.TEST_PRINT_PACKAGE_DIRECTORY) / ref).open('rb') as stream:
        yield stream


class PrintPackageFixtures:
    def setUp(self):
        super().setUp()
        private = Ed25519PrivateKey.generate()
        public = private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        self.storage = self.enterContext(TemporaryDirectory())
        self.enterContext(patch(f'{__name__}._SIGNING_KEY', private))
        self.enterContext(self.settings(
            EXAM_ARCHIVE_PRODUCTION_VERIFIER=_TEST_PROVIDER,
            EXAM_ARCHIVE_PRINT_PACKAGE_ADAPTER=__name__,
            EXAM_ARCHIVE_PRINT_MANIFEST_PUBLIC_KEY=base64.b64encode(public).decode('ascii'),
            TEST_PRINT_PACKAGE_DIRECTORY=self.storage,
        ))


class PrintReleaseTest(PrintPackageFixtures, PrintJobRequests, TestCase):
    def setUp(self):
        super().setUp()
        response = self.create_job(self.preview_token([self.first, self.second]))
        self.assertEqual(response.status_code, 202, response.content)
        self.job = ExamPrintJob.objects.get(pk=response.json()['job_id'])

    def url(self, view):
        return reverse(f'examintegrity:{view}', args=[self.contest.key, self.job.pk])

    def post(self, view, payload):
        return self.client.post(self.url(view), payload, content_type='application/json')

    def test_package_streams_two_exact_pdfs_and_handoff_requires_current_anchor(self):
        self.assertTrue(package_print_job(self.job.pk))
        self.assertFalse(package_print_job(self.job.pk))
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, 'READY_FOR_HANDOFF')
        self.assertEqual(ExamPrintPackage.objects.count(), 1)
        download_url = self.url('download_print_job')
        with patch('examintegrity.print_release.artifact_release_events', return_value=[]):
            with patch('examintegrity.print_release.require_archive_integrity',
                       side_effect=AuditIntegrityError('AUDIT_EVENTS_PENDING')):
                self.assertEqual(self.client.get(download_url).status_code, 409)
            self.assertFalse(ExamAuditEvent.objects.filter(event_type='PRINT_DOWNLOADED').exists())
            with patch('examintegrity.print_release.require_archive_integrity') as require:
                response = self.client.get(download_url)
                self.assertEqual(response.status_code, 200, response.content if not response.streaming else '')
                self.assertIn('no-store', response['Cache-Control'])
                archive = b''.join(response.streaming_content)
                with ZipFile(io.BytesIO(archive)) as zipped:
                    names = [name for name in zipped.namelist() if name.endswith('.pdf')]
                    self.assertEqual(len(names), 2)
                    self.assertEqual([zipped.read(name) for name in names],
                                     [bytes(row.evidence.signed_pdf_bytes) for row in (self.first, self.second)])
                    self.assertEqual(len(zipped.read('manifest.sig')), 64)
                self.assertEqual(require.call_args.args[0], self.contest.pk)
                self.assertEqual({event.event_type for event in require.call_args.args[1]},
                                 {'PRINT_JOB_CREATED', 'PRINT_JOB_READY'})
                self.assertTrue(ExamAuditEvent.objects.filter(event_type='PRINT_DOWNLOADED').exists())
                self.assertFalse(self.client.get(self.url('print_job_detail')).json()['physically_printed'])
                ack = self.post('acknowledge_print_job', {'event_type': 'PHYSICAL_PRINT_REPORTED', 'note': 'Test'})
                self.assertEqual(ack.status_code, 201, ack.content)
                self.assertTrue(self.client.get(self.url('print_job_detail')).json()['physically_printed'])
                manifest = self.client.get(self.url('print_job_manifest')).json()
                self.assertEqual(manifest['manifest_sha256'], self.job.package.manifest_sha256)
                self.assertEqual(manifest['signature_reference'], 'manifest.sig')

    def test_corrupt_second_pdf_never_publishes_partial_zip(self):
        ExamArtifactEvidence.objects.filter(artifact=self.second).update(signed_pdf_bytes=b'%PDF-1.7 changed')
        self.assertFalse(package_print_job(self.job.pk))
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, 'FAILED')
        self.assertEqual(self.job.failure_code, 'ARTIFACT_INTEGRITY_FAILED')
        self.assertFalse(ExamPrintPackage.objects.exists())
        self.assertEqual(list(Path(self.storage).iterdir()), [])
        self.assertEqual(self.client.get(self.url('download_print_job')).status_code, 409)

    def test_disabling_archive_blocks_print_access_and_preserves_ready_package(self):
        token = self.preview_token([self.first, self.second])
        self.assertTrue(package_print_job(self.job.pk))
        package = self.job.package
        package_path = Path(self.storage) / package.zip_ref
        contents = package_path.read_bytes()
        event_count = ExamAuditEvent.objects.count()
        download = self.url('download_print_job')

        self.config.enabled = False
        self.config.save(update_fields=['enabled'])
        self.assertEqual(self.client.get(download).status_code, 404)
        self.assertEqual(self.client.get(self.url('print_job_detail')).status_code, 404)
        self.assertEqual(self.create_job(token, key='disabled-archive-test').status_code, 403)
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, 'READY_FOR_HANDOFF')
        self.assertEqual(self.job.package.pk, package.pk)
        self.assertEqual(package_path.read_bytes(), contents)
        self.assertEqual(ExamPrintJob.objects.count(), 1)
        self.assertEqual(ExamAuditEvent.objects.count(), event_count)

        self.config.enabled = True
        self.config.save(update_fields=['enabled'])
        with patch('examintegrity.print_release.artifact_release_events', return_value=[]), \
                patch('examintegrity.print_release.require_archive_integrity'):
            response = self.client.get(download)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(b''.join(response.streaming_content), contents)

    def test_cancellation_defeats_active_lease(self):
        self.assertIsNotNone(_claim(self.job))
        result = self.post('cancel_print_job', {'reason': 'Synthetic cancellation'})
        self.assertEqual(result.status_code, 200, result.content)
        self.assertEqual(result.json()['status'], 'CANCELLED')
        self.assertFalse(package_print_job(self.job.pk))
        self.assertFalse(ExamPrintPackage.objects.exists())

    def test_expired_lease_can_be_recovered(self):
        self.assertIsNotNone(_claim(self.job))
        self.assertNotIn(self.job.pk, pending_print_job_ids())
        ExamPrintJob.objects.filter(pk=self.job.pk).update(lease_expires_at=timezone.now() - timedelta(seconds=1))
        self.assertIn(self.job.pk, pending_print_job_ids())
        self.assertTrue(package_print_job(self.job.pk))

    def test_revocation_after_package_denies_download_and_handoff(self):
        self.assertTrue(package_print_job(self.job.pk))
        ExamArtifactDisposition.objects.create(
            artifact=self.first, kind='REVOKE', reason='Synthetic revocation', actor=self.operator,
            timestamp=timezone.now(),
        )
        self.assertEqual(self.client.get(self.url('download_print_job')).status_code, 409)
        ack = self.post('acknowledge_print_job', {'event_type': 'HANDOFF_RECEIVED', 'note': 'Test'})
        self.assertEqual(ack.status_code, 409)
        self.assertFalse(ExamAuditEvent.objects.filter(
            event_type__in=['PRINT_DOWNLOADED', 'PRINT_HANDOFF_ACK'],
        ).exists())

    def test_wrong_room_cannot_discover_download_or_acknowledge(self):
        self.assertTrue(package_print_job(self.job.pk))
        self.role.room = self.other_room
        self.role.save(update_fields=['room'])
        self.assertEqual(self.client.get(self.url('print_job_detail')).status_code, 403)
        self.assertEqual(self.client.get(self.url('download_print_job')).status_code, 403)
        ack = self.post('acknowledge_print_job', {'event_type': 'HANDOFF_RECEIVED', 'note': 'Test'})
        self.assertEqual(ack.status_code, 403)
        self.assertEqual(self.client.get(self.create_url).json()['results'], [])

    def test_corrupted_private_zip_fails_before_download_audit(self):
        self.assertTrue(package_print_job(self.job.pk))
        path = Path(self.storage) / self.job.package.zip_ref
        with path.open('ab') as stream:
            stream.write(b'altered')
        response = self.client.get(self.url('download_print_job'))
        self.assertEqual((response.status_code, response.json()['code']), (409, 'ARTIFACT_INTEGRITY_FAILED'))
        self.assertFalse(ExamAuditEvent.objects.filter(event_type='PRINT_DOWNLOADED').exists())

    def test_abrupt_worker_death_replays_idempotently(self):
        with patch('examintegrity.print_worker._ready', side_effect=RuntimeError('abrupt worker death')):
            with self.assertRaises(RuntimeError):
                package_print_job(self.job.pk)
        files_before = list(Path(self.storage).iterdir())
        self.assertEqual(len(files_before), 1)
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, 'PREPARING')
        self.assertFalse(ExamPrintPackage.objects.filter(job=self.job).exists())
        self.assertFalse(ExamAuditEvent.objects.filter(event_type='PRINT_JOB_READY').exists())
        blob_before = files_before[0].read_bytes()
        ExamPrintJob.objects.filter(pk=self.job.pk).update(lease_expires_at=timezone.now() - timedelta(seconds=1))
        self.assertTrue(package_print_job(self.job.pk))
        files_after = list(Path(self.storage).iterdir())
        self.assertEqual(len(files_after), 1)
        self.assertEqual(files_after[0].read_bytes(), blob_before)
        self.assertEqual(ExamPrintPackage.objects.filter(job=self.job).count(), 1)
        self.assertEqual(ExamAuditEvent.objects.filter(event_type='PRINT_JOB_READY').count(), 1)

    def test_corrupted_preexisting_object_fails_closed_on_replay(self):
        with patch('examintegrity.print_worker._ready', side_effect=RuntimeError('abrupt worker death')):
            with self.assertRaises(RuntimeError):
                package_print_job(self.job.pk)
        files = list(Path(self.storage).iterdir())
        self.assertEqual(len(files), 1)
        corrupted = b'corrupted-package-bytes'
        files[0].write_bytes(corrupted)
        ExamPrintJob.objects.filter(pk=self.job.pk).update(lease_expires_at=timezone.now() - timedelta(seconds=1))
        self.assertFalse(package_print_job(self.job.pk))
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, 'FAILED')
        self.assertEqual(self.job.failure_code, 'ARTIFACT_INTEGRITY_FAILED')
        self.assertEqual(list(Path(self.storage).iterdir()), files)
        self.assertEqual(files[0].read_bytes(), corrupted)
        self.assertFalse(ExamPrintPackage.objects.exists())
        self.assertFalse(ExamAuditEvent.objects.filter(event_type='PRINT_JOB_READY').exists())
        self.assertEqual(self.client.get(self.url('download_print_job')).status_code, 409)
