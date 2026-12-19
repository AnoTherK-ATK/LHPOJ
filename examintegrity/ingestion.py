import hashlib
import json
from datetime import timezone

from examintegrity.models import CandidateExamEnrollment, ContestExamSettings, ExamAuditEvent, ExamAuditOutbox, \
    ExamJudgeDispatch, ExamSourceSnapshot


def _digest(payload):
    encoded = json.dumps(payload, sort_keys=True, separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(encoded).hexdigest()


def archive_enabled(participation):
    if participation is None or not participation.live:
        return False
    return ContestExamSettings.objects.filter(
        contest_id=participation.contest_id,
        enabled=True,
    ).exists()


def archive_enrollment(participation):
    return CandidateExamEnrollment.objects.select_related('room').filter(
        contest_id=participation.contest_id,
        participation_id=participation.pk,
        profile_id=participation.user_id,
        room__contest_id=participation.contest_id,
    ).first()


def capture_source(contest_submission, source, enrollment, actor_id, preferred_judge):
    submission = contest_submission.submission
    contest_problem = contest_submission.problem
    participation = contest_submission.participation

    if (not participation.live or source.submission_id != submission.pk or
            contest_problem.contest_id != participation.contest_id or
            contest_problem.problem_id != submission.problem_id or participation.user_id != submission.user_id or
            submission.contest_object_id != participation.contest_id or
            enrollment.participation_id != participation.pk or enrollment.contest_id != participation.contest_id or
            enrollment.profile_id != submission.user_id or enrollment.room.contest_id != participation.contest_id):
        raise ValueError('Contest submission linkage mismatch')

    source_bytes = source.source.encode('utf-8')
    source_sha256 = hashlib.sha256(source_bytes).hexdigest()
    byte_length = len(source_bytes)
    received_at_iso = submission.date.astimezone(timezone.utc).isoformat()

    meta = {
        'byte_length': byte_length,
        'contest_id': participation.contest_id,
        'contest_problem_id': contest_problem.pk,
        'language_id': submission.language_id,
        'origin_version': 'v1',
        'participation_id': participation.pk,
        'problem_id': submission.problem_id,
        'profile_id': submission.user_id,
        'received_at': received_at_iso,
        'source_sha256': source_sha256,
        'submission_id': submission.pk,
    }

    snapshot = ExamSourceSnapshot.objects.create(
        submission=submission,
        contest_id=participation.contest_id,
        profile_id=submission.user_id,
        problem_id=submission.problem_id,
        received_at=submission.date,
        encoding='UTF-8',
        source_sha256=source_sha256,
        byte_length=byte_length,
        source_bytes=source_bytes,
        origin_metadata_hash=_digest(meta),
        origin_version='v1',
    )

    details = dict(meta, snapshot_id=str(snapshot.pk), room_id=str(enrollment.room_id))
    event_hash = _digest({
        'actor_id': actor_id,
        'aggregate_id': str(submission.pk),
        'aggregate_type': 'submission',
        'event_type': 'SOURCE_ACCEPTED',
        'payload': details,
        'prev_hash': '',
        'role_snapshot': 'CANDIDATE',
        'timestamp': received_at_iso,
        'version': 'v1',
    })

    event = ExamAuditEvent.objects.create(
        contest_id=participation.contest_id,
        room_id=enrollment.room_id,
        aggregate_type='submission',
        aggregate_id=str(submission.pk),
        actor_id=actor_id,
        role_snapshot='CANDIDATE',
        timestamp=submission.date,
        event_type='SOURCE_ACCEPTED',
        sanitized_details=details,
        prev_hash='',
        event_hash=event_hash,
    )
    ExamAuditOutbox.objects.create(event=event)
    dispatch = ExamJudgeDispatch.objects.create(
        snapshot=snapshot, preferred_judge=preferred_judge or '', next_attempt_at=submission.date,
    )
    return snapshot, dispatch
