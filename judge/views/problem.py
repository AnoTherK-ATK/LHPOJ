import json
import logging
import os
import re
from datetime import timedelta
from operator import itemgetter
from random import randrange
from zipfile import BadZipFile

from django.conf import settings
from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
from django.db import transaction
from django.db.models import BooleanField, Case, IntegerField, Prefetch, Q, When
from django.db.utils import ProgrammingError
from django.forms import Textarea
from django.http import Http404, HttpResponse, HttpResponseForbidden, HttpResponseRedirect
from django.shortcuts import get_object_or_404, render
from django.template.loader import get_template
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.functional import cached_property
from django.utils.html import escape, format_html
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.safestring import mark_safe
from django.utils.translation import gettext as _, gettext_lazy
from django.views.generic import CreateView, DetailView, FormView, ListView, UpdateView, View
from django.views.generic.base import TemplateResponseMixin
from django.views.generic.detail import SingleObjectMixin
from lxml.etree import XMLSyntaxError
from reversion import revisions

from judge.comments import CommentedDetailView
from judge.forms import LanguageLimitFormSet, ProblemCloneForm, ProblemEditForm, ProblemEditTypeGroupForm, \
    ProblemImportPolygonForm, ProblemImportPolygonStatementFormSet, ProblemSubmitForm, ProposeProblemSolutionFormSet
from judge.models import Contest, ContestSubmission, Judge, Language, LanguageLimit, Problem, ProblemGroup, \
    ProblemTranslation, ProblemType, RuntimeVersion, Solution, Submission, SubmissionSource
from judge.template_context import misc_config
from judge.utils.codeforces_polygon import ImportPolygonError, PolygonImporter
from judge.utils.infinite_paginator import InfinitePaginationMixin
from judge.utils.ink_tools import InkToolFormMixin
from judge.utils.opengraph import generate_opengraph
from judge.utils.pdfoid import PDF_RENDERING_ENABLED, render_pdf
from judge.utils.problems import hot_problems, user_attempted_ids, \
    user_completed_ids
from judge.utils.strings import safe_float_or_none, safe_int_or_none
from judge.utils.tickets import own_ticket_filter
from judge.utils.views import InkTemplateMixin, QueryStringSortMixin, SingleObjectFormView, TitleMixin, \
    add_file_response, generic_message, ink_enabled
from judge.views.widgets import pdf_statement_uploader, submission_uploader

recjk = re.compile(r'[\u2E80-\u2E99\u2E9B-\u2EF3\u2F00-\u2FD5\u3005\u3007\u3021-\u3029\u3038-\u303A\u303B\u3400-\u4DB5'
                   r'\u4E00-\u9FC3\uF900-\uFA2D\uFA30-\uFA6A\uFA70-\uFAD9\U00020000-\U0002A6D6\U0002F800-\U0002FA1D]')


def get_contest_problem(problem, profile):
    try:
        return problem.contests.get(contest_id=profile.current_contest.contest_id)
    except ObjectDoesNotExist:
        return None


def get_contest_submission_count(problem, profile, virtual):
    return profile.current_contest.submissions.exclude(submission__status__in=['IE']) \
                  .filter(problem__problem=problem, participation__virtual=virtual).count()


def get_accessible_solution(problem, request):
    """Fetch the editorial for `problem`, or 404 if the requesting user can't see it.

    Shared by ProblemSolution and ProblemSolutionComments so the comments AJAX
    endpoint can't leak editorial comments to someone who can't see the editorial.
    """
    solution = get_object_or_404(Solution, problem=problem)
    if not solution.is_accessible_by(request.user) or request.in_contest:
        raise Http404()
    return solution


class ProblemDeleted(Exception):
    def __init__(self, problem_name):
        self.problem_name = problem_name


class ProblemMixin(object):
    model = Problem
    slug_url_kwarg = 'problem'
    slug_field = 'code'

    def get_object(self, queryset=None):
        problem = super(ProblemMixin, self).get_object(queryset)
        if not problem.is_accessible_by(self.request.user):
            raise Http404()
        if problem.is_deleted:
            raise ProblemDeleted(problem_name=problem.name)
        return problem

    def no_such_problem(self):
        code = self.kwargs.get(self.slug_url_kwarg, None)
        return generic_message(self.request, _('No such problem'),
                               _('Could not find a problem with the code "%s".') % code, status=404)

    def get(self, request, *args, **kwargs):
        try:
            return super(ProblemMixin, self).get(request, *args, **kwargs)
        except Http404:
            return self.no_such_problem()

    def dispatch(self, request, *args, **kwargs):
        try:
            return super().dispatch(request, *args, **kwargs)
        except ProblemDeleted as e:
            if ink_enabled(request):
                return generic_message(request, e.problem_name, _('This problem has been deleted.'), status=404)
            return render(request, 'problem/deleted.html', {'title': e.problem_name}, status=404)


class SolvedProblemMixin(object):
    def get_completed_problems(self):
        return user_completed_ids(self.profile) if self.profile is not None else ()

    def get_attempted_problems(self):
        return user_attempted_ids(self.profile) if self.profile is not None else ()

    @cached_property
    def in_contest(self):
        return self.profile is not None and self.profile.current_contest is not None

    @cached_property
    def contest(self):
        return self.request.profile.current_contest.contest

    @cached_property
    def profile(self):
        if not self.request.user.is_authenticated:
            return None
        return self.request.profile


class EditorialCommentsMixin:
    ink_comment_list = True

    def get_object(self, queryset=None):
        problem = super().get_object(queryset)
        self.solution = get_accessible_solution(problem, self.request)
        return problem

    def get_ink_thread_urls(self):
        code = self.object.code
        return reverse('problem_editorial', args=[code]), reverse('problem_editorial_comments', args=[code])


class ProblemSolution(EditorialCommentsMixin, InkTemplateMixin, SolvedProblemMixin, ProblemMixin, TitleMixin,
                      CommentedDetailView):
    context_object_name = 'problem'
    template_name = 'problem/editorial.html'
    ink_template_name = 'ink/community/editorial.html'

    def get_title(self):
        return _('Editorial for {0}').format(self.object.name)

    def get_content_title(self):
        return mark_safe(escape(_('Editorial for {0}')).format(
            format_html('<a href="{1}">{0}</a>', self.object.name, reverse('problem_detail', args=[self.object.code])),
        ))

    def get_context_data(self, **kwargs):
        context = super(ProblemSolution, self).get_context_data(**kwargs)

        context['solution'] = self.solution
        context['has_solved_problem'] = self.object.id in self.get_completed_problems()
        return context

    def get_comment_page(self):
        return 's:' + self.object.code

    def no_such_problem(self):
        code = self.kwargs.get(self.slug_url_kwarg, None)
        return generic_message(self.request, _('No such editorial'),
                               _('Could not find an editorial with the code "%s".') % code, status=404)


class ProblemSolutionComments(EditorialCommentsMixin, InkTemplateMixin, ProblemMixin, CommentedDetailView):
    context_object_name = 'problem'
    template_name = 'problem/editorial-comments-tab.html'
    ink_template_name = 'ink/community/thread.html'
    skip_comment_list = False

    def get_comment_page(self):
        return 's:' + self.object.code

    def uses_ink(self):
        return self.request.GET.get('ink') == '1' and super().uses_ink()


class ProblemClarificationsMixin(object):
    """Shared contest-problem/clarifications detection, used by both the main
    problem page and its lazy-loaded comments fragment."""

    contest_problem = None
    ink_comment_list = True
    hide_locked_ink_comments = True

    def get_ink_thread_urls(self):
        code = self.object.code
        return reverse('problem_detail', args=[code]), reverse('problem_comments', args=[code])

    def get_object(self, queryset=None):
        problem = super(ProblemClarificationsMixin, self).get_object(queryset)
        user = self.request.user
        authed = user.is_authenticated
        self.contest_problem = (None if not authed or user.profile.current_contest is None else
                                get_contest_problem(problem, user.profile))
        return problem

    def is_comment_locked(self):
        if self.contest_problem and self.contest_problem.contest.use_clarifications:
            return True
        return super(ProblemClarificationsMixin, self).is_comment_locked()

    def get_comment_page(self):
        return 'p:%s' % self.object.code

    def get_clarifications_context(self):
        if self.contest_problem and self.contest_problem.contest.use_clarifications:
            clarifications = self.object.clarifications
            return {
                'has_clarifications': clarifications.count() > 0,
                'clarifications': clarifications.order_by('-date'),
            }
        return {}


class ProblemComments(ProblemMixin, ProblemClarificationsMixin, InkTemplateMixin, CommentedDetailView):
    context_object_name = 'problem'
    template_name = 'problem/comments-tab.html'
    ink_template_name = 'ink/problem/discussion.html'
    skip_comment_list = False

    def uses_ink(self):
        return self.request.GET.get('ink') == '1' and super().uses_ink()

    def get_context_data(self, **kwargs):
        context = super(ProblemComments, self).get_context_data(**kwargs)
        context.update(self.get_clarifications_context())
        return context


class ProblemRaw(ProblemMixin, TitleMixin, TemplateResponseMixin, SingleObjectMixin, View):
    context_object_name = 'problem'
    template_name = 'problem/raw.html'

    def get_title(self):
        return self.object.name

    def get_context_data(self, **kwargs):
        context = super(ProblemRaw, self).get_context_data(**kwargs)

        try:
            trans = self.object.translations.get(language=self.request.LANGUAGE_CODE)
        except ProblemTranslation.DoesNotExist:
            trans = None

        context['problem_name'] = self.object.name if trans is None else trans.name
        context['url'] = self.request.build_absolute_uri()
        context['description'] = self.object.description if trans is None else trans.description
        return context

    def get(self, request, *args, **kwargs):
        self.object = self.get_object()
        with translation.override(settings.LANGUAGE_CODE):
            return self.render_to_response(self.get_context_data(
                object=self.object,
            ))


user_logger = logging.getLogger('judge.user')
user_submit_ip_logger = logging.getLogger('judge.user_submit_ip_logger')


class ProblemSubmitMixin(InkTemplateMixin):
    @cached_property
    def contest_problem(self):
        if not self.request.user.is_authenticated or self.request.profile.current_contest is None:
            return None
        return get_contest_problem(self.object, self.request.profile)

    @cached_property
    def remaining_submission_count(self):
        if not self.request.user.is_authenticated:
            return None
        max_subs = self.contest_problem and self.contest_problem.max_submissions
        if max_subs is None:
            return None
        # When an IE submission is rejudged into a non-IE status, it will count towards the
        # submission limit. We max with 0 to ensure that `remaining_submission_count` returns
        # a non-negative integer, which is required for future checks in this view.
        return max(
            0,
            max_subs - get_contest_submission_count(
                self.object, self.request.profile, self.request.profile.current_contest.virtual,
            ),
        )

    @cached_property
    def default_language(self):
        if not self.request.user.is_authenticated:
            return None
        # If old_submission exists (for resubmit), use its language
        if hasattr(self, 'old_submission') and self.old_submission is not None:
            return self.old_submission.language
        return self.request.profile.language

    def get_submit_form(self, *, bound=False, **kwargs):
        if not self.request.user.is_authenticated:
            return None

        if bound:
            form = ProblemSubmitForm(
                self.request.POST,
                self.request.FILES,
                instance=Submission(user=self.request.profile, problem=self.object),
            )
        else:
            initial = kwargs.get('initial', {})
            if 'language' not in initial:
                initial['language'] = self.default_language
            # For resubmit, include source code
            if hasattr(self, 'old_submission') and self.old_submission is not None:
                initial['source'] = self.old_submission.source.source

            form = ProblemSubmitForm(
                instance=Submission(user=self.request.profile, problem=self.object),
                initial=initial,
            )

        # Set judge choices
        if self.object.is_editable_by(self.request.user):
            form.fields['judge'].choices = tuple(
                Judge.objects.filter(online=True, problems=self.object).values_list('name', 'name'),
            )
        else:
            form.fields['judge'].choices = ()

        # Set language queryset
        form.fields['language'].queryset = (
            self.object.usable_languages.order_by('name', 'key')
            .prefetch_related(Prefetch('runtimeversion_set', RuntimeVersion.objects.order_by('priority')))
        )

        if self.uses_ink():
            form.fields['source'].widget = Textarea(attrs={
                'rows': 16, 'spellcheck': 'false', 'aria-describedby': 'source-keyboard-help',
            })
            return form

        # Set ACE editor settings
        form_data = getattr(form, 'cleaned_data', form.initial)
        if 'language' in form_data and form_data['language']:
            form.fields['source'].widget.mode = form_data['language'].ace
        if self.request.user.is_authenticated:
            form.fields['source'].widget.theme = self.request.profile.resolved_ace_theme

        return form

    def get_submit_context(self, form=None):
        if form is None:
            form = self.get_submit_form()
        contest_problem = self.contest_problem
        context = {
            'form': form,
            'no_judges': form is None or not form.fields['language'].queryset,
            'langs': Language.objects.all(),
            'contest_problem': contest_problem,
            'submission_limit': contest_problem and contest_problem.max_submissions,
            'submissions_left': self.remaining_submission_count,
            'ACE_URL': settings.ACE_URL,
            'ink_old_submission': getattr(self, 'old_submission', None) if self.uses_ink() else None,
            'default_lang': self.default_language,
        }
        if form is not None and self.uses_ink():
            context['editor_languages'] = (
                self.object.allowed_languages.order_by('name', 'key') if context['no_judges']
                else form.fields['language'].queryset
            )
            username = self.request.user.username
            code = self.object.code
            context['submission_history_url'] = (
                reverse('contest_user_submissions', args=(contest_problem.contest.key, username, code))
                if contest_problem else reverse('user_submissions', args=(code, username))
            )
        return context

    def handle_submission_post(self, request):
        contest_session = request.POST.get('ink_contest_session')
        stale_practice = (request.POST.get('ink_practice') == '1' and
                          (request.in_contest or request.official_contest_mode))
        stale_contest = contest_session is not None and (
            not request.in_contest or contest_session != str(request.participation.pk)
        )
        if stale_practice or stale_contest:
            return generic_message(request, _('Submission session changed'),
                                   _('Your contest session changed. Reopen the problem before submitting.'),
                                   status=409), None

        form = self.get_submit_form(bound=True)

        if not form.is_valid():
            return None, form  # Return None to indicate validation failure

        # Validation checks
        if (
            not request.user.has_perm('judge.spam_submission') and
            Submission.objects.filter(user=request.profile, rejudged_date__isnull=True)
                              .exclude(status__in=['D', 'IE', 'CE', 'AB']).count() >= settings.DMOJ_SUBMISSION_LIMIT
        ):
            return HttpResponse(format_html('<h1>{0}</h1>', _('You submitted too many submissions.')), status=429), None

        if not self.object.allowed_languages.filter(id=form.cleaned_data['language'].id).exists():
            raise PermissionDenied()

        if not request.user.is_superuser and self.object.banned_users.filter(id=request.profile.id).exists():
            return generic_message(request, _('Banned from submitting'),
                                   _('You have been declared persona non grata for this problem. '
                                     'You are permanently barred from submitting to this problem.'), status=403), None

        # Must check for zero and not None. None means infinite submissions remaining.
        if self.remaining_submission_count == 0:
            return generic_message(request, _('Too many submissions'),
                                   _('You have exceeded the submission limit for this problem.'), status=403), None

        # Organization credit check
        if settings.VNOJ_ENABLE_ORGANIZATION_CREDIT_LIMITATION:
            # check if the problem belongs to any organization
            organization = None
            if self.object.is_organization_private:
                organization = self.object.organization

            if organization is None:
                # check if the contest belongs to any organization
                if self.contest_problem is not None:
                    contest_object = request.profile.current_contest.contest

                    if contest_object.is_organization_private:
                        organization = contest_object.organization

            # check if org have credit to execute this submission
            if organization is not None:
                if not organization.has_credit_left():
                    org_name = organization.name
                    return generic_message(
                        request,
                        _('No credit'),
                        _(
                            'The organization %s has no credit left to execute this submission. '
                            'Ask the organization to buy more credit.',
                        )
                        % org_name, status=403,
                    ), None

        # Create submission
        with transaction.atomic():
            new_submission = form.save(commit=False)

            contest_problem = self.contest_problem
            if contest_problem is not None:
                # Use the contest object from current_contest.contest because we already use it
                # in profile.update_contest().
                new_submission.contest_object = request.profile.current_contest.contest
                if request.profile.current_contest.live:
                    new_submission.locked_after = new_submission.contest_object.locked_after
                new_submission.save()
                ContestSubmission(
                    submission=new_submission,
                    problem=contest_problem,
                    participation=request.profile.current_contest,
                ).save()
            else:
                new_submission.save()

            submission_file = form.files.get('submission_file', None)
            source_url = submission_uploader(
                submission_file=submission_file,
                problem_code=new_submission.problem.code,
                user_id=new_submission.user.user.id,
            ) if submission_file else ''

            source = SubmissionSource(submission=new_submission, source=form.cleaned_data['source'] + source_url)
            source.save()

        # Save a query.
        new_submission.source = source
        new_submission.judge(force_judge=True, judge_id=form.cleaned_data['judge'])

        # In contest mode, we should log the ip
        if settings.VNOJ_OFFICIAL_CONTEST_MODE:
            ip = request.META['REMOTE_ADDR']
            # I didn't log the timestamp here because
            # the logger can handle it.
            user_submit_ip_logger.info(
                '%s,%s,%s',
                request.user.username,
                ip,
                new_submission.problem.code,
            )

        return HttpResponseRedirect(reverse('submission_status', args=(new_submission.id,))), None


class ProblemDetail(ProblemMixin, ProblemClarificationsMixin, SolvedProblemMixin, ProblemSubmitMixin,
                    CommentedDetailView):
    context_object_name = 'problem'
    template_name = 'problem/problem.html'
    ink_template_name = 'ink/problem/detail.html'

    def get_context_data(self, **kwargs):
        context = super(ProblemDetail, self).get_context_data(**kwargs)
        user = self.request.user
        authed = user.is_authenticated
        contest_problem = self.contest_problem
        context['has_submissions'] = authed and Submission.objects.filter(user=user.profile,
                                                                          problem=self.object).exists()
        context['contest_problem'] = contest_problem
        context.update(self.get_clarifications_context())
        if contest_problem:
            context['submission_limit'] = contest_problem.max_submissions
            if contest_problem.max_submissions:
                context['submissions_left'] = max(contest_problem.max_submissions -
                                                  get_contest_submission_count(self.object, user.profile,
                                                                               user.profile.current_contest.virtual), 0)

        context['available_judges'] = Judge.objects.filter(online=True, problems=self.object)
        context['show_languages'] = self.object.allowed_languages.count() != Language.objects.count()
        context['has_pdf_render'] = PDF_RENDERING_ENABLED
        context['completed_problem_ids'] = self.get_completed_problems()
        context['attempted_problems'] = self.get_attempted_problems()

        can_edit = self.object.is_editable_by(user)
        context['can_edit_problem'] = can_edit
        if user.is_authenticated:
            tickets = self.object.tickets
            if not can_edit:
                tickets = tickets.filter(own_ticket_filter(user.profile.id))
            context['has_tickets'] = tickets.exists()
            context['num_open_tickets'] = tickets.filter(is_open=True).values('id').distinct().count()

        try:
            context['editorial'] = Solution.objects.get(problem=self.object)
        except ObjectDoesNotExist:
            pass
        try:
            translation = self.object.translations.get(language=self.request.LANGUAGE_CODE)
        except ProblemTranslation.DoesNotExist:
            context['title'] = self.object.name
            context['language'] = settings.LANGUAGE_CODE
            context['description'] = self.object.description
            context['translated'] = False
        else:
            context['title'] = translation.name
            context['language'] = self.request.LANGUAGE_CODE
            context['description'] = translation.description
            context['translated'] = True

        if not self.object.og_image or not self.object.summary:
            metadata = generate_opengraph('generated-meta-problem:%s:%d' % (context['language'], self.object.id),
                                          context['description'], 'problem')
        context['meta_description'] = self.object.summary or metadata[0]
        context['og_image'] = self.object.og_image or metadata[1]

        if user.is_authenticated:
            context.update(self.get_submit_context(kwargs.get('ink_bound_submit_form')))

        return context

    def post(self, request, *args, **kwargs):
        self.object = self.get_object()

        # Check if this is a submission (not a comment)
        if ('source' in request.POST or 'submission_file' in request.FILES or 'ink_practice' in request.POST or
                'ink_contest_session' in request.POST):
            if not request.user.is_authenticated:
                return HttpResponseForbidden()

            response, failed_form = self.handle_submission_post(request)
            if failed_form:
                # Re-render with form errors
                return self.render_to_response(self.get_context_data(
                    object=self.object,
                    comment_form=self.get_comment_form(request),
                    ink_bound_submit_form=failed_form,
                ))
            return response

        # Otherwise, handle as comment
        return super(ProblemDetail, self).post(request, *args, **kwargs)


class LatexError(Exception):
    pass


class ProblemPdfView(ProblemMixin, SingleObjectMixin, View):
    logger = logging.getLogger('judge.problem.pdf')
    languages = set(map(itemgetter(0), settings.LANGUAGES))

    def get(self, request, *args, **kwargs):
        if not PDF_RENDERING_ENABLED:
            raise Http404()

        language = kwargs.get('language', self.request.LANGUAGE_CODE)
        if language not in self.languages:
            raise Http404()

        problem = self.get_object()
        pdf_basename = '%s.%s.pdf' % (problem.code, language)

        def render_problem_pdf():
            self.logger.info('Rendering PDF in %s: %s', language, problem.code)

            with translation.override(language):
                try:
                    trans = problem.translations.get(language=language)
                except ProblemTranslation.DoesNotExist:
                    trans = None

                problem_name = trans.name if trans else problem.name
                return render_pdf(
                    html=get_template('problem/raw.html').render({
                        'problem': problem,
                        'problem_name': problem_name,
                        'description': trans.description if trans else problem.description,
                        'url': request.build_absolute_uri(),
                    }).replace('"//', '"https://').replace("'//", "'https://"),
                    title=problem_name,
                )

        response = HttpResponse()
        response['Content-Type'] = 'application/pdf'
        response['Content-Disposition'] = f'inline; filename={pdf_basename}'

        if settings.DMOJ_PDF_PROBLEM_CACHE:
            pdf_filename = os.path.join(settings.DMOJ_PDF_PROBLEM_CACHE, pdf_basename)
            if not os.path.exists(pdf_filename):
                with open(pdf_filename, 'wb') as f:
                    f.write(render_problem_pdf())

            if settings.DMOJ_PDF_PROBLEM_INTERNAL:
                url_path = f'{settings.DMOJ_PDF_PROBLEM_INTERNAL}/{pdf_basename}'
            else:
                url_path = None

            add_file_response(request, response, url_path, pdf_filename)
        else:
            response.content = render_problem_pdf()

        return response


class ProblemList(InkTemplateMixin, QueryStringSortMixin, TitleMixin, SolvedProblemMixin,
                  InfinitePaginationMixin, ListView):
    model = Problem
    title = gettext_lazy('Problem list')
    context_object_name = 'problems'
    template_name = 'problem/list.html'
    ink_template_name = 'ink/problem/list.html'
    paginate_by = 50
    preference_keys = ('hide_solved', 'show_types', 'has_public_editorial', 'full_text')
    sql_sort = frozenset(('points', 'ac_rate', 'user_count', 'code', 'date'))
    manual_sort = frozenset(('name', 'group', 'solved', 'type', 'editorial'))
    all_sorts = sql_sort | manual_sort
    default_desc = frozenset(('points', 'ac_rate', 'user_count'))
    # Default sort by date
    default_sort = '-date'

    def order_queryset(self, queryset):
        """
        Order the queryset based on the sort order.
        """
        queryset = queryset.add_i18n_name(self.request.LANGUAGE_CODE).order_by(self.default_sort, 'id')
        sort_key = self.order.lstrip('-')
        if sort_key in self.sql_sort:
            queryset = queryset.order_by(self.order, 'id')
        elif sort_key == 'name':
            queryset = queryset.order_by('i18n_name', self.order, 'name', 'id')
        elif sort_key == 'group':
            queryset = queryset.order_by(self.order + '__name', 'name', 'id')
        elif sort_key == 'editorial':
            queryset = queryset.order_by(self.order.replace('editorial', 'has_public_editorial'), 'id')
        elif sort_key == 'solved':
            if self.request.user.is_authenticated:
                profile = self.request.profile
                solved = user_completed_ids(profile)
                attempted = user_attempted_ids(profile)

                def _solved_sort_order(problem):
                    if problem.id in solved:
                        return 1
                    if problem.id in attempted:
                        return 0
                    return -1

                queryset = list(queryset)
                queryset.sort(key=_solved_sort_order, reverse=self.order.startswith('-'))
        elif sort_key == 'type':
            if self.show_types:
                queryset = list(queryset)
                queryset.sort(key=lambda problem: problem.types_list[0] if problem.types_list else '',
                              reverse=self.order.startswith('-'))
        if self.search_query and not self.request.GET.get('order'):
            if isinstance(queryset, list):
                queryset.sort(key=lambda problem: problem.code.lower() != self.search_query.lower())
            else:
                queryset = queryset.annotate(_code_match=Case(
                    When(code__iexact=self.search_query, then=0), default=1, output_field=IntegerField(),
                )).order_by('_code_match', *queryset.query.order_by)
        return queryset

    @cached_property
    def profile(self):
        if not self.request.user.is_authenticated:
            return None
        return self.request.profile

    @staticmethod
    def apply_full_text(queryset, query):
        if recjk.search(query):
            # MariaDB can't tokenize CJK properly, fallback to LIKE '%term%' for each term.
            for term in query.split():
                queryset = queryset.filter(Q(name__icontains=term) | Q(description__icontains=term) |
                                           Q(contests__contest__name__icontains=term) |
                                           Q(types__name__icontains=term))
            return queryset
        return queryset.search(query, queryset.BOOLEAN).extra(order_by=['-relevance'])

    def get_filter(self):
        _filter = Q(is_public=True) & Q(is_organization_private=False)
        if self.profile is not None:
            _filter = Problem.q_add_author_curator_tester(_filter, self.profile)
        return _filter

    def get_normal_queryset(self):
        _filter = self.get_filter()
        queryset = Problem.available.filter(_filter).select_related('group').defer('description', 'summary')

        if self.profile is not None and self.hide_solved:
            queryset = queryset.exclude(id__in=Submission.objects
                                        .filter(user=self.profile, result='AC')
                                        .values_list('problem_id', flat=True))
        if self.show_types:
            queryset = queryset.prefetch_related('types')
        queryset = queryset.annotate(has_public_editorial=Case(
            When(solution__is_public=True, solution__publish_on__lte=timezone.now(), then=True),
            default=False,
            output_field=BooleanField(),
        ))
        if self.has_public_editorial:
            queryset = queryset.filter(has_public_editorial=True)
        if self.category is not None:
            queryset = queryset.filter(group__id=self.category)
        if self.selected_types:
            if self.type_mode == 'and':
                for type_id in self.selected_types:
                    queryset = queryset.filter(types=type_id)
            else:
                queryset = queryset.filter(types__in=self.selected_types)
        if 'search' in self.request.GET:
            self.search_query = query = ' '.join(self.request.GET.getlist('search')).strip()
            if query:
                if settings.ENABLE_FTS and self.full_text:
                    matches = self.apply_full_text(queryset, query).order_by().values('pk')
                    queryset = queryset.filter(Q(code__icontains=query) | Q(pk__in=matches))
                else:
                    queryset = queryset.filter(
                        Q(code__icontains=query) | Q(name__icontains=query) | Q(source__icontains=query) |
                        Q(contests__contest__name__icontains=query) |
                        Q(types__name__icontains=query) |
                        Q(types__full_name__icontains=query) |
                        Q(description__icontains=query) |
                        Q(translations__name__icontains=query, translations__language=self.request.LANGUAGE_CODE))
        self.prepoint_queryset = queryset
        if self.point_start is not None:
            queryset = queryset.filter(points__gte=self.point_start)
        if self.point_end is not None:
            queryset = queryset.filter(points__lte=self.point_end)
        return queryset.distinct()

    def get_queryset(self):
        queryset = self.get_normal_queryset()
        return self.order_queryset(queryset)

    def get_hot_problems(self):
        return hot_problems(timedelta(days=1), settings.DMOJ_PROBLEM_HOT_PROBLEM_COUNT)

    def get_list_url(self):
        return reverse('problem_list')

    def get_context_data(self, **kwargs):
        context = super(ProblemList, self).get_context_data(**kwargs)
        context['hide_solved'] = int(self.hide_solved)
        context['show_types'] = int(self.show_types)
        context['has_public_editorial'] = int(self.has_public_editorial)
        context['full_text'] = int(self.full_text)
        context['category'] = self.category
        context['categories'] = ProblemGroup.objects.all()
        context['selected_types'] = self.selected_types
        context['type_mode'] = self.type_mode
        context['problem_types'] = ProblemType.objects.all()
        context['has_fts'] = settings.ENABLE_FTS
        context['search_query'] = self.search_query
        context['completed_problem_ids'] = self.get_completed_problems()
        context['attempted_problems'] = self.get_attempted_problems()
        context['hot_problems'] = self.get_hot_problems()
        context['point_start'], context['point_end'], context['point_values'] = self.get_noui_slider_points()
        context.update(self.get_sort_context())
        context.update(self.get_sort_paginate_context())
        if self.uses_ink():
            context['ink_list_url'] = self.get_list_url()
            filters = self.request.GET.copy()
            filters.pop('page', None)
            context['ink_random_query'] = filters.urlencode()
            for key in self.preference_keys:
                filters.pop(key, None)
            context['ink_preference_query'] = filters.urlencode()
            context['ink_order'] = self.order
            context['ink_point_start'] = self.point_start
            context['ink_point_end'] = self.point_end
            context['ink_filter_chips'] = self.get_ink_filter_chips(context)
        return context

    def get_ink_filter_chips(self, context):
        params = self.request.GET.copy()
        params.pop('page', None)
        if not self.request.GET:
            for name in self.preference_keys:
                if getattr(self, name):
                    params[name] = '1'
        base = context['ink_list_url']
        chips = []

        def add(label, name, value=None):
            retained = params.copy()
            if value is None:
                retained.pop(name, None)
            else:
                retained.setlist(name, [item for item in params.getlist(name) if item != value])
            chips.append((label, base + '?' + (retained.urlencode() or 'search=') + '#result-summary'))

        if self.search_query:
            add(self.search_query, 'search')
        if self.category:
            for group in context['categories']:
                if group.pk == self.category:
                    add(group.full_name, 'category')
                    break
        if self.selected_types:
            for problem_type in context['problem_types']:
                if problem_type.pk in self.selected_types:
                    add(problem_type.full_name, 'type', str(problem_type.pk))
        if self.point_start is not None:
            add(_('Minimum points: %(points)s') % {'points': self.point_start}, 'point_start')
        if self.point_end is not None:
            add(_('Maximum points: %(points)s') % {'points': self.point_end}, 'point_end')
        if self.hide_solved and self.request.user.is_authenticated:
            add(_('Hide solved problems'), 'hide_solved')
        if self.has_public_editorial:
            add(_('Has editorial'), 'has_public_editorial')
        return chips

    def get_noui_slider_points(self):
        points = sorted(self.prepoint_queryset.values_list('points', flat=True).distinct())
        if not points:
            return 0, 0, {}
        if len(points) == 1:
            return points[0] - 1, points[0] + 1, {
                'min': points[0] - 1,
                '50%': points[0],
                'max': points[0] + 1,
            }

        start, end = points[0], points[-1]
        if self.point_start is not None:
            start = self.point_start
        if self.point_end is not None:
            end = self.point_end
        points_map = {0.0: 'min', 1.0: 'max'}
        size = len(points) - 1
        return start, end, {points_map.get(i / size, '%.2f%%' % (100 * i / size,)): j for i, j in enumerate(points)}

    def GET_with_session(self, request, key):
        if not request.GET:
            return request.session.get(key, False)
        return request.GET.get(key, None) == '1'

    def setup_problem_list(self, request):
        self.hide_solved = self.GET_with_session(request, 'hide_solved')
        self.show_types = self.GET_with_session(request, 'show_types')
        self.full_text = self.GET_with_session(request, 'full_text')
        self.has_public_editorial = self.GET_with_session(request, 'has_public_editorial')

        self.search_query = None
        self.category = None
        self.selected_types = []

        # This actually copies into the instance dictionary...
        self.all_sorts = set(self.all_sorts)
        if not self.show_types:
            self.all_sorts.discard('type')

        self.category = safe_int_or_none(request.GET.get('category'))
        self.type_mode = request.GET.get('type_mode', 'or').lower()
        if self.type_mode not in ('and', 'or'):
            self.type_mode = 'or'
        if 'type' in request.GET:
            try:
                self.selected_types = list(map(int, request.GET.getlist('type')))
            except ValueError:
                pass

        self.point_start = safe_float_or_none(request.GET.get('point_start'))
        self.point_end = safe_float_or_none(request.GET.get('point_end'))

    def get(self, request, *args, **kwargs):
        self.setup_problem_list(request)

        try:
            return super(ProblemList, self).get(request, *args, **kwargs)
        except ProgrammingError as e:
            return generic_message(request, 'FTS syntax error', e.args[1], status=400)

    def post(self, request, *args, **kwargs):
        if self.uses_ink() and request.POST.get('ink_preferences') == '1':
            filters = request.GET.copy()
            filters.pop('page', None)
            for key in self.preference_keys:
                filters.pop(key, None)
                if request.POST.get(key) == '1':
                    filters[key] = '1'
            query = filters.urlencode()
            redirect_url = request.path + ('?' + query if query else '')
        else:
            filters = request.GET
            redirect_url = request.get_full_path()

        for key in self.preference_keys:
            if key in filters:
                request.session[key] = filters.get(key) == '1'
            else:
                request.session.pop(key, None)
        return HttpResponseRedirect(redirect_url)


class LanguageTemplateAjax(View):
    def get(self, request, *args, **kwargs):
        try:
            language = get_object_or_404(Language, id=int(request.GET.get('id', 0)))
        except ValueError:
            raise Http404()
        return HttpResponse(language.template, content_type='text/plain')


class RandomProblem(ProblemList):
    def get(self, request, *args, **kwargs):
        self.setup_problem_list(request)
        if self.in_contest:
            raise Http404()

        queryset = self.get_normal_queryset()
        count = queryset.count()
        if not count:
            return HttpResponseRedirect('%s%s%s' % (reverse('problem_list'), request.META['QUERY_STRING'] and '?',
                                                    request.META['QUERY_STRING']))
        return HttpResponseRedirect(queryset[randrange(count)].get_absolute_url())


class ProblemSubmit(LoginRequiredMixin, ProblemMixin, TitleMixin, ProblemSubmitMixin, SingleObjectFormView):
    template_name = 'problem/submit.html'
    ink_template_name = 'ink/problem/submit.html'
    form_class = ProblemSubmitForm

    def get_content_title(self):
        return mark_safe(
            escape(_('Submit to %s')) % format_html(
                '<a href="{0}">{1}</a>',
                reverse('problem_detail', args=[self.object.code]),
                self.object.translated_name(self.request.LANGUAGE_CODE),
            ),
        )

    def get_title(self):
        return _('Submit to %s') % self.object.translated_name(self.request.LANGUAGE_CODE)

    def get_form(self, form_class=None):
        return self.get_submit_form(bound=self.request.method == 'POST')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(self.get_submit_context(context.get('form')))
        return context

    def form_valid(self, form):
        response, failed_form = self.handle_submission_post(self.request)
        if failed_form:
            return self.form_invalid(failed_form)
        return response

    def get_success_url(self):
        # This is for compatibility with the parent class
        return reverse('submission_status', args=(1,))

    def post(self, request, *args, **kwargs):
        try:
            return super().post(request, *args, **kwargs)
        except Http404:
            # Is this really necessary? This entire post() method could be removed if we don't log this.
            user_logger.info(
                'Naughty user %s wants to submit to %s without permission',
                request.user.username,
                kwargs.get(self.slug_url_kwarg),
            )
            return HttpResponseForbidden(
                format_html('<h1>{0}</h1>', _('You are not allowed to submit to this problem.')),
            )

    def dispatch(self, request, *args, **kwargs):
        submission_id = kwargs.get('submission')
        if submission_id is not None:
            self.old_submission = get_object_or_404(
                Submission.objects.select_related('source', 'language'),
                id=submission_id,
            )
            if self.old_submission.language.file_only:
                raise Http404()
            if not request.user.has_perm('judge.resubmit_other') and self.old_submission.user != request.profile:
                raise PermissionDenied()
        else:
            self.old_submission = None

        return super().dispatch(request, *args, **kwargs)


class ProblemClone(InkToolFormMixin, ProblemMixin, PermissionRequiredMixin, TitleMixin, SingleObjectFormView):
    title = gettext_lazy('Clone Problem')
    template_name = 'problem/clone.html'
    form_class = ProblemCloneForm
    permission_required = 'judge.clone_problem'

    def form_valid(self, form):
        problem = self.object

        languages = problem.allowed_languages.all()
        # Materialise now, while `problem` still has its original pk. `language_limits` is a
        # reverse FK, so `.set()` on it would RE-PARENT the originals' rows to the clone,
        # silently stripping the limits from the source problem. We copy them instead.
        language_limits = list(problem.language_limits.all())
        organization = problem.organization
        types = problem.types.all()
        old_code = problem.code

        problem.pk = None
        problem.is_public = False
        problem.ac_rate = 0
        problem.user_count = 0
        problem.code = form.cleaned_data['code']
        problem.date = timezone.now()
        with revisions.create_revision(atomic=True):
            problem.save(is_clone=True)
            problem.curators.add(self.request.profile)
            problem.allowed_languages.set(languages)
            for language_limit in language_limits:
                language_limit.pk = None
                language_limit.problem = problem
            LanguageLimit.objects.bulk_create(language_limits)
            problem.organization = organization
            problem.types.set(types)
            revisions.set_user(self.request.user)
            revisions.set_comment(_('Cloned problem from %s') % old_code)

        return HttpResponseRedirect(reverse('problem_edit', args=(problem.code,)))

    def dispatch(self, request, *args, **kwargs):
        self.object = self.get_object()
        if not self.object.is_editable_by(request.user):
            raise PermissionDenied()
        return super().dispatch(request, *args, **kwargs)


class ProblemCreate(InkToolFormMixin, PermissionRequiredMixin, TitleMixin, CreateView):
    ink_martor_editors = True
    template_name = 'problem/create.html'
    model = Problem
    form_class = ProblemEditForm
    permission_required = 'judge.add_problem'

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['user'] = self.request.user
        return kwargs

    def get_title(self):
        return _('Creating new problem')

    def get_content_title(self):
        return _('Creating new problem')

    def save_statement(self, form, problem):
        statement_file = form.files.get('statement_file', None)
        if statement_file is not None:
            problem.pdf_url = pdf_statement_uploader(statement_file)

    def form_valid(self, form):
        with revisions.create_revision(atomic=True):
            self.object = problem = form.save()
            problem.curators.add(self.request.user.profile)
            problem.allowed_languages.set(Language.objects.filter(include_in_problem=True))
            problem.date = timezone.now()
            self.save_statement(form, problem)
            problem.save()

            revisions.set_comment(_('Created on site'))
            revisions.set_user(self.request.user)

        return HttpResponseRedirect(self.get_success_url())

    def get_initial(self):
        initial = super(ProblemCreate, self).get_initial()
        initial = initial.copy()
        initial['description'] = misc_config(self.request)['misc_config']['description_example']
        initial['memory_limit'] = 262144  # 256 MB
        initial['partial'] = True
        try:
            initial['group'] = ProblemGroup.objects.get(name='Uncategorized').pk
        except ProblemGroup.DoesNotExist:
            initial['group'] = ProblemGroup.objects.order_by('id').values_list('pk', flat=True).first()
        try:
            initial['types'] = ProblemType.objects.get(name='uncategorized').pk
        except ProblemType.DoesNotExist:
            initial['types'] = ProblemType.objects.order_by('id').values_list('pk', flat=True).first()
        return initial


class ProblemImportPolygon(InkToolFormMixin, PermissionRequiredMixin, TitleMixin, FormView):
    ink_template_name = 'ink/tools/polygon.html'
    ink_formsets = (('formset', gettext_lazy('Statement languages'), True),)
    title = gettext_lazy('Import problem from Codeforces Polygon package')
    template_name = 'problem/import-polygon.html'
    model = Problem
    form_class = ProblemImportPolygonForm
    permission_required = 'judge.import_polygon_package'

    def get_formset(self):
        return ProblemImportPolygonStatementFormSet(
            data=self.request.POST if self.request.POST else None,
            prefix='statements',
        )

    def get_context_data(self, **kwargs):
        if 'formset' not in kwargs:
            kwargs['formset'] = self.get_formset()
        context = super().get_context_data(**kwargs)
        context['site_languages_json'] = mark_safe(json.dumps({code: str(name) for code, name in settings.LANGUAGES}))
        return context

    def post(self, request, *args, **kwargs):
        form = self.get_form()
        formset = self.get_formset()
        if form.is_valid() and formset.is_valid():
            package = form.cleaned_data['package'].file
            code = form.cleaned_data['code']
            do_update = form.cleaned_data['do_update']
            config = {
                'ignore_zero_point_batches': form.cleaned_data['ignore_zero_point_batches'],
                'ignore_zero_point_cases': form.cleaned_data['ignore_zero_point_cases'],
                'append_main_solution_to_tutorial': form.cleaned_data['append_main_solution_to_tutorial'],
                'main_tutorial_language': form.cleaned_data.get('main_tutorial_language', None),
                'main_statement_language': None,
                'polygon_to_site_language_map': {},
            }
            mappings = [statement.cleaned_data for statement in formset if statement.cleaned_data]
            if len({row['site_language'] for row in mappings}) != len(mappings):
                form.add_error(None, _('Choose a different site language for each statement.'))
                return self.render_to_response(self.get_context_data(form=form, formset=formset))
            for statement in mappings:
                polygon_language = statement['polygon_language']
                site_language = statement['site_language']
                if site_language == settings.LANGUAGE_CODE:
                    config['main_statement_language'] = polygon_language
                else:
                    config['polygon_to_site_language_map'][polygon_language] = site_language

            try:
                importer = PolygonImporter(
                    package=package,
                    code=code,
                    authors=[self.request.profile],
                    curators=[],
                    do_update=do_update,
                    interactive=False,
                    config=config,
                )
                importer.run()
            except (BadZipFile, XMLSyntaxError):
                form.add_error('package', _('Not valid Polygon package'))
                return self.render_to_response(self.get_context_data(form=form, formset=formset), status=400)
            except ImportPolygonError as e:
                if not self.uses_ink():
                    return generic_message(request, _('Failed to import problem'), str(e), status=400)
                form.add_error(None, str(e))
                return self.render_to_response(self.get_context_data(form=form, formset=formset), status=400)

            return HttpResponseRedirect(reverse('problem_detail', args=[code]))

        return self.render_to_response(self.get_context_data(form=form, formset=formset))


class ProblemUpdatePolygon(ProblemImportPolygon, ProblemMixin, SingleObjectMixin):
    title = gettext_lazy('Update problem from Codeforces Polygon package')

    def get_object(self, queryset=None):
        problem = super().get_object(queryset)
        if not problem.is_editable_by(self.request.user):
            raise PermissionDenied()
        return problem

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['code'] = self.object.code
        return kwargs

    def dispatch(self, request, *args, **kwargs):
        self.object = self.get_object()
        return super().dispatch(request, *args, **kwargs)


class ProblemEdit(InkToolFormMixin, ProblemMixin, TitleMixin, UpdateView):
    ink_martor_editors = True
    ink_formsets = (
        ('lang_limit_formset', gettext_lazy('Language-specific resource limit'), True),
        ('solution_formset', gettext_lazy('Editorial'), False),
    )
    template_name = 'problem/editor.html'
    model = Problem
    form_class = ProblemEditForm

    def get_title(self):
        return _('Editing problem {0}').format(self.object.name)

    def get_content_title(self):
        return mark_safe(escape(_('Editing problem %s')) % (
            format_html('<a href="{1}">{0}</a>', self.object.name,
                        reverse('problem_detail', args=[self.object.code]))))

    def get_object(self, queryset=None):
        problem = super(ProblemEdit, self).get_object(queryset)
        if not problem.is_editable_by(self.request.user):
            raise PermissionDenied()
        return problem

    def get_solution_formset(self):
        if self.request.POST:
            return ProposeProblemSolutionFormSet(self.request.POST, instance=self.get_object())
        return ProposeProblemSolutionFormSet(instance=self.get_object())

    def get_language_limit_formset(self):
        if self.request.POST:
            return LanguageLimitFormSet(self.request.POST, instance=self.get_object(),
                                        form_kwargs={'user': self.request.user})
        return LanguageLimitFormSet(instance=self.get_object(), form_kwargs={'user': self.request.user})

    def get_context_data(self, **kwargs):
        data = super().get_context_data(**kwargs)
        if 'lang_limit_formset' not in data:
            data['lang_limit_formset'] = self.get_language_limit_formset()
        if 'solution_formset' not in data:
            data['solution_formset'] = self.get_solution_formset()
        return data

    def get_form_kwargs(self):
        kwargs = super(ProblemEdit, self).get_form_kwargs()
        if self.object.organization is not None:
            kwargs['org_pk'] = self.object.organization.id

        kwargs['user'] = self.request.user
        return kwargs

    def save_statement(self, form, problem):
        statement_file = form.files.get('statement_file', None)
        if statement_file is not None:
            problem.pdf_url = pdf_statement_uploader(statement_file)

    def post(self, request, *args, **kwargs):
        self.object = self.get_object()
        form = self.get_form()
        form_lang_limit = self.get_language_limit_formset()
        form_edit = self.get_solution_formset()
        if form.is_valid() and form_edit.is_valid() and form_lang_limit.is_valid():
            with revisions.create_revision(atomic=True):
                problem = form.save()
                self.save_statement(form, problem)
                problem.save()
                form_lang_limit.save()
                form_edit.save()

                revisions.set_comment(_('Edited from site'))
                revisions.set_user(self.request.user)

            return HttpResponseRedirect(reverse('problem_detail', args=[self.object.code]))

        return self.render_to_response(self.get_context_data(form=form, lang_limit_formset=form_lang_limit,
                                                             solution_formset=form_edit))

    def dispatch(self, request, *args, **kwargs):
        try:
            return super(ProblemEdit, self).dispatch(request, *args, **kwargs)
        except PermissionDenied:
            return generic_message(request, _("Can't edit problem"),
                                   _('You are not allowed to edit this problem.'), status=403)


class ProblemEditTypeGroup(InkToolFormMixin, PermissionRequiredMixin, ProblemMixin, TitleMixin, UpdateView):
    template_name = 'problem/type-group-editor.html'
    model = Problem
    form_class = ProblemEditTypeGroupForm
    permission_required = 'judge.edit_type_group_all_problem'

    def get_title(self):
        return _('Editing problem {0}').format(self.object.name)

    def post(self, request, *args, **kwargs):
        self.object = self.get_object()
        form = self.get_form()
        if form.is_valid():
            with revisions.create_revision(atomic=True):
                problem = form.save()
                problem.save()

                revisions.set_comment(_('Edited types/group from site'))
                revisions.set_user(self.request.user)

            return HttpResponseRedirect(reverse('problem_detail', args=[self.object.code]))

        return self.render_to_response(self.get_context_data(object=self.object))


class ProblemDelete(InkTemplateMixin, ProblemMixin, TitleMixin, DetailView):
    ink_template_name = 'ink/tools/problem-delete.html'
    template_name = 'problem/confirm_delete.html'

    def get_object(self, queryset=None):
        problem = super().get_object(queryset)
        if not problem.is_editable_by(self.request.user):
            raise PermissionDenied()
        return problem

    def get_title(self):
        return _('Delete problem %s') % self.object.name

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['affected_contests'] = Contest.objects.filter(
            contest_problems__problem=self.object,
        ).distinct()
        if self.uses_ink():
            context['affected_contests'] = context['affected_contests'].filter(
                pk__in=Contest.get_visible_contests(self.request.user).values('pk'),
            )
        context['next'] = self.request.GET.get('next', reverse('problem_list'))
        return context

    def post(self, request, *args, **kwargs):
        self.object = self.get_object()
        with revisions.create_revision(atomic=True):
            self.object.mark_as_deleted()
            revisions.set_user(self.request.user)
            revisions.set_comment(_('Marked as deleted'))
        next_url = request.POST.get('next', '')
        if not url_has_allowed_host_and_scheme(next_url, {request.get_host()}, require_https=request.is_secure()):
            next_url = reverse('problem_list')
        return HttpResponseRedirect(next_url)

    def dispatch(self, request, *args, **kwargs):
        try:
            return super().dispatch(request, *args, **kwargs)
        except PermissionDenied:
            return generic_message(request, _("Can't delete problem"),
                                   _('You are not allowed to delete this problem.'), status=403)
