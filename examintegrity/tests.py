import hashlib
from unittest.mock import Mock, patch

from django.contrib.admin import AdminSite
from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django.utils import timezone

from examintegrity.integrity_scan import verify_snapshot
from examintegrity.models import CandidateExamEnrollment, ContestExamSettings, ExamAuditOutbox, ExamJudgeDispatch, \
    ExamPrintJob, ExamRoom, ExamSourceSnapshot
from examintegrity.tasks import dispatch_exam_submission, enqueue_pending_exam_submissions
from judge.admin.submission import ContestSubmissionInline, SubmissionAdmin, SubmissionSourceInline
from judge.models import ContestSubmission, Judge, Language, Submission, SubmissionSource
from judge.models.tests.util import create_contest, create_contest_participation, create_contest_problem, \
    create_problem, create_user
from judge.views.problem import ProblemSubmitMixin


class ExamSchemaTest(TestCase):
    fixtures = ['language_small.json']

    @classmethod
    def setUpTestData(cls):
        cls.contest = create_contest('exam-schema')
        cls.candidate = create_user('exam-candidate')
        cls.room = ExamRoom.objects.create(contest=cls.contest, room_code='A101')
        cls.submission = Submission.objects.create(
            user=cls.candidate.profile,
            problem=create_problem('examschema'),
            language=Language.objects.first(),
        )

    def test_contest_config_defaults_to_disabled(self):
        config = ContestExamSettings.objects.create(
            contest=self.contest, policy_version='v1', template_version='v1',
        )
        config.refresh_from_db()
        self.assertFalse(config.enabled)
        self.assertEqual(config.phase, ContestExamSettings.ExamPhase.SCHEDULED)

    def test_snapshot_requires_bytes_and_protects_submission(self):
        source = 'print("Mã nguồn")\n'.encode('utf-8')
        fields = {
            'submission': self.submission,
            'contest': self.contest,
            'profile': self.candidate.profile,
            'problem': self.submission.problem,
            'received_at': self.submission.date,
            'source_sha256': hashlib.sha256(source).hexdigest(),
            'byte_length': len(source),
            'origin_metadata_hash': '0' * 64,
            'origin_version': 'v1',
        }
        with self.assertRaises(IntegrityError), transaction.atomic():
            ExamSourceSnapshot.objects.create(**fields)

        request = RequestFactory().get('/')
        request.user = self.candidate
        site = AdminSite()
        source_inline = SubmissionSourceInline(Submission, site)
        contest_inline = ContestSubmissionInline(Submission, site)
        submission_admin = SubmissionAdmin(Submission, site)
        self.assertNotIn('source', source_inline.get_readonly_fields(request, self.submission))
        self.assertNotIn('language', submission_admin.get_readonly_fields(request, self.submission))

        snapshot = ExamSourceSnapshot.objects.create(source_bytes=source, **fields)
        snapshot.refresh_from_db()
        self.assertEqual(bytes(snapshot.source_bytes), source)
        self.assertIn('source', source_inline.get_readonly_fields(request, self.submission))
        self.assertIn('language', submission_admin.get_readonly_fields(request, self.submission))
        self.assertIn('participation', contest_inline.get_readonly_fields(request, self.submission))
        self.assertNotIn('points', contest_inline.get_readonly_fields(request, self.submission))
        self.assertFalse(contest_inline.has_delete_permission(request, self.submission))
        with self.assertRaises(IntegrityError), transaction.atomic():
            ExamSourceSnapshot.objects.create(source_bytes=source, **fields)
        with self.assertRaises(ProtectedError):
            self.submission.delete()

    def test_print_job_requires_room_and_unique_idempotency_key(self):
        fields = {
            'contest': self.contest,
            'created_by': self.candidate,
            'selection_mode': ExamPrintJob.PrintSelectionMode.ALL_PROBLEMS,
            'request_fingerprint': '0' * 64,
            'idempotency_key': 'room-a101-test',
            'created_at': timezone.now(),
        }
        with self.assertRaises(IntegrityError), transaction.atomic():
            ExamPrintJob.objects.create(**fields)

        ExamPrintJob.objects.create(room=self.room, **fields)
        with self.assertRaises(IntegrityError), transaction.atomic():
            ExamPrintJob.objects.create(room=self.room, **fields)


class ExamIngestionTest(TestCase):
    fixtures = ['language_small.json']
    accepted_source = 'print("Mã nguồn")\r\n\t#test  \n'

    @classmethod
    def setUpTestData(cls):
        cls.contest = create_contest('exam-ingest', is_visible=True)
        cls.candidate = create_user('exam-ingest-candidate')
        cls.participation = create_contest_participation(cls.contest, cls.candidate.profile)
        cls.language = Language.objects.first()
        cls.problem = create_problem('examingest', is_public=True, allowed_languages=(cls.language.key,))
        cls.contest_problem = create_contest_problem(cls.contest, cls.problem)
        cls.room = ExamRoom.objects.create(contest=cls.contest, room_code='A101')
        CandidateExamEnrollment.objects.create(
            contest=cls.contest, participation=cls.participation, profile=cls.candidate.profile,
            room=cls.room, exam_number='001', username_snapshot=cls.candidate.username,
            identity_snapshot_hash='0' * 64,
        )
        cls.config = ContestExamSettings.objects.create(
            contest=cls.contest, enabled=True, policy_version='v1', template_version='v1',
        )

    def _submit(self, files=None):
        request = RequestFactory().post('/', REMOTE_ADDR='127.0.0.1')
        request.user = self.candidate
        request.profile = self.candidate.profile
        request.profile.current_contest = self.participation
        submission = Submission(user=request.profile, problem=self.problem, language=self.language)
        form = Mock(
            files=files or {}, save=Mock(return_value=submission),
            cleaned_data={'source': self.accepted_source, 'language': self.language, 'judge': ''},
        )
        view = ProblemSubmitMixin()
        view.request = request
        view.object = self.problem
        view.get_submit_form = Mock(return_value=form)
        return view.handle_submission_post(request)[0]

    def test_opt_in_commits_exact_snapshot_outbox_and_receipt(self):
        with patch.object(dispatch_exam_submission, 'delay') as enqueue, self.captureOnCommitCallbacks(execute=True):
            response = self._submit()
            enqueue.assert_not_called()
        snapshot = ExamSourceSnapshot.objects.get()
        data = self.accepted_source.encode('utf-8')
        self.assertEqual(bytes(snapshot.source_bytes), data)
        self.assertEqual(snapshot.submission.source.source, self.accepted_source)
        self.assertEqual(snapshot.source_sha256, hashlib.sha256(data).hexdigest())
        outbox = ExamAuditOutbox.objects.get(event__aggregate_id=str(snapshot.submission_id))
        self.assertEqual(outbox.event.room_id, self.room.pk)
        self.assertEqual(outbox.event.sanitized_details['snapshot_id'], str(snapshot.pk))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['X-Exam-Source-SHA256'], snapshot.source_sha256)
        enqueue.assert_called_once_with(str(snapshot.judge_dispatch.pk))

    def test_submit_url_archives_source_accepted_by_real_form(self):
        server = Judge.objects.create(name='exam-test-judge', online=True)
        server.problems.add(self.problem)
        server.runtimes.add(self.language)
        profile = self.candidate.profile
        profile.current_contest = self.participation
        profile.save(update_fields=['current_contest'])
        self.client.force_login(self.candidate)

        response = self.client.post(reverse('problem_submit', args=[self.problem.code]), {
            'source': self.accepted_source, 'language': self.language.pk,
        })

        self.assertEqual(response.status_code, 302)
        self.assertIn('X-Exam-Source-Id', response, response.get('Location'))
        snapshot = ExamSourceSnapshot.objects.get()
        self.assertEqual(bytes(snapshot.source_bytes), snapshot.submission.source.source.encode('utf-8'))
        self.assertEqual(response['X-Exam-Source-Id'], str(snapshot.pk))
        self.assertEqual(verify_snapshot(snapshot).event_type, 'SOURCE_ACCEPTED')

    def test_snapshot_or_outbox_failure_rolls_back_normal_submission(self):
        with patch.object(ExamAuditOutbox.objects, 'create', side_effect=IntegrityError):
            with self.assertRaises(IntegrityError):
                self._submit()
        for model in (Submission, ContestSubmission, SubmissionSource, ExamSourceSnapshot, ExamJudgeDispatch):
            self.assertFalse(model.objects.exists())

    def test_disabled_archive_preserves_original_dispatch_and_response(self):
        self.config.enabled = False
        self.config.save(update_fields=['enabled'])
        with patch.object(Submission, 'judge') as direct_judge:
            response = self._submit()
        direct_judge.assert_called_once_with(force_judge=True, judge_id='')
        self.assertEqual(response.status_code, 302)
        self.assertNotIn('X-Exam-Source-Id', response)
        self.assertFalse(ExamSourceSnapshot.objects.exists())

    def test_opt_in_rejects_upload_before_writing(self):
        response = self._submit(files={'submission_file': Mock()})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.content, b'UNSUPPORTED_LANGUAGE_TYPE')
        self.assertFalse(Submission.objects.exists())

    def test_pending_dispatch_reconciles_and_uses_snapshot(self):
        self._submit()
        dispatch = ExamJudgeDispatch.objects.get()
        with patch.object(dispatch_exam_submission, 'delay') as enqueue:
            enqueue_pending_exam_submissions.run()
        enqueue.assert_called_once_with(str(dispatch.pk))
        with patch('examintegrity.tasks.judge_submission', side_effect=[False, True]) as judge:
            dispatch_exam_submission.run(dispatch.pk)
            dispatch.refresh_from_db()
            self.assertIsNone(dispatch.dispatched_at)
            ExamJudgeDispatch.objects.filter(pk=dispatch.pk).update(next_attempt_at=timezone.now())
            dispatch_exam_submission.run(dispatch.pk)
            dispatch_exam_submission.run(dispatch.pk)
        self.assertEqual(judge.call_count, 2)
        self.assertEqual(judge.call_args.kwargs['initial_source'], self.accepted_source)
        dispatch.refresh_from_db()
        self.assertIsNotNone(dispatch.dispatched_at)
