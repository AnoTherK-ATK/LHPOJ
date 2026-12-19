from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from time import time
from unittest.mock import patch

from django.db import close_old_connections, connections
from django.test import Client, TestCase, TransactionTestCase, skipUnlessDBFeature
from django.urls import reverse
from django.utils import timezone

from examintegrity.models import ExamArtifactDisposition, ExamArtifactEvidence, ExamAuditEvent, ExamAuditOutbox, \
    ExamIntegrityIncident, ExamPrintJob
from examintegrity.print_preview import PREVIEW_AGE, read_print_preview
from examintegrity.print_worker import package_print_job
from examintegrity.test_print_jobs import PrintJobRequests
from examintegrity.test_print_release import PrintPackageFixtures

REASON = 'Replace the damaged paper copies'
KEY = 'room-reprint-0001'


class ReprintRequests(PrintPackageFixtures, PrintJobRequests):
    def setUp(self):
        super().setUp()
        token = self.preview_token([self.first, self.second], copies_per_item=2, sort_by='CANDIDATE_NAME')
        response = self.create_job(token)
        self.assertEqual(response.status_code, 202, response.content)
        self.original = ExamPrintJob.objects.get(pk=response.json()['job_id'])
        self.reprint_url = reverse('examintegrity:preview_reprint_job', args=[self.contest.key, self.original.pk])

    def reprint_preview(self, reason=REASON, *, client=None):
        return (client or self.client).post(self.reprint_url, {'reason': reason}, content_type='application/json')

    def reprint_token(self, reason=REASON):
        response = self.reprint_preview(reason)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()['preview_token']

    def post_reprint(self, token, reason=REASON, *, key=KEY, client=None):
        return (client or self.client).post(
            self.create_url, {'preview_token': token, 'reason': reason}, content_type='application/json',
            HTTP_IDEMPOTENCY_KEY=key,
        )

    @staticmethod
    def item_pins(job):
        return list(job.items.order_by('ordinal').values_list(
            'ordinal', 'artifact_id', 'pinned_artifact_version', 'pinned_pdf_sha256', 'candidate_exam_number',
            'copies', 'problem_scope_snapshot',
        ))


class PrintReprintTest(ReprintRequests, TestCase):
    def test_reprint_preserves_exact_order_pins_and_source_package(self):
        self.assertTrue(package_print_job(self.original.pk))
        self.original.refresh_from_db()
        original_package = self.original.package
        original_pins = self.item_pins(self.original)
        audit_count = ExamAuditEvent.objects.count()
        preview = self.reprint_preview(f'  {REASON}  ')
        self.assertEqual(preview.status_code, 200, preview.content)
        self.assertIn('no-store', preview['Cache-Control'])
        data = preview.json()
        self.assertEqual(data['summary']['total_pages'], 16)
        self.assertEqual([item['artifact_id'] for item in data['items']], [str(self.second.pk), str(self.first.pk)])
        self.assertEqual([item['copies'] for item in data['items']], [2, 2])
        self.assertNotIn(REASON, repr(read_print_preview(preview.wsgi_request, data['preview_token'])))
        self.assertEqual(audit_count, ExamAuditEvent.objects.count())
        self.assertEqual(ExamPrintJob.objects.count(), 1)

        with self.settings(EXAM_ARCHIVE_PRINT_PACKAGING_ENABLED=True):
            with patch('examintegrity.print_jobs.publish_print_job') as publish:
                with self.captureOnCommitCallbacks(execute=True):
                    response = self.post_reprint(data['preview_token'])
                self.assertEqual(response.status_code, 202, response.content)
                new = ExamPrintJob.objects.get(pk=response.json()['job_id'])
                publish.assert_called_once_with(new.pk)
        self.assertEqual(new.reprint_of_id, self.original.pk)
        self.assertEqual(self.item_pins(new), original_pins)
        self.assertEqual(response.json()['reprint_of_job_id'], str(self.original.pk))
        self.assertFalse(response.json()['physically_printed'])
        event = ExamAuditEvent.objects.get(aggregate_id=str(new.pk), event_type='PRINT_REPRINT_REQUESTED')
        self.assertEqual(event.sanitized_details['reason'], REASON)
        self.assertEqual(event.sanitized_details['original_job_id'], str(self.original.pk))
        self.assertEqual(event.actor_id, self.operator.pk)
        self.assertTrue(event.outbox)
        self.assertTrue(package_print_job(new.pk))
        self.original.refresh_from_db()
        self.assertEqual(self.original.package.pk, original_package.pk)
        self.assertEqual(self.original.package.zip_sha256, original_package.zip_sha256)
        self.assertEqual(self.item_pins(self.original), original_pins)

        with patch('examintegrity.print_release.artifact_release_events', return_value=[]):
            with patch('examintegrity.print_release.require_archive_integrity') as require:
                url = reverse('examintegrity:print_job_manifest', args=[self.contest.key, new.pk])
                manifest = self.client.get(url)
                self.assertEqual(manifest.status_code, 200, manifest.content)
                self.assertEqual([row['artifact_id'] for row in manifest.json()['items']],
                                 [str(self.second.pk), str(self.first.pk)])
                events = {(row.aggregate_id, row.event_type) for row in require.call_args.args[1]}
                self.assertIn((str(new.pk), 'PRINT_REPRINT_REQUESTED'), events)
                self.assertIn((str(self.original.pk), 'PRINT_JOB_CREATED'), events)
                self.assertIn((str(self.original.pk), 'PRINT_JOB_READY'), events)

    def test_expiry_replay_is_scoped_and_reason_conflict_is_rejected(self):
        self.assertTrue(package_print_job(self.original.pk))
        token = self.reprint_token()
        response = self.post_reprint(token)
        self.assertEqual(response.status_code, 202, response.content)
        changed = self.reprint_token('Reprint for the evidence review')
        conflict = self.post_reprint(changed, 'Reprint for the evidence review')
        self.assertEqual((conflict.status_code, conflict.json()['code']), (409, 'IDEMPOTENCY_CONFLICT'))
        self.assertEqual(self.post_reprint(token, REASON + ' again').status_code, 422)
        self.assertEqual(self.create_job(token, key='room-reprint-missing-reason').status_code, 422)
        ordinary = self.post_reprint(self.preview_token(), REASON, key='room-reprint-normal-token')
        self.assertEqual(ordinary.status_code, 422)
        with patch('django.core.signing.time.time', return_value=time() + PREVIEW_AGE + 10):
            replay = self.post_reprint(token, f' {REASON} ')
            self.assertEqual(replay.json()['job_id'], response.json()['job_id'])
            self.assertEqual(self.post_reprint(token, key='room-reprint-0002').status_code, 409)
            self.role.room = self.other_room
            self.role.save(update_fields=['room'])
            self.assertEqual(self.post_reprint(token).status_code, 403)
        self.assertEqual(ExamPrintJob.objects.filter(reprint_of=self.original).count(), 1)
        self.assertEqual(ExamAuditEvent.objects.filter(event_type='PRINT_REPRINT_REQUESTED').count(), 1)

    def test_source_requires_package_and_room_create_permission(self):
        detail = reverse('examintegrity:print_job_detail', args=[self.contest.key, self.original.pk])
        self.assertFalse(self.client.get(detail).json()['reprint_available'])
        self.assertEqual(self.reprint_preview().status_code, 409)
        self.assertTrue(package_print_job(self.original.pk))
        self.assertTrue(self.client.get(detail).json()['reprint_available'])
        signed = self.reprint_token()
        other_session = Client()
        other_session.force_login(self.operator)
        self.assertEqual(self.post_reprint(signed, client=other_session).status_code, 403)
        self.role.role = 'PROCTOR'
        self.role.save(update_fields=['role'])
        state = self.client.get(detail).json()
        self.assertTrue(state['download_available'])
        self.assertFalse(state['reprint_available'])
        self.assertEqual(self.reprint_preview().status_code, 403)
        self.role.role = 'PRINT_OPERATOR'
        self.role.room = self.other_room
        self.role.save(update_fields=['role', 'room'])
        self.assertEqual(self.reprint_preview().status_code, 403)
        self.assertEqual(ExamPrintJob.objects.count(), 1)

    def test_revoked_pdf_after_preview_blocks_copy(self):
        self.assertTrue(package_print_job(self.original.pk))
        token = self.reprint_token()
        ExamArtifactDisposition.objects.create(
            artifact=self.first, kind='REVOKE', reason='Synthetic revocation', actor=self.operator,
            timestamp=timezone.now(),
        )
        self.assertEqual(self.post_reprint(token).status_code, 409)
        self.assertEqual(ExamPrintJob.objects.count(), 1)

    def test_corrupted_pdf_bytes_after_preview_block_copy(self):
        self.assertTrue(package_print_job(self.original.pk))
        token = self.reprint_token()
        ExamArtifactEvidence.objects.filter(artifact=self.second).update(signed_pdf_bytes=b'%PDF-1.7 altered')
        response = self.post_reprint(token)
        self.assertEqual((response.status_code, response.json()['code']), (409, 'ARTIFACT_INTEGRITY_FAILED'))
        self.assertEqual(ExamPrintJob.objects.count(), 1)

    def test_tampered_source_ready_audit_denies_preview(self):
        self.assertTrue(package_print_job(self.original.pk))
        ExamAuditEvent.objects.filter(
            aggregate_id=str(self.original.pk), event_type='PRINT_JOB_READY',
        ).update(sanitized_details={'zip_sha256': '0' * 64})
        response = self.reprint_preview()
        self.assertEqual((response.status_code, response.json()['code']), (409, 'ARTIFACT_INTEGRITY_FAILED'))
        self.assertEqual(ExamPrintJob.objects.count(), 1)

    def test_reprint_audit_failure_rolls_back_job_items_and_outboxes(self):
        self.assertTrue(package_print_job(self.original.pk))
        token = self.reprint_token()
        before = ExamAuditOutbox.objects.count()
        outbox_create = ExamAuditOutbox.objects.create

        def create_outbox(*, event):
            if event.event_type == 'PRINT_REPRINT_REQUESTED':
                raise RuntimeError('Synthetic reprint outbox failure')
            return outbox_create(event=event)

        with patch.object(ExamAuditOutbox.objects, 'create', side_effect=create_outbox):
            with self.assertRaisesMessage(RuntimeError, 'Synthetic reprint outbox failure'):
                self.post_reprint(token)
        self.assertEqual(ExamPrintJob.objects.count(), 1)
        self.assertEqual(ExamAuditOutbox.objects.count(), before)
        self.assertEqual(ExamAuditEvent.objects.filter(event_type='PRINT_JOB_CREATED').count(), 1)
        self.assertEqual(self.post_reprint(token).status_code, 202)

    def test_worker_reports_a_corrupt_reprint_audit_and_holds_the_contest(self):
        self.assertTrue(package_print_job(self.original.pk))
        response = self.post_reprint(self.reprint_token())
        self.assertEqual(response.status_code, 202, response.content)
        child = ExamPrintJob.objects.get(pk=response.json()['job_id'])
        ExamAuditEvent.objects.filter(
            aggregate_id=str(child.pk), event_type='PRINT_REPRINT_REQUESTED',
        ).update(sanitized_details={'original_job_id': str(child.pk)})
        with self.assertLogs('examintegrity.audit_delivery', level='CRITICAL'):
            self.assertFalse(package_print_job(child.pk))
        child.refresh_from_db()
        self.assertEqual(child.status, 'FAILED')
        self.assertFalse(hasattr(child, 'package'))
        self.assertTrue(ExamIntegrityIncident.objects.filter(
            contest=self.contest, target_id=str(child.pk), code='EVIDENCE_AUDIT_MISMATCH',
        ).exists())


@skipUnlessDBFeature('has_select_for_update')
class ConcurrentReprintTest(ReprintRequests, TransactionTestCase):
    def setUp(self):
        self.setUpTestData()
        super().setUp()

    def test_concurrent_retry_commits_one_reprint_and_audit(self):
        self.assertTrue(package_print_job(self.original.pk))
        token = self.reprint_token()
        barrier = Barrier(2)

        def submit():
            close_old_connections()
            client = Client()
            client.cookies = self.client.cookies.copy()
            try:
                barrier.wait(timeout=5)
                response = self.post_reprint(token, client=client)
                return response.status_code, response.json()
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            requests = [pool.submit(submit) for _ in range(2)]
            first, second = [attempt.result(timeout=20) for attempt in requests]
        self.assertEqual(first[0], 202, first[1])
        self.assertEqual(second[0], 202, second[1])
        self.assertEqual(first[1]['job_id'], second[1]['job_id'])
        self.assertEqual(ExamPrintJob.objects.filter(reprint_of=self.original).count(), 1)
        self.assertEqual(ExamAuditEvent.objects.filter(event_type='PRINT_REPRINT_REQUESTED').count(), 1)
