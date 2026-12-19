import logging
from uuid import UUID

from celery import current_app
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.crypto import constant_time_compare

from examintegrity.confirmation_auth import ArchiveAuthError
from examintegrity.models import ContestExamSettings, ExamArtifact, ExamPrintJob, ExamPrintJobItem
from examintegrity.print_preview import authorized_print_room, read_print_preview, revalidate_print_preview
from examintegrity.print_release import print_job_pins_digest
from examintegrity.print_reprints import reason_digest, reprint_request_fingerprint, revalidate_reprint_preview
from examintegrity.print_requests import parse_reprint_reason
from examintegrity.print_verification import verify_print_artifact
from examintegrity.selection_audit import digest_json, record_selection_event
from examintegrity.signing_contract import fingerprint

logger = logging.getLogger(__name__)
PRINT_QUEUE = 'exam_print_pack'
PRINT_TASK = 'examintegrity.tasks.package_exam_print_job'
Status = ExamPrintJob.PrintJobStatus
_UNSET = object()


def print_packaging_enabled():
    return bool(getattr(settings, 'EXAM_ARCHIVE_PRINT_PACKAGING_ENABLED', False))


def publish_print_job(job_id):
    try:
        current_app.send_task(PRINT_TASK, args=(str(job_id),), queue=PRINT_QUEUE, retry=False)
    except Exception:
        logger.warning('Could not enqueue archive print job %s', job_id)


def pending_print_job_ids():
    pending = Q(status=Status.CREATED) | Q(status=Status.PREPARING, lease_expires_at__lte=timezone.now())
    return ExamPrintJob.objects.filter(pending).order_by('created_at', 'pk').values_list(
        'pk', flat=True,
    )[:100]


def describe_print_job(job, item_count=None):
    if item_count is None:
        item_count = job.items.count()
    package = getattr(job, 'package', None) if job.status == Status.READY_FOR_HANDOFF else None
    return {
        'job_id': str(job.pk),
        'contest_key': job.contest.key,
        'room_code': job.room.room_code,
        'status': job.status,
        'item_count': item_count,
        'processed_count': item_count if package else 0,
        'failed_count': item_count if job.status == Status.FAILED else 0,
        'download_available': False,
        'reprint_available': False,
        'package_sha256': package.zip_sha256 if package else None,
        'reprint_of_job_id': str(job.reprint_of_id) if job.reprint_of_id else None,
        'created_at': job.created_at.isoformat(),
        'physically_printed': False,
    }


def _verify_artifacts(items):
    pins = {item['artifact_id']: (item['version'], item['pdf_sha256']) for item in items}
    artifacts = ExamArtifact.objects.filter(pk__in=pins).select_related(
        'bundle', 'signing_profile', 'render_attempt__job', 'evidence',
    ).defer('evidence__signed_pdf_bytes', 'render_attempt__unsigned_pdf_bytes')
    for artifact in artifacts.iterator(chunk_size=40):
        if pins.pop(str(artifact.pk)) != (artifact.version, artifact.pdf_sha256):
            raise ArchiveAuthError('PREVIEW_EXPIRED')
        verify_print_artifact(artifact)
    if pins:
        raise ArchiveAuthError('PREVIEW_EXPIRED')


def _parse_reprint_uuid(value):
    try:
        if not isinstance(value, str) or len(value) != 36 or str(UUID(value)) != value.lower():
            raise ValueError
        return UUID(value)
    except ValueError:
        raise ArchiveAuthError('PREVIEW_EXPIRED') from None


def execute_create_print_job(request, contest_key, token, idem_key, reason=_UNSET):
    # A committed response may be recovered after expiry. Creation always uses a fresh preview.
    payload = read_print_preview(request, token, max_age=None)
    is_reprint = payload.get('kind') == 'reprint'
    if is_reprint:
        if reason is _UNSET:
            raise ArchiveAuthError('INVALID_SELECTION')
        normalized_reason = parse_reprint_reason(reason)
        expected_digest = payload.get('reason_sha256')
        if (not isinstance(expected_digest, str) or
                not constant_time_compare(reason_digest(normalized_reason), expected_digest)):
            raise ArchiveAuthError('INVALID_SELECTION')
    else:
        if reason is not _UNSET:
            raise ArchiveAuthError('INVALID_SELECTION')
        normalized_reason = None
    return _create_print_job(request, contest_key, token, idem_key, payload, normalized_reason)


def lock_print_actor(actor):
    current_superuser = get_user_model().objects.select_for_update().filter(
        pk=actor.pk, is_active=True,
    ).values_list('is_superuser', flat=True).first()
    if current_superuser is None or current_superuser != actor.is_superuser:
        raise ArchiveAuthError('PRINT_PERMISSION_DENIED')


@transaction.atomic
def _create_print_job(request, contest_key, token, idem_key, payload, normalized_reason=None):
    actor = request.user
    lock_print_actor(actor)
    scope = payload.get('scope')
    if not isinstance(scope, dict) or 'contest' not in scope or 'room' not in scope:
        raise ArchiveAuthError('PREVIEW_EXPIRED')
    config = ContestExamSettings.objects.select_for_update().filter(contest_id=scope['contest'], enabled=True).first()
    if config is None:
        raise ArchiveAuthError('PRINT_PERMISSION_DENIED')
    is_reprint = payload.get('kind') == 'reprint'
    room_code = payload.get('room_code') if is_reprint else payload['selection']['room_code']
    room = authorized_print_room(actor, contest_key, room_code)
    if config.contest_id != room.contest_id or scope['room'] != str(room.pk):
        raise ArchiveAuthError('PRINT_PERMISSION_DENIED')

    key_fields = {'created_by': actor, 'contest_id': room.contest_id,
                  'idempotency_key': fingerprint(idem_key.encode('ascii'))}
    if is_reprint:
        original_uuid = _parse_reprint_uuid(payload.get('original_job_id'))
        if not isinstance(payload.get('pins'), str):
            raise ArchiveAuthError('PREVIEW_EXPIRED')
        request_fingerprint = reprint_request_fingerprint(
            room, str(original_uuid), payload['pins'], normalized_reason,
        )
    else:
        request_fingerprint = digest_json([str(room.pk), payload['selection'], payload['pins']])
    previous = ExamPrintJob.objects.select_related('contest', 'room').filter(**key_fields).first()
    if previous is not None:
        if previous.request_fingerprint != request_fingerprint:
            raise ArchiveAuthError('IDEMPOTENCY_CONFLICT')
        return describe_print_job(previous)

    if is_reprint:
        source = ExamPrintJob.objects.select_for_update().filter(
            pk=original_uuid, contest_id=room.contest_id, room_id=room.pk,
        ).first()
        if source is None:
            raise ArchiveAuthError('PRINT_PERMISSION_DENIED')
        room, source, items, orig_created, orig_ready = revalidate_reprint_preview(request, contest_key, token, source)
        _verify_artifacts(items)
        # Permissions, holds, dispositions and source state can change while the approved verifier runs.
        room, source, items, orig_created, orig_ready = revalidate_reprint_preview(request, contest_key, token, source)
        selection_mode, problem_code, reprint_of_id = source.selection_mode, source.problem_code, source.pk
        extra_event = ('PRINT_REPRINT_REQUESTED', {
            'reason': normalized_reason,
            'reason_sha256': reason_digest(normalized_reason),
            'original_job_id': str(source.pk),
            'original_created_event_id': str(orig_created.pk),
            'original_ready_event_id': str(orig_ready.pk),
        })
    else:
        room, normalized, items = revalidate_print_preview(request, contest_key, token)
        _verify_artifacts(items)
        # Permissions, holds and dispositions can change while the approved verifier runs.
        revalidate_print_preview(request, contest_key, token)
        selection_mode = normalized['selection_mode']
        problem_code = normalized['problem_code'] or ''
        reprint_of_id = None
        for item in items:
            item['copies'] = normalized['copies_per_item']
        extra_event = None

    job = ExamPrintJob.objects.create(
        **key_fields, room=room, selection_mode=selection_mode, problem_code=problem_code,
        reprint_of_id=reprint_of_id, request_fingerprint=request_fingerprint, created_at=timezone.now(),
    )
    job_items = [
        ExamPrintJobItem(job=job, ordinal=ordinal, artifact_id=item['artifact_id'],
                         pinned_artifact_version=item['version'], pinned_pdf_sha256=item['pdf_sha256'],
                         candidate_exam_number=item['exam_number'], copies=item['copies'],
                         problem_scope_snapshot=item['problem_scope'])
        for ordinal, item in enumerate(items, 1)
    ]
    ExamPrintJobItem.objects.bulk_create(job_items)
    record_selection_event(
        contest_id=room.contest_id, room_id=room.pk, actor_id=actor.pk, aggregate_type='print_job',
        aggregate_id=str(job.pk), event_type='PRINT_JOB_CREATED',
        details={'item_count': len(job_items), 'pins_sha256': print_job_pins_digest(job, job_items)},
    )
    if extra_event is not None:
        event_type, details = extra_event
        record_selection_event(
            contest_id=room.contest_id, room_id=room.pk, actor_id=actor.pk, aggregate_type='print_job',
            aggregate_id=str(job.pk), event_type=event_type, details=details,
        )
    if print_packaging_enabled():
        transaction.on_commit(lambda: publish_print_job(job.pk))
    return describe_print_job(job, item_count=len(job_items))
