import logging
from datetime import timedelta

from django.db import transaction
from django.db.models import Exists, OuterRef, Q, Subquery
from django.utils import timezone

from examintegrity.confirmation_auth import ArchiveAuthError
from examintegrity.models import ExamPdfRenderAttempt, ExamPdfRenderJob, ExamSelectionBundle
from examintegrity.pdf_document import pdf_html
from examintegrity.pdf_profiles import PdfRenderError, hash_bytes
from examintegrity.pdf_runner import render_pdf
from examintegrity.selection_audit import record_selection_event

logger = logging.getLogger(__name__)
State = ExamPdfRenderAttempt.State
RENDER_LEASE = timedelta(seconds=90)
RETRY_DELAY = timedelta(seconds=30)
MAX_ATTEMPTS = 3
RETRY_ERRORS = {'LEASE_EXPIRED', 'RENDER_PROCESS', 'RENDERER_UNAVAILABLE'}


def _finish(attempt, bundle, now, *, output=None, error=''):
    fields = {'state': State.FAILED, 'error_code': error, 'finished_at': now}
    if output is not None:
        pdf, pages, template_hash, context_hash = output
        fields = {
            'state': State.READY, 'finished_at': now, 'page_count': pages, 'template_sha256': template_hash,
            'source_context_sha256': context_hash, 'unsigned_pdf_sha256': hash_bytes(pdf),
            'unsigned_pdf_bytes': pdf,
        }
    if not ExamPdfRenderAttempt.objects.filter(pk=attempt.pk, state=State.RUNNING).update(**fields):
        return False
    details = {'bundle_id': str(bundle.pk), 'job_id': str(attempt.job_id), 'version': attempt.version,
               'selection_digest': bundle.selection_digest, 'template_version': bundle.template_version,
               'canonicalizer_version': bundle.canonicalizer_version}
    if output is not None:
        details['preview_matched'] = 'preview_context_sha256' in attempt.job.event.sanitized_details
    details.update({key: value for key, value in fields.items() if key not in ('unsigned_pdf_bytes', 'finished_at')})
    record_selection_event(
        contest_id=bundle.contest_id, room_id=bundle.enrollment.room_id, actor_id=None,
        aggregate_type='pdf_render', aggregate_id=str(attempt.pk), event_type='PDF_RENDER_' + fields['state'],
        details=details,
    )
    return True


def _current(bundle, confirmation):
    return (
        bundle.status == ExamSelectionBundle.BundleStatus.CONFIRMED and
        bundle.selection_digest == confirmation.selection_digest and
        not ExamSelectionBundle.objects.filter(supersedes_bundle=bundle).exists()
    )


@transaction.atomic
def claim_pdf_attempt(job_id):
    job = ExamPdfRenderJob.objects.select_related('confirmation').filter(pk=job_id).first()
    if job is None:
        return None
    bundle = ExamSelectionBundle.objects.select_for_update().get(pk=job.confirmation.bundle_id)
    previous = job.attempts.defer('unsigned_pdf_bytes').order_by('-version').first()
    now = timezone.now()
    if not _current(bundle, job.confirmation):
        if previous and previous.state == State.RUNNING and previous.lease_expires_at <= now:
            _finish(previous, bundle, now, error='BUNDLE_REPLACED')
        return None
    if previous is not None:
        if previous.state == State.READY:
            return None
        if previous.state == State.RUNNING:
            if previous.lease_expires_at > now:
                return None
            _finish(previous, bundle, now, error='LEASE_EXPIRED')
        elif previous.error_code not in RETRY_ERRORS or previous.finished_at > now - RETRY_DELAY:
            return None
        if previous.version >= MAX_ATTEMPTS:
            return None
    return ExamPdfRenderAttempt.objects.create(
        job=job, version=1 if previous is None else previous.version + 1,
        created_at=now, lease_expires_at=now + RENDER_LEASE,
    )


@transaction.atomic
def finish_pdf_attempt(attempt_id, *, output=None, error=''):
    attempt = ExamPdfRenderAttempt.objects.select_related('job__confirmation').defer('unsigned_pdf_bytes').get(
        pk=attempt_id,
    )
    confirmation = attempt.job.confirmation
    bundle = ExamSelectionBundle.objects.select_for_update().get(pk=confirmation.bundle_id)
    attempt.refresh_from_db(fields=['state'])
    now = timezone.now()
    if attempt.state != State.RUNNING or attempt.lease_expires_at <= now:
        return False
    if not _current(bundle, confirmation):
        output, error = None, 'BUNDLE_REPLACED'
    return _finish(attempt, bundle, now, output=output, error=error)


def render_confirmed_pdf(job_id):
    attempt = claim_pdf_attempt(job_id)
    if attempt is None:
        return
    confirmation = attempt.job.confirmation
    try:
        event = attempt.job.event
        markup, ink, template_hash, context_hash = pdf_html(confirmation.bundle, confirmation=confirmation, event=event)
        details = event.sanitized_details
        if ('preview_template_sha256' in details or 'preview_context_sha256' in details) and (
            details.get('preview_template_sha256') != template_hash or
            details.get('preview_context_sha256') != context_hash
        ):
            raise PdfRenderError('PREVIEW_MISMATCH')
        pdf, pages = render_pdf(markup, ink)
    except ArchiveAuthError as error:
        finish_pdf_attempt(attempt.pk, error=error.code)
    except PdfRenderError as error:
        finish_pdf_attempt(attempt.pk, error=error.code)
    else:
        finish_pdf_attempt(attempt.pk, output=(pdf, pages, template_hash, context_hash))


def pending_pdf_job_ids(limit=100):
    now = timezone.now()
    latest = ExamPdfRenderAttempt.objects.filter(job=OuterRef('pk')).order_by('-version')
    superseded = ExamSelectionBundle.objects.filter(supersedes_bundle=OuterRef('confirmation__bundle_id'))
    return ExamPdfRenderJob.objects.annotate(
        replaced=Exists(superseded),
        latest_state=Subquery(latest.values('state')[:1]),
        latest_version=Subquery(latest.values('version')[:1]),
        lease_until=Subquery(latest.values('lease_expires_at')[:1]),
        latest_finished=Subquery(latest.values('finished_at')[:1]),
        latest_error=Subquery(latest.values('error_code')[:1]),
    ).filter(confirmation__bundle__status='CONFIRMED').filter(
        Q(latest_state=State.RUNNING, lease_until__lte=now) | (Q(replaced=False) & (
            Q(latest_state__isnull=True) |
            Q(latest_state=State.FAILED, latest_version__lt=MAX_ATTEMPTS, latest_error__in=RETRY_ERRORS,
              latest_finished__lte=now - RETRY_DELAY)
        )),
    ).order_by('event__timestamp', 'pk').values_list('pk', flat=True)[:limit]
