import json
import time
from datetime import timedelta
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import BACKEND_SESSION_KEY, login
from django.contrib.auth.models import AnonymousUser
from django.contrib.sessions.middleware import SessionMiddleware
from django.http import HttpResponse
from django.middleware.csrf import get_token
from django.test import RequestFactory, TestCase, override_settings
from django.utils import timezone
from django.views.decorators.csrf import csrf_protect

from examintegrity.confirmation_auth import ArchiveAuthError, PRIMARY_AUTH_TS, issue_confirmation_challenge, \
    record_second_factor, require_confirmation_session, require_independent_witness, verify_confirmation_challenge
from examintegrity.models import CandidateExamEnrollment, ContestExamSettings, ExamRoom, ExamSelectionBundle
from examintegrity.policy import ArchiveAction
from judge.middleware import APIMiddleware
from judge.models.tests.util import create_contest, create_contest_participation, create_user


class ConfirmationAuthTest(TestCase):
    fixtures = ['language_small.json']
    action = ArchiveAction.OWN_CONFIRM
    backend = 'django.contrib.auth.backends.ModelBackend'
    route = '/api/v1/contests/confirmation-auth/exam-archive/bundles/test/confirm'

    @classmethod
    def setUpTestData(cls):
        cls.candidate = create_user('confirmation-candidate')
        cls.other = create_user('confirmation-other')
        contest = create_contest('confirmation-auth', end_time=timezone.now() - timedelta(hours=1))
        participation = create_contest_participation(contest, cls.candidate.profile)
        room = ExamRoom.objects.create(contest=contest, room_code='A101')
        enrollment = CandidateExamEnrollment.objects.create(
            contest=contest, participation=participation, profile=cls.candidate.profile, room=room,
            exam_number='001', username_snapshot=cls.candidate.username, identity_snapshot_hash='0' * 64,
        )
        ContestExamSettings.objects.create(
            contest=contest, enabled=True, policy_version='v1', template_version='v1',
            phase=ContestExamSettings.ExamPhase.CONFIRMATION_OPEN,
        )
        cls.bundle = ExamSelectionBundle.objects.create(
            contest=contest, enrollment=enrollment, mode=ContestExamSettings.PdfMode.PER_CANDIDATE,
            bundle_version=1, status=ExamSelectionBundle.BundleStatus.FROZEN, policy_version='v1',
            template_version='v1', canonicalizer_version='v1', selection_digest='a' * 64,
        )

    def _browser_request(self, user=None):
        request = RequestFactory().post(self.route)
        SessionMiddleware(lambda request: None).process_request(request)
        request.user = AnonymousUser()
        login(request, user or self.candidate, backend=self.backend)
        return request

    def test_challenge_binds_session_login_and_frozen_digest(self):
        request = self._browser_request()
        token = issue_confirmation_challenge(request, self.action, self.bundle)
        nonce = verify_confirmation_challenge(request, self.action, self.bundle, token)
        self.assertRegex(nonce, '^[0-9a-f]{32}$')
        different_session = self._browser_request()
        with self.assertRaises(ArchiveAuthError) as error:
            verify_confirmation_challenge(different_session, self.action, self.bundle, token)
        self.assertEqual(error.exception.code, 'CONFIRMATION_CHALLENGE_INVALID')

        self.bundle.selection_digest = 'b' * 64
        with self.assertRaises(ArchiveAuthError):
            verify_confirmation_challenge(request, self.action, self.bundle, token)
        self.bundle.selection_digest = 'a' * 64
        login(request, self.candidate, backend=self.backend)
        with self.assertRaises(ArchiveAuthError):
            verify_confirmation_challenge(request, self.action, self.bundle, token)

    def test_challenge_expiration_and_generic_errors(self):
        request = self._browser_request()
        token = issue_confirmation_challenge(request, self.action, self.bundle)
        with patch('django.core.signing.time.time', return_value=time.time() + 301):
            with self.assertRaises(ArchiveAuthError) as error:
                verify_confirmation_challenge(request, self.action, self.bundle, token)
        response = error.exception.as_response('request-test-1')
        self.assertEqual(response.status_code, 409)
        body = json.loads(response.content)
        self.assertEqual(body['code'], 'CONFIRMATION_CHALLENGE_INVALID')
        self.assertEqual(body['request_id'], 'request-test-1')
        self.assertNotIn(str(self.bundle.pk), response.content.decode())
        with self.assertRaises(ArchiveAuthError):
            verify_confirmation_challenge(request, self.action, self.bundle, 'invalid')

    def test_rejects_anonymous_bearer_ip_and_impersonation(self):
        current = self._browser_request()
        request = RequestFactory().post('/archive-test/', HTTP_AUTHORIZATION='Bearer token')
        request.session, request.user = current.session, current.user
        with self.assertRaises(ArchiveAuthError):
            require_confirmation_session(request)
        current.session[BACKEND_SESSION_KEY] = 'judge.ip_auth.IPBasedAuthBackend'
        with self.assertRaises(ArchiveAuthError):
            require_confirmation_session(current)
        current.session[BACKEND_SESSION_KEY] = self.backend
        current.impersonator = self.other
        with self.assertRaises(ArchiveAuthError):
            require_confirmation_session(current)
        current.user = AnonymousUser()
        with self.assertRaises(ArchiveAuthError) as error:
            require_confirmation_session(current)
        self.assertEqual(error.exception.status_code, 401)

    @override_settings(EXAM_ARCHIVE_SESSION_MAX_AGE=60)
    def test_stale_future_and_missing_primary_login_are_denied(self):
        request = self._browser_request()
        now = int(timezone.now().timestamp())
        for bad_value in (now - 61, now + 5, None, True, 'bad'):
            with self.subTest(bad_value=bad_value):
                request.session[PRIMARY_AUTH_TS] = bad_value
                with self.assertRaises(ArchiveAuthError):
                    require_confirmation_session(request)

    def test_2fa_only_accepts_archive_verification_marker(self):
        request = self._browser_request()
        self.candidate.profile.is_totp_enabled = True
        request.session['2fa_passed'] = True
        with self.assertRaises(ArchiveAuthError):
            require_confirmation_session(request)
        record_second_factor(request)
        self.assertRegex(require_confirmation_session(request), '^[0-9a-f]{64}$')
        login(request, self.candidate, backend=self.backend)
        with self.assertRaises(ArchiveAuthError):
            require_confirmation_session(request)

    def test_witness_needs_different_actor_and_session(self):
        proctor = self._browser_request()
        another_proctor_session = self._browser_request()
        witness = self._browser_request(self.other)
        proctor_fingerprint = require_confirmation_session(proctor)
        witness_fingerprint = require_confirmation_session(witness)
        with self.assertRaises(ArchiveAuthError):
            require_independent_witness(another_proctor_session, initiator_id=proctor.user.pk,
                                        initiator_session_fingerprint=proctor_fingerprint)
        with self.assertRaises(ArchiveAuthError):
            require_independent_witness(witness, initiator_id=proctor.user.pk,
                                        initiator_session_fingerprint=witness_fingerprint)
        self.assertEqual(require_independent_witness(witness, initiator_id=proctor.user.pk,
                                                     initiator_session_fingerprint=proctor_fingerprint),
                         witness_fingerprint)

    def test_authentication_policy_composes_with_django_csrf(self):
        @csrf_protect
        def confirmation_probe(request):
            issue_confirmation_challenge(request, self.action, self.bundle)
            return HttpResponse(status=204)

        request = self._browser_request()
        csrf_token = get_token(request)
        request.COOKIES[settings.CSRF_COOKIE_NAME] = request.META['CSRF_COOKIE']
        response = confirmation_probe(request)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(json.loads(response.content)['code'], 'CSRF_FAILED')
        request.META['HTTP_X_CSRFTOKEN'] = csrf_token
        self.assertEqual(confirmation_probe(request).status_code, 204)

    def test_api_middleware_does_not_bypass_csrf_on_archive_routes(self):
        middleware = APIMiddleware(lambda request: HttpResponse(status=204))
        request = RequestFactory().post(self.route, HTTP_AUTHORIZATION='Bearer token')
        response = middleware(request)
        self.assertEqual(response.status_code, 401)
        self.assertEqual(json.loads(response.content)['code'], 'AUTHENTICATION_REQUIRED')
        self.assertFalse(getattr(request, 'csrf_processing_done', False))

        legacy_path = '/api/v1/contests/confirmation-auth/exam-archive-extra'
        legacy_request = RequestFactory().post(legacy_path, HTTP_AUTHORIZATION='Bearer token')
        self.assertEqual(middleware(legacy_request).status_code, 400)
