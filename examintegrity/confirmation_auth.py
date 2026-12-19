import re
import secrets
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import BACKEND_SESSION_KEY, HASH_SESSION_KEY, SESSION_KEY
from django.core import signing
from django.http import JsonResponse
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from examintegrity.models import ExamSelectionBundle
from examintegrity.policy import ArchiveAction, can_access

PRIMARY_AUTH_TS = 'exam_archive_authenticated_at'
PRIMARY_AUTH_NONCE = 'exam_archive_login_nonce'
SECOND_FACTOR_VERIFIED = 'exam_archive_second_factor_verified'
CHALLENGE_SALT = 'examintegrity.confirmation_challenge.v1'
CANDIDATE_CONSENT_VERSION = 'vi-v1'
ASSISTED_CONSENT_VERSION = 'assisted-vi-v1'
_CONFIRMATION_ACTIONS = {ArchiveAction.OWN_CONFIRM, ArchiveAction.ASSIST_INITIATE, ArchiveAction.ASSIST_WITNESS}
_ARCHIVE_PATH = re.compile(r'^/(?:api/v1/contests|contest)/[^/]+/exam-archive(?:/|$)')
_AUTH_ERRORS = {
    'AUTHENTICATION_REQUIRED': (401, 'Authentication required.'),
    'ARCHIVE_PERMISSION_DENIED': (403, 'Archive permission denied.'),
    'CONFIRMATION_SESSION_REQUIRED': (403, 'Sign in again to obtain a fresh confirmation session.'),
    'CONFIRMATION_CHALLENGE_INVALID': (409, 'The confirmation challenge is invalid or has expired.'),
    'CONFIRMATION_ALREADY_RECORDED': (409, 'This bundle already has a confirmation.'),
    'ASSISTED_WITNESS_PENDING': (409, 'Independent witness acknowledgement is required.'),
    'ASSISTED_WITNESS_RECORDED': (409, 'An independent witness already acknowledged this request.'),
    'CSRF_FAILED': (403, 'The CSRF check failed.'),
    'INVALID_CURSOR': (400, 'The pagination cursor is invalid.'),
    'NOT_FOUND': (404, 'The archive resource could not be found.'),
    'SELECTION_STALE': (412, 'The selection has changed.'),
    'SELECTION_FROZEN': (409, 'This selection is frozen. Create a successor bundle to change it.'),
    'IDEMPOTENCY_CONFLICT': (409, 'The idempotency key was already used for a different request.'),
    'RECOMMENDATION_CHANGED': (409, 'The recommended submission has changed.'),
    'INVALID_SELECTION': (422, 'The requested selection is invalid.'),
    'EXAM_NOT_CLOSED': (409, 'The exam is not closed.'),
    'CONFIRMATION_NOT_OPEN': (409, 'The candidate confirmation window is not open.'),
    'BUNDLE_SUPERSEDED': (409, 'The bundle already has a successor.'),
    'PDF_PREVIEW_REQUIRED': (409, 'Open the PDF preview before confirming this bundle.'),
    'PDF_PREVIEW_UNAVAILABLE': (503, 'The PDF preview is temporarily unavailable.'),
    'PDF_PREVIEW_CONTENT_LIMIT': (422, 'The PDF preview cannot represent this source. Contact an exam proctor.'),
    'PRINT_PERMISSION_DENIED': (403, 'Print preparation is not permitted for this selection.'),
    'ARTIFACT_SCOPE_MISMATCH': (409, 'A selected PDF does not match the requested problem scope.'),
    'ARTIFACT_SCOPE_OVERLAP': (409, 'The selected PDFs repeat a problem for the same candidate.'),
    'ARTIFACT_INTEGRITY_FAILED': (409, 'A selected PDF has inconsistent evidence.'),
    'SIGNING_NOT_VERIFIED': (409, 'A selected PDF is not eligible for printing.'),
    'PREVIEW_EXPIRED': (409, 'The print preview is invalid, expired, or out of date.'),
    'PRINT_JOB_NOT_READY': (409, 'The print job is unavailable for handoff.'),
    'PRINT_JOB_CANNOT_CANCEL': (409, 'The print job can no longer be cancelled.'),
    'PRINT_PACKAGE_UNAVAILABLE': (503, 'The print package is temporarily unavailable.'),
}


def is_archive_path(path_info):
    return bool(_ARCHIVE_PATH.match(path_info))


class ArchiveAuthError(Exception):
    def __init__(self, code):
        self.code = code
        self.status_code, self.message = _AUTH_ERRORS[code]
        super().__init__(self.message)

    def as_response(self, request_id=None):
        return JsonResponse({
            'code': self.code,
            'message': self.message,
            'request_id': request_id or uuid4().hex,
        }, status=self.status_code)


def _is_interactive_session(request, user):
    session = getattr(request, 'session', None)
    if not user or not user.is_authenticated or not user.is_active or session is None:
        return False
    backend = session.get(BACKEND_SESSION_KEY)
    return bool(
        session.session_key and session.get(HASH_SESSION_KEY) and backend and
        backend != 'judge.ip_auth.IPBasedAuthBackend' and str(session.get(SESSION_KEY)) == str(user.pk) and
        not request.headers.get('Authorization') and not getattr(user, 'is_impersonate', False) and
        not getattr(request, 'impersonator', None),
    )


def record_primary_auth(sender, request, user, **kwargs):
    session = getattr(request, 'session', None)
    if session is None:
        return
    for key in (PRIMARY_AUTH_TS, PRIMARY_AUTH_NONCE, SECOND_FACTOR_VERIFIED):
        session.pop(key, None)
    if _is_interactive_session(request, user):
        session[PRIMARY_AUTH_TS] = int(timezone.now().timestamp())
        session[PRIMARY_AUTH_NONCE] = secrets.token_urlsafe(32)


def record_second_factor(request):
    # The site's generic 2fa_passed flag is also used by its API-token middleware.
    if _is_interactive_session(request, request.user) and request.session.get(PRIMARY_AUTH_NONCE):
        request.session[SECOND_FACTOR_VERIFIED] = True


def require_confirmation_session(request):
    user = getattr(request, 'user', None)
    if not user or not user.is_authenticated or not user.is_active:
        raise ArchiveAuthError('AUTHENTICATION_REQUIRED')
    if not _is_interactive_session(request, user):
        raise ArchiveAuthError('CONFIRMATION_SESSION_REQUIRED')

    session = request.session
    authenticated_at = session.get(PRIMARY_AUTH_TS)
    auth_nonce = session.get(PRIMARY_AUTH_NONCE)
    max_age = getattr(settings, 'EXAM_ARCHIVE_SESSION_MAX_AGE', 900)
    now = int(timezone.now().timestamp())
    if (not isinstance(authenticated_at, int) or isinstance(authenticated_at, bool) or
            not isinstance(auth_nonce, str) or not auth_nonce or
            not 0 <= now - authenticated_at <= max_age):
        raise ArchiveAuthError('CONFIRMATION_SESSION_REQUIRED')

    profile = getattr(user, 'profile', None)
    if profile is None:
        raise ArchiveAuthError('CONFIRMATION_SESSION_REQUIRED')
    needs_factor = (
        profile.is_totp_enabled or profile.is_webauthn_enabled or getattr(settings, 'EXAM_ARCHIVE_REQUIRE_2FA', False)
    )
    if needs_factor and session.get(SECOND_FACTOR_VERIFIED) is not True:
        raise ArchiveAuthError('CONFIRMATION_SESSION_REQUIRED')

    return salted_hmac('examintegrity.session', session.session_key, algorithm='sha256').hexdigest()


def _challenge_binding(request, action, bundle, assisted_request_id):
    session_fingerprint = require_confirmation_session(request)
    try:
        action = ArchiveAction(action)
    except (ValueError, TypeError):
        raise ArchiveAuthError('ARCHIVE_PERMISSION_DENIED') from None
    if action not in _CONFIRMATION_ACTIONS or not can_access(
        request.user, action, contest=bundle.contest, enrollment=bundle.enrollment,
    ):
        raise ArchiveAuthError('ARCHIVE_PERMISSION_DENIED')
    digest = bundle.selection_digest
    if (bundle.status != ExamSelectionBundle.BundleStatus.FROZEN or not re.fullmatch('[0-9a-f]{64}', digest) or
            ExamSelectionBundle.objects.filter(supersedes_bundle=bundle).exists()):
        raise ArchiveAuthError('CONFIRMATION_CHALLENGE_INVALID')

    login_fingerprint = salted_hmac(
        'examintegrity.login', request.session[PRIMARY_AUTH_NONCE], algorithm='sha256',
    ).hexdigest()
    binding = {
        'actor': str(request.user.pk),
        'session': session_fingerprint,
        'login': login_fingerprint,
        'action': action.value,
        'bundle': str(bundle.pk),
        'selection_digest': digest,
        'template_version': bundle.template_version,
    }
    if action == ArchiveAction.OWN_CONFIRM:
        binding['consent_text_version'] = CANDIDATE_CONSENT_VERSION
    if assisted_request_id is not None:
        binding['assisted_request'] = str(assisted_request_id)
        binding['consent_text_version'] = ASSISTED_CONSENT_VERSION
    return binding


def confirmation_challenge_max_age():
    return getattr(settings, 'EXAM_ARCHIVE_CHALLENGE_MAX_AGE', 300)


def issue_confirmation_challenge(request, action, bundle, *, assisted_request_id=None, pdf_context=None):
    binding = _challenge_binding(request, action, bundle, assisted_request_id)
    if pdf_context is not None:
        binding['pdf_context_sha256'] = pdf_context
    return signing.dumps(dict(binding, nonce=secrets.token_hex(16)), salt=CHALLENGE_SALT)


def verify_confirmation_challenge(request, action, bundle, token, *, assisted_request_id=None, pdf_context=None):
    """Return the nonce for consumption in the caller's confirmation transaction."""
    binding = _challenge_binding(request, action, bundle, assisted_request_id)
    if pdf_context is not None:
        binding['pdf_context_sha256'] = pdf_context
    if not isinstance(token, str) or len(token) > 4096:
        raise ArchiveAuthError('CONFIRMATION_CHALLENGE_INVALID')
    max_age = confirmation_challenge_max_age()
    try:
        data = signing.loads(token, salt=CHALLENGE_SALT, max_age=max_age)
    except (signing.BadSignature, ValueError):
        raise ArchiveAuthError('CONFIRMATION_CHALLENGE_INVALID') from None
    if not isinstance(data, dict):
        raise ArchiveAuthError('CONFIRMATION_CHALLENGE_INVALID')
    nonce = data.pop('nonce', None)
    if data != binding or not isinstance(nonce, str) or not re.fullmatch('[0-9a-f]{32}', nonce):
        raise ArchiveAuthError('CONFIRMATION_CHALLENGE_INVALID')
    return nonce


def require_independent_witness(request, *, initiator_id, initiator_session_fingerprint):
    witness_fingerprint = require_confirmation_session(request)
    same_actor = str(request.user.pk) == str(initiator_id)
    if (initiator_id is None or not initiator_session_fingerprint or same_actor or
            constant_time_compare(witness_fingerprint, initiator_session_fingerprint)):
        raise ArchiveAuthError('ARCHIVE_PERMISSION_DENIED')
    return witness_fingerprint
