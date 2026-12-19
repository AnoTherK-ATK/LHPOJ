import hashlib
import logging
from datetime import datetime, timedelta, timezone as utc_timezone

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.db.models import Q
from django.utils import timezone

from examintegrity.audit_anchor import AuditAnchor
from examintegrity.audit_delivery import record_incident, require_matches
from examintegrity.audit_entries import checked_entries
from examintegrity.audit_wire import AuditIntegrityError, digest, valid_uuid
from examintegrity.candidate_review import checked_manifest, review_sources
from examintegrity.confirmation_auth import ArchiveAuthError
from examintegrity.ingestion import _digest as origin_digest
from examintegrity.models import ExamArtifact, ExamAuditChainHead, ExamAuditEvent, ExamAuditOutbox, \
    ExamCandidateConfirmation, ExamIntegrityIncident, ExamIntegrityScan, ExamPdfRenderAttempt, ExamSelectionBundle, \
    ExamSourceSnapshot
from examintegrity.pdf_document import confirmation_document
from examintegrity.pdf_profiles import PdfRenderError
from examintegrity.print_verification import get_production_verifier, verify_print_artifact
from examintegrity.selection_audit import aggregate_tip, audit_commitment, digest_json
from examintegrity.signing_adapter import verify_pdf
from examintegrity.signing_contract import SigningError, fingerprint, validate_policy
from examintegrity.signing_jobs import _pinned_unsigned, _request, _verify_report, verify_ready_render

logger = logging.getLogger(__name__)
BATCH_SIZE = 100
SCAN_AGE = timedelta(hours=36)
UNAVAILABLE = {'ANCHOR_UNAVAILABLE', 'ANCHOR_CLOCK_INVALID', 'AUDIT_EVENTS_PENDING', 'VERIFIER_UNAVAILABLE',
               'TRUST_POLICY_UNAVAILABLE', 'PRODUCTION_VERIFIER_UNAVAILABLE'}

EVIDENCE_LINKS = {
    'SOURCE_ACCEPTED': (ExamSourceSnapshot, 'snapshot_id'),
    'SELECTION_FROZEN': (ExamSelectionBundle, None),
    'CONFIRM_CANDIDATE': (ExamCandidateConfirmation, 'confirmation_id'),
    'CONFIRM_ASSISTED': (ExamCandidateConfirmation, 'confirmation_id'),
    'PDF_RENDER_READY': (ExamPdfRenderAttempt, None),
    'PDF_TEST_VERIFIED': (ExamArtifact, None),
    'PDF_VERIFIED': (ExamArtifact, None),
}


def chunks(queryset):
    previous = None
    while True:
        window = queryset if previous is None else queryset.filter(pk__gt=previous)
        rows = list(window.order_by('pk')[:BATCH_SIZE])
        if not rows:
            return
        yield rows
        previous = rows[-1].pk


def _known_checkpoint(anchor, head):
    known = ExamIntegrityScan.objects.filter(namespace=anchor.namespace, verified=True).order_by(
        '-checkpoint_number',
    ).first()
    if known is not None and not _covers_checkpoint(anchor, head, known.checkpoint_number, known.checkpoint_sha256):
        raise AuditIntegrityError('ANCHOR_ROLLBACK')


def _covers_checkpoint(anchor, head, number, sha):
    if head['number'] < number:
        return False
    if head['number'] == number:
        return head['tip'] == sha
    return digest(anchor.read(number)) == sha


def verify_anchor_inventory(anchor):
    head = anchor.query('head')
    _known_checkpoint(anchor, head)
    if not head['number']:
        raise AuditIntegrityError('AUDIT_EVENTS_PENDING')
    previous = ''
    for number in range(1, head['number'] + 1):
        body = anchor.read(number)
        if body.get('previous') != previous:
            raise AuditIntegrityError('ANCHOR_CHAIN_INVALID')
        try:
            entries = checked_entries(body['entries'])
        except (ValueError, KeyError) as error:
            raise AuditIntegrityError('ANCHOR_PROOF_INVALID') from error
        events = {str(event.pk): event for event in ExamAuditEvent.objects.filter(pk__in=[key for key, _ in entries])}
        for event_id, sha in entries:
            event = events.get(event_id)
            if event is None:
                raise AuditIntegrityError('ANCHORED_EVENT_MISSING')
            if audit_commitment(event) != sha:
                record_incident('ANCHORED_EVENT_MISMATCH', contest_id=event.contest_id,
                                target_kind='audit_event', target_id=event.pk)
                raise AuditIntegrityError('ANCHORED_EVENT_MISMATCH')
        previous = digest(body)
    if previous != head['tip']:
        raise AuditIntegrityError('ANCHOR_CHAIN_INVALID')
    return head


def _scopes():
    fields = ('contest_id', 'aggregate_type', 'aggregate_id')
    scopes = ExamAuditEvent.objects.order_by(*fields).values_list(*fields).distinct()
    while rows := list(scopes[:BATCH_SIZE]):
        yield from rows
        contest, kind, entity = rows[-1]
        scopes = scopes.filter(
            Q(contest_id__gt=contest) | Q(contest_id=contest, aggregate_type__gt=kind) |
            Q(contest_id=contest, aggregate_type=kind, aggregate_id__gt=entity),
        )


def _verify_chains():
    valid = True
    for contest, kind, entity in _scopes():
        scope = digest_json([contest, kind, entity])
        head = ExamAuditChainHead.objects.filter(pk=scope).values_list('tip_id', flat=True).first()
        chain = ExamAuditEvent.objects.filter(contest_id=contest, aggregate_type=kind, aggregate_id=entity)
        try:
            tail = aggregate_tip(chain.order_by('pk')[:50001].iterator(chunk_size=200))
            current = ExamAuditChainHead.objects.filter(pk=scope).values_list('tip_id', flat=True).first()
            if head is not None and head == current and (tail is None or head != tail.pk):
                raise AuditIntegrityError('AUDIT_HEAD_INVALID')
        except AuditIntegrityError as error:
            valid = False
            record_incident(error.code, contest_id=contest, target_kind='audit_chain', target_id=scope)
    return valid


def _require_audit(query, **details):
    events = list(query[:2])
    if (len(events) != 1 or not isinstance(events[0].sanitized_details, dict) or
            any(events[0].sanitized_details.get(key) != value for key, value in details.items())):
        raise AuditIntegrityError('EVIDENCE_AUDIT_MISMATCH')
    return events[0]


def verify_snapshot(snapshot):
    data = snapshot.source_bytes
    submission = snapshot.submission
    try:
        contest_submission = submission.contest
        participation = contest_submission.participation
        original = submission.source.source.encode('utf-8')
    except (AttributeError, UnicodeError) as error:
        raise AuditIntegrityError('SOURCE_LINK_MISSING') from error
    if (data is None or snapshot.encoding != 'UTF-8' or snapshot.origin_version != 'v1' or
            bytes(data) != original or len(data) != snapshot.byte_length or
            hashlib.sha256(data).hexdigest() != snapshot.source_sha256 or
            submission.user_id != snapshot.profile_id or submission.problem_id != snapshot.problem_id or
            submission.contest_object_id != snapshot.contest_id or submission.date != snapshot.received_at or
            contest_submission.problem.contest_id != snapshot.contest_id or
            contest_submission.problem.problem_id != snapshot.problem_id or
            participation.contest_id != snapshot.contest_id or participation.user_id != snapshot.profile_id or
            not participation.live):
        raise AuditIntegrityError('SOURCE_INTEGRITY_MISMATCH')
    meta = {
        'byte_length': snapshot.byte_length, 'contest_id': snapshot.contest_id,
        'contest_problem_id': contest_submission.problem_id, 'language_id': submission.language_id,
        'origin_version': snapshot.origin_version, 'participation_id': participation.pk,
        'problem_id': snapshot.problem_id, 'profile_id': snapshot.profile_id,
        'received_at': snapshot.received_at.astimezone(utc_timezone.utc).isoformat(),
        'source_sha256': snapshot.source_sha256, 'submission_id': snapshot.submission_id,
    }
    if origin_digest(meta) != snapshot.origin_metadata_hash:
        raise AuditIntegrityError('SOURCE_METADATA_MISMATCH')
    return _require_audit(ExamAuditEvent.objects.filter(
        contest_id=snapshot.contest_id, aggregate_type='submission', aggregate_id=str(snapshot.submission_id),
        event_type='SOURCE_ACCEPTED',
    ), snapshot_id=str(snapshot.pk), **meta)


def verify_bundle(bundle):
    manifest = checked_manifest(bundle, bundle.status)
    review_sources(bundle, manifest)
    return _require_audit(ExamAuditEvent.objects.filter(
        contest_id=bundle.contest_id, aggregate_type='bundle', aggregate_id=str(bundle.pk),
        event_type='SELECTION_FROZEN',
    ), selection_digest=bundle.selection_digest, bundle_version=bundle.bundle_version)


def verify_confirmation(confirmation):
    try:
        event = confirmation.pdf_job.event
    except AttributeError as error:
        raise AuditIntegrityError('CONFIRMATION_EVENT_MISSING') from error
    confirmation_document(confirmation, event)
    return event


def verify_render(render):
    confirmation = render.job.confirmation
    bundle = confirmation.bundle
    return verify_ready_render(render, bundle, confirmation, bundle.selection_digest)


def production_artifact_event(artifact):
    return _require_audit(ExamAuditEvent.objects.filter(
        contest_id=artifact.bundle.contest_id, room_id=artifact.bundle.enrollment.room_id, aggregate_type='artifact',
        aggregate_id=str(artifact.pk), event_type='PDF_VERIFIED',
    ), pdf_sha256=artifact.pdf_sha256, validation_sha256=artifact.evidence.validation_sha256,
        selection_digest=artifact.selection_digest, render_attempt_id=str(artifact.render_attempt_id),
        policy_sha256=artifact.trust_policy_sha256)


def verify_artifact(artifact):
    if artifact.state == ExamArtifact.ArtifactState.VERIFIED:
        if get_production_verifier() is None:
            raise AuditIntegrityError('PRODUCTION_VERIFIER_UNAVAILABLE')
        verify_print_artifact(artifact)
        verify_render(artifact.render_attempt)
        return production_artifact_event(artifact)
    try:
        evidence = artifact.evidence
    except AttributeError as error:
        raise AuditIntegrityError('SIGNED_BLOB_MISSING') from error
    signed = bytes(evidence.signed_pdf_bytes)
    report = evidence.validation_report
    if (not isinstance(report, dict) or artifact.pdf_sha256 != fingerprint(signed) or
            evidence.signed_pdf_sha256 != artifact.pdf_sha256 or
            evidence.validation_sha256 != digest_json(report) or
            artifact.final_pdf_ref != f'db:archive-signed-pdf:{artifact.pk}' or
            artifact.validation_report_ref != f'db:archive-verify:{artifact.pk}'):
        raise AuditIntegrityError('SIGNED_EVIDENCE_MISMATCH')
    if artifact.state != ExamArtifact.ArtifactState.TEST_VERIFIED:
        raise AuditIntegrityError('PRODUCTION_VERIFIER_UNAVAILABLE')
    if not artifact.render_attempt_id or not artifact.signing_profile_id:
        raise AuditIntegrityError('SIGNED_LINEAGE_MISSING')
    audit = ExamAuditEvent.objects.filter(contest_id=artifact.bundle.contest_id, aggregate_type='artifact',
                                          aggregate_id=str(artifact.pk), event_type='PDF_TEST_VERIFIED')
    audited = _require_audit(
        audit, pdf_sha256=artifact.pdf_sha256, validation_sha256=evidence.validation_sha256,
        selection_digest=artifact.selection_digest, render_attempt_id=str(artifact.render_attempt_id),
        policy_sha256=artifact.trust_policy_sha256,
    )
    unsigned, _ = _pinned_unsigned(artifact)
    request = _request(artifact)
    _verify_report(artifact, request, signed, report)
    profile = artifact.signing_profile
    policy = settings.EXAM_ARCHIVE_TEST_SIGNING_POLICIES.get(profile.trust_policy_version)
    if validate_policy(policy, profile.trust_policy_version) != artifact.trust_policy_sha256:
        raise AuditIntegrityError('TRUST_POLICY_UNAVAILABLE')
    # Revalidate historical TEST evidence at the time pinned by its anchored report.
    stamp = report.get('validation_utc')
    if not isinstance(stamp, str) or not artifact.finished_at:
        raise AuditIntegrityError('VALIDATION_TIME_MISSING')
    validated_at = datetime.fromisoformat(stamp)
    if (validated_at.utcoffset() is None or not artifact.created_at <= validated_at <= artifact.finished_at):
        raise AuditIntegrityError('VALIDATION_TIME_MISMATCH')
    result = verify_pdf(request, unsigned, signed, policy, validation_utc=stamp)
    _verify_report(artifact, request, signed, result)
    return audited


def _verify_rows(queryset, verify, kind, contest_id):
    valid = True
    for batch in chunks(queryset):
        for row in batch:
            try:
                verify(row)
            except (AuditIntegrityError, ArchiveAuthError, PdfRenderError, SigningError) as error:
                if error.code in UNAVAILABLE:
                    raise AuditIntegrityError(error.code) from error
                valid = False
                record_incident(error.code, contest_id=contest_id(row), target_kind=kind, target_id=row.pk)
            except (ObjectDoesNotExist, AttributeError, KeyError, TypeError, ValidationError, ValueError):
                valid = False
                record_incident('EVIDENCE_INVALID', contest_id=contest_id(row), target_kind=kind, target_id=row.pk)
    return valid


def _verify_event_evidence(event):
    model, field = EVIDENCE_LINKS[event.event_type]
    object_id = event.sanitized_details[field] if field else event.aggregate_id
    if not valid_uuid(object_id) or not model.objects.filter(pk=object_id).exists():
        raise AuditIntegrityError('AUDIT_EVIDENCE_MISSING')


def _verify_outbox(anchor):
    if ExamAuditEvent.objects.filter(outbox__isnull=True).exists():
        raise AuditIntegrityError('AUDIT_OUTBOX_MISSING')
    for batch in chunks(ExamAuditOutbox.objects.select_related('event')):
        entries = sorted([str(row.event_id), audit_commitment(row.event)] for row in batch)
        reply = anchor.query('observe', entries=entries)
        try:
            require_matches(reply, entries)
        except AuditIntegrityError as error:
            if error.code != 'AUDIT_EVENTS_PENDING':
                raise
            observed = {match[0] for match in reply['matches']}
            if any(str(row.event_id) not in observed and row.delivery_status == 'DELIVERED' for row in batch):
                raise AuditIntegrityError('DELIVERED_EVENT_UNANCHORED') from error


def run_integrity_scan():
    started = timezone.now()
    namespace = settings.EXAM_ARCHIVE_AUDIT_NAMESPACE
    try:
        head, clean = _scan()
    except AuditIntegrityError as error:
        if error.code in UNAVAILABLE:
            logger.error('Exam archive checkpoint verification pending code=%s', error.code)
        elif error.code != 'ANCHORED_EVENT_MISMATCH':
            record_incident(error.code)
        head, clean = None, False
    ExamIntegrityScan.objects.create(namespace=namespace, checkpoint_number=head['number'] if head else 0,
                                     checkpoint_sha256=head['tip'] if head else '', verified=head is not None,
                                     started_at=started, completed_at=timezone.now())
    return clean


def _scan():
    anchor = AuditAnchor()
    head = verify_anchor_inventory(anchor)
    source = ExamSourceSnapshot.objects.select_related(
        'submission__source', 'submission__contest__problem', 'submission__contest__participation',
    )
    bundle = ExamSelectionBundle.objects.filter(status__in=('FROZEN', 'CONFIRMED'))
    artifact = ExamArtifact.objects.filter(state__in=('TEST_VERIFIED', 'VERIFIED')).select_related('bundle')
    render = ExamPdfRenderAttempt.objects.filter(state=ExamPdfRenderAttempt.State.READY).select_related(
        'job__confirmation__bundle', 'job__event',
    )
    event = ExamAuditEvent.objects.filter(event_type__in=EVIDENCE_LINKS)
    checks = [
        _verify_chains(),
        _verify_rows(event, _verify_event_evidence, 'audit_event', lambda row: row.contest_id),
        _verify_rows(source, verify_snapshot, 'source', lambda row: row.contest_id),
        _verify_rows(bundle, verify_bundle, 'bundle', lambda row: row.contest_id),
        _verify_rows(ExamCandidateConfirmation.objects.select_related('bundle'), verify_confirmation,
                     'confirmation', lambda row: row.bundle.contest_id),
        _verify_rows(render, verify_render, 'render', lambda row: row.job.confirmation.bundle.contest_id),
        _verify_rows(artifact, verify_artifact, 'artifact', lambda row: row.bundle.contest_id),
    ]
    _verify_outbox(anchor)
    latest = anchor.query('head')
    if not _covers_checkpoint(anchor, latest, head['number'], head['tip']):
        raise AuditIntegrityError('ANCHOR_ROLLBACK')
    return head, all(checks)


def require_archive_integrity(contest_id, required_events):
    """Verify membership of caller-derived audit events for exact artifacts checked at handoff."""
    if ExamIntegrityIncident.objects.filter(Q(contest__isnull=True) | Q(contest_id=contest_id)).exists():
        raise AuditIntegrityError('ARCHIVE_INTEGRITY_HOLD')
    event_ids = [event.pk for event in required_events]
    if not event_ids or len(set(event_ids)) != len(event_ids):
        raise AuditIntegrityError('RELEASE_EVIDENCE_MISSING')
    anchor = AuditAnchor()
    scan = ExamIntegrityScan.objects.filter(
        namespace=anchor.namespace, started_at__gte=timezone.now() - SCAN_AGE,
    ).order_by('-started_at', '-pk').first()
    if scan is None or not scan.verified:
        raise AuditIntegrityError('INTEGRITY_SCAN_REQUIRED')
    head = anchor.query('head')
    _known_checkpoint(anchor, head)
    for start in range(0, len(event_ids), BATCH_SIZE):
        ids = event_ids[start:start + BATCH_SIZE]
        events = list(ExamAuditEvent.objects.filter(pk__in=ids, contest_id=contest_id))
        if len(events) != len(ids):
            raise AuditIntegrityError('RELEASE_EVIDENCE_MISSING')
        entries = sorted([str(event.pk), audit_commitment(event)] for event in events)
        observed = anchor.query('observe', entries=entries)
        if not _covers_checkpoint(anchor, observed, head['number'], head['tip']):
            raise AuditIntegrityError('ANCHOR_ROLLBACK')
        require_matches(observed, entries)
    if ExamIntegrityIncident.objects.filter(Q(contest__isnull=True) | Q(contest_id=contest_id)).exists():
        raise AuditIntegrityError('ARCHIVE_INTEGRITY_HOLD')
