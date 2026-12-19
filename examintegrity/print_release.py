from django.utils.crypto import constant_time_compare

from examintegrity.audit_wire import AuditIntegrityError
from examintegrity.confirmation_auth import ArchiveAuthError
from examintegrity.integrity_scan import _require_audit, production_artifact_event, require_archive_integrity, \
    verify_bundle, verify_confirmation, verify_render, verify_snapshot
from examintegrity.models import ExamAuditEvent, ExamPrintJob
from examintegrity.print_artifacts import describe_artifact, has_integrity_hold, room_artifacts
from examintegrity.print_verification import verify_print_artifact
from examintegrity.selection_audit import digest_json
from examintegrity.signing_contract import is_digest


PRINT_INTEGRITY_CODES = frozenset({
    'ARTIFACT_INTEGRITY_FAILED', 'PRINT_JOB_PINS_INVALID', 'PRINT_JOB_ARTIFACT_MISSING',
    'PRINT_JOB_ARTIFACT_MISMATCH', 'PRINT_MANIFEST_PINS_MISMATCH', 'EVIDENCE_AUDIT_MISMATCH',
})


def print_job_pins_digest(job, items):
    return digest_json({
        'version': 'print-job-pins-v1',
        'job_id': str(job.pk),
        'contest_id': job.contest_id,
        'room_id': str(job.room_id),
        'actor_id': job.created_by_id,
        'selection_mode': job.selection_mode,
        'problem_code': job.problem_code,
        'request_fingerprint': job.request_fingerprint,
        'reprint_of': str(job.reprint_of_id) if job.reprint_of_id else None,
        'items': [_item_pin(item) for item in items],
    })


def print_job_event(job, event_type, **details):
    return _require_audit(ExamAuditEvent.objects.filter(
        contest_id=job.contest_id, room_id=job.room_id, aggregate_type='print_job', aggregate_id=str(job.pk),
        event_type=event_type,
    ), **details)


def pinned_job_items(job):
    items = list(job.items.order_by('ordinal')[:501])
    if (not 1 <= len(items) <= 500 or any(item.ordinal != index for index, item in enumerate(items, 1)) or
            any(not 1 <= item.copies <= 10 for item in items) or
            job.room.contest_id != job.contest_id):
        raise AuditIntegrityError('PRINT_JOB_PINS_INVALID')
    creation = print_job_event(job, 'PRINT_JOB_CREATED', item_count=len(items),
                               pins_sha256=print_job_pins_digest(job, items))
    if creation.actor_id != job.created_by_id:
        raise AuditIntegrityError('PRINT_JOB_PINS_INVALID')
    return items, creation


def verified_ready_print_job(job):
    package = getattr(job, 'package', None)
    if (job.status != ExamPrintJob.PrintJobStatus.READY_FOR_HANDOFF or package is None or
            not is_digest(package.zip_sha256) or not is_digest(package.manifest_sha256)):
        raise AuditIntegrityError('PRINT_JOB_PINS_INVALID')
    items, created = pinned_job_items(job)
    ready = print_job_event(job, 'PRINT_JOB_READY', zip_sha256=package.zip_sha256,
                            manifest_sha256=package.manifest_sha256, item_count=len(items))
    return package, items, created, ready


def _item_pin(item):
    return (
        item.ordinal, str(item.artifact_id), item.pinned_artifact_version, item.pinned_pdf_sha256,
        item.candidate_exam_number, item.copies, item.problem_scope_snapshot,
    )


def reprint_audit_events(job, items):
    if job.reprint_of_id is None:
        return ()
    original = ExamPrintJob.objects.select_related('contest', 'room', 'package').filter(pk=job.reprint_of_id).first()
    if (original is None or original.pk == job.pk or original.contest_id != job.contest_id or
            original.room_id != job.room_id or original.room.contest_id != job.contest_id):
        raise AuditIntegrityError('PRINT_JOB_PINS_INVALID')
    _, orig_items, orig_created, orig_ready = verified_ready_print_job(original)
    if ((job.selection_mode, job.problem_code) != (original.selection_mode, original.problem_code) or
            [_item_pin(item) for item in items] != [_item_pin(item) for item in orig_items]):
        raise AuditIntegrityError('PRINT_JOB_PINS_INVALID')
    reprint_event = print_job_event(
        job, 'PRINT_REPRINT_REQUESTED',
        original_job_id=str(original.pk),
        original_created_event_id=str(orig_created.pk),
        original_ready_event_id=str(orig_ready.pk),
    )
    reason = reprint_event.sanitized_details.get('reason')
    reason_sha256 = reprint_event.sanitized_details.get('reason_sha256')
    if (reprint_event.actor_id != job.created_by_id or not isinstance(reason, str) or
            reason.strip() != reason or not 5 <= len(reason) <= 1000 or
            not isinstance(reason_sha256, str) or
            not constant_time_compare(reason_sha256, digest_json(reason))):
        raise AuditIntegrityError('PRINT_JOB_PINS_INVALID')
    return reprint_event, orig_created, orig_ready


def pinned_job_artifacts(job, items):
    if has_integrity_hold(job.contest_id):
        raise AuditIntegrityError('ARCHIVE_INTEGRITY_HOLD')
    artifacts = {row.pk: row for row in room_artifacts(job.room).filter(pk__in=[item.artifact_id for item in items])}
    for item in items:
        artifact = artifacts.pop(item.artifact_id, None)
        if artifact is None:
            raise AuditIntegrityError('PRINT_JOB_ARTIFACT_MISSING')
        details, _ = describe_artifact(artifact, job.room, integrity_hold=False)
        if not details['print_eligible']:
            raise ArchiveAuthError('SIGNING_NOT_VERIFIED')
        if (details['version'], details['pdf_sha256'], details['exam_number'], details['problem_scope']) != (
                item.pinned_artifact_version, item.pinned_pdf_sha256, item.candidate_exam_number,
                item.problem_scope_snapshot):
            raise AuditIntegrityError('PRINT_JOB_ARTIFACT_MISMATCH')
        yield item, artifact


def artifact_release_events(artifact):
    bundle = artifact.bundle
    verified_sources = [verify_snapshot(item.snapshot) for item in bundle.print_items]
    verify_render(artifact.render_attempt)
    render = _require_audit(ExamAuditEvent.objects.filter(
        contest_id=bundle.contest_id, room_id=bundle.enrollment.room_id, aggregate_type='pdf_render',
        aggregate_id=str(artifact.render_attempt_id), event_type='PDF_RENDER_READY',
    ), unsigned_pdf_sha256=artifact.render_attempt.unsigned_pdf_sha256,
        selection_digest=artifact.selection_digest, page_count=artifact.page_count)
    return [*verified_sources, verify_bundle(bundle), verify_confirmation(artifact.confirmation),
            render, production_artifact_event(artifact)]


def require_print_release(job, package, manifest):
    current_package, items, created, ready = verified_ready_print_job(job)
    if current_package.pk != package.pk:
        raise AuditIntegrityError('PRINT_JOB_PINS_INVALID')
    if ((manifest.get('job_id'), manifest.get('contest_key'), manifest.get('room_code')) !=
            (str(job.pk), job.contest.key, job.room.room_code) or
            [(row.get('ordinal'), row.get('artifact_id'), row.get('version'), row.get('pdf_sha256'), row.get('copies'))
             for row in manifest.get('items', [])] !=
            [(item.ordinal, str(item.artifact_id), item.pinned_artifact_version, item.pinned_pdf_sha256, item.copies)
             for item in items]):
        raise AuditIntegrityError('PRINT_MANIFEST_PINS_MISMATCH')
    events = {created.pk: created, ready.pk: ready}
    for event in reprint_audit_events(job, items):
        events[event.pk] = event
    for _, artifact in pinned_job_artifacts(job, items):
        verify_print_artifact(artifact)
        for event in artifact_release_events(artifact):
            events[event.pk] = event
    require_archive_integrity(job.contest_id, list(events.values()))
    # The authority lookup is external. Recheck the current dispositions before handing off.
    for _ in pinned_job_artifacts(job, items):
        pass
