from django.utils.crypto import constant_time_compare

from examintegrity.audit_wire import AuditIntegrityError
from examintegrity.confirmation_auth import ArchiveAuthError
from examintegrity.models import ExamPrintJob
from examintegrity.policy import ArchiveAction, can_access
from examintegrity.print_artifacts import describe_artifact
from examintegrity.print_preview import artifact_preview_pin, mint_print_preview, print_session, read_print_preview, \
    revalidate_preview_scope
from examintegrity.print_release import pinned_job_artifacts, print_job_pins_digest, verified_ready_print_job
from examintegrity.print_requests import Mode, valid_code
from examintegrity.selection_audit import digest_json


def reason_digest(reason):
    return digest_json(reason)


def _open_reprint_source(actor, contest_key, job_id):
    job = ExamPrintJob.objects.select_related('room__contest__exam_settings', 'contest', 'package').filter(
        contest__key=contest_key, contest__exam_settings__enabled=True, pk=job_id,
    ).first()
    if (job is None or job.room.contest_id != job.contest_id or
            not can_access(actor, ArchiveAction.PRINT_CREATE, contest=job.room.contest, room=job.room)):
        raise ArchiveAuthError('PRINT_PERMISSION_DENIED')
    return job


def _resolve_reprint_source(job):
    if job.status != ExamPrintJob.PrintJobStatus.READY_FOR_HANDOFF or getattr(job, 'package', None) is None:
        raise ArchiveAuthError('PRINT_JOB_NOT_READY')
    try:
        package, job_items, created, ready = verified_ready_print_job(job)
        items, item_pins = [], []
        for job_item, artifact in pinned_job_artifacts(job, job_items):
            details, _ = describe_artifact(artifact, job.room, integrity_hold=False)
            items.append(dict(details, ordinal=job_item.ordinal, copies=job_item.copies))
            item_pins.append([job_item.ordinal, job_item.copies, artifact_preview_pin(artifact, details)])
    except AuditIntegrityError:
        raise ArchiveAuthError('ARTIFACT_INTEGRITY_FAILED') from None
    pins = digest_json({
        'version': 'reprint-pins-v1',
        'original_job_id': str(job.pk),
        'contest_id': job.contest_id,
        'room_id': str(job.room_id),
        'selection_mode': job.selection_mode,
        'problem_code': job.problem_code,
        'pins_sha256': print_job_pins_digest(job, job_items),
        'package': [str(package.pk), package.zip_sha256, package.manifest_sha256],
        'events': [[str(created.pk), created.event_hash], [str(ready.pk), ready.event_hash]],
        'artifacts': item_pins,
    })
    return items, pins, created, ready


def summarize_reprint(job, items):
    mode = job.selection_mode
    copies_values = {item['copies'] for item in items}
    return {
        'original_job_id': str(job.pk),
        'room_code': job.room.room_code,
        'selection_mode': mode,
        'problem_code': job.problem_code or None,
        'copies_per_item': copies_values.pop() if len(copies_values) == 1 else None,
        'artifact_count': len(items),
        'pdf_count': len(items),
        'total_pages': sum(item['page_count'] * item['copies'] for item in items),
        'full_bundle_warning': mode == Mode.FILTER_CANDIDATES_WITH_PROBLEM and any(
            len(item['problem_scope']) > 1 for item in items
        ),
        'required_exact_artifact_scope': mode == Mode.SINGLE_PROBLEM,
    }


def reprint_request_fingerprint(room, original_job_id, pins, reason):
    return digest_json(['reprint-v1', str(room.pk), original_job_id, pins, reason_digest(reason)])


def issue_reprint_preview(request, contest_key, job_id, reason):
    session = print_session(request)
    job = _open_reprint_source(request.user, contest_key, job_id)
    items, pins, _, _ = _resolve_reprint_source(job)
    token = mint_print_preview(
        request, job.room, session, kind='reprint', room_code=job.room.room_code,
        original_job_id=str(job.pk), reason_sha256=reason_digest(reason), pins=pins,
    )
    return token, summarize_reprint(job, items), items


def revalidate_reprint_preview(request, contest_key, token, source):
    payload = read_print_preview(request, token)
    room_code = payload.get('room_code')
    if (payload.get('kind') != 'reprint' or not valid_code(room_code) or
            payload.get('original_job_id') != str(source.pk) or
            not isinstance(payload.get('pins'), str)):
        raise ArchiveAuthError('PREVIEW_EXPIRED')
    room = revalidate_preview_scope(request, contest_key, room_code, payload)
    if source.contest_id != room.contest_id or source.room_id != room.pk or source.room.contest_id != room.contest_id:
        raise ArchiveAuthError('PRINT_PERMISSION_DENIED')
    fresh_source = ExamPrintJob.objects.select_related('contest', 'room', 'package').get(pk=source.pk)
    items, pins, created, ready = _resolve_reprint_source(fresh_source)
    if not constant_time_compare(payload['pins'], pins):
        raise ArchiveAuthError('PREVIEW_EXPIRED')
    return room, fresh_source, items, created, ready
