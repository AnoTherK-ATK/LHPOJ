from contextlib import ExitStack

from django.db import transaction
from django.db.models import Count
from django.http import FileResponse, JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from examintegrity.audit_delivery import record_incident
from examintegrity.audit_wire import AuditIntegrityError
from examintegrity.confirmation_auth import ArchiveAuthError
from examintegrity.models import ExamAuditEvent, ExamPrintJob, ExamRoom
from examintegrity.pdf_profiles import PdfRenderError
from examintegrity.policy import ArchiveAction, can_access, can_view_print_jobs
from examintegrity.print_artifacts import has_integrity_hold
from examintegrity.print_jobs import Status, describe_print_job, lock_print_actor
from examintegrity.print_package import PrintPackageError, open_verified_print_package
from examintegrity.print_preview import print_session
from examintegrity.print_release import PRINT_INTEGRITY_CODES, require_print_release
from examintegrity.print_requests import checked_print_note, valid_code
from examintegrity.print_views import create_print_job
from examintegrity.print_worker import lock_print_job, record_print_job_event
from examintegrity.selection_requests import json_payload
from examintegrity.signing_contract import SigningError

PAGE_SIZE = 40
_DOWNLOAD = ArchiveAction.PRINT_DOWNLOAD
_CREATE = ArchiveAction.PRINT_CREATE
_ACK_TYPES = ('HANDOFF_RECEIVED', 'PHYSICAL_PRINT_REPORTED')
_EVIDENCE_ERRORS = (ArchiveAuthError, AuditIntegrityError, PdfRenderError, PrintPackageError, SigningError, OSError)


def _allows(actor, room, action):
    if action is None:
        return can_view_print_jobs(actor, room)
    return can_access(actor, action, contest=room.contest, room=room)


def _authorize(request, job, action):
    print_session(request)
    if job.room.contest_id != job.contest_id or not _allows(request.user, job.room, action):
        raise ArchiveAuthError('PRINT_PERMISSION_DENIED')


def _job(request, contest_key, job_id, action=None):
    print_session(request)
    job = ExamPrintJob.objects.select_related('room__contest', 'contest', 'package').filter(
        contest__key=contest_key, contest__exam_settings__enabled=True, pk=job_id,
    ).first()
    if job is None:
        raise ArchiveAuthError('NOT_FOUND')
    _authorize(request, job, action)
    return job


def _page(request):
    value = request.GET.get('page', '1')
    if not value.isascii() or not value.isdecimal() or len(value) > 6 or int(value) < 1:
        raise ArchiveAuthError('INVALID_CURSOR')
    return int(value)


def _audits(job):
    return ExamAuditEvent.objects.filter(contest_id=job.contest_id, room_id=job.room_id,
                                         aggregate_type='print_job', aggregate_id=str(job.pk))


def _describe(request, job, item_count=None):
    data = describe_print_job(job, item_count)
    held = has_integrity_hold(job.contest_id)
    data['download_available'] = bool(data['package_sha256'] and _allows(request.user, job.room, _DOWNLOAD) and
                                      not held)
    data['reprint_available'] = bool(data['package_sha256'] and _allows(request.user, job.room, _CREATE) and
                                     not held)
    data['physically_printed'] = _audits(job).filter(
        event_type='PRINT_HANDOFF_ACK', sanitized_details__kind='PHYSICAL_PRINT_REPORTED',
    ).exists()
    return data


@never_cache
@require_http_methods(['GET', 'POST'])
def print_jobs(request, contest_key):
    if request.method == 'POST':
        return create_print_job(request, contest_key)
    try:
        print_session(request)
        page = _page(request)
        room_code = request.GET.get('room_code')
        rooms = ExamRoom.objects.select_related('contest').filter(
            contest__key=contest_key, contest__exam_settings__enabled=True,
        )
        if room_code is not None:
            if not valid_code(room_code):
                raise ArchiveAuthError('INVALID_SELECTION')
            rooms = rooms.filter(room_code=room_code)
        scopes = [room.pk for room in rooms if _allows(request.user, room, None)]
        if not scopes:
            raise ArchiveAuthError('PRINT_PERMISSION_DENIED')
        start = (page - 1) * PAGE_SIZE
        jobs = list(ExamPrintJob.objects.filter(contest__key=contest_key, room_id__in=scopes).select_related(
            'contest', 'room__contest', 'package',
        ).annotate(item_count=Count('items')).order_by('-created_at', '-pk')[start:start + PAGE_SIZE + 1])
        return JsonResponse({'results': [_describe(request, job, job.item_count) for job in jobs[:PAGE_SIZE]],
                             'next': str(page + 1) if len(jobs) > PAGE_SIZE else None})
    except ArchiveAuthError as error:
        return error.as_response()


@never_cache
@require_GET
def print_job_detail(request, contest_key, job_id):
    try:
        return JsonResponse(_describe(request, _job(request, contest_key, job_id)))
    except ArchiveAuthError as error:
        return error.as_response()


def _package(job):
    package = getattr(job, 'package', None)
    if job.status != Status.READY_FOR_HANDOFF or package is None:
        raise ArchiveAuthError('PRINT_JOB_NOT_READY')
    return package


def _open_package(stack, package):
    return stack.enter_context(open_verified_print_package(
        package.zip_ref, zip_sha256=package.zip_sha256, manifest_sha256=package.manifest_sha256,
    ))


def _release_error(error, job):
    code = getattr(error, 'code', None)
    if job is not None and code in PRINT_INTEGRITY_CODES:
        record_incident(code, contest_id=job.contest_id, target_kind='print_job', target_id=str(job.pk))
    if isinstance(error, ArchiveAuthError):
        return error.as_response()
    if isinstance(error, OSError) or code in {
        'PRINT_STORAGE_UNAVAILABLE', 'PRINT_SIGNER_UNAVAILABLE', 'PRINT_PACKAGE_UNAVAILABLE',
    }:
        return ArchiveAuthError('PRINT_PACKAGE_UNAVAILABLE').as_response()
    return ArchiveAuthError('ARTIFACT_INTEGRITY_FAILED').as_response()


@transaction.atomic
def _release(request, job, package, manifest, *, event_type=None, **details):
    lock_print_actor(request.user)
    job = lock_print_job(job)
    _authorize(request, job, _DOWNLOAD)
    current = _package(job)
    if (current.pk, current.zip_sha256, current.manifest_sha256) != (
            package.pk, package.zip_sha256, package.manifest_sha256):
        raise ArchiveAuthError('ARTIFACT_INTEGRITY_FAILED')
    require_print_release(job, current, manifest)
    _authorize(request, job, _DOWNLOAD)
    if event_type:
        return record_print_job_event(job, event_type, actor_id=request.user.pk, zip_sha256=current.zip_sha256,
                                      **details)
    return None


@never_cache
@require_GET
def download_print_job(request, contest_key, job_id):
    job = None
    try:
        job = _job(request, contest_key, job_id, _DOWNLOAD)
        package = _package(job)
        with ExitStack() as resources:
            stream, manifest = _open_package(resources, package)
            _release(request, job, package, manifest, event_type='PRINT_DOWNLOADED')
            response = FileResponse(stream, as_attachment=True, filename=f'exam-print-{job.pk}.zip',
                                    content_type='application/zip')
            response._resource_closers.append(resources.pop_all().close)
            return response
    except _EVIDENCE_ERRORS as error:
        return _release_error(error, job)


@never_cache
@require_GET
def print_job_manifest(request, contest_key, job_id):
    job = None
    try:
        job = _job(request, contest_key, job_id, _DOWNLOAD)
        package = _package(job)
        with ExitStack() as resources:
            _, manifest = _open_package(resources, package)
            _release(request, job, package, manifest)
        return JsonResponse(dict(manifest, manifest_sha256=package.manifest_sha256, signature_reference='manifest.sig'))
    except _EVIDENCE_ERRORS as error:
        return _release_error(error, job)


def _checked_note(note, minimum):
    return checked_print_note(note, minimum)


@never_cache
@require_POST
@csrf_protect
def cancel_print_job(request, contest_key, job_id):
    try:
        job = _job(request, contest_key, job_id, _CREATE)
        payload = json_payload(request, required=('reason',), max_bytes=8192)
        reason = _checked_note(payload['reason'], 5)
        with transaction.atomic():
            lock_print_actor(request.user)
            job = lock_print_job(job)
            _authorize(request, job, _CREATE)
            if job.status not in (Status.CREATED, Status.PREPARING):
                raise ArchiveAuthError('PRINT_JOB_CANNOT_CANCEL')
            job.status = Status.CANCELLED
            job.lease_expires_at = None
            job.save(update_fields=['status', 'lease_expires_at'])
            record_print_job_event(job, 'PRINT_JOB_CANCELLED', actor_id=request.user.pk, reason=reason)
        return JsonResponse(_describe(request, job))
    except ArchiveAuthError as error:
        return error.as_response()


@never_cache
@require_POST
@csrf_protect
def acknowledge_print_job(request, contest_key, job_id):
    job = None
    try:
        job = _job(request, contest_key, job_id, _DOWNLOAD)
        payload = json_payload(request, required=('event_type', 'note'), max_bytes=8192)
        kind = payload['event_type']
        if kind not in _ACK_TYPES:
            raise ArchiveAuthError('INVALID_SELECTION')
        note = _checked_note(payload['note'], 1)
        package = _package(job)
        with ExitStack() as resources:
            _, manifest = _open_package(resources, package)
            audit = _release(request, job, package, manifest, event_type='PRINT_HANDOFF_ACK', kind=kind, note=note)
        return JsonResponse({'event_id': str(audit.pk), 'recorded_at': audit.timestamp.isoformat()}, status=201)
    except _EVIDENCE_ERRORS as error:
        return _release_error(error, job)


@never_cache
@require_GET
def print_job_audit(request, contest_key, job_id):
    try:
        job = _job(request, contest_key, job_id)
        start = (_page(request) - 1) * PAGE_SIZE
        rows = list(_audits(job).order_by('timestamp', 'pk')[start:start + PAGE_SIZE + 1])
        return JsonResponse({'results': [
            {'event_id': str(row.pk), 'event_type': row.event_type, 'actor_id': row.actor_id,
             'recorded_at': row.timestamp.isoformat(), 'object_id': row.aggregate_id, 'event_hash': row.event_hash}
            for row in rows[:PAGE_SIZE]
        ], 'next': str(start // PAGE_SIZE + 2) if len(rows) > PAGE_SIZE else None})
    except ArchiveAuthError as error:
        return error.as_response()
