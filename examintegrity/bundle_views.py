from uuid import UUID

from django.conf import settings
from django.core import signing
from django.http import JsonResponse
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from examintegrity.bundle_manifest import CANONICAL_VERSION
from examintegrity.bundles import bundle_response, create_bundle, supersede_bundle
from examintegrity.confirmation_auth import ArchiveAuthError, require_confirmation_session
from examintegrity.models import ContestExamSettings, ExamSelection, ExamSelectionBundle
from examintegrity.selection_requests import idempotency_key, is_submission_id, json_payload
from examintegrity.selection_views import _selection_scope


def _id_list(value):
    if (not isinstance(value, list) or not value or not all(is_submission_id(item) for item in value) or
            len(value) != len(set(value))):
        raise ArchiveAuthError('INVALID_SELECTION')
    return sorted(value)


def _bundles(config, roster):
    return ExamSelectionBundle.objects.filter(
        contest_id=config.contest_id, enrollment__in=roster, canonicalizer_version=CANONICAL_VERSION,
    ).select_related('enrollment')


def _bundle_metadata(request, bundle):
    data = bundle_response(bundle)
    if bundle.enrollment.profile_id == getattr(getattr(request.user, 'profile', None), 'pk', None):
        data['review_url'] = reverse('exam_archive_candidate_review', args=[data['contest_key'], bundle.pk])
    return data


def _list_bundles(request, config, roster):
    bundles = _bundles(config, roster)
    filters = [request.GET.get(key, '') for key in ('candidate_id', 'room_code', 'status')]
    candidate, room, status = filters
    if candidate:
        if (len(candidate) > 10 or not candidate.isascii() or not candidate.isdecimal() or
                not is_submission_id(int(candidate))):
            raise ArchiveAuthError('INVALID_SELECTION')
        bundles = bundles.filter(enrollment__profile_id=int(candidate))
    if room:
        bundles = bundles.filter(enrollment__room__room_code=room)
    if status:
        bundles = bundles.filter(status=status)
    salt = 'examintegrity.bundle_list.v1'
    scope = [config.contest_id, str(request.user.pk), *filters]
    token = request.GET.get('cursor')
    if token is not None:
        try:
            if len(token) > 4096:
                raise ValueError
            data = signing.loads(token, salt=salt)
            if data['scope'] != scope:
                raise ValueError
            bundles = bundles.filter(pk__gt=UUID(data['pk']))
        except (signing.BadSignature, KeyError, TypeError, AttributeError, ValueError):
            raise ArchiveAuthError('INVALID_CURSOR') from None
    rows = list(bundles.order_by('pk')[:41])
    next_token = signing.dumps({'scope': scope, 'pk': str(rows[39].pk)}, salt=salt) if len(rows) == 41 else None
    return JsonResponse({'results': [_bundle_metadata(request, bundle) for bundle in rows[:40]], 'next': next_token})


@never_cache
@require_http_methods(['GET', 'POST'])
def selection_bundles(request, contest_key):
    try:
        config, roster = _selection_scope(request, contest_key, bundle_metadata=True)
        if request.method == 'GET':
            return _list_bundles(request, config, roster)
        data = json_payload(
            request, required=('mode', 'candidate_id', 'selection_policy'), optional=('submission_ids',),
        )
        mode, policy, candidate = data['mode'], data['selection_policy'], data['candidate_id']
        if (mode not in ContestExamSettings.PdfMode.values or policy not in ExamSelection.Policy.values or
                not is_submission_id(candidate)):
            raise ArchiveAuthError('INVALID_SELECTION')
        enrollment = roster.filter(profile_id=candidate).first()
        if enrollment is None:
            raise ArchiveAuthError('NOT_FOUND')
        if (policy == ExamSelection.Policy.MANUAL) != ('submission_ids' in data):
            raise ArchiveAuthError('INVALID_SELECTION')
        ids = _id_list(data['submission_ids']) if 'submission_ids' in data else None
        bundle = create_bundle(request.user, config, enrollment, mode=mode, policy=policy, submission_ids=ids)
    except ArchiveAuthError as error:
        return error.as_response()
    return JsonResponse(_bundle_metadata(request, bundle), status=201)


@never_cache
@require_GET
def selection_bundle_detail(request, contest_key, bundle_id):
    try:
        config, roster = _selection_scope(request, contest_key, bundle_metadata=True)
        bundle = _bundles(config, roster).filter(pk=bundle_id).first()
        if bundle is None:
            raise ArchiveAuthError('NOT_FOUND')
    except ArchiveAuthError as error:
        return error.as_response()
    return JsonResponse(_bundle_metadata(request, bundle))


@never_cache
@require_POST
def supersede_selection_bundle(request, contest_key, bundle_id):
    try:
        config, roster = _selection_scope(request, contest_key, bundle_metadata=True)
        bundle = _bundles(config, roster).filter(pk=bundle_id).first()
        if bundle is None:
            raise ArchiveAuthError('NOT_FOUND')
        data = json_payload(request, required=('reason',), optional=('proposed_submission_ids',))
        reason = data['reason']
        if not isinstance(reason, str) or not 5 <= len(reason.strip()) <= len(reason) <= 1000:
            raise ArchiveAuthError('INVALID_SELECTION')
        if getattr(settings, 'EXAM_ARCHIVE_REQUIRE_2FA', False):
            require_confirmation_session(request)
        proposed = _id_list(data['proposed_submission_ids']) if 'proposed_submission_ids' in data else None
        response = supersede_bundle(
            request.user, config, bundle.enrollment, bundle.pk, key=idempotency_key(request),
            reason=reason, proposed_ids=proposed,
        )
    except ArchiveAuthError as error:
        return error.as_response()
    return JsonResponse(response, status=201)
