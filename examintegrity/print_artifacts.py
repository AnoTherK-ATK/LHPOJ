from django.db.models import Count, Exists, F, OuterRef, Prefetch, Q, Subquery
from django.utils import timezone

from examintegrity.bundle_manifest import CANONICAL_VERSION
from examintegrity.candidate_review import checked_manifest
from examintegrity.confirmation_auth import ArchiveAuthError
from examintegrity.models import ExamArtifact, ExamArtifactDisposition, ExamBundleItem, ExamIntegrityIncident, \
    ExamPdfRenderAttempt, ExamSelectionBundle
from examintegrity.selection_audit import digest_json
from examintegrity.signing_contract import SigningError, is_digest, owner_scope
from judge.models import ContestParticipation, ContestProblem

State = ExamArtifact.ArtifactState
Disposition = ExamArtifactDisposition.DispositionKind


def room_artifacts(room):
    dispositions = ExamArtifactDisposition.objects.filter(artifact_id=OuterRef('pk'))
    releases = ExamArtifactDisposition.objects.filter(
        artifact_id=OuterRef('artifact_id'), kind=Disposition.RELEASE, related_hold_id=OuterRef('pk'),
        timestamp__gte=OuterRef('timestamp'), timestamp__lte=timezone.now(),
    )
    disposition_count = dispositions.order_by().values('artifact_id').annotate(count=Count('*')).values('count')
    successor = ExamSelectionBundle.objects.filter(supersedes_bundle_id=OuterRef('bundle_id'))
    items = ExamBundleItem.objects.select_related('problem', 'snapshot').defer('snapshot__source_bytes').order_by(
        'ordinal',
    )
    return ExamArtifact.objects.filter(
        bundle__contest_id=room.contest_id, bundle__enrollment__contest_id=room.contest_id,
        bundle__enrollment__room=room, bundle__enrollment__participation__contest_id=room.contest_id,
        bundle__enrollment__participation__virtual=ContestParticipation.LIVE,
        bundle__enrollment__participation__user_id=F('bundle__enrollment__profile_id'),
        confirmation__bundle_id=F('bundle_id'),
        confirmation__candidate_user_id=F('bundle__enrollment__profile__user_id'),
    ).select_related('bundle__enrollment', 'confirmation', 'signing_profile', 'evidence', 'render_attempt__job').defer(
        'evidence__signed_pdf_bytes', 'render_attempt__unsigned_pdf_bytes',
    ).annotate(
        revoked=Exists(dispositions.filter(kind=Disposition.REVOKE)),
        superseded=Exists(successor) | Exists(dispositions.filter(kind=Disposition.SUPERSEDE)),
        held=Exists(dispositions.filter(kind=Disposition.HOLD).exclude(Exists(releases))),
        disposition_count=Subquery(disposition_count),
    ).prefetch_related(Prefetch('bundle__items', queryset=items, to_attr='print_items'))


def has_integrity_hold(contest_id):
    return ExamIntegrityIncident.objects.filter(Q(contest__isnull=True) | Q(contest_id=contest_id)).exists()


def checked_problem_code(room, problem_code):
    if not problem_code:
        return ''
    canonical = ContestProblem.objects.filter(contest_id=room.contest_id, problem__code=problem_code).values_list(
        'problem__code', flat=True,
    ).first()
    if canonical is None:
        raise ArchiveAuthError('INVALID_SELECTION')
    return canonical


def _frozen_scope(artifact, room):
    bundle = artifact.bundle
    enrollment = bundle.enrollment
    try:
        manifest = checked_manifest(bundle, ExamSelectionBundle.BundleStatus.CONFIRMED)
        rows = [row for row in manifest['problems'] if row['status'] == 'INCLUDED']
        scope = [row['problem_code'] for row in rows]
        submissions = [row['submission_id'] for row in rows]
        if (manifest['room_id'] != str(room.pk) or manifest['room_code'] != room.room_code or
                manifest['exam_number'] != enrollment.exam_number or not isinstance(manifest['identity_value'], str) or
                bundle.canonicalizer_version != CANONICAL_VERSION or manifest['problem_scope'] != scope or
                not scope or len(set(scope)) != len(scope) or len(set(submissions)) != len(submissions) or
                len(rows) != len(bundle.print_items) or (bundle.mode == 'PER_SUBMISSION' and len(scope) != 1) or
                artifact.selection_digest != bundle.selection_digest or
                artifact.confirmation.selection_digest != bundle.selection_digest or
                artifact.template_version != bundle.template_version or
                artifact.canonicalizer_version != bundle.canonicalizer_version):
            raise ValueError
        for row, item in zip(rows, bundle.print_items):
            source = item.snapshot
            if (row['ordinal'], row['problem_id'], row['problem_code'], row['submission_id'], row['source_sha256']) != (
                item.ordinal, item.problem_id, item.problem.code, item.submission_id, item.source_sha256,
            ) or (source.contest_id, source.profile_id, source.problem_id, source.submission_id, source.source_sha256,
                  source.byte_length) != (room.contest_id, enrollment.profile_id, item.problem_id, item.submission_id,
                                          item.source_sha256, row['source_byte_length']):
                raise ValueError
    except (ArchiveAuthError, KeyError, TypeError, ValueError):
        raise ArchiveAuthError('ARTIFACT_INTEGRITY_FAILED') from None
    return manifest, scope, submissions


def _production_evidence(artifact):
    """Check the publisher's immutable metadata. Packaging must verify the actual signed bytes and trust."""
    evidence = getattr(artifact, 'evidence', None)
    render, profile = artifact.render_attempt, artifact.signing_profile
    if (evidence is None or render is None or profile is None or not artifact.finished_at or
            artifact.final_pdf_ref != f'db:archive-signed-pdf:{artifact.pk}' or
            artifact.validation_report_ref != f'db:archive-verify:{artifact.pk}' or
            profile.trust_policy_version.startswith('test-') or
            not profile.usable_from <= artifact.finished_at < profile.usable_until or
            render.state != ExamPdfRenderAttempt.State.READY or
            render.job.confirmation_id != artifact.confirmation_id or
            artifact.page_count < 1 or artifact.page_count != render.page_count or
            artifact.template_sha256 != render.template_sha256 or
            not all(is_digest(value) for value in (artifact.pdf_sha256, artifact.cert_fingerprint,
                                                   artifact.trust_policy_sha256, artifact.template_sha256,
                                                   render.unsigned_pdf_sha256)) or
            artifact.pdf_sha256 != evidence.signed_pdf_sha256 or
            artifact.cert_fingerprint != profile.cert_fingerprint):
        return False
    try:
        report = evidence.validation_report
        if (profile.owner_scope != owner_scope(profile.mode, artifact.bundle.contest_id) or
                not isinstance(report, dict) or evidence.validation_sha256 != digest_json(report)):
            return False
    except (SigningError, TypeError, ValueError):
        return False
    fields = {
        'outcome': State.VERIFIED, 'realm': 'PRODUCTION', 'operation': str(artifact.pk), 'coverage': 'ENTIRE_FILE',
        'policy_sha256': artifact.trust_policy_sha256, 'policy_version': profile.trust_policy_version,
        'cert_fingerprint': artifact.cert_fingerprint, 'signed_sha256': artifact.pdf_sha256,
        'unsigned_sha256': render.unsigned_pdf_sha256,
    }
    return all(report.get(key) == value for key, value in fields.items())


def describe_artifact(artifact, room, *, integrity_hold):
    manifest, scope, submissions = _frozen_scope(artifact, room)
    disposition = 'CURRENT'
    if artifact.revoked:
        disposition = 'REVOKED'
    elif artifact.superseded:
        disposition = 'SUPERSEDED'
    elif artifact.held or integrity_hold:
        disposition = 'HELD'
    status = artifact.state
    if status == State.VERIFIED and not _production_evidence(artifact):
        status = State.FAILED
    data = {
        'artifact_id': str(artifact.pk), 'bundle_id': str(artifact.bundle_id), 'mode': artifact.bundle.mode,
        'version': artifact.version, 'room_code': room.room_code, 'exam_number': manifest['exam_number'],
        'problem_scope': scope, 'submission_ids': submissions, 'status': status,
        'pdf_sha256': artifact.pdf_sha256 if status == State.VERIFIED else None,
        'print_eligible': status == State.VERIFIED and disposition == 'CURRENT', 'disposition': disposition,
    }
    if status == State.VERIFIED:
        data.update(page_count=artifact.page_count, signer_certificate_fingerprint=artifact.cert_fingerprint)
    return data, manifest['identity_value']
