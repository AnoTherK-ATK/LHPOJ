from datetime import timedelta
from time import time
from unittest.mock import patch
from uuid import uuid4

from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from examintegrity.bundle_manifest import CANONICAL_VERSION, build_manifest
from examintegrity.confirmation_auth import ArchiveAuthError
from examintegrity.models import CandidateExamEnrollment, ContestExamSettings, ExamArtifact, ExamArtifactDisposition, \
    ExamArtifactEvidence, ExamAuditEvent, ExamBundleItem, ExamCandidateConfirmation, ExamIntegrityIncident, \
    ExamPdfRenderAttempt, ExamPdfRenderJob, ExamPrintJob, ExamRoleAssignment, ExamRoom, ExamSelectionBundle, \
    ExamSigningProfile, ExamSourceSnapshot
from examintegrity.print_preview import PREVIEW_AGE, revalidate_print_preview
from examintegrity.selection_audit import digest_json, record_selection_event
from examintegrity.signing_contract import fingerprint
from judge.models import Language, Submission
from judge.models.tests.util import create_contest, create_contest_participation, create_contest_problem, \
    create_problem, create_user


class PrintPreviewFixtures:
    fixtures = ['language_small.json']

    @classmethod
    def setUpTestData(cls):
        cls.now = timezone.now() - timedelta(hours=1)
        cls.contest = create_contest('print-preview', end_time=cls.now)
        cls.config = ContestExamSettings.objects.create(
            contest=cls.contest, enabled=True, phase='EXAM_CLOSED', policy_version='v1', template_version='v1',
        )
        cls.room = ExamRoom.objects.create(contest=cls.contest, room_code='A101')
        cls.other_room = ExamRoom.objects.create(contest=cls.contest, room_code='A102')
        cls.operator = create_user('print-operator')
        cls.role = ExamRoleAssignment.objects.create(
            contest=cls.contest, actor=cls.operator, room=cls.room, scope='ROOM', role='PRINT_OPERATOR',
            granted_at=cls.now,
        )
        cls.problems = [create_contest_problem(cls.contest, create_problem(code), order=ordinal) for ordinal, code in (
            (1, 'printone'), (2, 'printtwo'),
        )]
        cls.profile = ExamSigningProfile.objects.create(
            owner_scope='SYSTEM', mode='SYSTEM_MANAGED', version=1, signer_key_ref='synthetic-fixture',
            cert_fingerprint='1' * 64, trust_policy_version='fixture-policy-v1', usable_from=cls.now,
            usable_until=cls.now + timedelta(days=1),
        )
        cls.first = cls._artifact(create_user('print-zeta'), cls.room, '001', cls.problems, 3)
        cls.second = cls._artifact(create_user('print-alpha'), cls.room, '002', cls.problems[:1], 5,
                                   mode='PER_SUBMISSION')
        cls.other = cls._artifact(create_user('print-other'), cls.other_room, '003', cls.problems, 2)

    @classmethod
    def _artifact(cls, candidate, room, exam_number, problems, pages, *, mode='PER_CANDIDATE', enrollment=None,
                  bundle_version=1, unsigned=b'%PDF-1.7 test unsigned', signed=b'%PDF-1.7 test signed'):
        if enrollment is None:
            enrollment = CandidateExamEnrollment.objects.create(
                contest=cls.contest, room=room, profile=candidate.profile, exam_number=exam_number,
                participation=create_contest_participation(cls.contest, candidate.profile),
                username_snapshot=candidate.username, identity_snapshot_hash='2' * 64,
            )
        pins, sources = {}, []
        source = b'private source fixture'
        for cp in problems:
            submission = Submission.objects.create(
                user=candidate.profile, language=Language.objects.first(), problem=cp.problem,
                contest_object=cls.contest,
            )
            snapshot = ExamSourceSnapshot.objects.create(
                submission=submission, contest=cls.contest, profile=candidate.profile, problem=cp.problem,
                received_at=cls.now, encoding='UTF-8', source_sha256=fingerprint(source),
                byte_length=len(source),
                origin_metadata_hash='3' * 64, origin_version='v1', source_bytes=source,
            )
            sources.append(snapshot)
            pins[cp.problem_id] = {
                'submission_id': submission.pk, 'source_sha256': snapshot.source_sha256,
                'source_byte_length': snapshot.byte_length,
            }
        manifest = build_manifest(
            cls.config, enrollment, mode=mode, policy='MANUAL', problems=cls.problems, pinned=pins,
            eligible_problem_ids=pins, cutoff=cls.now,
        )
        bundle = ExamSelectionBundle.objects.create(
            contest=cls.contest, enrollment=enrollment, mode=mode, bundle_version=bundle_version, status='CONFIRMED',
            canonicalizer_version=CANONICAL_VERSION, policy_version='v1', template_version='v1',
            selection_digest=digest_json(manifest), manifest=manifest,
        )
        for ordinal, snapshot in enumerate(sources, 1):
            ExamBundleItem.objects.create(bundle=bundle, ordinal=ordinal, snapshot=snapshot, problem=snapshot.problem,
                                          submission=snapshot.submission, source_sha256=snapshot.source_sha256)
        confirmation = ExamCandidateConfirmation.objects.create(
            bundle=bundle, selection_digest=bundle.selection_digest, method='CANDIDATE', candidate_user=candidate,
            signature_ref='private-ink', signature_sha256='4' * 64, consent_version='vi-v1', confirmed_at=cls.now,
            auth_proof_hash='5' * 64,
        )
        event = record_selection_event(
            contest_id=cls.contest.pk, room_id=room.pk, actor_id=candidate.pk, aggregate_type='bundle',
            aggregate_id=str(bundle.pk), event_type='CONFIRM_CANDIDATE',
            details={'confirmation_id': str(confirmation.pk)},
        )
        job = ExamPdfRenderJob.objects.create(confirmation=confirmation, event=event)
        render = ExamPdfRenderAttempt.objects.create(
            job=job, version=1, state='READY', created_at=cls.now, lease_expires_at=cls.now + timedelta(minutes=1),
            finished_at=cls.now, page_count=pages, template_sha256='6' * 64, source_context_sha256='7' * 64,
            unsigned_pdf_sha256=fingerprint(unsigned), unsigned_pdf_bytes=unsigned,
        )
        # Isolated fixture for the publisher contract. The deployed signer produces TEST_VERIFIED.
        artifact_id = uuid4()
        artifact = ExamArtifact.objects.create(
            pk=artifact_id,
            bundle=bundle, confirmation=confirmation, render_attempt=render, signing_profile=cls.profile,
            version=1, template_version='v1', template_sha256=render.template_sha256,
            canonicalizer_version=CANONICAL_VERSION, selection_digest=bundle.selection_digest, state='VERIFIED',
            final_pdf_ref=f'db:archive-signed-pdf:{artifact_id}',
            validation_report_ref=f'db:archive-verify:{artifact_id}', pdf_sha256=fingerprint(signed),
            cert_fingerprint=cls.profile.cert_fingerprint, trust_policy_sha256='8' * 64,
            page_count=pages, created_at=cls.now, finished_at=cls.now,
        )
        report = {
            'realm': 'PRODUCTION', 'outcome': 'VERIFIED', 'operation': str(artifact.pk), 'coverage': 'ENTIRE_FILE',
            'policy_sha256': artifact.trust_policy_sha256, 'policy_version': cls.profile.trust_policy_version,
            'cert_fingerprint': artifact.cert_fingerprint, 'signed_sha256': artifact.pdf_sha256,
            'unsigned_sha256': render.unsigned_pdf_sha256,
        }
        ExamArtifactEvidence.objects.create(artifact=artifact, signed_pdf_bytes=signed,
                                            signed_pdf_sha256=artifact.pdf_sha256, validation_report=report,
                                            validation_sha256=digest_json(report))
        return artifact

    def setUp(self):
        self.client.force_login(self.operator)
        self.preview_url = reverse('examintegrity:preview_print_job', args=[self.contest.key])
        self.lookup_url = reverse('examintegrity:print_artifacts', args=[self.contest.key])

    def preview(self, artifacts=None, **fields):
        payload = {
            'room_code': self.room.room_code, 'artifact_ids': [str(item.pk) for item in artifacts or (self.first,)],
            'selection_mode': 'ALL_PROBLEMS', 'copies_per_item': 1, 'sort_by': 'EXAM_NUMBER', **fields,
        }
        return self.client.post(self.preview_url, payload, content_type='application/json')


class PrintPreviewTest(PrintPreviewFixtures, TestCase):
    def test_two_immutable_items_sorted_with_actual_print_counts_and_no_mutation(self):
        event_count = ExamAuditEvent.objects.count()
        response = self.preview([self.second, self.first], copies_per_item=2)
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual(body['summary']['total_pages'], 16)
        self.assertEqual(body['summary']['pdf_count'], 2)
        self.assertEqual([item['artifact_id'] for item in body['items']], [str(self.first.pk), str(self.second.pk)])
        self.assertNotIn(b'db:archive-', response.content)
        self.assertNotIn(b'private source fixture', response.content)
        self.assertIn('no-store', response['Cache-Control'])
        _, _, pins = revalidate_print_preview(response.wsgi_request, self.contest.key, body['preview_token'])
        self.assertEqual(pins, body['items'])
        self.assertFalse(ExamPrintJob.objects.exists())
        self.assertEqual(ExamAuditEvent.objects.count(), event_count)
        response = self.preview([self.first, self.second], sort_by='CANDIDATE_NAME')
        self.assertEqual([item['exam_number'] for item in response.json()['items']], ['002', '001'])

    def test_scope_conflict_and_filter_keep_the_entire_pdf(self):
        response = self.preview(selection_mode='SINGLE_PROBLEM', problem_code='printone')
        self.assertEqual((response.status_code, response.json()['code']), (409, 'ARTIFACT_SCOPE_MISMATCH'))
        exact = self.preview([self.second], selection_mode='SINGLE_PROBLEM', problem_code='printone').json()
        self.assertTrue(exact['summary']['required_exact_artifact_scope'])
        filtered = self.preview(selection_mode='FILTER_CANDIDATES_WITH_PROBLEM', problem_code='printtwo').json()
        self.assertTrue(filtered['summary']['full_bundle_warning'])
        self.assertEqual(filtered['items'][0]['problem_scope'], ['printone', 'printtwo'])
        self.assertEqual(filtered['items'][0]['pdf_sha256'], self.first.pdf_sha256)
        response = self.preview([self.first, self.second], selection_mode='FILTER_CANDIDATES_WITH_PROBLEM',
                                problem_code='printtwo')
        self.assertEqual((response.status_code, response.json()['code']), (409, 'ARTIFACT_SCOPE_MISMATCH'))

    def test_cross_room_and_unknown_ids_are_indistinguishable(self):
        for alien in (self.other.pk, uuid4()):
            response = self.preview(artifact_ids=[str(self.first.pk), str(alien)])
            self.assertEqual((response.status_code, response.json()['code']), (403, 'PRINT_PERMISSION_DENIED'))
        response = self.client.get(self.lookup_url, {'room_code': self.other_room.room_code})
        self.assertEqual(response.status_code, 403)
        for fields in ({'copies_per_item': True}, {'artifact_ids': [str(self.first.pk)] * 2}, {'wrong': 'field'}):
            self.assertEqual(self.preview(**fields).status_code, 422)
        self.assertEqual(self.preview(artifact_ids=[str(uuid4()) for _ in range(500)]).status_code, 403)

    def test_same_room_code_in_another_contest_cannot_resolve_the_artifact(self):
        contest = create_contest('print-other-contest', end_time=self.now)
        room = ExamRoom.objects.create(contest=contest, room_code=self.room.room_code)
        ContestExamSettings.objects.create(contest=contest, enabled=True, phase='EXAM_CLOSED',
                                           policy_version='v1', template_version='v1')
        ExamRoleAssignment.objects.create(contest=contest, actor=self.operator, room=room, scope='ROOM',
                                          role='PRINT_OPERATOR', granted_at=self.now)
        self.preview_url = reverse('examintegrity:preview_print_job', args=[contest.key])
        result = self.preview()
        self.assertEqual((result.status_code, result.json()['code']), (403, 'PRINT_PERMISSION_DENIED'))

    def test_overlapping_problem_coverage_from_two_versions_is_rejected(self):
        clone = ExamArtifact.objects.get(pk=self.first.pk)
        evidence = clone.evidence
        clone.pk = uuid4()
        clone.version += 1
        clone.final_pdf_ref = f'db:archive-signed-pdf:{clone.pk}'
        clone.validation_report_ref = f'db:archive-verify:{clone.pk}'
        clone.save(force_insert=True)
        report = dict(evidence.validation_report, operation=str(clone.pk))
        ExamArtifactEvidence.objects.create(artifact=clone, signed_pdf_bytes=evidence.signed_pdf_bytes,
                                            signed_pdf_sha256=clone.pdf_sha256, validation_report=report,
                                            validation_sha256=digest_json(report))
        response = self.preview([self.first, clone])
        self.assertEqual((response.status_code, response.json()['code']), (409, 'ARTIFACT_SCOPE_OVERLAP'))

    def test_phase_permission_csrf_and_token_session_expiry(self):
        response = self.preview()
        token = response.json()['preview_token']
        another = Client()
        another.force_login(self.operator)
        request = another.get(self.lookup_url, {'room_code': self.room.room_code}).wsgi_request
        with self.assertRaisesMessage(ArchiveAuthError, 'Print preparation is not permitted'):
            revalidate_print_preview(request, self.contest.key, token)
        with patch('django.core.signing.time.time', return_value=time() + PREVIEW_AGE + 10):
            with self.assertRaisesMessage(ArchiveAuthError, 'expired'):
                revalidate_print_preview(response.wsgi_request, self.contest.key, token)
        ContestExamSettings.objects.filter(pk=self.config.pk).update(phase='ARCHIVED')
        with self.assertRaisesMessage(ArchiveAuthError, 'out of date'):
            revalidate_print_preview(response.wsgi_request, self.contest.key, token)
        ContestExamSettings.objects.filter(pk=self.config.pk).update(phase='HOLD')
        self.assertEqual(self.preview().status_code, 403)
        ContestExamSettings.objects.filter(pk=self.config.pk).update(phase='EXAM_CLOSED')
        ExamRoleAssignment.objects.filter(pk=self.role.pk).update(revoked_at=timezone.now())
        self.assertEqual(self.preview().status_code, 403)
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.operator)
        self.assertEqual(csrf.post(self.preview_url, {}, content_type='application/json').json()['code'], 'CSRF_FAILED')

    def test_preview_token_is_invalidated_by_signer_rotation(self):
        response = self.preview()
        token = response.json()['preview_token']
        ContestExamSettings.objects.filter(pk=self.config.pk).update(signing_profile=self.profile)
        with self.assertRaisesMessage(ArchiveAuthError, 'out of date'):
            revalidate_print_preview(response.wsgi_request, self.contest.key, token)

    def test_preview_token_stays_stale_after_room_permission_is_regranted(self):
        response = self.preview()
        token = response.json()['preview_token']
        ExamRoleAssignment.objects.filter(pk=self.role.pk).update(revoked_at=timezone.now())
        ExamRoleAssignment.objects.create(contest=self.contest, actor=self.operator, room=self.room, scope='ROOM',
                                          role='PRINT_OPERATOR', granted_at=timezone.now())
        self.assertEqual(self.preview().status_code, 200)
        with self.assertRaisesMessage(ArchiveAuthError, 'out of date'):
            revalidate_print_preview(response.wsgi_request, self.contest.key, token)

    def test_anonymous_and_authorization_header_cannot_use_browser_preview(self):
        query = {'room_code': self.room.room_code}
        self.assertEqual(Client().get(self.lookup_url, query).status_code, 401)
        bearer = self.client.get(self.lookup_url, query, HTTP_AUTHORIZATION='Bearer fixture')
        self.assertEqual((bearer.status_code, bearer.json()['code']), (401, 'AUTHENTICATION_REQUIRED'))

    def test_disposition_release_targets_one_hold_and_cannot_cancel_revocation(self):
        def disposition(kind, *, timestamp=None, **fields):
            return ExamArtifactDisposition.objects.create(artifact=self.first, kind=kind, actor=self.operator,
                                                          timestamp=timestamp or timezone.now(), reason='fixture',
                                                          **fields)

        before = self.preview()
        hold = disposition('HOLD')
        later = disposition('HOLD')
        disposition('RELEASE', related_hold=hold)
        disposition('RELEASE', related_hold=later, timestamp=timezone.now() + timedelta(hours=1))
        self.assertEqual(self.preview().json()['code'], 'SIGNING_NOT_VERIFIED')
        disposition('RELEASE', related_hold=later)
        self.assertEqual(self.preview().status_code, 200)
        with self.assertRaisesMessage(ArchiveAuthError, 'out of date'):
            revalidate_print_preview(before.wsgi_request, self.contest.key, before.json()['preview_token'])
        disposition('REVOKE')
        disposition('RELEASE', related_hold=later)
        self.assertEqual(self.preview().status_code, 409)
        listed = self.client.get(self.lookup_url, {'room_code': self.room.room_code, 'eligibility': 'all'}).json()
        first = next(item for item in listed['results'] if item['artifact_id'] == str(self.first.pk))
        self.assertEqual(first['disposition'], 'REVOKED')

    def test_unverified_and_integrity_held_artifacts_are_excluded(self):
        ExamArtifact.objects.filter(pk=self.first.pk).update(state='TEST_VERIFIED')
        self.assertEqual(self.preview().json()['code'], 'SIGNING_NOT_VERIFIED')
        listed = self.client.get(self.lookup_url, {'room_code': self.room.room_code, 'eligibility': 'all'}).json()
        self.assertEqual([item['artifact_id'] for item in listed['results']], [str(self.second.pk)])
        ExamArtifactEvidence.objects.filter(artifact=self.second).update(validation_sha256='0' * 64)
        self.assertEqual(self.preview([self.second]).status_code, 409)
        ExamIntegrityIncident.objects.create(contest=self.contest, fingerprint='9' * 64, target_kind='archive',
                                             code='SYNTHETIC', detected_at=timezone.now())
        listed = self.client.get(self.lookup_url, {'room_code': self.room.room_code}).json()
        self.assertEqual(listed, {'results': [], 'next': None})

    def test_mismatched_pdf_locator_cannot_pass_verification_metadata_check(self):
        ExamArtifact.objects.filter(pk=self.first.pk).update(final_pdf_ref=self.second.final_pdf_ref)
        response = self.preview()
        self.assertEqual((response.status_code, response.json()['code']), (409, 'SIGNING_NOT_VERIFIED'))

    def test_seal_cursor_is_bound_to_room_and_filters(self):
        query = {'room_code': self.room.room_code, 'problem_code': 'printone'}
        with patch('examintegrity.print_views.PAGE_SIZE', 1):
            first = self.client.get(self.lookup_url, query).json()
            second = self.client.get(self.lookup_url, dict(query, cursor=first['next'])).json()
            self.assertIsNone(second['next'])
            self.assertEqual({first['results'][0]['artifact_id'], second['results'][0]['artifact_id']},
                             {str(self.first.pk), str(self.second.pk)})
            wrong = self.client.get(self.lookup_url, dict(query, problem_code='printtwo', cursor=first['next']))
            self.assertEqual(wrong.json()['code'], 'INVALID_CURSOR')
