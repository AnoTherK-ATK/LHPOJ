from operator import itemgetter
from uuid import uuid4

from celery.result import AsyncResult
from django.contrib import messages
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.core import signing
from django.core.cache import cache
from django.http import Http404, HttpResponse, HttpResponseBadRequest, HttpResponseRedirect
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils.html import escape, format_html
from django.utils.safestring import mark_safe
from django.utils.translation import gettext as _, ngettext
from django.views.generic import DetailView
from django.views.generic.detail import BaseDetailView

from judge.forms import CompareSubmissionsForm
from judge.models import Language, Problem, Submission
from judge.tasks import apply_submission_filter, rejudge_problem_filter, rescore_problem
from judge.utils.celery import redirect_to_task_status
from judge.utils.views import InkTemplateMixin, TitleMixin, ink_enabled
from judge.views.problem import ProblemMixin


class ManageProblemSubmissionMixin(ProblemMixin):
    def get_object(self, queryset=None):
        problem = super().get_object(queryset)
        user = self.request.user
        if not problem.is_subs_manageable_by(user):
            raise Http404()
        return problem


class ManageProblemSubmissionActionMixin(ManageProblemSubmissionMixin):
    def perform_action(self):
        raise NotImplementedError()

    def get(self, request, *args, **kwargs):
        raise Http404()

    def post(self, request, *args, **kwargs):
        try:
            self.object = self.get_object()
        except Http404:
            return self.no_such_problem()
        else:
            return self.perform_action()


class ManageProblemSubmissionView(InkTemplateMixin, TitleMixin, ManageProblemSubmissionMixin, DetailView):
    ink_template_name = 'ink/tools/submissions.html'
    template_name = 'problem/manage_submission.html'

    def get_title(self):
        return _('Managing submissions for %s') % (self.object.name,)

    def get_content_title(self):
        return mark_safe(escape(_('Managing submissions for %s')) % (
            format_html('<a href="{1}">{0}</a>', self.object.name,
                        reverse('problem_detail', args=[self.object.code]))))

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['submission_count'] = self.object.submission_set.count()
        context['languages'] = [(lang_id, short_name or key) for lang_id, key, short_name in
                                Language.objects.values_list('id', 'key', 'short_name')]
        context['results'] = sorted(map(itemgetter(0), Submission.RESULT))
        context['result_options'] = [(code, f'{code} · {label}') for code, label in
                                     sorted(Submission.RESULT, key=itemgetter(0))]
        context['form_compare'] = CompareSubmissionsForm()
        return context


class BaseRejudgeSubmissionsView(PermissionRequiredMixin, ManageProblemSubmissionActionMixin, BaseDetailView):
    permission_required = 'judge.rejudge_submission_lot'
    confirmation_salt = 'ink.problem-rejudge'

    def confirmation_scope(self):
        return [self.object.pk, self.request.user.pk]

    def perform_action(self):
        if self.request.POST.get('use_range', 'off') == 'on':
            try:
                start = int(self.request.POST.get('start'))
                end = int(self.request.POST.get('end'))
            except (TypeError, ValueError):
                return HttpResponseBadRequest()
            if not 0 < start <= end:
                return HttpResponseBadRequest()
            id_range = (start, end)
        else:
            id_range = None

        try:
            languages = list(map(int, self.request.POST.getlist('language')))
        except ValueError:
            return HttpResponseBadRequest()

        return self.generate_response(id_range, languages, self.request.POST.getlist('result'))

    def generate_response(self, id_range, languages, results):
        raise NotImplementedError()


class RejudgeSubmissionsView(BaseRejudgeSubmissionsView):
    def perform_action(self):
        if self.request.POST.get('ink_manage') != '1':
            return super().perform_action()
        try:
            data = signing.loads(self.request.POST.get('confirmation', ''), salt=self.confirmation_salt, max_age=600)
        except signing.BadSignature:
            return HttpResponseBadRequest()
        if data['scope'] != self.confirmation_scope():
            return HttpResponseBadRequest()
        filters = data['filters']
        current = apply_submission_filter(self.object.submission_set.all(), *filters).count()
        if not current or current != data['count']:
            messages.error(self.request, _('The matching submissions have changed. Preview again.'))
            return HttpResponseRedirect(reverse('problem_manage_submissions', args=[self.object.code]))
        if not cache.add('ink-rejudge-confirmed:' + data['nonce'], True, timeout=600):
            messages.error(self.request, _('This confirmation has already been used.'))
            return HttpResponseRedirect(reverse('problem_manage_submissions', args=[self.object.code]))
        return self.generate_response(*filters)

    def generate_response(self, id_range, languages, results):
        status = rejudge_problem_filter.delay(self.object.id, id_range, languages, results,
                                              user_id=self.request.user.id)
        return redirect_to_task_status(
            status, message=_('Rejudging selected submissions for %s...') % (self.object.name,),
            redirect=reverse('problem_submissions_rejudge_success', args=[self.object.code, status.id]),
            back=reverse('problem_manage_submissions', args=[self.object.code]),
        )


class PreviewRejudgeSubmissionsView(BaseRejudgeSubmissionsView):
    def generate_response(self, id_range, languages, results):
        queryset = apply_submission_filter(self.object.submission_set.all(), id_range, languages, results)
        count = queryset.count()
        if self.request.POST.get('ink_manage') != '1' or not ink_enabled(self.request):
            return HttpResponse(str(count))
        confirmation = signing.dumps({
            'scope': self.confirmation_scope(), 'filters': [id_range, languages, results], 'count': count,
            'nonce': uuid4().hex,
        }, salt=self.confirmation_salt)
        response = render(self.request, 'ink/tools/rejudge-confirm.html', {
            'title': _('Rejudge Submissions'), 'problem': self.object, 'count': count, 'confirmation': confirmation,
        })
        response['Cache-Control'] = 'private, no-store'
        return response


class RescoreAllSubmissionsView(ManageProblemSubmissionActionMixin, BaseDetailView):
    def perform_action(self):
        expected = self.request.POST.get('expected_count')
        if expected is not None and expected != str(self.object.submission_set.count()):
            messages.error(self.request, _('The matching submissions have changed. Preview again.'))
            return HttpResponseRedirect(reverse('problem_manage_submissions', args=[self.object.code]))
        status = rescore_problem.delay(self.object.id)
        return redirect_to_task_status(
            status, message=_('Rescoring all submissions for %s...') % (self.object.name,),
            redirect=reverse('problem_submissions_rescore_success', args=[self.object.code, status.id]),
            back=reverse('problem_manage_submissions', args=[self.object.code]),
        )


def rejudge_success(request, problem, task_id):
    target = get_object_or_404(Problem, code=problem)
    if not target.is_subs_manageable_by(request.user):
        raise Http404()
    count = AsyncResult(task_id).result
    if not isinstance(count, int):
        raise Http404()
    messages.success(request, ngettext('Successfully scheduled %d submission for rejudging.',
                                       'Successfully scheduled %d submissions for rejudging.', count) % (count,))
    return HttpResponseRedirect(reverse('problem_manage_submissions', args=[problem]))


def rescore_success(request, problem, task_id):
    target = get_object_or_404(Problem, code=problem)
    if not target.is_subs_manageable_by(request.user):
        raise Http404()
    count = AsyncResult(task_id).result
    if not isinstance(count, int):
        raise Http404()
    messages.success(request, ngettext('%d submission was successfully rescored.',
                                       '%d submissions were successfully rescored.', count) % (count,))
    return HttpResponseRedirect(reverse('problem_manage_submissions', args=[problem]))
