from uuid import uuid4

from django.conf import settings
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Exists, OuterRef, Q
from django.http import HttpResponseNotFound
from django.shortcuts import redirect
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.generic import DetailView

from examintegrity.bundle_manifest import CANONICAL_VERSION
from examintegrity.bundles import _selection_pool, _validate_scope, bundle_response, create_bundle, freeze_bundle, \
    supersede_bundle
from examintegrity.confirmation_auth import ArchiveAuthError, require_confirmation_session
from examintegrity.models import ContestExamSettings, ExamSelection, ExamSelectionBundle, ExamSelectionReplay
from examintegrity.policy import bundle_management_rooms
from examintegrity.selection_mutations import lock_selection_scope, selection_replay
from examintegrity.selection_requests import is_submission_id, request_uuid
from judge.utils.views import TitleMixin
from judge.views.contests import ContestMixin


def _submitted_ids(request):
    raw_ids = [value for value in request.POST.getlist('submission_id') if value]
    if any(len(value) > 10 or not value.isascii() or not value.isdecimal() for value in raw_ids):
        raise ArchiveAuthError('INVALID_SELECTION')
    ids = sorted(map(int, raw_ids))
    if not ids or len(set(ids)) != len(ids) or not all(map(is_submission_id, ids)):
        raise ArchiveAuthError('INVALID_SELECTION')
    return ids


def _selection_key(request):
    return request_uuid(request.POST.get('selection_key')).hex


def _create_from_saved(actor, config, enrollment, ids, key):
    replay_fields, response = selection_replay(actor, config, key, {
        'action': 'create_bundle_from_saved', 'enrollment': str(enrollment.pk), 'submission_ids': ids,
    })
    if response is not None:
        return
    _validate_scope(actor, config, enrollment, config.pdf_mode)
    choices = ExamSelection.objects.filter(enrollment=enrollment, contest_problem__contest_id=config.contest_id)
    if config.pdf_mode == ContestExamSettings.PdfMode.PER_SUBMISSION:
        if len(ids) != 1:
            raise ArchiveAuthError('INVALID_SELECTION')
        choices = choices.filter(snapshot__submission_id=ids[0])
    if ids != sorted(choices.values_list('snapshot__submission_id', flat=True)):
        raise ArchiveAuthError('SELECTION_STALE')
    bundle = ExamSelectionBundle.objects.filter(
        contest_id=config.contest_id, enrollment=enrollment, mode=config.pdf_mode,
        status=ExamSelectionBundle.BundleStatus.DRAFT, supersedes_bundle__isnull=True,
        canonicalizer_version=CANONICAL_VERSION, policy_version=config.policy_version,
        template_version=config.template_version,
    ).annotate(
        item_count=Count('items'), picked_count=Count('items', filter=Q(items__submission_id__in=ids)),
    ).filter(item_count=len(ids), picked_count=len(ids)).order_by('-bundle_version').first()
    if bundle is None:
        bundle = create_bundle(
            actor, config, enrollment, mode=config.pdf_mode, policy=ExamSelection.Policy.MANUAL, submission_ids=ids,
        )
    ExamSelectionReplay.objects.create(**replay_fields, response=bundle_response(bundle))


@method_decorator(never_cache, name='dispatch')
class BundleManagement(ContestMixin, TitleMixin, DetailView):
    template_name = 'examintegrity/bundle-management.html'

    def get_title(self):
        return _('Manage exam bundles')

    def _load_enrollment(self):
        self.object = self.get_object()
        roster = self.exam_archive_roster
        if roster is None:
            return False
        self.config = self.object.exam_settings
        rooms = bundle_management_rooms(self.request.user, self.object)
        if rooms is not None:
            roster = roster.filter(room_id__in=rooms)
        self.enrollment = roster.select_related('room', 'participation').filter(
            pk=self.kwargs['enrollment_id'],
        ).first()
        return self.enrollment is not None

    def _bundles(self):
        successors = ExamSelectionBundle.objects.filter(supersedes_bundle=OuterRef('pk'))
        return ExamSelectionBundle.objects.filter(
            contest=self.object, enrollment=self.enrollment, canonicalizer_version=CANONICAL_VERSION,
        ).annotate(superseded=Exists(successors))

    def _page(self, *, replacement=None, error=None):
        phase = ContestExamSettings.ExamPhase
        config = self.config
        can_write = (config.phase in (phase.EXAM_CLOSED, phase.CONFIRMATION_OPEN) and
                     timezone.now() >= (config.effective_end_at or self.object.end_time))
        bundle_page = Paginator(self._bundles().order_by('-bundle_version', 'mode', 'pk'), 25).get_page(
            self.request.GET.get('page'),
        )
        choices = ExamSelection.objects.filter(
            enrollment=self.enrollment, contest_problem__contest=self.object,
        ).order_by('contest_problem__order', 'contest_problem_id').values_list(
            'contest_problem__problem__code', 'snapshot__submission_id',
        )
        context = self.get_context_data(
            object=self.object, enrollment=self.enrollment,
            choices=[(code, submission_id, uuid4().hex) for code, submission_id in choices], bundle_page=bundle_page,
            can_write=can_write, pdf_mode=config.pdf_mode, selection_key=uuid4().hex, error=error,
        )
        if replacement is not None and can_write:
            problems, pool = _selection_pool(config, self.enrollment)
            pins = {item['problem_id']: item['submission_id']
                    for item in replacement.manifest['problems'] if item['status'] == 'INCLUDED'}
            context.update(
                replacement=replacement,
                replacement_choices=[
                    (problem.problem.code, pool[problem.problem_id], pins.get(problem.problem_id))
                    for problem in problems if pool.get(problem.problem_id) and
                    (replacement.mode == ContestExamSettings.PdfMode.PER_CANDIDATE or problem.problem_id in pins)
                ],
                replacement_reason=self.request.POST.get('reason', '')[:1000] if error else '',
                replacement_ids=self.request.POST.getlist('submission_id') if error else None,
            )
        return self.render_to_response(context, status=error.status_code if error else 200)

    def get(self, request, *args, **kwargs):
        if not self._load_enrollment():
            return HttpResponseNotFound()
        replacement = None
        if 'replace' in request.GET:
            try:
                bundle_id = request_uuid(request.GET['replace'])
            except ArchiveAuthError:
                return HttpResponseNotFound()
            replacement = self._bundles().filter(pk=bundle_id, mode=self.config.pdf_mode, superseded=False).exclude(
                status=ExamSelectionBundle.BundleStatus.DRAFT,
            ).first()
            if replacement is None:
                return HttpResponseNotFound()
        return self._page(replacement=replacement)

    @transaction.atomic
    def _mutate(self, request, action):
        config, enrollment = lock_selection_scope(request.user, self.config, self.enrollment)
        rooms = bundle_management_rooms(request.user, self.object)
        if rooms is not None and enrollment.room_id not in rooms:
            raise ArchiveAuthError('NOT_FOUND')
        if action == 'create':
            _create_from_saved(request.user, config, enrollment, _submitted_ids(request), _selection_key(request))
            return
        if action not in ('freeze', 'supersede'):
            raise ArchiveAuthError('INVALID_SELECTION')
        bundle_id = request_uuid(request.POST.get('bundle_id'))
        if not self._bundles().filter(pk=bundle_id).exists():
            raise ArchiveAuthError('NOT_FOUND')
        if action == 'freeze':
            freeze_bundle(request.user, config, enrollment, bundle_id)
            return
        reason = request.POST.get('reason', '').strip()
        if not 5 <= len(reason) <= 1000:
            raise ArchiveAuthError('INVALID_SELECTION')
        if getattr(settings, 'EXAM_ARCHIVE_REQUIRE_2FA', False):
            require_confirmation_session(request)
        supersede_bundle(
            request.user, config, enrollment, bundle_id, key=_selection_key(request),
            reason=reason, proposed_ids=_submitted_ids(request),
        )

    def post(self, request, *args, **kwargs):
        if not self._load_enrollment():
            return HttpResponseNotFound()
        action = request.POST.get('action')
        try:
            self._mutate(request, action)
        except ArchiveAuthError as error:
            if error.code == 'NOT_FOUND':
                return HttpResponseNotFound()
            replacement = None
            if action == 'supersede' and request.POST.get('bundle_id'):
                try:
                    bundle_id = request_uuid(request.POST['bundle_id'])
                except ArchiveAuthError:
                    pass
                else:
                    replacement = self._bundles().filter(pk=bundle_id, superseded=False).exclude(
                        status=ExamSelectionBundle.BundleStatus.DRAFT,
                    ).first()
            return self._page(replacement=replacement, error=error)
        return redirect('exam_archive_bundle_management', self.object.key, self.enrollment.pk)
