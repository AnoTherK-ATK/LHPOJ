import hashlib
import logging
from datetime import timedelta

from celery import shared_task
from django.db import transaction
from django.utils import timezone

from examintegrity.audit_anchor import anchor_enabled
from examintegrity.audit_delivery import deliver_audit_batch
from examintegrity.integrity_scan import run_integrity_scan
from examintegrity.models import ExamJudgeDispatch
from examintegrity.pdf_jobs import pending_pdf_job_ids, render_confirmed_pdf
from examintegrity.pdf_runner import renderer_enabled
from examintegrity.print_jobs import PRINT_QUEUE, pending_print_job_ids, print_packaging_enabled, publish_print_job
from examintegrity.signing_adapter import signing_enabled
from examintegrity.signing_jobs import pending_signing_render_ids, sign_ready_render
from judge.judgeapi import judge_submission

logger = logging.getLogger(__name__)


@shared_task(ignore_result=True)
def dispatch_exam_submission(dispatch_id):
    with transaction.atomic():
        dispatch = ExamJudgeDispatch.objects.select_for_update().get(pk=dispatch_id)
        now = timezone.now()
        if dispatch.dispatched_at or dispatch.next_attempt_at is None or dispatch.next_attempt_at > now:
            return
        # A committed lease lets another worker retry after a crash without holding SQL locks over the bridge call.
        dispatch.next_attempt_at = now + timedelta(minutes=1)
        dispatch.save(update_fields=['next_attempt_at'])

    snapshot = dispatch.snapshot
    submission = snapshot.submission
    if submission.status == 'QU' and submission.rejudged_date is None:
        data = bytes(snapshot.source_bytes) if snapshot.source_bytes is not None else b''
        if (snapshot.source_bytes is None or len(data) != snapshot.byte_length or
                hashlib.sha256(data).hexdigest() != snapshot.source_sha256):
            logger.error('Archive source integrity check failed for snapshot %s', snapshot.pk)
            ExamJudgeDispatch.objects.filter(pk=dispatch.pk).update(next_attempt_at=None)
            return
        if not judge_submission(submission, judge_id=dispatch.preferred_judge or None,
                                initial_source=data.decode('utf-8')):
            return
    ExamJudgeDispatch.objects.filter(pk=dispatch.pk).update(dispatched_at=timezone.now(), next_attempt_at=None)


@shared_task(ignore_result=True)
def enqueue_pending_exam_submissions():
    pending = ExamJudgeDispatch.objects.filter(dispatched_at__isnull=True, next_attempt_at__lte=timezone.now())
    for dispatch_id in pending.order_by('next_attempt_at', 'pk').values_list('pk', flat=True)[:100]:
        dispatch_exam_submission.delay(str(dispatch_id))


@shared_task(ignore_result=True, queue='exam_pdf', acks_late=True, reject_on_worker_lost=True)
def render_exam_pdf(job_id):
    if renderer_enabled():
        render_confirmed_pdf(job_id)


@shared_task(ignore_result=True, queue='exam_pdf')
def enqueue_pending_exam_pdfs():
    if renderer_enabled():
        for job_id in pending_pdf_job_ids():
            render_exam_pdf.delay(str(job_id))


@shared_task(ignore_result=True, queue='exam_signing', acks_late=True, reject_on_worker_lost=True)
def sign_exam_render(render_id):
    if signing_enabled():
        sign_ready_render(render_id)


@shared_task(ignore_result=True, queue='exam_signing')
def enqueue_pending_exam_signatures():
    if signing_enabled():
        for render_id in pending_signing_render_ids():
            sign_exam_render.delay(str(render_id))


@shared_task(ignore_result=True, queue='exam_audit', acks_late=True)
def deliver_exam_archive_audit():
    if anchor_enabled():
        deliver_audit_batch()


@shared_task(ignore_result=True, queue='exam_audit')
def verify_exam_archive_integrity():
    if anchor_enabled():
        run_integrity_scan()


@shared_task(ignore_result=True, queue=PRINT_QUEUE)
def enqueue_pending_print_jobs():
    if print_packaging_enabled():
        for job_id in pending_print_job_ids():
            publish_print_job(job_id)


@shared_task(ignore_result=True, queue=PRINT_QUEUE, acks_late=True, reject_on_worker_lost=True)
def package_exam_print_job(job_id):
    if print_packaging_enabled():
        from examintegrity.print_worker import package_print_job
        package_print_job(job_id)
