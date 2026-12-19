import hashlib
from collections import defaultdict

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from examintegrity.bundle_manifest import CANONICAL_VERSION, build_manifest, utc_stamp
from examintegrity.confirmation_auth import ArchiveAuthError
from examintegrity.models import ContestExamSettings, ExamArtifact, ExamArtifactDisposition, ExamBundleItem, \
    ExamScoreRevision, ExamSelection, ExamSelectionBundle, ExamSelectionReplay
from examintegrity.pdf_profiles import TEMPLATE_SHA256
from examintegrity.policy import ArchiveAction, can_access
from examintegrity.selection_audit import digest_json, record_selection_event
from examintegrity.selection_mutations import lock_selection_scope, selection_replay, snapshot_score
from examintegrity.selection_queries import candidate_deadline, eligible_snapshots, matrix_recommendations
from judge.models import ContestProblem


def _validate_scope(actor, config, enrollment, mode):
    if not can_access(actor, ArchiveAction.SELECTION_MANAGE, contest=config.contest, enrollment=enrollment):
        raise ArchiveAuthError('ARCHIVE_PERMISSION_DENIED')
    phase = ContestExamSettings.ExamPhase
    if (config.phase not in (phase.EXAM_CLOSED, phase.CONFIRMATION_OPEN) or
            timezone.now() < (config.effective_end_at or config.contest.end_time)):
        raise ArchiveAuthError('EXAM_NOT_CLOSED')
    if mode != config.pdf_mode:
        raise ArchiveAuthError('INVALID_SELECTION')


def require_candidate_confirmation_window(actor, config, enrollment, *, action=ArchiveAction.OWN_CONFIRM):
    if timezone.now() < (config.effective_end_at or config.contest.end_time):
        raise ArchiveAuthError('EXAM_NOT_CLOSED')
    if config.phase != ContestExamSettings.ExamPhase.CONFIRMATION_OPEN:
        raise ArchiveAuthError('CONFIRMATION_NOT_OPEN')
    if not can_access(actor, action, contest=config.contest, enrollment=enrollment):
        raise ArchiveAuthError('ARCHIVE_PERMISSION_DENIED')


def _selection_pool(config, enrollment):
    problems = list(ContestProblem.objects.filter(contest_id=config.contest_id)
                    .select_related('problem').order_by('order', 'pk'))
    pool = defaultdict(list)
    for snapshot in eligible_snapshots(config, [enrollment], [problem.pk for problem in problems]):
        pool[snapshot.problem_id].append(snapshot)
    return problems, pool


def _choose(pool, policy, ids, mode):
    by_submission = {item.submission_id: item for options in pool.values() for item in options}
    if policy != ExamSelection.Policy.MANUAL:
        ids = [matrix_recommendations(options)[policy] for options in pool.values()]
        ids = [submission_id for submission_id in ids if submission_id is not None]
    if not ids or any(submission_id not in by_submission for submission_id in ids):
        raise ArchiveAuthError('INVALID_SELECTION')
    chosen = {by_submission[submission_id].problem_id: by_submission[submission_id] for submission_id in ids}
    if len(chosen) != len(ids) or (mode == ContestExamSettings.PdfMode.PER_SUBMISSION and len(chosen) != 1):
        raise ArchiveAuthError('INVALID_SELECTION')
    return chosen


def _frozen_overlap(config, enrollment, mode, problem_ids, *, has_predecessor=False):
    active = ExamSelectionBundle.objects.filter(
        contest_id=config.contest_id, enrollment=enrollment, mode=mode,
        status__in=(ExamSelectionBundle.BundleStatus.FROZEN, ExamSelectionBundle.BundleStatus.CONFIRMED),
    )
    if has_predecessor:
        superseded = ExamSelectionBundle.objects.filter(supersedes_bundle__isnull=False).values('supersedes_bundle_id')
        active = active.exclude(pk__in=superseded)
    if mode == ContestExamSettings.PdfMode.PER_SUBMISSION:
        active = active.filter(items__problem_id__in=problem_ids)
    return active.exists()


def _manifest_entry(snapshot, score, revision, policy):
    return {
        'submission_id': snapshot.submission_id, 'source_sha256': snapshot.source_sha256,
        'source_byte_length': snapshot.byte_length, 'accepted_at': utc_stamp(snapshot.received_at),
        'language': snapshot.submission.language.key, 'score_snapshot': score or None,
        'score_revision': revision, 'selection_policy': policy,
    }


def _write_draft(actor, config, enrollment, mode, policy, problems, pool, chosen, predecessor=None):
    saved_choices = ExamSelection.objects.filter(enrollment=enrollment, contest_problem__contest_id=config.contest_id)
    saved = {(choice.contest_problem.problem_id, choice.snapshot_id): choice
             for choice in saved_choices.select_related('contest_problem', 'score_revision')}
    entries, revisions = {}, {}
    for problem_id, snapshot in chosen.items():
        selection = saved.get((problem_id, snapshot.pk)) if policy == ExamSelection.Policy.MANUAL else None
        if selection is None:
            score, revision = snapshot_score(snapshot)
        else:
            score, revision = selection.score_snapshot, selection.score_revision
        entries[problem_id] = _manifest_entry(snapshot, score, revision.revision if revision else None,
                                              selection.selection_policy if selection else policy)
        revisions[problem_id] = revision
    manifest = build_manifest(
        config, enrollment, mode=mode, policy=policy, problems=problems, pinned=entries,
        eligible_problem_ids=pool.keys(), cutoff=candidate_deadline(config, enrollment.participation),
        display={'contest_name': config.contest.name, 'template_sha256': TEMPLATE_SHA256.get(config.template_version),
                 'organizer': config.contest.organization.name if config.contest.organization_id else ''},
    )
    series = ExamSelectionBundle.objects.filter(contest_id=config.contest_id, enrollment=enrollment, mode=mode)
    last_version = series.aggregate(last=Max('bundle_version'))['last'] or 0
    bundle = ExamSelectionBundle.objects.create(
        contest_id=config.contest_id, enrollment=enrollment, mode=mode, bundle_version=last_version + 1,
        policy_version=config.policy_version, template_version=config.template_version, supersedes_bundle=predecessor,
        canonicalizer_version=CANONICAL_VERSION, manifest=manifest,
    )
    ExamBundleItem.objects.bulk_create([
        ExamBundleItem(
            bundle=bundle, ordinal=row['ordinal'], snapshot=chosen[row['problem_id']],
            problem_id=row['problem_id'], submission_id=row['submission_id'],
            source_sha256=row['source_sha256'], score_revision=revisions[row['problem_id']],
        )
        for row in manifest['problems'] if row['status'] == 'INCLUDED'
    ])
    record_selection_event(contest_id=config.contest_id, room_id=enrollment.room_id, actor_id=actor.pk,
                           aggregate_type='bundle', aggregate_id=str(bundle.pk), event_type='SELECTION_CREATED',
                           details={'bundle_version': bundle.bundle_version, 'mode': mode, 'selection_policy': policy,
                                    'submission_ids': [row['submission_id'] for row in manifest['problems']
                                                       if row['status'] == 'INCLUDED']})
    return bundle


@transaction.atomic
def create_bundle(actor, config, enrollment, *, mode, policy, submission_ids):
    config, enrollment = lock_selection_scope(actor, config, enrollment)
    _validate_scope(actor, config, enrollment, mode)
    problems, pool = _selection_pool(config, enrollment)
    chosen = _choose(pool, policy, submission_ids, mode)
    if _frozen_overlap(config, enrollment, mode, chosen):
        raise ArchiveAuthError('SELECTION_FROZEN')
    return _write_draft(actor, config, enrollment, mode, policy, problems, pool, chosen)


def bundle_response(bundle):
    manifest = bundle.manifest
    return {
        'bundle_id': str(bundle.pk), 'contest_key': manifest['contest_key'],
        'candidate_id': bundle.enrollment.profile_id,
        'exam_number': manifest['exam_number'], 'room_code': manifest['room_code'], 'mode': bundle.mode,
        'state': bundle.status, 'selection_policy': manifest['selection_policy'],
        'selection_digest': bundle.selection_digest or None,
        'items': [row for row in manifest['problems'] if row['status'] == 'INCLUDED'],
    }


@transaction.atomic
def supersede_bundle(actor, config, enrollment, bundle_id, *, key, reason, proposed_ids):
    config, enrollment = lock_selection_scope(actor, config, enrollment)
    previous = ExamSelectionBundle.objects.select_for_update().filter(
        pk=bundle_id, contest_id=config.contest_id, enrollment=enrollment,
    ).first()
    if previous is None:
        raise ArchiveAuthError('NOT_FOUND')
    if not can_access(actor, ArchiveAction.SELECTION_MANAGE, contest=config.contest, enrollment=enrollment):
        raise ArchiveAuthError('ARCHIVE_PERMISSION_DENIED')
    replay_fields, response = selection_replay(actor, config, key, {
        'action': 'supersede_bundle', 'bundle': str(previous.pk), 'reason': reason, 'proposed_ids': proposed_ids,
    })
    if response is not None:
        return response
    _validate_scope(actor, config, enrollment, previous.mode)
    if previous.status == ExamSelectionBundle.BundleStatus.DRAFT or ExamSelectionBundle.objects.filter(
        supersedes_bundle=previous,
    ).exists():
        raise ArchiveAuthError('BUNDLE_SUPERSEDED')

    problems, pool = _selection_pool(config, enrollment)
    prior_items = list(previous.items.values_list('problem_id', 'submission_id'))
    ids = proposed_ids if proposed_ids is not None else [row[1] for row in prior_items]
    chosen = _choose(pool, ExamSelection.Policy.MANUAL, ids, previous.mode)
    if previous.mode == ContestExamSettings.PdfMode.PER_SUBMISSION and set(chosen) != {row[0] for row in prior_items}:
        raise ArchiveAuthError('INVALID_SELECTION')
    successor = _write_draft(actor, config, enrollment, previous.mode, ExamSelection.Policy.MANUAL,
                             problems, pool, chosen, predecessor=previous)
    ExamArtifactDisposition.objects.bulk_create([
        ExamArtifactDisposition(artifact=artifact, kind=ExamArtifactDisposition.DispositionKind.SUPERSEDE,
                                reason=reason, actor=actor, timestamp=timezone.now())
        for artifact in ExamArtifact.objects.filter(bundle=previous, state=ExamArtifact.ArtifactState.VERIFIED)
    ])
    record_selection_event(contest_id=config.contest_id, room_id=enrollment.room_id, actor_id=actor.pk,
                           aggregate_type='bundle', aggregate_id=str(previous.pk), event_type='BUNDLE_SUPERSEDED',
                           details={'successor_id': str(successor.pk), 'reason': reason})
    response = bundle_response(successor)
    ExamSelectionReplay.objects.create(**replay_fields, response=response)
    return response


@transaction.atomic
def freeze_bundle(actor, config, enrollment, bundle_id, *, confirmation_action=None):
    config, enrollment = lock_selection_scope(actor, config, enrollment)
    bundle = ExamSelectionBundle.objects.select_for_update().filter(
        pk=bundle_id, contest_id=config.contest_id, enrollment=enrollment,
    ).first()
    if bundle is None:
        raise ArchiveAuthError('NOT_FOUND')
    if confirmation_action is not None:
        require_candidate_confirmation_window(actor, config, enrollment, action=confirmation_action)
        if bundle.status == ExamSelectionBundle.BundleStatus.DRAFT and bundle.mode != config.pdf_mode:
            raise ArchiveAuthError('INVALID_SELECTION')
    else:
        _validate_scope(actor, config, enrollment, bundle.mode)
    if ExamSelectionBundle.objects.filter(supersedes_bundle=bundle).exists():
        raise ArchiveAuthError('BUNDLE_SUPERSEDED')
    if bundle.status != ExamSelectionBundle.BundleStatus.DRAFT:
        return bundle

    problems, pool = _selection_pool(config, enrollment)
    eligible = {snapshot.pk: snapshot for entries in pool.values() for snapshot in entries}
    pins = {row['problem_id']: row for row in bundle.manifest['problems'] if row['status'] == 'INCLUDED'}
    items = list(bundle.items.select_related('snapshot', 'score_revision').order_by('ordinal'))
    if len(pins) != len(items) or not pins or _frozen_overlap(
        config, enrollment, bundle.mode, pins, has_predecessor=bool(bundle.supersedes_bundle_id),
    ):
        raise ArchiveAuthError('SELECTION_FROZEN')
    rebuilt = {}
    for item in items:
        snapshot = eligible.get(item.snapshot_id)
        pin = pins.get(item.problem_id)
        if (snapshot is None or pin is None or snapshot.problem_id != item.problem_id or
                snapshot.submission_id != item.submission_id or snapshot.source_sha256 != item.source_sha256):
            raise ArchiveAuthError('INVALID_SELECTION')
        stored = item.snapshot
        data = stored.source_bytes
        if data is None or len(data) != stored.byte_length or hashlib.sha256(data).hexdigest() != stored.source_sha256:
            raise ArchiveAuthError('INVALID_SELECTION')
        revision = item.score_revision
        if revision and (revision.snapshot_id != stored.pk or
                         revision.score_scope != ExamScoreRevision.ScoreScope.CONTEST):
            raise ArchiveAuthError('INVALID_SELECTION')
        rebuilt[item.problem_id] = _manifest_entry(
            snapshot, pin['score_snapshot'], revision.revision if revision else None, pin['selection_policy'],
        )

    manifest = build_manifest(
        config, enrollment, mode=bundle.mode, policy=bundle.manifest['selection_policy'],
        problems=problems, pinned=rebuilt,
        eligible_problem_ids=pool.keys(), cutoff=candidate_deadline(config, enrollment.participation),
        display=bundle.manifest.get('display'),
    )
    if manifest != bundle.manifest:
        raise ArchiveAuthError('SELECTION_STALE')
    bundle.selection_digest = digest_json(manifest)
    bundle.status = ExamSelectionBundle.BundleStatus.FROZEN
    bundle.save(update_fields=['status', 'selection_digest'])
    record_selection_event(
        contest_id=config.contest_id, room_id=enrollment.room_id, actor_id=actor.pk, aggregate_type='bundle',
        aggregate_id=str(bundle.pk), event_type='SELECTION_FROZEN',
        details={'selection_digest': bundle.selection_digest, 'bundle_version': bundle.bundle_version},
    )
    return bundle
