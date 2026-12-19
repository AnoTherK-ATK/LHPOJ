from enum import Enum

from django.db.models import F, Q
from django.utils import timezone

from examintegrity.models import CandidateExamEnrollment, ContestExamSettings, ExamRoleAssignment

_CONTEST_SELECTION_ROLES = {'ORGANIZER', 'AUDITOR', 'SELECTOR'}
_ROOM_SELECTION_ROLES = _CONTEST_SELECTION_ROLES | {'PROCTOR', 'WITNESS', 'PRINT_OPERATOR'}
_BUNDLE_MANAGEMENT_ROLES = {'ORGANIZER', 'SELECTOR'}


class ArchiveAction(str, Enum):
    OWN_REVIEW = 'archive.own.review'
    OWN_CONFIRM = 'archive.own.confirm'
    OWN_ARTIFACT_DOWNLOAD = 'archive.own.artifact.download'
    SELECTION_VIEW = 'archive.selection.view'
    SELECTION_MANAGE = 'archive.selection.manage'
    ASSIST_INITIATE = 'archive.assistance.initiate'
    ASSIST_WITNESS = 'archive.assistance.witness'
    PRINT_CREATE = 'archive.print.create'
    PRINT_DOWNLOAD = 'archive.print.download'
    AUDIT_READ = 'archive.audit.read'
    MANAGE_POLICY = 'archive.policy.manage'


def _active_grants(actor, contest, now):
    return ExamRoleAssignment.objects.filter(actor=actor, contest=contest, granted_at__lte=now, revoked_at__isnull=True)


def _granted_roles(actor, contest, room, now):
    scope = Q(scope=ExamRoleAssignment.RoleScope.CONTEST, room__isnull=True)
    if room is not None:
        scope |= Q(scope=ExamRoleAssignment.RoleScope.ROOM, room=room)
    grants = _active_grants(actor, contest, now).filter(scope).values_list('scope', 'role')
    contest_roles, room_roles = set(), set()
    for grant_scope, role in grants:
        (contest_roles if grant_scope == ExamRoleAssignment.RoleScope.CONTEST else room_roles).add(role)
    return contest_roles, room_roles


def can_view_print_jobs(actor, room):
    return (can_access(actor, ArchiveAction.PRINT_DOWNLOAD, contest=room.contest, room=room) or
            can_access(actor, ArchiveAction.AUDIT_READ, contest=room.contest, room=room))


def selection_enrollments(actor, contest, *, bundle_metadata=False):
    """Return the live roster in the actor's selection scope for an enabled contest."""
    roster = CandidateExamEnrollment.objects.filter(
        contest=contest, participation__contest=contest, participation__virtual=0,
        participation__user_id=F('profile_id'), room__contest=contest,
    )
    if not actor.is_authenticated or not actor.is_active:
        return None
    if actor.is_superuser:
        return roster
    grants = _active_grants(actor, contest, timezone.now())
    if grants.filter(scope=ExamRoleAssignment.RoleScope.CONTEST, room__isnull=True,
                     role__in=_CONTEST_SELECTION_ROLES).exists():
        return roster
    room_roles = _CONTEST_SELECTION_ROLES if bundle_metadata else _ROOM_SELECTION_ROLES
    rooms = list(grants.filter(scope=ExamRoleAssignment.RoleScope.ROOM, room__contest=contest,
                               role__in=room_roles).values_list('room_id', flat=True))
    own = Q(profile__user=actor)
    if not rooms and not roster.filter(own).exists():
        return None
    return roster.filter(own | Q(room_id__in=rooms))


def bundle_management_rooms(actor, contest):
    """Return room IDs where an operator may manage bundles, or None for the entire contest."""
    if not actor.is_authenticated or not actor.is_active or getattr(actor, 'is_impersonate', False):
        return set()
    if actor.is_superuser:
        return None
    grants = _active_grants(actor, contest, timezone.now()).filter(role__in=_BUNDLE_MANAGEMENT_ROLES)
    if grants.filter(scope=ExamRoleAssignment.RoleScope.CONTEST, room__isnull=True).exists():
        return None
    return set(grants.filter(scope=ExamRoleAssignment.RoleScope.ROOM, room__contest=contest)
               .values_list('room_id', flat=True))


def can_access(actor, action, *, contest, room=None, enrollment=None, audit_event=None):
    """Check a single archive scope. Pass persisted objects, never unverified request IDs."""
    if not actor or not actor.is_authenticated or not actor.is_active:
        return False
    try:
        action = ArchiveAction(action)
    except (ValueError, TypeError):
        return False

    if room is not None and room.contest_id != contest.pk:
        return False
    if audit_event is not None:
        if action != ArchiveAction.AUDIT_READ or audit_event.contest_id != contest.pk:
            return False
        if room is not None and room.pk != audit_event.room_id:
            return False
        room = audit_event.room
        if room is not None and room.contest_id != contest.pk:
            return False

    own = False
    if enrollment is not None:
        participation = enrollment.participation
        if (enrollment.contest_id != contest.pk or participation.contest_id != contest.pk or
                participation.user_id != enrollment.profile_id or not participation.live or
                enrollment.room.contest_id != contest.pk or (room is not None and room.pk != enrollment.room_id)):
            return False
        if audit_event is not None and audit_event.room_id != enrollment.room_id:
            return False
        room = enrollment.room
        own = enrollment.profile.user_id == actor.pk

    now = timezone.now()
    contest_roles, room_roles = _granted_roles(actor, contest, room, now)
    roles = contest_roles | room_roles
    organizer = actor.is_superuser or 'ORGANIZER' in roles
    auditor = actor.is_superuser or 'AUDITOR' in roles
    impersonated = getattr(actor, 'is_impersonate', False)

    if action == ArchiveAction.MANAGE_POLICY:
        return not impersonated and room is None and (actor.is_superuser or 'ORGANIZER' in contest_roles)

    config = ContestExamSettings.objects.filter(contest=contest, enabled=True).first()
    if config is None:
        return False

    phase = ContestExamSettings.ExamPhase
    ended = now >= (config.effective_end_at or contest.end_time)
    confirmation_open = ended and config.phase == phase.CONFIRMATION_OPEN
    closed = ended and config.phase in (phase.EXAM_CLOSED, phase.CONFIRMATION_OPEN, phase.ARCHIVED)

    if action == ArchiveAction.OWN_REVIEW:
        return enrollment is not None and (own or organizer or auditor)
    if action == ArchiveAction.OWN_CONFIRM:
        return own and confirmation_open and not impersonated
    if action == ArchiveAction.OWN_ARTIFACT_DOWNLOAD:
        return own and closed and not impersonated
    if action == ArchiveAction.SELECTION_VIEW:
        return own or actor.is_superuser or bool(
            contest_roles & _CONTEST_SELECTION_ROLES or room_roles & _ROOM_SELECTION_ROLES,
        )
    if action == ArchiveAction.SELECTION_MANAGE:
        return not impersonated and (organizer or 'SELECTOR' in roles or (own and config.candidate_can_choose))

    if action in (ArchiveAction.ASSIST_INITIATE, ArchiveAction.ASSIST_WITNESS):
        role = 'PROCTOR' if action == ArchiveAction.ASSIST_INITIATE else 'WITNESS'
        return (enrollment is not None and not own and not impersonated and confirmation_open and role in room_roles)

    if action in (ArchiveAction.PRINT_CREATE, ArchiveAction.PRINT_DOWNLOAD):
        if room is None or not closed or impersonated:
            return False
        if organizer or 'PRINT_OPERATOR' in room_roles:
            return True
        return action == ArchiveAction.PRINT_DOWNLOAD and (
            'PROCTOR' in room_roles or ('AUDITOR' in roles and 'AUDITOR_DOWNLOAD' in roles)
        )

    if action == ArchiveAction.AUDIT_READ:
        own_event = audit_event is not None and audit_event.actor_id == actor.pk and not impersonated
        return organizer or auditor or own_event
    return False
