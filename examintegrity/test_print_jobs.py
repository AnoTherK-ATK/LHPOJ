from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from time import time
from unittest.mock import patch

from django.db import close_old_connections, connection
from django.test import Client, TestCase, TransactionTestCase, override_settings, skipUnlessDBFeature
from django.urls import reverse
from django.utils import timezone

from examintegrity.confirmation_auth import ArchiveAuthError
from examintegrity.models import ExamArtifactEvidence, ExamAuditEvent, ExamAuditOutbox, ExamPrintJob, ExamPrintJobItem
from examintegrity.print_jobs import PRINT_QUEUE, PRINT_TASK, print_job_pins_digest
from examintegrity.print_preview import PREVIEW_AGE
from examintegrity.tasks import enqueue_pending_print_jobs
from examintegrity.test_print_preview import PrintPreviewFixtures

_TEST_PROVIDER = 'examintegrity.test_print_jobs.synthetic_verifier'
_KEY = 'print-job-idempotency-01'


def synthetic_verifier(*, signed_bytes, unsigned_bytes, expected):
    return dict(expected, outcome='VERIFIED', coverage='ENTIRE_FILE')


class PrintJobRequests(PrintPreviewFixtures):
    def setUp(self):
        super().setUp()
        self.create_url = reverse('examintegrity:create_print_job', args=[self.contest.key])

    def preview_token(self, artifacts=None, **fields):
        response = self.preview(artifacts, **fields)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()['preview_token']

    def create_job(self, token, *, key=_KEY, client=None, **headers):
        return (client or self.client).post(self.create_url, {'preview_token': token}, content_type='application/json',
                                            HTTP_IDEMPOTENCY_KEY=key, **headers)


@override_settings(EXAM_ARCHIVE_PRODUCTION_VERIFIER=_TEST_PROVIDER)
class PrintJobTest(PrintJobRequests, TestCase):
    @override_settings(EXAM_ARCHIVE_PRINT_PACKAGING_ENABLED=True)
    def test_two_items_commit_with_one_outbox_and_postcommit_dispatch(self):
        token = self.preview_token([self.second, self.first], copies_per_item=2)
        with patch('examintegrity.print_jobs.current_app.send_task') as publish:
            with self.captureOnCommitCallbacks(execute=True) as callbacks:
                response = self.create_job(token)
                publish.assert_not_called()
            self.assertEqual(len(callbacks), 1)
        self.assertEqual(response.status_code, 202, response.content)
        self.assertIn('no-store', response['Cache-Control'])
        job = ExamPrintJob.objects.get()
        items = list(job.items.order_by('ordinal'))
        self.assertEqual(response.json()['job_id'], str(job.pk))
        self.assertEqual(response.json()['item_count'], 2)
        self.assertEqual(response.json()['status'], 'CREATED')
        self.assertFalse(response.json()['download_available'])
        self.assertEqual(
            [(item.ordinal, item.artifact_id, item.pinned_artifact_version, item.pinned_pdf_sha256, item.copies)
             for item in items],
            [(1, self.first.pk, self.first.version, self.first.pdf_sha256, 2),
             (2, self.second.pk, self.second.version, self.second.pdf_sha256, 2)],
        )
        self.assertEqual([item.candidate_exam_number for item in items], ['001', '002'])
        self.assertEqual([item.problem_scope_snapshot for item in items], [['printone', 'printtwo'], ['printone']])
        event = ExamAuditEvent.objects.get(event_type='PRINT_JOB_CREATED', aggregate_id=str(job.pk))
        self.assertEqual(event.sanitized_details['pins_sha256'], print_job_pins_digest(job, items))
        self.assertTrue(ExamAuditOutbox.objects.filter(event=event, delivery_status='PENDING').exists())
        publish.assert_called_once_with(PRINT_TASK, args=(str(job.pk),), queue=PRINT_QUEUE, retry=False)

    def test_same_key_replays_after_expiry_and_changed_selection_conflicts(self):
        token = self.preview_token()
        first = self.create_job(token)
        self.assertEqual(first.status_code, 202, first.content)
        refreshed = self.preview_token()
        self.assertEqual(self.create_job(refreshed).json(), first.json())
        with patch('django.core.signing.time.time', return_value=time() + PREVIEW_AGE + 5):
            self.assertEqual(self.create_job(token).json(), first.json())
            expired = self.create_job(token, key=_KEY + '-new')
            self.assertEqual((expired.status_code, expired.json()['code']), (409, 'PREVIEW_EXPIRED'))
        changed = self.create_job(self.preview_token(copies_per_item=2))
        self.assertEqual((changed.status_code, changed.json()['code']), (409, 'IDEMPOTENCY_CONFLICT'))
        self.assertEqual(ExamPrintJob.objects.count(), 1)
        self.assertEqual(ExamAuditEvent.objects.filter(event_type='PRINT_JOB_CREATED').count(), 1)

    def test_wrong_session_room_and_revoked_role_are_denied(self):
        token = self.preview_token()
        other = Client()
        other.force_login(self.operator)
        self.assertEqual(self.create_job(token, client=other).status_code, 403)
        wrong_room = self.preview([self.other], room_code=self.other_room.room_code)
        self.assertEqual(wrong_room.status_code, 403)
        self.assertEqual(self.create_job(token).status_code, 202)
        self.role.revoked_at = timezone.now()
        self.role.save(update_fields=['revoked_at'])
        self.assertEqual(self.create_job(token).status_code, 403)
        self.assertEqual(ExamPrintJob.objects.count(), 1)

    def test_changed_pdf_bytes_abort_the_whole_selection(self):
        token = self.preview_token([self.first, self.second])
        ExamArtifactEvidence.objects.filter(artifact=self.second).update(signed_pdf_bytes=b'%PDF-1.7 changed')
        with self.captureOnCommitCallbacks() as callbacks:
            result = self.create_job(token)
        self.assertEqual((result.status_code, result.json()['code']), (409, 'ARTIFACT_INTEGRITY_FAILED'))
        self.assertFalse(callbacks)
        self.assertFalse(ExamPrintJob.objects.exists())
        self.assertFalse(ExamPrintJobItem.objects.exists())
        self.assertFalse(ExamAuditEvent.objects.filter(event_type='PRINT_JOB_CREATED').exists())

    @override_settings(EXAM_ARCHIVE_PRODUCTION_VERIFIER='')
    def test_missing_production_verifier_blocks_creation(self):
        response = self.create_job(self.preview_token())
        self.assertEqual((response.status_code, response.json()['code']), (409, 'SIGNING_NOT_VERIFIED'))
        self.assertFalse(ExamPrintJob.objects.exists())

    def test_verifier_must_confirm_every_trust_pin(self):
        token = self.preview_token()
        for field, value in [('policy_version', 'wrong'), ('policy_sha256', '0' * 64),
                             ('unsigned_sha256', '0' * 64), ('realm', 'TEST'), ('coverage', 'PARTIAL')]:
            with self.subTest(field=field):
                def wrong_verifier(**kwargs):
                    return dict(synthetic_verifier(**kwargs), **{field: value})

                with patch('examintegrity.print_verification.get_production_verifier', return_value=wrong_verifier):
                    result = self.create_job(token)
                self.assertEqual((result.status_code, result.json()['code']), (409, 'SIGNING_NOT_VERIFIED'))
        self.assertFalse(ExamPrintJob.objects.exists())

    def test_csrf_bearer_and_invalid_print_request_are_rejected(self):
        token = self.preview_token()
        enforce_csrf = Client(enforce_csrf_checks=True)
        enforce_csrf.cookies = self.client.cookies.copy()
        self.assertEqual(self.create_job(token, client=enforce_csrf).status_code, 403)
        bearer = self.create_job(token, HTTP_AUTHORIZATION='Bearer synthetic')
        self.assertEqual((bearer.status_code, bearer.json()['code']), (401, 'AUTHENTICATION_REQUIRED'))
        self.assertEqual(self.create_job(token, key='short').status_code, 422)
        self.assertEqual(self.client.post(
            self.create_url, {'preview_token': token, 'room_code': 'A101'}, content_type='application/json',
            HTTP_IDEMPOTENCY_KEY=_KEY,
        ).status_code, 422)
        self.assertFalse(ExamPrintJob.objects.exists())

    @override_settings(EXAM_ARCHIVE_PRINT_PACKAGING_ENABLED=True)
    def test_audit_outbox_failure_rolls_back_items_and_queue(self):
        token = self.preview_token([self.first, self.second])
        with patch('examintegrity.selection_audit.ExamAuditOutbox.objects.create',
                   side_effect=ArchiveAuthError('ARTIFACT_INTEGRITY_FAILED')):
            with self.captureOnCommitCallbacks() as callbacks:
                self.assertEqual(self.create_job(token).status_code, 409)
        self.assertFalse(callbacks)
        self.assertFalse(ExamPrintJob.objects.exists())
        self.assertFalse(ExamPrintJobItem.objects.exists())
        self.assertFalse(ExamAuditEvent.objects.filter(event_type='PRINT_JOB_CREATED').exists())

    @override_settings(EXAM_ARCHIVE_PRINT_PACKAGING_ENABLED=True)
    def test_broker_failure_keeps_job_for_reconciliation(self):
        token = self.preview_token()
        with patch('examintegrity.print_jobs.current_app.send_task', side_effect=OSError):
            with self.assertLogs('examintegrity.print_jobs', level='WARNING'):
                with self.captureOnCommitCallbacks(execute=True):
                    result = self.create_job(token)
        self.assertEqual(result.status_code, 202, result.content)
        with patch('examintegrity.tasks.publish_print_job') as publish:
            enqueue_pending_print_jobs()
        publish.assert_called_once_with(ExamPrintJob.objects.get().pk)


@skipUnlessDBFeature('has_select_for_update')
@override_settings(EXAM_ARCHIVE_PRODUCTION_VERIFIER=_TEST_PROVIDER, EXAM_ARCHIVE_PRINT_PACKAGING_ENABLED=True)
class ConcurrentPrintJobTest(PrintJobRequests, TransactionTestCase):
    def setUp(self):
        self.setUpTestData()
        super().setUp()

    def test_concurrent_replays_commit_once(self):
        token = self.preview_token([self.first, self.second])
        ready = Barrier(2)

        def submit():
            close_old_connections()
            client = Client()
            client.cookies = self.client.cookies.copy()
            try:
                ready.wait(timeout=10)
                response = self.create_job(token, client=client)
                return response.status_code, response.json()
            finally:
                connection.close()

        with patch('examintegrity.print_jobs.publish_print_job') as publish:
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(lambda index: submit(), range(2)))
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[0][0], 202, results)
        self.assertEqual(ExamPrintJob.objects.count(), 1)
        self.assertEqual(ExamPrintJobItem.objects.count(), 2)
        self.assertEqual(ExamAuditEvent.objects.filter(event_type='PRINT_JOB_CREATED').count(), 1)
        self.assertEqual(ExamAuditOutbox.objects.filter(event__event_type='PRINT_JOB_CREATED').count(), 1)
        publish.assert_called_once()
