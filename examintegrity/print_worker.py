import re
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from examintegrity.audit_delivery import record_incident
from examintegrity.audit_wire import AuditIntegrityError
from examintegrity.confirmation_auth import ArchiveAuthError
from examintegrity.models import ContestExamSettings, ExamPrintJob, ExamPrintPackage
from examintegrity.pdf_profiles import PdfRenderError
from examintegrity.print_jobs import Status
from examintegrity.print_package import PrintPackageError, build_print_package, get_print_package_adapter, \
    open_verified_print_package
from examintegrity.print_release import PRINT_INTEGRITY_CODES, pinned_job_artifacts, pinned_job_items, \
    reprint_audit_events
from examintegrity.print_verification import verify_print_artifact
from examintegrity.selection_audit import record_selection_event
from examintegrity.signing_contract import SigningError

LEASE = timedelta(minutes=15)
_OPAQUE_REFERENCE = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,239}')


def record_print_job_event(job, event_type, *, actor_id=None, **details):
    return record_selection_event(
        contest_id=job.contest_id, room_id=job.room_id, actor_id=actor_id, aggregate_type='print_job',
        aggregate_id=str(job.pk), event_type=event_type, details=details,
    )


def lock_print_job(job):
    ContestExamSettings.objects.select_for_update().get(contest_id=job.contest_id)
    return ExamPrintJob.objects.select_for_update().get(pk=job.pk)


@transaction.atomic
def _claim(job):
    job = lock_print_job(job)
    now = timezone.now()
    if job.status == Status.PREPARING and job.lease_expires_at and job.lease_expires_at > now:
        return None
    if job.status not in (Status.CREATED, Status.PREPARING):
        return None
    job.lease_expires_at = now + LEASE
    job.status = Status.PREPARING
    job.save(update_fields=['status', 'lease_expires_at'])
    record_print_job_event(job, 'PRINT_JOB_PREPARING')
    return job.lease_expires_at


def _owns_lease(job, lease):
    return job.status == Status.PREPARING and job.lease_expires_at == lease and timezone.now() < lease


@transaction.atomic
def _ready(job, lease, items, ref, zip_sha256, manifest_sha256):
    job = lock_print_job(job)
    if not _owns_lease(job, lease):
        return False
    current_items, _ = pinned_job_items(job)
    if [row.pk for row in items] != [row.pk for row in current_items]:
        raise AuditIntegrityError('PRINT_JOB_PINS_INVALID')
    reprint_audit_events(job, current_items)
    for _ in pinned_job_artifacts(job, current_items):
        pass
    ExamPrintPackage.objects.create(
        job=job, zip_ref=ref, zip_sha256=zip_sha256, manifest_ref=f'{ref}#manifest.json',
        manifest_sha256=manifest_sha256, manifest_signature_ref=f'{ref}#manifest.sig', created_at=timezone.now(),
    )
    job.status = Status.READY_FOR_HANDOFF
    job.lease_expires_at = None
    job.save(update_fields=['status', 'lease_expires_at'])
    record_print_job_event(job, 'PRINT_JOB_READY', zip_sha256=zip_sha256, manifest_sha256=manifest_sha256,
                           item_count=len(items))
    return True


@transaction.atomic
def _fail(job, lease, code):
    job = lock_print_job(job)
    if not _owns_lease(job, lease):
        return
    job.status = Status.FAILED
    job.lease_expires_at = None
    job.failure_code = code
    job.save(update_fields=['status', 'lease_expires_at', 'failure_code'])
    record_print_job_event(job, 'PRINT_JOB_FAILED', failure_code=code)


def package_print_job(job_id):
    job = ExamPrintJob.objects.filter(pk=job_id).first()
    if job is None:
        return False
    lease = _claim(job)
    if lease is None:
        return False
    try:
        adapter = get_print_package_adapter()
        items, _ = pinned_job_items(job)
        reprint_audit_events(job, items)
        verified = ((item, artifact, verify_print_artifact(artifact))
                    for item, artifact in pinned_job_artifacts(job, items))
        with build_print_package(job, verified) as (stream, zip_sha256, manifest_sha256):
            ref = adapter.publish_package(stream, job_id=str(job.pk), zip_sha256=zip_sha256)
            if not isinstance(ref, str) or not _OPAQUE_REFERENCE.fullmatch(ref):
                raise PrintPackageError('PRINT_STORAGE_UNAVAILABLE')
        with open_verified_print_package(ref, zip_sha256=zip_sha256, manifest_sha256=manifest_sha256):
            return _ready(job, lease, items, ref, zip_sha256, manifest_sha256)
    except (ArchiveAuthError, AuditIntegrityError, PdfRenderError, PrintPackageError, SigningError, OSError) as error:
        code = getattr(error, 'code', 'PRINT_STORAGE_UNAVAILABLE')
        if code in PRINT_INTEGRITY_CODES:
            record_incident(code, contest_id=job.contest_id, target_kind='print_job', target_id=str(job.pk))
        _fail(job, lease, code)
        return False
