import hashlib

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from examintegrity.confirmation_auth import ArchiveAuthError
from examintegrity.models import CandidateExamEnrollment, ContestExamSettings, ExamScoreRevision, \
    ExamSelection, ExamSelectionBundle, ExamSelectionReplay
from examintegrity.policy import ArchiveAction, can_access
from examintegrity.selection_audit import digest_json, record_selection_event
from examintegrity.selection_queries import eligible_snapshots, matrix_recommendations, serialize_revision


def lock_selection_scope(actor, config, enrollment):
    # Acquire locks consistently before claiming an actor-wide key or editing a candidate's selection.
    actor = get_user_model().objects.select_for_update().filter(pk=actor.pk, is_active=True).first()
    if actor is None:
        raise ArchiveAuthError('AUTHENTICATION_REQUIRED')
    enrollment = CandidateExamEnrollment.objects.select_for_update().filter(
        pk=enrollment.pk, contest_id=config.contest_id,
    ).first()
    config = ContestExamSettings.objects.select_related('contest').filter(pk=config.pk, enabled=True).first()
    if enrollment is None or config is None:
        raise ArchiveAuthError('NOT_FOUND')
    # The request actor retains impersonation flags which are not present on a reloaded User instance.
    return config, enrollment


def selection_replay(actor, config, key, payload):
    fields = {
        'actor': actor, 'contest_id': config.contest_id, 'key_digest': hashlib.sha256(key.encode('ascii')).hexdigest(),
    }
    fingerprint = digest_json(payload)
    replay = ExamSelectionReplay.objects.filter(**fields).first()
    if replay is not None and replay.fingerprint != fingerprint:
        raise ArchiveAuthError('IDEMPOTENCY_CONFLICT')
    return dict(fields, fingerprint=fingerprint), replay.response if replay is not None else None


def snapshot_score(snapshot):
    revision_data = serialize_revision(snapshot)
    score = revision_data['score_snapshot'] or ''
    revision = None
    if revision_data['score_revision'] is not None:
        revision = ExamScoreRevision.objects.filter(
            snapshot=snapshot, revision=revision_data['score_revision'],
            score_scope=ExamScoreRevision.ScoreScope.CONTEST, points=float(score),
        ).first()
    return score, revision


def selection_is_frozen(config, enrollment, contest_problem):
    return ExamSelectionBundle.objects.filter(
        contest_id=config.contest_id, enrollment=enrollment,
        status__in=(ExamSelectionBundle.BundleStatus.FROZEN, ExamSelectionBundle.BundleStatus.CONFIRMED),
    ).filter(
        Q(mode=ContestExamSettings.PdfMode.PER_CANDIDATE) | Q(items__problem_id=contest_problem.problem_id),
    ).exists()


@transaction.atomic
def save_selection(actor, config, enrollment, contest_problem, *, version, key, submission_id, policy, reason):
    config, enrollment = lock_selection_scope(actor, config, enrollment)
    if contest_problem.contest_id != config.contest_id:
        raise ArchiveAuthError('NOT_FOUND')
    if not can_access(actor, ArchiveAction.SELECTION_MANAGE, contest=config.contest, enrollment=enrollment):
        raise ArchiveAuthError('ARCHIVE_PERMISSION_DENIED')
    replay_fields, response = selection_replay(actor, config, key, {
        'action': 'save_selection', 'enrollment': str(enrollment.pk), 'problem': contest_problem.pk,
        'expected_version': version, 'policy': policy, 'reason': reason, 'submission_id': submission_id,
    })
    if response is not None:
        return response

    if selection_is_frozen(config, enrollment, contest_problem):
        raise ArchiveAuthError('SELECTION_FROZEN')

    selection = ExamSelection.objects.filter(enrollment=enrollment, contest_problem=contest_problem).first()
    current_version = selection.version if selection is not None else 0
    if current_version != version:
        raise ArchiveAuthError('SELECTION_STALE')

    eligible = eligible_snapshots(config, [enrollment], [contest_problem.pk])
    if policy == ExamSelection.Policy.MANUAL:
        snapshot = eligible.filter(submission_id=submission_id).first()
    else:
        snapshots = list(eligible)
        snapshot = next((item for item in snapshots if item.submission_id == submission_id), None)
        if snapshot is not None and matrix_recommendations(snapshots).get(policy) != submission_id:
            raise ArchiveAuthError('RECOMMENDATION_CHANGED')
    if snapshot is None:
        raise ArchiveAuthError('INVALID_SELECTION')

    score, score_revision = snapshot_score(snapshot)
    previous_id = selection.snapshot.submission_id if selection else None
    if selection is None:
        selection = ExamSelection(enrollment=enrollment, contest_problem=contest_problem)
    selection.snapshot = snapshot
    selection.version = current_version + 1
    selection.selection_policy = policy
    selection.reason = reason
    selection.actor = actor
    selection.score_snapshot = score
    selection.score_revision = score_revision
    selection.updated_at = timezone.now()
    selection.save()

    result = {
        'enrollment_id': str(enrollment.pk), 'problem_code': contest_problem.problem.code,
        'selected_submission_id': snapshot.submission_id, 'selection_version': selection.version,
        'etag': f'"{selection.version}"',
    }
    ExamSelectionReplay.objects.create(**replay_fields, response=result)
    record_selection_event(
        contest_id=config.contest_id, room_id=enrollment.room_id, actor_id=actor.pk,
        aggregate_type='selection', aggregate_id=str(selection.pk), event_type='SELECTION_SAVED', details={
            'selection_version': selection.version, 'previous_submission_id': previous_id,
            'new_submission_id': submission_id, 'selection_policy': policy, 'reason': reason,
            'resolver_version': 'v1', 'score_snapshot': score,
            'score_revision': getattr(score_revision, 'revision', None),
        },
    )
    return result
