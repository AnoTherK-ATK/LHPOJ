from django.core import signing
from django.db.models import Q
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from examintegrity.confirmation_auth import ArchiveAuthError, _is_interactive_session
from examintegrity.models import ExamRoom
from examintegrity.policy import ArchiveAction, _active_grants, can_access
from examintegrity.print_artifacts import checked_problem_code, describe_artifact, has_integrity_hold, room_artifacts
from examintegrity.print_requests import Mode, parse_print_selection
from examintegrity.selection_audit import digest_json

PREVIEW_FIELDS = ('room_code', 'artifact_ids', 'selection_mode', 'copies_per_item', 'sort_by')
PREVIEW_AGE = 300
MAX_PREVIEW_TOKEN = 32768
_PREVIEW_SALT = 'examintegrity.print_preview.v1'


def print_session(request):
    actor = request.user
    if not actor.is_authenticated or not actor.is_active:
        raise ArchiveAuthError('AUTHENTICATION_REQUIRED')
    if not _is_interactive_session(request, actor):
        raise ArchiveAuthError('PRINT_PERMISSION_DENIED')
    return salted_hmac('examintegrity.print_session', request.session.session_key, algorithm='sha256').hexdigest()


def authorized_print_room(actor, contest_key, room_code):
    room = ExamRoom.objects.select_related('contest__exam_settings').filter(
        contest__key=contest_key, contest__exam_settings__enabled=True, room_code=room_code,
    ).first()
    if room is None or not can_access(actor, ArchiveAction.PRINT_CREATE, contest=room.contest, room=room):
        raise ArchiveAuthError('PRINT_PERMISSION_DENIED')
    return room


def resolve_print_selection(room, selection):
    problem = checked_problem_code(room, selection['problem_code'])
    ids = selection['artifact_ids']
    artifacts = list(room_artifacts(room).filter(pk__in=ids))
    if len(artifacts) != len(ids):
        raise ArchiveAuthError('PRINT_PERMISSION_DENIED')

    mode = selection['selection_mode']
    hold = has_integrity_hold(room.contest_id)
    selected, used = [], set()
    for artifact in artifacts:
        item, name = describe_artifact(artifact, room, integrity_hold=hold)
        if not item['print_eligible']:
            raise ArchiveAuthError('SIGNING_NOT_VERIFIED')
        scope = item['problem_scope']
        if ((mode == Mode.SINGLE_PROBLEM and scope != [problem]) or
                (mode == Mode.FILTER_CANDIDATES_WITH_PROBLEM and problem not in scope)):
            raise ArchiveAuthError('ARTIFACT_SCOPE_MISMATCH')
        coverage = {(artifact.bundle.enrollment_id, code) for code in scope}
        if used & coverage:
            raise ArchiveAuthError('ARTIFACT_SCOPE_OVERLAP')
        used.update(coverage)
        sort_key = (name.casefold(),) if selection['sort_by'] == 'CANDIDATE_NAME' else ()
        pin = artifact_preview_pin(artifact, item)
        selected.append(((*sort_key, item['exam_number'], item['artifact_id']), item, pin))
    selected.sort(key=lambda row: row[0])
    normalized = dict(selection, room_code=room.room_code, problem_code=problem or None,
                      artifact_ids=[item['artifact_id'] for _, item, _ in selected])
    return normalized, [item for _, item, _ in selected], digest_json([pin for _, _, pin in selected])


def artifact_preview_pin(artifact, item):
    return [str(artifact.bundle.enrollment_id), artifact.selection_digest, artifact.trust_policy_sha256,
            artifact.evidence.validation_sha256, artifact.disposition_count, item]


def _room_binding(room, actor):
    config = room.contest.exam_settings
    grants = _active_grants(actor, room.contest, timezone.now()).filter(Q(room=room) | Q(room__isnull=True))
    grant_state = [
        [str(pk), scope, role, granted.isoformat()]
        for pk, scope, role, granted in grants.order_by('pk').values_list('pk', 'scope', 'role', 'granted_at')
    ]
    return {
        'contest': room.contest_id, 'room': str(room.pk), 'phase': config.phase,
        'phase_updated_at': config.phase_updated_at.isoformat() if config.phase_updated_at else None,
        'effective_end': (config.effective_end_at or room.contest.end_time).isoformat(),
        'policy_version': config.policy_version,
        'signing_profile_id': str(config.signing_profile_id) if config.signing_profile_id else None,
        'grants': digest_json([actor.is_superuser, grant_state]),
    }


def mint_print_preview(request, room, session, **binding):
    payload = {**binding, 'actor': str(request.user.pk), 'session': session, 'scope': _room_binding(room, request.user)}
    return signing.dumps(payload, salt=_PREVIEW_SALT, compress=True)


def issue_print_preview(request, contest_key, data):
    session = print_session(request)
    selection = parse_print_selection(data)
    room = authorized_print_room(request.user, contest_key, selection['room_code'])
    normalized, items, pins = resolve_print_selection(room, selection)
    token = mint_print_preview(request, room, session, selection=normalized, pins=pins)
    return token, normalized, items


def read_print_preview(request, token, *, max_age=PREVIEW_AGE):
    session = print_session(request)
    try:
        if not isinstance(token, str) or not 1 <= len(token) <= MAX_PREVIEW_TOKEN:
            raise ValueError
        payload = signing.loads(token, salt=_PREVIEW_SALT, max_age=max_age)
    except (signing.BadSignature, ValueError):
        raise ArchiveAuthError('PREVIEW_EXPIRED') from None
    if payload['actor'] != str(request.user.pk) or not constant_time_compare(payload['session'], session):
        raise ArchiveAuthError('PRINT_PERMISSION_DENIED')
    return payload


def revalidate_preview_scope(request, contest_key, room_code, payload):
    room = authorized_print_room(request.user, contest_key, room_code)
    scope = _room_binding(room, request.user)
    if (scope['contest'], scope['room']) != (payload['scope']['contest'], payload['scope']['room']):
        raise ArchiveAuthError('PRINT_PERMISSION_DENIED')
    if payload['scope'] != scope:
        raise ArchiveAuthError('PREVIEW_EXPIRED')
    return room


def revalidate_print_preview(request, contest_key, token):
    """Recheck an issued preview under the create transaction's scope lock."""
    payload = read_print_preview(request, token)
    if payload.get('kind') is not None:
        raise ArchiveAuthError('PREVIEW_EXPIRED')
    selection = parse_print_selection(payload['selection'])
    room = revalidate_preview_scope(request, contest_key, selection['room_code'], payload)
    normalized, items, pins = resolve_print_selection(room, selection)
    if payload['selection'] != normalized or not constant_time_compare(payload['pins'], pins):
        raise ArchiveAuthError('PREVIEW_EXPIRED')
    return room, normalized, items
