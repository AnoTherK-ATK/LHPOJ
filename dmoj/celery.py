import logging
import socket

from celery import Celery
from celery.schedules import crontab
from celery.signals import task_failure

app = Celery('dmoj')

from django.conf import settings  # noqa: E402, I202, django must be imported here
app.config_from_object(settings, namespace='CELERY')

if hasattr(settings, 'CELERY_BROKER_URL_SECRET'):
    app.conf.broker_url = settings.CELERY_BROKER_URL_SECRET
if hasattr(settings, 'CELERY_RESULT_BACKEND_SECRET'):
    app.conf.result_backend = settings.CELERY_RESULT_BACKEND_SECRET

# Load task modules from all registered Django app configs.
app.autodiscover_tasks()

# Logger to enable reporting of errors.
logger = logging.getLogger('judge.celery')

# Load periodic tasks
app.conf.beat_schedule = {
    'recover-exam-judge-dispatch': {
        'task': 'examintegrity.tasks.enqueue_pending_exam_submissions',
        'schedule': 60.0,
    },
    'daily-queue-time-stats': {
        'task': 'judge.tasks.webhook.queue_time_stats',
        'schedule': crontab(minute=0, hour=0),
        'options': {
            'expires': 60 * 60 * 24,
        },
    },
    'problem-garbage-collector': {
        'task': 'judge.tasks.problem.problem_garbage_collect',
        'schedule': crontab(**settings.VNOJ_PROBLEM_GARBAGE_COLLECTOR_CRONTAB_KWARGS),
        'options': {
            'expires': 60 * 60 * 24,
        },
    },
    'organization-monthly-reset': {
        'task': 'judge.tasks.organization.organization_monthly_reset',
        'schedule': crontab(minute=0, hour=0, day_of_month=1),
        'options': {
            'expires': 60 * 60 * 24,
        },
    },
}
if getattr(settings, 'EXAM_ARCHIVE_PDF_PYTHON', ''):
    app.conf.beat_schedule['process-exam-pdf-jobs'] = {
        'task': 'examintegrity.tasks.enqueue_pending_exam_pdfs',
        'schedule': 30.0,
        'options': {'queue': 'exam_pdf', 'expires': 30},
    }
if getattr(settings, 'EXAM_ARCHIVE_TEST_SIGNING_ENABLED', False):
    app.conf.beat_schedule['process-exam-signing-jobs'] = {
        'task': 'examintegrity.tasks.enqueue_pending_exam_signatures',
        'schedule': 30.0,
        'options': {'queue': 'exam_signing', 'expires': 30},
    }
if getattr(settings, 'EXAM_ARCHIVE_PRINT_PACKAGING_ENABLED', False):
    app.conf.beat_schedule['process-exam-print-jobs'] = {
        'task': 'examintegrity.tasks.enqueue_pending_print_jobs',
        'schedule': 30.0,
        'options': {'queue': 'exam_print_pack', 'expires': 30},
    }
if getattr(settings, 'EXAM_ARCHIVE_AUDIT_SOCKET', ''):
    app.conf.beat_schedule.update({
        'deliver-exam-audit': {
            'task': 'examintegrity.tasks.deliver_exam_archive_audit',
            'schedule': 30.0,
            'options': {'queue': 'exam_audit', 'expires': 30},
        },
        'verify-exam-integrity': {
            'task': 'examintegrity.tasks.verify_exam_archive_integrity',
            'schedule': crontab(hour=2, minute=20),
            'options': {'queue': 'exam_audit', 'expires': 3600},
        },
    })


@task_failure.connect()
def celery_failure_log(sender, task_id, exception, traceback, *args, **kwargs):
    logger.error('Celery Task %s: %s on %s', sender.name, task_id, socket.gethostname(),  # noqa: G201
                 exc_info=(type(exception), exception, traceback))
