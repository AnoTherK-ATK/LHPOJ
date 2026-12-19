from urllib.parse import urlencode

from django.core.paginator import Paginator
from django.db.models import Exists, OuterRef, Q
from django.http import HttpResponseNotFound
from django.urls import reverse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.generic import DetailView

from examintegrity.bundle_manifest import CANONICAL_VERSION
from examintegrity.confirmation_auth import ArchiveAuthError
from examintegrity.models import ContestExamSettings, ExamCandidateConfirmation, ExamPrintJob, ExamRoom, \
    ExamSelectionBundle
from examintegrity.policy import ArchiveAction, can_access, can_view_print_jobs
from examintegrity.print_preview import print_session
from judge.utils.views import TitleMixin
from judge.views.contests import ContestMixin


@method_decorator(never_cache, name='dispatch')
class ContestArchive(ContestMixin, TitleMixin, DetailView):
    template_name = 'examintegrity/contest-archive.html'

    def get_title(self):
        return _('Exam Archive')

    def get(self, request, *args, **kwargs):
        self.object = self.get_object()
        if self.exam_archive_roster is None:
            return HttpResponseNotFound()
        return self.render_to_response(self.get_context_data(object=self.object))

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        config = self.object.exam_settings
        phase = ContestExamSettings.ExamPhase
        phase_labels = {
            phase.SCHEDULED: _('Scheduled'),
            phase.RUNNING: _('Running'),
            phase.HOLD: _('On hold'),
            phase.EXAM_CLOSED: _('Exam closed'),
            phase.CONFIRMATION_OPEN: _('Confirmation open'),
            phase.ARCHIVED: _('Archived'),
        }
        own = self.exam_archive_roster.filter(profile__user=self.request.user)
        context.update(
            archive_phase=phase_labels[config.phase], show_matrix=True, is_archive_candidate=own.exists(),
            selection_matrix_url=reverse('examintegrity:selection_matrix', args=[self.object.key]),
        )
        if context['is_archive_candidate']:
            context.update(self._candidate_history(config, own))
        if _print_rooms(self.request, self.object):
            context['print_jobs_url'] = reverse('exam_archive_print_jobs', args=[self.object.key])
        return context

    def _candidate_history(self, config, own):
        status = ExamSelectionBundle.BundleStatus
        actor = self.request.user
        can_review = (config.phase == ContestExamSettings.ExamPhase.CONFIRMATION_OPEN and
                      timezone.now() >= (config.effective_end_at or self.object.end_time))
        successors = ExamSelectionBundle.objects.filter(supersedes_bundle=OuterRef('pk'))
        receipts = ExamCandidateConfirmation.objects.filter(
            bundle_id=OuterRef('pk'), selection_digest=OuterRef('selection_digest'), candidate_user=actor,
        )
        bundles = ExamSelectionBundle.objects.filter(
            contest=self.object, enrollment__in=own, canonicalizer_version=CANONICAL_VERSION,
        ).annotate(superseded=Exists(successors), has_receipt=Exists(receipts)).filter(
            Q(superseded=False) | Q(status=status.CONFIRMED, has_receipt=True),
        ).only('bundle_version', 'mode', 'status', 'selection_digest', 'manifest').order_by(
            '-bundle_version', 'mode', 'pk',
        )
        page = Paginator(bundles, 40).get_page(self.request.GET.get('bundle_page'))
        rows = []
        for bundle in page:
            confirmed = bundle.status == status.CONFIRMED and bundle.has_receipt
            reviewable = can_review and bundle.status in (status.DRAFT, status.FROZEN) and not bundle.superseded
            link = reverse('exam_archive_candidate_review', args=[self.object.key, bundle.pk]) if (
                confirmed or reviewable
            ) else None
            rows.append({
                'version': bundle.bundle_version, 'mode': bundle.mode, 'status': bundle.status,
                'short_digest': bundle.selection_digest[:12], 'link': link, 'confirmed': confirmed,
                'superseded': bundle.superseded, 'problems': bundle.manifest.get('problems', ()),
            })
        return {
            'candidate_bundles': rows, 'candidate_has_next': page.has_next(),
            'candidate_next_url': '?' + urlencode({'bundle_page': page.next_page_number()}) if page.has_next() else '',
            'candidate_previous_url': '?' + urlencode({'bundle_page': page.previous_page_number()}) if
            page.has_previous() else '',
        }


def _print_rooms(request, contest):
    try:
        print_session(request)
    except ArchiveAuthError:
        return []
    if not getattr(contest, 'exam_settings', None) or not contest.exam_settings.enabled:
        return []
    return [room for room in ExamRoom.objects.filter(contest=contest).select_related('contest').order_by('room_code')
            if can_view_print_jobs(request.user, room)]


@method_decorator(never_cache, name='dispatch')
class ContestPrintJobs(ContestMixin, TitleMixin, DetailView):
    template_name = 'examintegrity/print-jobs.html'
    wizard = False

    def get_title(self):
        return _('Print packages')

    def get(self, request, *args, **kwargs):
        self.object = self.get_object()
        rooms = _print_rooms(request, self.object)
        writable = [room for room in rooms if can_access(
            request.user, ArchiveAction.PRINT_CREATE, contest=self.object, room=room,
        )]
        if not rooms or (self.wizard and not writable):
            return HttpResponseNotFound()
        job_id = kwargs.get('job_id')
        if job_id and not ExamPrintJob.objects.filter(pk=job_id, contest=self.object, room__in=rooms).exists():
            return HttpResponseNotFound()
        context = self.get_context_data(object=self.object)
        context.update(
            rooms=writable if self.wizard else rooms,
            show_wizard=self.wizard, can_create_print_job=bool(writable), initial_print_job=str(job_id or ''),
            print_problems=self.object.contest_problems.select_related('problem').order_by('order', 'pk'),
        )
        return self.render_to_response(context)
