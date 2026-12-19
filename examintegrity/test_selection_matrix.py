import hashlib
import json
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from io import BytesIO
from threading import Barrier
from unittest import skipUnless
from unittest.mock import patch
from uuid import uuid4

from PIL import Image
from django.db import close_old_connections, connection
from django.test import Client, RequestFactory, TestCase, TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from examintegrity.bundles import freeze_bundle
from examintegrity.confirmation_auth import ArchiveAuthError, PRIMARY_AUTH_TS, verify_confirmation_challenge
from examintegrity.models import CandidateExamEnrollment, ContestExamSettings, ExamAssistanceRequest, \
    ExamAssistanceWitness, ExamAuditEvent, \
    ExamCandidateConfirmation, ExamCandidateInk, ExamConfirmationReplay, ExamPdfRenderAttempt, ExamPdfRenderJob, \
    ExamRoleAssignment, ExamRoom, \
    ExamScoreRevision, ExamSelection, ExamSelectionBundle, ExamSourceSnapshot
from examintegrity.pdf_document import pdf_html
from examintegrity.pdf_jobs import RENDER_LEASE, claim_pdf_attempt, finish_pdf_attempt, pending_pdf_job_ids, \
    render_confirmed_pdf
from examintegrity.pdf_profiles import PdfRenderError
from examintegrity.pdf_runner import render_pdf
from examintegrity.policy import ArchiveAction
from examintegrity.selection_audit import digest_json
from examintegrity.selection_views import selection_matrix
from judge.models import ContestSubmission, Language, Submission
from judge.models.tests.util import create_contest, create_contest_participation, create_contest_problem, \
    create_problem, create_user


class SelectionMatrixTest(TestCase):
    fixtures = ['language_small.json']

    @classmethod
    def setUpTestData(cls):
        cls.ends = timezone.now()
        cls.contest = create_contest('matrix', is_visible=True, end_time=cls.ends)
        cls.config = ContestExamSettings.objects.create(
            contest=cls.contest, enabled=True, policy_version='v1', template_version='v1',
            effective_end_at=cls.ends,
        )
        cls.room = ExamRoom.objects.create(contest=cls.contest, room_code='A101')
        cls.other_room = ExamRoom.objects.create(contest=cls.contest, room_code='A102')
        cls.candidate = create_user('matrix-candidate')
        cls.other = create_user('matrix-other')
        cls.proctor = create_user('matrix-proctor', is_staff=True)
        cls.admin = create_user('matrix-admin', is_superuser=True)
        cls.first = cls._enroll(cls.candidate, cls.room, '001')
        cls.second = cls._enroll(cls.other, cls.other_room, '002')
        ExamRoleAssignment.objects.create(
            contest=cls.contest, actor=cls.proctor, room=cls.room, scope='ROOM', role='PROCTOR',
            granted_at=cls.ends - timedelta(hours=1),
        )
        cls.language = Language.objects.first()
        cls.problem = create_problem('matrixone')
        cls.contest_problem = create_contest_problem(cls.contest, cls.problem)
        cls.second_problem = create_contest_problem(cls.contest, create_problem('matrixtwo'), order=2)
        cls.highest = cls._snapshot(cls.first, 70, cls.ends - timedelta(minutes=2))
        cls.latest = cls._snapshot(cls.first, 15, cls.ends)
        cls._snapshot(cls.first, 100, cls.ends + timedelta(seconds=1))
        cls._snapshot(cls.first, 100, cls.ends, participation=cls.second.participation)
        cls._snapshot(cls.second, 100, cls.ends)
        ExamScoreRevision.objects.create(
            snapshot=cls.highest, revision=12, score_scope='CONTEST', points=70, status='D', created_at=cls.ends,
        )
        ExamScoreRevision.objects.create(
            snapshot=cls.highest, revision=13, score_scope='SUBMISSION', points=100, status='D', created_at=cls.ends,
        )

    @classmethod
    def _enroll(cls, candidate, room, number):
        return CandidateExamEnrollment.objects.create(
            contest=cls.contest, profile=candidate.profile, room=room, exam_number=number,
            participation=create_contest_participation(cls.contest, candidate.profile),
            username_snapshot=candidate.username, identity_snapshot_hash='0' * 64,
        )

    @classmethod
    def _snapshot(cls, enrollment, points, received_at, participation=None, contest_problem=None,
                  data=b'private source sentinel'):
        contest_problem = contest_problem or cls.contest_problem
        submission = Submission.objects.create(
            user=enrollment.profile, language=cls.language, problem=contest_problem.problem,
            contest_object=cls.contest, status='D', result='PAC', points=100,
        )
        ContestSubmission.objects.create(
            submission=submission, problem=contest_problem, participation=participation or enrollment.participation,
            points=points,
        )
        return ExamSourceSnapshot.objects.create(
            submission=submission, profile=enrollment.profile, problem=contest_problem.problem, contest=cls.contest,
            received_at=received_at, source_bytes=data, byte_length=len(data),
            source_sha256=hashlib.sha256(data).hexdigest(), origin_metadata_hash='0' * 64, origin_version='v1',
        )

    def _matrix_url(self):
        return reverse('examintegrity:selection_matrix', args=[self.contest.key])

    def _revisions_url(self, enrollment):
        return reverse('examintegrity:eligible_submission_revisions',
                       args=[self.contest.key, enrollment.pk, self.problem.code])

    def test_matrix_prefers_latest_and_highest_eligible_without_writing(self):
        self.client.force_login(self.candidate)
        response = self.client.get(self._matrix_url())
        self.assertEqual(response.status_code, 200)
        self.assertIn('no-store', response['Cache-Control'])
        payload = response.json()
        self.assertEqual(payload['problem_codes'], ['matrixone', 'matrixtwo'])
        row, = payload['results']
        self.assertEqual(row['enrollment_id'], str(self.first.pk))
        first_cell, missing_cell = row['cells']
        self.assertEqual(first_cell['revision_count'], 2)
        self.assertEqual(first_cell['selection_state'], 'NONE')
        self.assertEqual(first_cell['recommendations'], {
            'LAST_BEFORE_DEADLINE': self.latest.submission_id,
            'HIGHEST_SCORE': self.highest.submission_id,
        })
        self.assertFalse(missing_cell['eligible'])
        self.assertFalse(ExamSelectionBundle.objects.exists())

    def test_revision_dropdown_omits_code_and_respects_room_scope(self):
        self.client.force_login(self.proctor)
        response = self.client.get(self._revisions_url(self.first))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()['can_manage'])
        self.assertNotIn(b'private source sentinel', response.content)
        latest, highest = response.json()['results']
        self.assertEqual(latest['submission_id'], self.latest.submission_id)
        self.assertEqual(highest['source_sha256'], self.highest.source_sha256)
        self.assertEqual(highest['score_snapshot'], '70.0')
        self.assertEqual(highest['score_revision'], 12)
        self.assertEqual(self.client.get(self._revisions_url(self.second)).status_code, 404)
        self.assertEqual(self.client.get(self._matrix_url(), {'room_code': 'A102'}).json()['results'], [])

    def test_keyset_cursor_is_bound_to_query_scope(self):
        self.client.force_login(self.admin)
        with patch('examintegrity.selection_views.MATRIX_PAGE_SIZE', 1):
            first = self.client.get(self._matrix_url()).json()
            self.assertEqual(first['results'][0]['exam_number'], '001')
            second = self.client.get(self._matrix_url(), {'cursor': first['next']}).json()
            self.assertEqual(second['results'][0]['exam_number'], '002')
            self.assertIsNone(second['next'])
            response = self.client.get(self._matrix_url(), {'cursor': first['next'], 'room_code': 'A101'})
            self.assertEqual(response.status_code, 400)

    def test_matrix_filters_display_identity_and_cell_state_before_pagination(self):
        self.client.force_login(self.admin)
        self.assertEqual(self._save(self.highest.submission_id).status_code, 200)
        with patch('examintegrity.selection_views.MATRIX_PAGE_SIZE', 1):
            for filters in ({'display_name': 'OTHER'}, {'problem_code': self.problem.code, 'selection_state': 'NONE'}):
                page = self.client.get(self._matrix_url(), filters).json()
                self.assertEqual([row['exam_number'] for row in page['results']], ['002'])
                self.assertIsNone(page['next'])
        draft = self.client.get(self._matrix_url(), {'selection_state': 'DRAFT'}).json()
        self.assertEqual([row['exam_number'] for row in draft['results']], ['001'])
        revision = self.client.get(self._revisions_url(self.first)).json()
        self.assertTrue(revision['can_manage'])
        self.assertEqual(revision['selection_state'], 'DRAFT')
        self.assertEqual(revision['selected_submission_id'], self.highest.submission_id)

    def test_contest_archive_links_and_direct_access_are_scoped(self):
        url = reverse('exam_archive_contest', args=[self.contest.key])
        contest_url = reverse('contest_view', args=[self.contest.key])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_login(create_user('archive-unassigned-staff', is_staff=True))
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertNotContains(self.client.get(contest_url), url)
        self.client.force_login(self.proctor)
        self.assertContains(self.client.get(contest_url), url)
        page = self.client.get(url)
        self.assertContains(page, self._matrix_url())
        self.assertIn('no-store', page['Cache-Control'])
        self.config.enabled = False
        self.config.save(update_fields=['enabled'])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertNotContains(self.client.get(contest_url), url)

    def test_contest_archive_candidate_only_links_to_own_review_in_window(self):
        draft = self._bundles([self.highest.submission_id]).json()
        review, _ = self._candidate_urls(draft['bundle_id'])
        url = reverse('exam_archive_contest', args=[self.contest.key])
        self.client.force_login(self.candidate)
        self.assertNotContains(self.client.get(url), review)
        self._open_confirmation()
        self.assertContains(self.client.get(url), review)
        self.client.force_login(self.other)
        self.assertNotContains(self.client.get(url), review)

    def test_contest_bundle_management_creates_freezes_and_replaces_scoped_draft(self):
        url = reverse('exam_archive_bundle_management', args=[self.contest.key, self.first.pk])
        other_url = reverse('exam_archive_bundle_management', args=[self.contest.key, self.second.pk])
        self.client.force_login(self.proctor)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertNotIn('manage_bundles_url', self.client.get(self._matrix_url()).json()['results'][0])
        ExamRoleAssignment.objects.create(
            contest=self.contest, actor=self.proctor, room=self.room, scope='ROOM', role='SELECTOR',
            granted_at=self.ends - timedelta(hours=1),
        )
        self.assertEqual(self.client.get(other_url).status_code, 404)
        row, = self.client.get(self._matrix_url()).json()['results']
        self.assertEqual(row['manage_bundles_url'], url)
        self.assertEqual(self._save(self.highest.submission_id).status_code, 200)
        self.config.phase = ContestExamSettings.ExamPhase.EXAM_CLOSED
        self.config.save(update_fields=['phase'])
        management = self.client.get(url)
        self.assertContains(management, f'#{self.highest.submission_id}')
        self.assertContains(management, '<input type="hidden" name="action" value="create">', html=True)
        params = {'action': 'create', 'selection_key': uuid4().hex, 'submission_id': self.highest.submission_id}
        self.assertRedirects(self.client.post(url, params), url)
        self.assertRedirects(self.client.post(url, params), url)
        self.assertRedirects(self.client.post(url, dict(params, selection_key=uuid4().hex)), url)
        bundle = ExamSelectionBundle.objects.get()
        self.assertContains(self.client.get(url), '<input type="hidden" name="action" value="freeze">', html=True)
        self.assertRedirects(self.client.post(url, {'action': 'freeze', 'bundle_id': bundle.pk}), url)
        bundle.refresh_from_db()
        self.assertEqual(bundle.status, 'FROZEN')
        replacement_page = self.client.get(url + f'?replace={bundle.pk}')
        self.assertContains(replacement_page, f'#{self.latest.submission_id}')
        self.assertContains(replacement_page, '<input type="hidden" name="action" value="supersede">', html=True)
        replacement = {
            'action': 'supersede', 'bundle_id': bundle.pk, 'selection_key': uuid4().hex,
            'reason': 'Candidate requested a different revision', 'submission_id': self.latest.submission_id,
        }
        invalid = self.client.post(url, dict(replacement, reason='test'))
        self.assertContains(invalid, 'value="supersede"', status_code=422)
        self.assertContains(invalid, '>test</textarea>', status_code=422)
        self.assertRedirects(self.client.post(url, replacement), url)
        successor = ExamSelectionBundle.objects.get(supersedes_bundle=bundle)
        self.assertEqual(successor.status, 'DRAFT')
        self._open_confirmation()
        self.client.force_login(self.candidate)
        landing = reverse('exam_archive_contest', args=[self.contest.key])
        response = self.client.get(landing)
        self.assertContains(response, self._candidate_urls(successor.pk)[0])
        self.assertNotContains(response, self._candidate_urls(bundle.pk)[0])

    def test_matrix_queries_do_not_grow_per_enrollment_or_problem(self):
        factory = RequestFactory()
        counts = []
        for filters in ({'exam_number': '001', 'problem_code': 'matrixone'}, {}):
            request = factory.get(self._matrix_url(), filters)
            request.user = self.admin
            with CaptureQueriesContext(connection) as queries:
                self.assertEqual(selection_matrix(request, self.contest.key).status_code, 200)
            counts.append(len(queries))
            self.assertFalse(any('source_bytes' in query['sql'] for query in queries))
        self.assertEqual(counts[0], counts[1])

    def _save(self, submission_id, *, version=0, key='test-selection-save-001', policy='MANUAL', client=None):
        url = reverse('examintegrity:save_submission_selection',
                      args=[self.contest.key, self.first.pk, self.problem.code])
        return (client or self.client).post(
            url, {'submission_id': submission_id, 'selection_policy': policy, 'reason': 'Record the chosen revision'},
            content_type='application/json', HTTP_IF_MATCH=f'"{version}"', HTTP_IDEMPOTENCY_KEY=key,
        )

    def test_selection_save_replays_and_rechecks_etag(self):
        self.client.force_login(self.candidate)
        self.assertEqual(self._save(self.highest.submission_id).status_code, 403)
        self.config.candidate_can_choose = True
        self.config.save(update_fields=['candidate_can_choose'])
        response = self._save(self.highest.submission_id, policy='HIGHEST_SCORE')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response['ETag'], '"1"')
        self.assertEqual(self._save(self.highest.submission_id, policy='HIGHEST_SCORE').json(), response.json())
        self.assertEqual(self._save(self.latest.submission_id).status_code, 409)
        stale = self._save(self.latest.submission_id, key='test-selection-update-001')
        self.assertEqual(stale.status_code, 412)
        self.assertEqual(self._save(self.latest.submission_id, version=1, key='test-selection-update-001').status_code,
                         200)
        self.assertEqual(ExamSelection.objects.get().version, 2)
        revisions = self.client.get(self._revisions_url(self.first))
        self.assertEqual(revisions['ETag'], '"2"')
        self.assertEqual(ExamAuditEvent.objects.filter(event_type='SELECTION_SAVED').count(), 2)

    def test_selection_rejects_foreign_late_and_stale_preset(self):
        self.client.force_login(self.admin)
        invalid = ExamSourceSnapshot.objects.exclude(pk__in=(self.latest.pk, self.highest.pk))
        for snapshot in invalid:
            self.assertEqual(self._save(snapshot.submission_id).status_code, 422)
        mismatch = self._save(self.latest.submission_id, policy='HIGHEST_SCORE')
        self.assertEqual(mismatch.status_code, 409)
        self.assertEqual(mismatch.json()['code'], 'RECOMMENDATION_CHANGED')
        session_client = Client(enforce_csrf_checks=True)
        session_client.force_login(self.admin)
        csrf = self._save(self.highest.submission_id, client=session_client)
        self.assertEqual(csrf.status_code, 403)
        self.assertEqual(csrf.json()['code'], 'CSRF_FAILED')
        bearer = self.client.get(self._matrix_url(), HTTP_AUTHORIZATION='Bearer ' + 'A' * 48)
        self.assertEqual(bearer.status_code, 401)
        self.assertEqual(bearer.json()['code'], 'AUTHENTICATION_REQUIRED')
        self.assertFalse(ExamSelection.objects.exists())

    def _bundles(self, ids, mode='PER_CANDIDATE'):
        self.config.phase = ContestExamSettings.ExamPhase.EXAM_CLOSED
        self.config.pdf_mode = mode
        self.config.save(update_fields=['phase', 'pdf_mode'])
        self.client.force_login(self.admin)
        url = reverse('examintegrity:selection_bundles', args=[self.contest.key])
        return self.client.post(url, {
            'mode': mode, 'candidate_id': self.first.profile_id, 'selection_policy': 'MANUAL', 'submission_ids': ids,
        }, content_type='application/json')

    def test_freeze_keeps_pinned_scores_and_supersede_preserves_old_evidence(self):
        response = self._bundles([self.highest.submission_id])
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()['state'], 'DRAFT')
        bundle = ExamSelectionBundle.objects.get(pk=response.json()['bundle_id'])
        self.assertEqual(bundle.manifest['problems'][1]['status'], 'NO_SUBMISSION')
        ContestSubmission.objects.filter(submission_id=self.highest.submission_id).update(points=99)
        frozen = freeze_bundle(self.admin, self.config, self.first, bundle.pk)
        self.assertEqual(frozen.status, 'FROZEN')
        self.assertEqual(frozen.selection_digest, digest_json(bundle.manifest))
        self.assertEqual(frozen.manifest['problems'][0]['score_snapshot'], '70.0')
        self.assertEqual(freeze_bundle(self.admin, self.config, self.first, bundle.pk).selection_digest,
                         frozen.selection_digest)
        self.assertEqual(self._save(self.latest.submission_id).status_code, 409)

        url = reverse('examintegrity:supersede_selection_bundle', args=[self.contest.key, bundle.pk])
        data = {'reason': 'Change the selected revision', 'proposed_submission_ids': [self.latest.submission_id]}
        headers = {'content_type': 'application/json', 'HTTP_IDEMPOTENCY_KEY': 'test-supersession-0001'}
        response = self.client.post(url, data, **headers)
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(self.client.post(url, data, **headers).json(), response.json())
        successor = ExamSelectionBundle.objects.get(pk=response.json()['bundle_id'])
        self.assertEqual(successor.supersedes_bundle_id, bundle.pk)
        self.assertEqual(successor.status, 'DRAFT')
        bundle.refresh_from_db()
        self.assertEqual(bundle.selection_digest, frozen.selection_digest)
        self.assertEqual(bundle.status, 'FROZEN')
        self.assertNotEqual(freeze_bundle(self.admin, self.config, self.first, successor.pk).selection_digest,
                            frozen.selection_digest)

    def test_per_submission_scope_and_snapshot_integrity(self):
        self.assertEqual(self._bundles([self.highest.submission_id, self.latest.submission_id]).status_code, 422)
        response = self._bundles([self.highest.submission_id], mode='PER_SUBMISSION')
        self.assertEqual(response.status_code, 201, response.content)
        bundle = ExamSelectionBundle.objects.get(pk=response.json()['bundle_id'])
        self.assertEqual(bundle.manifest['problem_scope'], ['matrixone'])
        self.assertEqual(len(bundle.manifest['problems']), 1)
        ExamSourceSnapshot.objects.filter(pk=self.highest.pk).update(source_bytes=b'altered')
        with self.assertRaises(ArchiveAuthError):
            freeze_bundle(self.admin, self.config, self.first, bundle.pk)
        bundle.refresh_from_db()
        self.assertEqual(bundle.status, 'DRAFT')

    def test_whole_candidate_freeze_covers_an_unselected_problem(self):
        snapshot = self._snapshot(self.first, 20, self.ends, contest_problem=self.second_problem)
        response = self._bundles([self.highest.submission_id])
        self.assertEqual(response.status_code, 201, response.content)
        bundle = ExamSelectionBundle.objects.get(pk=response.json()['bundle_id'])
        self.assertEqual(bundle.manifest['problems'][1]['status'], 'NOT_SELECTED')
        freeze_bundle(self.admin, self.config, self.first, bundle.pk)
        self.problem = self.second_problem.problem
        denied = self._save(snapshot.submission_id)
        self.assertEqual(denied.status_code, 409)
        self.assertEqual(denied.json()['code'], 'SELECTION_FROZEN')
        cell = self.client.get(self._matrix_url()).json()['results'][0]['cells'][1]
        self.assertEqual(cell['selection_state'], 'FROZEN')
        self.assertIsNone(cell['selected_submission_id'])
        detail = reverse('examintegrity:selection_bundle_detail', args=[self.contest.key, bundle.pk])
        self.client.force_login(self.proctor)
        self.assertEqual(self.client.get(detail).status_code, 403)

    def _open_confirmation(self):
        self.config.phase = ContestExamSettings.ExamPhase.CONFIRMATION_OPEN
        self.config.save(update_fields=['phase'])

    def _candidate_urls(self, bundle_id):
        args = [self.contest.key, bundle_id]
        return (reverse('exam_archive_candidate_review', args=args),
                reverse('examintegrity:confirmation_challenge', args=args))

    def test_candidate_review_pins_template_and_renders_full_escaped_snapshot(self):
        code = '\n#include <iostream> & học\n' + ' ' * 800 + 'last line\n'
        snapshot = self._snapshot(self.first, 20, self.ends, data=code.encode('utf-8'))
        response = self._bundles([snapshot.submission_id])
        self.assertEqual(response.status_code, 201, response.content)
        bundle_id = response.json()['bundle_id']
        review, challenge = self._candidate_urls(bundle_id)
        self._open_confirmation()

        candidate = Client(enforce_csrf_checks=True)
        candidate.force_login(self.candidate)
        detail = candidate.get(reverse('examintegrity:selection_bundle_detail', args=[self.contest.key, bundle_id]))
        self.assertEqual(detail.json()['review_url'], review)
        self.assertContains(candidate.get(review), 'Mở bản xem trước')
        self.assertEqual(ExamSelectionBundle.objects.get(pk=bundle_id).status, 'DRAFT')
        csrf = candidate.cookies['csrftoken'].value
        self.assertEqual(candidate.post(review).json()['code'], 'CSRF_FAILED')
        start = candidate.post(review, {}, HTTP_X_CSRFTOKEN=csrf)
        self.assertEqual(start.status_code, 302, start.content)
        bundle = ExamSelectionBundle.objects.get(pk=bundle_id)
        self.assertEqual(bundle.status, 'FROZEN')

        self.config.template_version = 'later-template'
        self.config.save(update_fields=['template_version'])
        preview = candidate.get(start['Location'])
        self.assertContains(preview, f'data-digest="{bundle.selection_digest}"')
        self.assertContains(preview, f'data-template-version="{bundle.template_version}"')
        self.assertNotContains(preview, 'later-template')
        self.assertContains(preview, 'Không nộp bài')
        self.assertContains(preview, f'Bài nộp #{snapshot.submission_id}', count=2)
        self.assertContains(preview, code.replace('<', '&lt;').replace('>', '&gt;').replace(' & ', ' &amp; '))
        self.assertNotContains(preview, '<iostream>')
        self.assertIn('no-store', preview['Cache-Control'])
        self.assertEqual(candidate.post(challenge).json()['code'], 'CSRF_FAILED')

        response = candidate.post(challenge, {}, HTTP_X_CSRFTOKEN=csrf,
                                  HTTP_IF_MATCH=f'"{bundle.selection_digest}"')
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        self.assertEqual(data['preview_url'], start['Location'])
        self.assertEqual(data['template_version'], bundle.template_version)
        self.assertContains(preview, f'data-consent-version="{data["consent_text_version"]}"')
        self.assertIn('no-store', response['Cache-Control'])
        event = ExamAuditEvent.objects.get(event_type='CONFIRM_CHALLENGE_ISSUED')
        self.assertEqual(event.actor_id, self.candidate.pk)
        self.assertEqual(event.sanitized_details['selection_digest'], bundle.selection_digest)
        self.assertEqual(event.sanitized_details['consent_text_version'], data['consent_text_version'])
        self.assertNotIn(data['challenge_token'], str(event.sanitized_details))
        self.assertFalse(ExamCandidateConfirmation.objects.exists())

    def test_candidate_review_denies_early_foreign_and_stale_sessions(self):
        response = self._bundles([self.highest.submission_id])
        review, challenge = self._candidate_urls(response.json()['bundle_id'])
        candidate = Client()
        candidate.force_login(self.candidate)
        self.assertEqual(candidate.post(challenge).json()['code'], 'CONFIRMATION_NOT_OPEN')
        self._open_confirmation()
        original_end = self.config.effective_end_at
        self.config.effective_end_at = timezone.now() + timedelta(hours=1)
        self.config.save(update_fields=['effective_end_at'])
        self.assertEqual(candidate.post(challenge).json()['code'], 'EXAM_NOT_CLOSED')
        self.assertEqual(candidate.get(review).status_code, 409)
        self.config.effective_end_at = original_end
        self.config.save(update_fields=['effective_end_at'])

        for actor in (self.other, self.proctor, self.admin):
            with self.subTest(actor=actor):
                foreign = Client()
                foreign.force_login(actor)
                self.assertEqual(foreign.post(challenge).status_code, 404)
                self.assertNotContains(foreign.get(review), 'private source sentinel', status_code=404)
        self.assertEqual(candidate.post(challenge, HTTP_AUTHORIZATION='Bearer test').status_code, 401)
        session = candidate.session
        session[PRIMARY_AUTH_TS] = 0
        session.save()
        self.assertEqual(candidate.post(challenge).json()['code'], 'CONFIRMATION_SESSION_REQUIRED')
        self.assertEqual(ExamSelectionBundle.objects.get().status, 'DRAFT')
        self.assertFalse(ExamAuditEvent.objects.filter(event_type='CONFIRM_CHALLENGE_ISSUED').exists())

    def test_candidate_confirmation_rejects_the_other_tabs_digest_and_token(self):
        second_snapshot = self._snapshot(self.first, 20, self.ends, contest_problem=self.second_problem)
        first = self._bundles([self.highest.submission_id], mode='PER_SUBMISSION')
        second = self._bundles([second_snapshot.submission_id], mode='PER_SUBMISSION')
        self.assertEqual(first.status_code, 201, first.content)
        self.assertEqual(second.status_code, 201, second.content)
        _, first_challenge = self._candidate_urls(first.json()['bundle_id'])
        _, second_challenge = self._candidate_urls(second.json()['bundle_id'])
        self._open_confirmation()
        candidate = Client()
        candidate.force_login(self.candidate)
        first_reply = candidate.post(first_challenge)
        second_reply = candidate.post(second_challenge)
        self.assertEqual(first_reply.status_code, 200, first_reply.content)
        self.assertEqual(second_reply.status_code, 200, second_reply.content)
        first_data, second_data = first_reply.json(), second_reply.json()
        self.assertNotEqual(first_data['selection_digest'], second_data['selection_digest'])
        wrong_tab = candidate.post(second_challenge, HTTP_IF_MATCH=f'"{first_data["selection_digest"]}"')
        self.assertEqual(wrong_tab.status_code, 409)
        self.assertEqual(wrong_tab.json()['code'], 'CONFIRMATION_CHALLENGE_INVALID')
        second_bundle = ExamSelectionBundle.objects.get(pk=second.json()['bundle_id'])
        with self.assertRaisesMessage(ArchiveAuthError, 'invalid or has expired'):
            verify_confirmation_challenge(
                second_reply.wsgi_request, ArchiveAction.OWN_CONFIRM, second_bundle, first_data['challenge_token'],
            )
        self.assertTrue(verify_confirmation_challenge(
            second_reply.wsgi_request, ArchiveAction.OWN_CONFIRM, second_bundle, second_data['challenge_token'],
        ))
        preview = candidate.get(second_data['preview_url'])
        self.assertContains(preview, 'đúng một bài nộp')
        self.assertNotContains(preview, self.problem.code)
        self.assertEqual(candidate.get(second_data['preview_url'].split('?')[0],
                                       {'digest': first_data['selection_digest']}).status_code, 409)
        self.assertEqual(ExamAuditEvent.objects.filter(event_type='CONFIRM_CHALLENGE_ISSUED').count(), 2)

    def _confirmation_attempt(self, candidate):
        draft = self._bundles([self.highest.submission_id])
        self.assertEqual(draft.status_code, 201, draft.content)
        bundle_id = draft.json()['bundle_id']
        self._open_confirmation()
        candidate.force_login(self.candidate)
        review, challenge = self._candidate_urls(bundle_id)
        self.assertContains(candidate.get(review), 'Mở bản xem trước')
        csrf = candidate.cookies['csrftoken'].value
        frozen = candidate.post(challenge, HTTP_X_CSRFTOKEN=csrf)
        self.assertEqual(frozen.status_code, 200, frozen.content)
        data = frozen.json()
        url = reverse('examintegrity:confirm_bundle', args=[self.contest.key, bundle_id])
        payload = {
            'challenge_token': data['challenge_token'], 'selection_digest': data['selection_digest'],
            'consent_accepted': True, 'confirmation_method': 'CANDIDATE',
            'signature_strokes': {'width': 640, 'height': 240, 'paths': [
                [{'x': 5, 'y': 20}, {'x': 5, 'y': 20}, {'x': 55.9999, 'y': 32}],
            ]},
        }
        headers = {'content_type': 'application/json', 'HTTP_IDEMPOTENCY_KEY': 'test-confirmation-0001',
                   'HTTP_X_CSRFTOKEN': csrf}
        return url, data['preview_url'], payload, headers

    def test_candidate_confirmation_commits_ink_audit_and_replays_receipt(self):
        candidate = Client(enforce_csrf_checks=True)
        url, preview, payload, headers = self._confirmation_attempt(candidate)
        self.assertEqual(candidate.post(url, payload, content_type='application/json').json()['code'], 'CSRF_FAILED')
        response = candidate.post(url, payload, **headers)
        self.assertEqual(response.status_code, 202, response.content)
        self.assertIn('no-store', response['Cache-Control'])
        receipt = response.json()
        self.assertEqual(receipt['status'], 'CONFIRMED_PENDING_PDF')
        confirmation = ExamCandidateConfirmation.objects.get(pk=receipt['confirmation_id'])
        self.assertEqual(confirmation.bundle.status, 'CONFIRMED')
        self.assertEqual(confirmation.selection_digest, payload['selection_digest'])
        self.assertEqual(confirmation.candidate_user, self.candidate)
        ink = confirmation.ink
        png = bytes(ink.png_bytes)
        self.assertEqual(hashlib.sha256(png).hexdigest(), confirmation.signature_sha256)
        self.assertEqual(confirmation.signature_ref, f'db:exam-candidate-ink:{confirmation.pk}')
        with Image.open(BytesIO(png)) as image:
            self.assertEqual(image.format, 'PNG')
            self.assertEqual(image.size, (640, 240))
            self.assertIsNotNone(image.getbbox())
        self.assertEqual(json.loads(bytes(ink.strokes_bytes))['paths'], [[{'x': 5, 'y': 20}, {'x': 56, 'y': 32}]])
        event = ExamAuditEvent.objects.get(event_type='CONFIRM_CANDIDATE')
        self.assertEqual(event.sanitized_details['signature_sha256'], confirmation.signature_sha256)
        self.assertEqual(event.sanitized_details['confirmation_id'], receipt['confirmation_id'])
        self.assertNotIn(payload['challenge_token'], str(event.sanitized_details))
        self.assertEqual(event.outbox.delivery_status, 'PENDING')
        self.assertEqual(candidate.post(url, payload, **headers).json(), receipt)
        changed = dict(payload, challenge_token='another challenge')
        self.assertEqual(candidate.post(url, changed, **headers).json()['code'], 'IDEMPOTENCY_CONFLICT')
        unique_key = dict(headers, HTTP_IDEMPOTENCY_KEY='test-confirmation-0002')
        self.assertEqual(candidate.post(url, payload, **unique_key).json()['code'], 'CONFIRMATION_ALREADY_RECORDED')
        self.config.phase = ContestExamSettings.ExamPhase.HOLD
        self.config.save(update_fields=['phase'])
        self.assertEqual(candidate.post(url, payload, **headers).json(), receipt)
        result = candidate.get(preview)
        self.assertContains(result, receipt['confirmation_id'])
        self.assertNotContains(result, 'data-submit-confirmation')
        self.assertNotContains(candidate.get(preview.split('?')[0], {'digest': '0' * 64}),
                               receipt['confirmation_id'], status_code=409)
        self.assertEqual(ExamCandidateConfirmation.objects.count(), 1)
        self.assertEqual(ExamConfirmationReplay.objects.count(), 1)

    def test_candidate_confirmation_leaves_replaced_bundle_unconfirmed(self):
        candidate = Client()
        url, _, payload, headers = self._confirmation_attempt(candidate)
        bundle = ExamSelectionBundle.objects.get(selection_digest=payload['selection_digest'])
        replacement_url = reverse('examintegrity:supersede_selection_bundle', args=[self.contest.key, bundle.pk])
        replacement = {'reason': 'Update the pinned revision', 'proposed_submission_ids': [self.latest.submission_id]}
        response = self.client.post(replacement_url, replacement, content_type='application/json',
                                    HTTP_IDEMPOTENCY_KEY='test-supersession-replacement')
        self.assertEqual(response.status_code, 201, response.content)
        result = candidate.post(url, payload, **headers)
        self.assertEqual(result.status_code, 409, result.content)
        self.assertEqual(result.json()['code'], 'BUNDLE_SUPERSEDED')
        self.assertFalse(ExamCandidateConfirmation.objects.filter(bundle=bundle).exists())
        self.assertFalse(ExamAuditEvent.objects.filter(event_type='CONFIRM_CANDIDATE').exists())

    def test_pdf_preview_binds_confirmed_job_to_reviewed_content(self):
        candidate = Client(enforce_csrf_checks=True)
        url, _, payload, headers = self._confirmation_attempt(candidate)
        bundle = ExamSelectionBundle.objects.get(selection_digest=payload['selection_digest'])
        path = reverse('exam_archive_candidate_pdf_preview', args=[self.contest.key, bundle.pk])
        _, challenge_url = self._candidate_urls(bundle.pk)
        pdf_bytes = b'%PDF-1.7\nSynthetic'
        with override_settings(EXAM_ARCHIVE_PDF_PYTHON='/synthetic/python'), \
                patch('examintegrity.pdf_preview.render_pdf', return_value=(pdf_bytes, 2)):
            denied = candidate.post(url, payload, **headers)
            self.assertEqual(denied.json()['code'], 'PDF_PREVIEW_REQUIRED')
            self.assertEqual(candidate.get(path, {'digest': '0' * 64}).status_code, 409)
            guest = Client()
            guest.force_login(self.other)
            self.assertEqual(guest.get(path, {'digest': bundle.selection_digest}).status_code, 404)
            preview = candidate.get(path, {'digest': bundle.selection_digest})
            self.assertEqual(preview.status_code, 200, preview.content)
            self.assertIn('no-store', preview['Cache-Control'])
            self.assertEqual(preview['X-Archive-Page-Count'], '2')
            issued = candidate.post(challenge_url, HTTP_X_CSRFTOKEN=headers['HTTP_X_CSRFTOKEN'])
            self.assertEqual(issued.status_code, 200, issued.content)
            fresh = issued.json()
            self.assertEqual(fresh['preview_page_count'], 2)
            payload['challenge_token'] = fresh['challenge_token']
            confirmed = candidate.post(url, payload, **headers)
            self.assertEqual(confirmed.status_code, 202, confirmed.content)
            self.assertEqual(candidate.get(path, {'digest': bundle.selection_digest}).status_code, 409)
        job = ExamPdfRenderJob.objects.get()
        self.assertEqual(list(pending_pdf_job_ids()), [job.pk])
        self.assertEqual(job.event.sanitized_details['preview_context_sha256'], fresh['preview_context_sha256'])
        with patch('examintegrity.pdf_jobs.render_pdf', return_value=(pdf_bytes, 3)) as renderer:
            render_confirmed_pdf(job.pk)
            render_confirmed_pdf(job.pk)
        renderer.assert_called_once()
        attempt = job.attempts.get()
        self.assertEqual(attempt.state, 'READY')
        self.assertEqual(attempt.source_context_sha256, fresh['preview_context_sha256'])
        self.assertEqual(attempt.unsigned_pdf_sha256, hashlib.sha256(pdf_bytes).hexdigest())
        self.assertEqual(attempt.page_count, 3)
        self.assertEqual(job.event.outbox.delivery_status, 'PENDING')

    def test_pdf_lease_recovery_creates_new_version_and_fences_expired_attempt(self):
        candidate = Client()
        url, _, payload, headers = self._confirmation_attempt(candidate)
        self.assertEqual(candidate.post(url, payload, **headers).status_code, 202)
        job = ExamPdfRenderJob.objects.get()
        first = claim_pdf_attempt(job.pk)
        self.assertIsNone(claim_pdf_attempt(job.pk))
        with patch('examintegrity.pdf_jobs.timezone.now', return_value=first.lease_expires_at + RENDER_LEASE):
            self.assertEqual(list(pending_pdf_job_ids()), [job.pk])
            second = claim_pdf_attempt(job.pk)
            self.assertFalse(finish_pdf_attempt(first.pk, error='WRONG_WORKER'))
        first.refresh_from_db()
        self.assertEqual(first.state, 'FAILED')
        self.assertEqual(first.error_code, 'LEASE_EXPIRED')
        self.assertEqual(second.version, 2)
        self.assertFalse(ExamPdfRenderAttempt.objects.filter(unsigned_pdf_bytes__isnull=False).exists())

    def test_pdf_worker_rejects_preview_input_change_before_render(self):
        candidate = Client()
        url, _, payload, headers = self._confirmation_attempt(candidate)
        self.assertEqual(candidate.post(url, payload, **headers).status_code, 202)
        job = ExamPdfRenderJob.objects.get()
        job.event.sanitized_details.update(preview_template_sha256='0' * 64, preview_context_sha256='0' * 64)
        job.event.save(update_fields=['sanitized_details'])
        with patch('examintegrity.pdf_jobs.render_pdf') as renderer:
            render_confirmed_pdf(job.pk)
        renderer.assert_not_called()
        attempt = job.attempts.get()
        self.assertEqual(attempt.error_code, 'PREVIEW_MISMATCH')
        self.assertIsNone(attempt.unsigned_pdf_bytes)
        self.assertEqual(list(pending_pdf_job_ids()), [])

    @skipUnless(os.environ.get('LHPOJ_TEST_ARCHIVE_PDF_PYTHON'), 'requires the isolated PDF interpreter and Poppler')
    def test_real_archive_pdf_preserves_source_order_and_embeds_approved_fonts(self):
        first = self._snapshot(self.first, 100, self.ends, data=(
            'START_OF_SOURCE\r\n\t// Tiếng Việt <tag> & "quote"\r\n\r\n' + 'x' * 900 + '\r\nEND_OF_SOURCE  \r\n'
        ).encode('utf-8'))
        second = self._snapshot(self.first, 100, self.ends, contest_problem=self.second_problem,
                                data=b'SECOND_SOURCE')
        response = self._bundles([first.submission_id, second.submission_id])
        self.assertEqual(response.status_code, 201)
        frozen = freeze_bundle(self.admin, self.config, self.first, response.json()['bundle_id'])
        html, ink, template_hash, context_hash = pdf_html(frozen)
        self.assertIn('&lt;tag&gt; &amp;', html)
        self.assertIn('<code></code>', html)
        self.assertEqual(len(template_hash), 64)
        self.assertEqual(len(context_hash), 64)
        with override_settings(EXAM_ARCHIVE_PDF_PYTHON=os.environ['LHPOJ_TEST_ARCHIVE_PDF_PYTHON']):
            pdf, pages = render_pdf(html, ink)
            with self.assertRaisesMessage(PdfRenderError, 'ASSET_DENIED'):
                render_pdf('<html><body><img src="https://example.invalid/fixture.png"></body></html>')
        text = subprocess.check_output(['pdftotext', '-', '-'], input=pdf).decode('utf-8')
        info = subprocess.check_output(['pdfinfo', '-'], input=pdf).decode('utf-8')
        fonts = subprocess.check_output(['pdffonts', '-'], input=pdf).decode('utf-8')
        self.assertIn('(A4)', info)
        self.assertIn('Trang 1 / ' + str(pages), text)
        self.assertIn('Tiếng Việt <tag> & "quote"', text)
        self.assertIn('Archive-Mono', fonts)
        self.assertIn('Archive-Sans', fonts)
        self.assertTrue(all(line.split()[-5:-2] == ['yes', 'yes', 'yes'] for line in fonts.splitlines()[2:]))
        self.assertLess(text.index('START_OF_SOURCE'), text.index('END_OF_SOURCE'))
        self.assertLess(text.index('END_OF_SOURCE'), text.index('SECOND_SOURCE'))

    @skipUnless(os.environ.get('LHPOJ_TEST_ARCHIVE_PDF_PYTHON'), 'requires the isolated PDF interpreter and Poppler')
    def test_render_confirmed_per_submission_pdf_with_private_ink(self):
        draft = self._bundles([self.highest.submission_id], mode='PER_SUBMISSION')
        self.assertEqual(draft.status_code, 201)
        bundle_id = draft.json()['bundle_id']
        self._open_confirmation()
        candidate = Client(enforce_csrf_checks=True)
        candidate.force_login(self.candidate)
        review, challenge = self._candidate_urls(bundle_id)
        self.assertEqual(candidate.get(review).status_code, 200)
        headers = {'HTTP_X_CSRFTOKEN': candidate.cookies['csrftoken'].value}
        self.assertEqual(candidate.post(review, **headers).status_code, 302)
        bundle = ExamSelectionBundle.objects.get(pk=bundle_id)
        path = reverse('exam_archive_candidate_pdf_preview', args=[self.contest.key, bundle_id])
        with override_settings(EXAM_ARCHIVE_PDF_PYTHON=os.environ['LHPOJ_TEST_ARCHIVE_PDF_PYTHON']):
            preview = candidate.get(path, {'digest': bundle.selection_digest})
            self.assertEqual(preview.status_code, 200, preview.content[:200])
            challenge_data = candidate.post(challenge, **headers).json()
            confirm_url = reverse('examintegrity:confirm_bundle', args=[self.contest.key, bundle_id])
            payload = {
                'challenge_token': challenge_data['challenge_token'], 'selection_digest': bundle.selection_digest,
                'consent_accepted': True, 'confirmation_method': 'CANDIDATE',
                'signature_strokes': {'width': 640, 'height': 240, 'paths': [
                    [{'x': 20, 'y': 20}, {'x': 30, 'y': 50}],
                ]},
            }
            response = candidate.post(confirm_url, payload, content_type='application/json',
                                      HTTP_IDEMPOTENCY_KEY='test-real-pdf-confirmation', **headers)
            self.assertEqual(response.status_code, 202, response.content)
            job = ExamPdfRenderJob.objects.get()
            render_confirmed_pdf(job.pk)
        attempt = job.attempts.get()
        self.assertEqual(attempt.state, 'READY', attempt.error_code)
        self.assertEqual(attempt.source_context_sha256, challenge_data['preview_context_sha256'])
        for blob in (preview.content, bytes(attempt.unsigned_pdf_bytes)):
            text = subprocess.check_output(['pdftotext', '-', '-'], input=blob).decode('utf-8')
            self.assertIn('private source sentinel', text)
            self.assertNotIn(self.second_problem.problem.code, text)
        images = subprocess.check_output(['pdfimages', '-list', '-'], input=bytes(attempt.unsigned_pdf_bytes))
        self.assertIn(b'640', images)

    def test_candidate_confirmation_denies_wrong_context_and_expired_token(self):
        candidate = Client()
        url, _, payload, headers = self._confirmation_attempt(candidate)
        self.assertEqual(candidate.post(url, dict(payload, selection_digest='2' * 64), **headers).status_code, 409)
        self.assertEqual(candidate.post(url, dict(payload, consent_accepted=1), **headers).status_code, 422)
        self.assertEqual(candidate.post(url, dict(payload, confirmation_method='ASSISTED'), **headers).status_code, 422)
        self.assertEqual(candidate.post(url, payload, HTTP_AUTHORIZATION='Bearer test', **headers).status_code, 401)
        for actor, status in ((self.other, 404), (self.admin, 404), (self.candidate, 409)):
            other_session = Client()
            other_session.force_login(actor)
            self.assertEqual(other_session.post(url, payload, **headers).status_code, status)
        with override_settings(EXAM_ARCHIVE_CHALLENGE_MAX_AGE=-1):
            self.assertEqual(candidate.post(url, payload, **headers).status_code, 409)
        self.config.phase = ContestExamSettings.ExamPhase.HOLD
        self.config.save(update_fields=['phase'])
        self.assertEqual(candidate.post(url, payload, **headers).json()['code'], 'CONFIRMATION_NOT_OPEN')
        self.assertFalse(ExamCandidateConfirmation.objects.exists())
        self.assertFalse(ExamConfirmationReplay.objects.exists())

    def test_candidate_confirmation_rolls_back_confirmation_and_ink_if_audit_fails(self):
        candidate = Client()
        url, _, payload, headers = self._confirmation_attempt(candidate)
        with patch('examintegrity.candidate_confirmation.record_selection_event', side_effect=RuntimeError('audit')):
            with self.assertRaisesMessage(RuntimeError, 'audit'):
                candidate.post(url, payload, **headers)
        self.assertFalse(ExamCandidateConfirmation.objects.exists())
        self.assertFalse(ExamCandidateInk.objects.exists())
        self.assertFalse(ExamConfirmationReplay.objects.exists())
        self.assertEqual(ExamSelectionBundle.objects.get().status, 'FROZEN')
        self.assertEqual(candidate.post(url, payload, **headers).status_code, 202)

    def test_candidate_confirmation_rechecks_source_hash_before_committing(self):
        candidate = Client()
        url, _, payload, headers = self._confirmation_attempt(candidate)
        ExamSourceSnapshot.objects.filter(pk=self.highest.pk).update(source_bytes=b'different source')
        self.assertEqual(candidate.post(url, payload, **headers).status_code, 422)
        self.assertFalse(ExamCandidateConfirmation.objects.exists())
        self.assertFalse(ExamCandidateInk.objects.exists())
        self.assertEqual(ExamSelectionBundle.objects.get().status, 'FROZEN')

    def test_confirmation_rejects_missing_source_bytes_with_an_unresolved_storage_reference(self):
        candidate = Client()
        url, _, payload, headers = self._confirmation_attempt(candidate)
        ExamSourceSnapshot.objects.filter(pk=self.highest.pk).update(
            source_bytes=None, storage_ref='synthetic:unresolved',
        )
        response = candidate.post(url, payload, **headers)
        self.assertEqual(response.status_code, 422, response.content)
        self.assertFalse(ExamCandidateConfirmation.objects.exists())
        self.assertFalse(ExamCandidateInk.objects.exists())
        self.assertFalse(ExamConfirmationReplay.objects.exists())
        self.assertEqual(ExamSelectionBundle.objects.get().status, 'FROZEN')

    def _witness(self, username, room):
        witness = create_user(username)
        self._grant_witness(witness, room)
        client = Client()
        client.force_login(witness)
        return witness, client

    def _grant_witness(self, actor, room):
        return ExamRoleAssignment.objects.create(
            contest=self.contest, actor=actor, room=room, scope='ROOM', role='WITNESS', granted_at=self.ends,
        )

    def _assisted_urls(self, request_id):
        args = [self.contest.key, request_id]
        return (reverse('examintegrity:witness_ack', args=args), reverse('examintegrity:assisted_challenge', args=args))

    def _assisted_attempt(self):
        draft = self._bundles([self.highest.submission_id])
        self.assertEqual(draft.status_code, 201, draft.content)
        bundle_id = draft.json()['bundle_id']
        self._open_confirmation()
        proctor = Client()
        proctor.force_login(self.proctor)
        url = reverse('examintegrity:create_assistance', args=[self.contest.key])
        payload = {
            'bundle_id': bundle_id, 'reason': 'Lý do hỗ trợ giả lập',
            'candidate_presence_description': 'Đã đối chiếu danh tính tại phòng thi',
            'method': 'CANDIDATE_UNABLE_TO_SIGN',
        }
        return proctor, url, payload

    def _post_json(self, client, url, payload, **headers):
        return client.post(url, payload, content_type='application/json', **headers)

    def test_assisted_confirmation_records_independent_proof_without_candidate_ink(self):
        proctor, create, data = self._assisted_attempt()
        result = self._post_json(proctor, create, data)
        self.assertEqual(result.status_code, 201, result.content)
        opened = result.json()
        self.assertEqual(opened['status'], 'AWAITING_WITNESS')
        self.assertEqual(self._post_json(proctor, create, data).json()['assisted_request_id'],
                         opened['assisted_request_id'])
        proof = ExamAssistanceRequest.objects.get(pk=opened['assisted_request_id'])
        ack_url, challenge_url = self._assisted_urls(proof.pk)
        self.assertEqual(proctor.post(challenge_url).json()['code'], 'ASSISTED_WITNESS_PENDING')
        self.assertFalse(ExamCandidateConfirmation.objects.exists())
        witness, observer = self._witness('assist-witness', self.room)
        view = observer.get(opened['review_url'])
        self.assertContains(view, proof.selection_digest)
        self.assertContains(view, 'Thí sinh không thể ký tay')
        self.assertNotContains(view, 'private source sentinel')
        attestation = {
            'event_seen': True, 'note': 'Tôi đã quan sát trực tiếp', 'selection_digest': proof.selection_digest,
        }
        self.assertEqual(self._post_json(observer, ack_url, attestation).json()['status'], 'WITNESS_ACKNOWLEDGED')
        self.assertEqual(self._post_json(observer, ack_url, attestation).status_code, 200)
        self.assertEqual(ExamAssistanceWitness.objects.count(), 1)
        self.assertFalse(ExamCandidateConfirmation.objects.exists())
        challenge = proctor.post(challenge_url).json()
        confirm_url = reverse('examintegrity:confirm_bundle', args=[self.contest.key, proof.bundle_id])
        submission = {
            'confirmation_method': 'ASSISTED', 'consent_accepted': True, 'assisted_request_id': str(proof.pk),
            'selection_digest': proof.selection_digest, 'challenge_token': challenge['challenge_token'],
        }
        headers = {'HTTP_IDEMPOTENCY_KEY': 'test-assisted-confirmation'}
        self.assertEqual(self._post_json(proctor, confirm_url, dict(submission, signature_strokes={}),
                                         **headers).status_code, 422)
        self.assertEqual(self._post_json(observer, confirm_url, submission, **headers).status_code, 403)
        response = self._post_json(proctor, confirm_url, submission, **headers)
        self.assertEqual(response.status_code, 202, response.content)
        self.assertEqual(self._post_json(proctor, confirm_url, submission, **headers).json(), response.json())
        confirmation = ExamCandidateConfirmation.objects.get(pk=response.json()['confirmation_id'])
        self.assertEqual((confirmation.method, confirmation.proctor, confirmation.witness, confirmation.candidate_user),
                         ('ASSISTED', self.proctor, witness, self.candidate))
        self.assertEqual(confirmation.witness_event, proof.witness_ack.event)
        self.assertEqual(confirmation.signature_ref, '')
        self.assertIsNone(proof.png_bytes)
        self.assertFalse(ExamCandidateInk.objects.exists())
        self.assertNotIn(data['reason'], str(proof.proctor_event.sanitized_details))
        self.assertFalse(ExamAuditEvent.objects.filter(event_type='CONFIRM_CANDIDATE').exists())
        self.assertEqual(ExamAuditEvent.objects.filter(event_type='CONFIRM_ASSISTED').count(), 1)
        html, ink, _, _ = pdf_html(confirmation.bundle, confirmation=confirmation, event=confirmation.pdf_job.event)
        self.assertIn('Thí sinh không thể ký tay', html)
        self.assertNotIn('<img class="ink"', html)
        self.assertEqual(ink, b'')
        viewer = Client()
        viewer.force_login(self.candidate)
        review_url, _ = self._candidate_urls(proof.bundle_id)
        self.assertContains(viewer.get(review_url), 'Biên bản ghi nhận thí sinh không thể ký tay.')

    def test_assisted_confirmation_checks_independence_room_csrf_and_role_revocation(self):
        proctor, create, data = self._assisted_attempt()
        before_end = timezone.now() + timedelta(hours=1)
        self.config.effective_end_at = before_end
        self.config.save(update_fields=['effective_end_at'])
        self.assertEqual(self._post_json(proctor, create, data).json()['code'], 'EXAM_NOT_CLOSED')
        self.config.effective_end_at = self.ends
        self.config.save(update_fields=['effective_end_at'])
        proof = self._post_json(proctor, create, data).json()
        ack_url, challenge_url = self._assisted_urls(proof['assisted_request_id'])
        self._grant_witness(self.proctor, self.room)
        evidence = {'event_seen': True, 'note': 'Observed live in the room'}
        self.assertEqual(self._post_json(proctor, ack_url, evidence).status_code, 403)
        _, foreign = self._witness('foreign-witness', self.other_room)
        self.assertNotContains(foreign.get(proof['review_url']), data['reason'], status_code=403)
        self.assertEqual(self._post_json(foreign, ack_url, evidence).status_code, 403)
        witness, observer = self._witness('scoped-witness', self.room)
        reauth = Client(enforce_csrf_checks=True)
        reauth.force_login(witness)
        self.assertEqual(self._post_json(reauth, ack_url, evidence).json()['code'], 'CSRF_FAILED')
        rejected = self._post_json(observer, ack_url, evidence, HTTP_AUTHORIZATION='Bearer test')
        self.assertEqual(rejected.status_code, 401)
        self.assertEqual(self._post_json(observer, ack_url, dict(evidence, selection_digest='0' * 64)).status_code, 409)
        self.assertEqual(self._post_json(observer, ack_url, evidence).status_code, 200)
        ExamRoleAssignment.objects.filter(actor=witness).update(revoked_at=timezone.now())
        self.assertEqual(proctor.post(challenge_url).status_code, 403)
        self.assertFalse(ExamCandidateConfirmation.objects.exists())

    def test_assisted_proctor_device_flow_preserves_captured_ink_through_normal_pages(self):
        _, create, data = self._assisted_attempt()
        proctor = Client(enforce_csrf_checks=True)
        proctor.force_login(self.proctor)
        page_url = reverse('exam_archive_assisted', args=[self.contest.key]) + '?bundle=' + data['bundle_id']
        self.assertContains(proctor.get(page_url), 'Chốt và mở bản xem trước')
        csrf = proctor.cookies['csrftoken'].value
        response = proctor.post(page_url, {'action': 'prepare'}, HTTP_X_CSRFTOKEN=csrf)
        self.assertEqual(response.status_code, 302, response.content)
        self.assertContains(proctor.get(page_url), 'private source sentinel')
        bundle = ExamSelectionBundle.objects.get(pk=data['bundle_id'])
        strokes = {'width': 640, 'height': 240, 'paths': [[{'x': 4, 'y': 7}, {'x': 70, 'y': 81}]]}
        self.assertEqual(self._post_json(proctor, create, dict(data, signature_strokes=strokes),
                                         HTTP_X_CSRFTOKEN=csrf).status_code, 422)
        form_data = dict(
            data, action='request', observed='yes', method='CANDIDATE_SIGNS_ON_PROCTOR_DEVICE',
            signature_strokes=json.dumps(strokes), selection_digest=bundle.selection_digest,
        )
        response = proctor.post(page_url, form_data, HTTP_X_CSRFTOKEN=csrf)
        self.assertEqual(response.status_code, 302, response.content)
        witness_url = response['Location']
        self.assertContains(proctor.get(witness_url), 'Đang chờ nhân chứng')
        witness, observer = self._witness('device-witness', self.room)
        self.assertContains(observer.get(witness_url), 'Thí sinh tự ký trên thiết bị của giám thị')
        observed = {'observed': 'yes', 'selection_digest': bundle.selection_digest}
        response = observer.post(witness_url, dict(observed, action='witness', note='Tôi thấy thí sinh tự ký'))
        self.assertEqual(response.status_code, 302, response.content)
        preview_path = reverse('exam_archive_assisted_pdf_preview', args=[self.contest.key, bundle.pk])
        with override_settings(EXAM_ARCHIVE_PDF_PYTHON='/synthetic/python'), \
                patch('examintegrity.pdf_preview.render_pdf', return_value=(b'%PDF-1.7\nSynthetic', 2)):
            self.assertEqual(observer.get(preview_path, {'digest': bundle.selection_digest}).status_code, 404)
            self.assertEqual(proctor.get(preview_path, {'digest': bundle.selection_digest}).status_code, 200)
            response = proctor.post(witness_url, dict(observed, action='finalize'), HTTP_X_CSRFTOKEN=csrf)
        self.assertEqual(response.status_code, 302, response.content)
        self.assertContains(proctor.get(witness_url), 'Đã xác nhận có hỗ trợ')
        confirmation = ExamCandidateConfirmation.objects.get(bundle=bundle)
        proof = confirmation.witness_event.assistance_witness.assistance
        self.assertEqual(confirmation.witness, witness)
        self.assertEqual(bytes(confirmation.ink.png_bytes), bytes(proof.png_bytes))
        self.assertEqual(json.loads(bytes(confirmation.ink.strokes_bytes)), strokes)
        self.assertEqual(hashlib.sha256(bytes(proof.png_bytes)).hexdigest(), confirmation.signature_sha256)
        html, ink, _, context_hash = pdf_html(
            confirmation.bundle, confirmation=confirmation, event=confirmation.pdf_job.event,
        )
        self.assertIn('Thí sinh tự ký trên thiết bị của giám thị', html)
        self.assertIn('<img class="ink"', html)
        self.assertEqual(ink, bytes(proof.png_bytes))
        self.assertEqual(context_hash, confirmation.pdf_job.event.sanitized_details['preview_context_sha256'])

    def test_assisted_finalize_challenge_cannot_be_reused_for_a_different_witnessed_request(self):
        proctor, create, data = self._assisted_attempt()
        first = self._post_json(proctor, create, data).json()['assisted_request_id']
        second = self._post_json(proctor, create, dict(data, reason='Một yêu cầu hỗ trợ khác')).json()
        second = second['assisted_request_id']
        _, observer = self._witness('other-request-witness', self.room)
        note = {'event_seen': True, 'note': 'Tôi đã chứng kiến trực tiếp'}
        first_ack, first_challenge = self._assisted_urls(first)
        second_ack, _ = self._assisted_urls(second)
        self.assertEqual(self._post_json(observer, first_ack, note).status_code, 200)
        self.assertEqual(self._post_json(observer, second_ack, note).status_code, 200)
        token = proctor.post(first_challenge).json()
        confirm_url = reverse('examintegrity:confirm_bundle', args=[self.contest.key, data['bundle_id']])
        payload = {
            'confirmation_method': 'ASSISTED', 'consent_accepted': True, 'assisted_request_id': second,
            'selection_digest': token['selection_digest'], 'challenge_token': token['challenge_token'],
        }
        response = self._post_json(proctor, confirm_url, payload, HTTP_IDEMPOTENCY_KEY='other-request-confirm')
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()['code'], 'CONFIRMATION_CHALLENGE_INVALID')
        self.assertFalse(ExamCandidateConfirmation.objects.exists())


@skipUnless(connection.vendor == 'mysql', 'requires row locks in the archive MariaDB backend')
class PdfLeaseConcurrencyTest(TransactionTestCase):
    fixtures = ['language_small.json']

    def test_two_workers_claim_one_version(self):
        SelectionMatrixTest.setUpTestData()
        fixture = SelectionMatrixTest('test_pdf_lease_recovery_creates_new_version_and_fences_expired_attempt')
        fixture.client = Client()
        candidate = Client()
        url, _, payload, headers = fixture._confirmation_attempt(candidate)
        self.assertEqual(candidate.post(url, payload, **headers).status_code, 202)
        job = ExamPdfRenderJob.objects.get()
        barrier = Barrier(2, timeout=10)

        def claim():
            close_old_connections()
            try:
                barrier.wait()
                attempt = claim_pdf_attempt(job.pk)
                return attempt.version if attempt else None
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(claim) for _ in range(2)]
            self.assertCountEqual([result.result(timeout=15) for result in results], [1, None])
        self.assertEqual(job.attempts.count(), 1)
