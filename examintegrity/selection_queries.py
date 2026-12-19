from decimal import Decimal

from django.db.models import F, OuterRef, Q, Subquery

from examintegrity.models import ExamScoreRevision, ExamSourceSnapshot


def candidate_deadline(config, participation):
    effective_end = config.effective_end_at or config.contest.end_time
    time_limit = config.contest.time_limit
    if time_limit is None or participation.pre_registered:
        return effective_end
    return min(effective_end, participation.real_start + time_limit)


def eligible_snapshots(config, enrollments, contest_problem_ids):
    contest_id = config.contest_id
    enrollment_scope = Q(pk__in=[])
    for enrollment in enrollments:
        if enrollment.contest_id == contest_id:
            enrollment_scope |= Q(
                profile_id=enrollment.profile_id, submission__contest__participation_id=enrollment.participation_id,
                received_at__lte=candidate_deadline(config, enrollment.participation),
            )

    latest_score = ExamScoreRevision.objects.filter(
        snapshot_id=OuterRef('pk'), score_scope=ExamScoreRevision.ScoreScope.CONTEST,
    ).order_by('-revision').values('revision')[:1]
    return ExamSourceSnapshot.objects.filter(
        enrollment_scope, contest_id=contest_id,
        submission__contest_object_id=contest_id,
        submission__user_id=F('profile_id'),
        submission__problem_id=F('problem_id'),
        submission__contest__problem_id__in=contest_problem_ids,
        submission__contest__problem__contest_id=contest_id,
        submission__contest__problem__problem_id=F('problem_id'),
        submission__contest__participation__contest_id=contest_id,
        submission__contest__participation__user_id=F('profile_id'),
        submission__contest__participation__virtual=0,
        submission__language__file_only=False,
    ).select_related('problem', 'submission__contest', 'submission__language').only(
        'submission_id', 'profile_id', 'problem_id', 'received_at', 'source_sha256', 'byte_length', 'problem__code',
        'submission__status', 'submission__result', 'submission__contest__points', 'submission__language__key',
    ).annotate(score_revision=Subquery(latest_score)).order_by('-received_at', '-submission_id')


def _completed_score(snapshot):
    if snapshot.submission.status != 'D':
        return None
    score = Decimal(str(snapshot.submission.contest.points))
    return score if score.is_finite() else None


def matrix_recommendations(revisions):
    latest_id = None
    highest_id = None
    highest_score = None
    for snapshot in revisions:
        if latest_id is None:
            latest_id = snapshot.submission_id
        score = _completed_score(snapshot)
        if score is not None and (highest_score is None or score > highest_score):
            highest_score = score
            highest_id = snapshot.submission_id
    return {'LAST_BEFORE_DEADLINE': latest_id, 'HIGHEST_SCORE': highest_id}


def serialize_revision(snapshot):
    score = _completed_score(snapshot)
    return {
        'submission_id': snapshot.submission_id,
        'problem_code': snapshot.problem.code,
        'received_at': snapshot.received_at.isoformat(),
        'source_sha256': snapshot.source_sha256,
        'language': snapshot.submission.language.key,
        'verdict': snapshot.submission.result,
        'score_snapshot': format(score, 'f') if score is not None else None,
        'score_revision': snapshot.score_revision if score is not None else None,
        'eligible': True,
    }
