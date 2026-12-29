import json

from django import forms
from django.conf import settings
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import ImproperlyConfigured, PermissionDenied, ValidationError
from django.http import Http404, HttpResponse, HttpResponseBadRequest, HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404
from django.template.defaultfilters import truncatechars
from django.template.loader import get_template
from django.urls import reverse, reverse_lazy
from django.utils.functional import cached_property
from django.utils.html import escape, format_html, linebreaks
from django.utils.safestring import mark_safe
from django.utils.translation import gettext as _, gettext_lazy
from django.views import View
from django.views.generic import ListView
from django.views.generic.detail import SingleObjectMixin
from django.views.generic.edit import FormView

from judge import event_poster as event
from judge.models import GeneralIssue, Notification, Problem, Profile, Ticket, TicketMessage, make_notification
from judge.tasks import on_new_ticket, on_new_ticket_message
from judge.utils.diggpaginator import DiggPaginator
from judge.utils.tickets import filter_visible_tickets, own_ticket_filter
from judge.utils.views import InkTemplateMixin, SingleObjectFormView, TitleMixin, paginate_query_context
from judge.views.problem import ProblemMixin
from judge.widgets import MartorWidget

ticket_widget = MartorWidget(attrs={'data-markdownfy-url': reverse_lazy('ticket_preview')})


class TicketForm(forms.Form):
    title = forms.CharField(max_length=100, label=gettext_lazy('Ticket title'))
    issue_url = forms.URLField(label=_('Related page URL'), max_length=200, required=False)
    body = forms.CharField(label=_('Message'), widget=ticket_widget)

    def __init__(self, request, issue_url=None, *args, **kwargs):
        self.request = request
        super(TicketForm, self).__init__(*args, **kwargs)
        self.fields['title'].widget.attrs.update({'placeholder': _('Ticket title')})
        self.fields['issue_url'].widget.attrs.update({'placeholder': _('Link to the issue')})
        self.fields['body'].widget.attrs.update({'placeholder': _('Issue description')})

        # if issue_url is not None, then the issue_url field is required
        if issue_url is not None:
            self.fields['issue_url'].required = True
            self.fields['issue_url'].initial = issue_url

    def clean(self):
        if self.request is not None and self.request.user.is_authenticated:
            profile = self.request.profile
            if profile.mute:
                suffix_msg = '' if profile.ban_reason is None else _(' Reason: ') + profile.ban_reason
                raise ValidationError(_('Your part is silent, little toad.') + suffix_msg)
        return super(TicketForm, self).clean()


class InkTicketFormMixin(InkTemplateMixin):
    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        if self.uses_ink() and 'body' in form.fields:
            form.fields['body'].widget = forms.Textarea(attrs={'rows': 7})
        return form


class NewTicketView(LoginRequiredMixin, InkTicketFormMixin, SingleObjectFormView):
    ink_template_name = 'ink/community/ticket-form.html'
    form_class = TicketForm
    template_name = 'ticket/new.html'

    def get_assignees(self):
        return []

    def get_form_kwargs(self):
        kwargs = super(NewTicketView, self).get_form_kwargs()
        kwargs['request'] = self.request
        return kwargs

    def form_valid(self, form):
        ticket = Ticket(user=self.request.profile, title=form.cleaned_data['title'])
        ticket.linked_item = self.object
        ticket.save()
        message = TicketMessage(ticket=ticket, user=ticket.user, body=form.cleaned_data['body'])
        message.save()
        ticket.assignees.set(self.get_assignees())
        if event.real:
            event.post('tickets', {
                'type': 'new-ticket', 'id': ticket.id,
                'message': message.id, 'user': ticket.user_id,
                'assignees': list(ticket.assignees.values_list('id', flat=True)),
            })
        make_notification(
            ticket.assignees.all(), title=_('New ticket: %s') % ticket.title, body=message.body,
            url=reverse('ticket', args=[ticket.id]), popup=True,
            priority=Notification.Priority.TICKET,
        )
        on_new_ticket.delay(ticket.pk, ticket.content_type.pk, ticket.object_id, form.cleaned_data['body'])
        return HttpResponseRedirect(reverse('ticket', args=[ticket.id]))


class NewIssueTicketView(LoginRequiredMixin, InkTicketFormMixin, TitleMixin, FormView):
    ink_template_name = 'ink/community/ticket-form.html'
    form_class = TicketForm
    template_name = 'ticket/new_issue.html'

    def get_form_kwargs(self):
        kwargs = super(NewIssueTicketView, self).get_form_kwargs()
        kwargs['request'] = self.request
        kwargs['issue_url'] = self.request.GET.get('issue_url', '')
        return kwargs

    def get_title(self):
        return _('Open new issue')

    def get_content_title(self):
        return _('Open new issue')

    def form_valid(self, form):
        ticket = Ticket(user=self.request.profile, title=form.cleaned_data['title'])
        issue_object = GeneralIssue(issue_url=form.cleaned_data['issue_url'])
        issue_object.save()
        ticket.linked_item = issue_object
        ticket.save()
        message = TicketMessage(ticket=ticket, user=ticket.user, body=form.cleaned_data['body'])
        message.save()
        if event.real:
            event.post('tickets', {
                'type': 'new-ticket', 'id': ticket.id,
                'message': message.id, 'user': ticket.user_id,
                'assignees': [],
            })
        on_new_ticket.delay(ticket.pk, ticket.content_type.pk, ticket.object_id, form.cleaned_data['body'])
        return HttpResponseRedirect(reverse('ticket', args=[ticket.id]))


class NewProblemTicketView(ProblemMixin, TitleMixin, NewTicketView):
    template_name = 'ticket/new_problem.html'

    def get_assignees(self):
        if self.request.in_contest:
            contest = self.request.participation.contest
            if self.object.contests.filter(contest=contest).exists():
                return list(contest.authors.all()) + list(contest.curators.all())
        return list(self.object.authors.all()) + list(self.object.curators.all())

    def get_title(self):
        return _('New ticket for %s') % self.object.name

    def get_content_title(self):
        return mark_safe(escape(_('New ticket for %s')) %
                         format_html('<a href="{0}">{1}</a>', reverse('problem_detail', args=[self.object.code]),
                                     self.object.translated_name(self.request.LANGUAGE_CODE)))

    def form_valid(self, form):
        if not self.object.is_accessible_by(self.request.user):
            raise Http404()
        return super().form_valid(form)


class TicketCommentForm(forms.Form):
    body = forms.CharField(label=_('Message'), widget=ticket_widget)


class TicketMixin(LoginRequiredMixin):
    model = Ticket

    def get_object(self, queryset=None):
        ticket = super(TicketMixin, self).get_object(queryset)
        profile_id = self.request.profile.id
        if self.request.user.has_perm('judge.change_ticket'):
            return ticket
        if ticket.user_id == profile_id:
            return ticket
        if ticket.assignees.filter(id=profile_id).exists():
            return ticket
        linked = ticket.linked_item
        if isinstance(linked, Problem) and linked.is_editable_by(self.request.user):
            return ticket
        raise PermissionDenied()


class TicketView(InkTicketFormMixin, TitleMixin, TicketMixin, SingleObjectFormView):
    ink_template_name = 'ink/community/ticket.html'
    form_class = TicketCommentForm
    template_name = 'ticket/ticket.html'
    context_object_name = 'ticket'

    def form_valid(self, form):
        message = TicketMessage(user=self.request.profile,
                                body=form.cleaned_data['body'],
                                ticket=self.object)
        message.save()
        if event.real:
            event.post('tickets', {
                'type': 'ticket-message', 'id': self.object.id,
                'message': message.id, 'user': self.object.user_id,
                'assignees': list(self.object.assignees.values_list('id', flat=True)),
            })
            event.post('ticket-%d' % self.object.id, {
                'type': 'ticket-action', 'message': message.id,
            })

        if self.request.profile != self.object.user:
            recipient_ids = [self.object.user_id]
        else:
            recipient_ids = list(self.object.assignees.values_list('id', flat=True))

        make_notification(
            recipient_ids, title=_('New reply on ticket: %s') % self.object.title, body=message.body,
            url=reverse('ticket', args=[self.object.id]), popup=True,
            priority=Notification.Priority.TICKET,
        )

        on_new_ticket_message.delay(message.pk, message.ticket.pk, message.body)
        return HttpResponseRedirect('%s#message-%d' % (reverse('ticket', args=[self.object.id]), message.id))

    def get_title(self):
        return _('%(title)s - Ticket %(id)d') % {'title': self.object.title, 'id': self.object.id}

    def get_context_data(self, **kwargs):
        context = super(TicketView, self).get_context_data(**kwargs)
        context['ticket_messages'] = self.object.messages.select_related('user__user')
        context['assignees'] = self.object.assignees.select_related('user', 'display_badge')
        if self.request.profile != self.object.user:
            context['autofill_replies'] = json.dumps(getattr(settings, 'TICKET_AUTOFILL_REPLIES', []))
        return context


def may_manage_ticket_notes(request, ticket):
    return request.user.has_perm('judge.change_ticket') or ticket.assignees.filter(pk=request.profile.pk).exists()


class TicketStatusChangeView(TicketMixin, SingleObjectMixin, View):
    open = None
    contributive = None

    def post(self, request, *args, **kwargs):
        if self.open is None and self.contributive is None:
            raise ImproperlyConfigured('Need to define open or contributive')
        ticket = self.get_object()
        if self.open is not None and ticket.is_open != self.open:
            ticket.is_open = self.open
            ticket.save()
            action_msg = TicketMessage(ticket=ticket, user=request.profile, body='',
                                       action=TicketMessage.OPEN if self.open else TicketMessage.CLOSE)
            action_msg.save()
            if event.real:
                event.post('tickets', {
                    'type': 'ticket-status', 'id': ticket.id,
                    'open': self.open, 'user': ticket.user_id,
                    'assignees': list(ticket.assignees.values_list('id', flat=True)),
                    'title': ticket.title,
                })
                event.post('ticket-%d' % ticket.id, {
                    'type': 'ticket-action', 'open': self.open, 'message': action_msg.id,
                })

        if self.contributive is not None and not may_manage_ticket_notes(request, ticket):
            raise PermissionDenied()
        if self.contributive is not None and ticket.is_contributive != self.contributive:
            if ticket.user_id == request.profile.pk and not request.user.has_perm('judge.change_ticket'):
                return HttpResponseBadRequest(_('You cannot vote your own ticket.'), content_type='text/plain')
            ticket.user.update_contribution_points(settings.VNOJ_CP_TICKET *
                                                   (self.contributive - ticket.is_contributive))
            ticket.is_contributive = self.contributive
            ticket.save()
        if request.POST.get('ink_ticket') == '1':
            return HttpResponseRedirect(reverse('ticket', args=[ticket.id]))
        return HttpResponse(status=204)


class TicketNotesForm(forms.Form):
    notes = forms.CharField(widget=forms.Textarea(), required=False)


class TicketNotesEditView(InkTemplateMixin, TicketMixin, SingleObjectFormView):
    ink_template_name = 'ink/community/ticket-notes.html'
    template_name = 'ticket/edit-notes.html'
    form_class = TicketNotesForm
    context_object_name = 'ticket'

    def uses_ink(self):
        return (self.request.GET.get('ink') == '1' or self.request.POST.get('ink_ticket') == '1') and super().uses_ink()

    def get_object(self, queryset=None):
        ticket = super().get_object(queryset)
        if not may_manage_ticket_notes(self.request, ticket):
            raise PermissionDenied()
        return ticket

    def get_context_data(self, **kwargs):
        return super().get_context_data(title=_('Assignee notes'), **kwargs)

    def get_initial(self):
        return {'notes': self.get_object().notes}

    def form_valid(self, form):
        ticket = self.get_object()
        ticket.notes = notes = form.cleaned_data['notes']
        ticket.save(update_fields=['notes'])
        if self.uses_ink():
            return HttpResponseRedirect(reverse('ticket', args=[ticket.id]))
        if notes:
            return HttpResponse(linebreaks(notes, autoescape=True))
        else:
            return HttpResponse()

    def form_invalid(self, form):
        return HttpResponseBadRequest()


class TicketList(LoginRequiredMixin, InkTemplateMixin, ListView):
    ink_template_name = 'ink/community/tickets.html'
    model = Ticket
    template_name = 'ticket/list.html'
    context_object_name = 'tickets'
    paginate_by = 50
    paginator_class = DiggPaginator

    @cached_property
    def profile(self):
        return self.request.profile

    @cached_property
    def can_edit_all(self):
        return self.request.user.has_perm('judge.change_ticket')

    @cached_property
    def filter_users(self):
        return [value for value in self.request.GET.getlist('user') if value]

    @cached_property
    def filter_assignees(self):
        return [value for value in self.request.GET.getlist('assignee') if value]

    def GET_with_session(self, key):
        if not self.request.GET:
            return self.request.session.get(key, False)
        return self.request.GET.get(key, None) == '1'

    def _get_queryset(self):
        return Ticket.objects.select_related('user__user').prefetch_related('assignees__user').order_by('-id')

    def get_queryset(self):
        queryset = self._get_queryset()
        if self.GET_with_session('open'):
            queryset = queryset.filter(is_open=True)
        if self.GET_with_session('own'):
            queryset = queryset.filter(own_ticket_filter(self.profile.id))
        elif not self.can_edit_all:
            queryset = filter_visible_tickets(queryset, self.request.user)
        if self.filter_assignees:
            queryset = queryset.filter(assignees__user__username__in=self.filter_assignees)
        if self.filter_users:
            queryset = queryset.filter(user__user__username__in=self.filter_users)
        return queryset.distinct()

    def get_context_data(self, **kwargs):
        context = super(TicketList, self).get_context_data(**kwargs)

        page = context['page_obj']
        context['title'] = _('Tickets - Page %(number)d of %(total)d') % {
            'number': page.number,
            'total': page.paginator.num_pages,
        }
        context['can_edit_all'] = self.can_edit_all
        context['filter_status'] = {
            'open': self.GET_with_session('open'),
            'own': self.GET_with_session('own'),
            'user': self.filter_users,
            'assignee': self.filter_assignees,
            'user_id': json.dumps(list(Profile.objects.filter(user__username__in=self.filter_users)
                                       .values_list('id', flat=True))),
            'assignee_id': json.dumps(list(Profile.objects.filter(user__username__in=self.filter_assignees)
                                           .values_list('id', flat=True))),
            'own_id': self.profile.id if self.GET_with_session('own') else 'null',
        }
        context.update(paginate_query_context(self.request))
        return context

    def post(self, request, *args, **kwargs):
        if request.POST.get('ink_filters') == '1' and self.uses_ink():
            filters = request.GET.copy()
            filters.clear()
            filters['filter'] = '1'
            for key in ('open', 'own'):
                filters[key] = '1' if request.POST.get(key) == '1' else '0'
                if request.POST.get('ink_preferences') == '1':
                    request.session[key] = filters[key] == '1'
            for key in ('user', 'assignee'):
                filters.setlist(key, [value.strip() for value in request.POST.getlist(key) if value.strip()])
            return HttpResponseRedirect(request.path + '?' + filters.urlencode())
        filters = request.GET.copy()
        if request.POST.get('ink_preferences') == '1' and self.uses_ink():
            filters.pop('page', None)
            for key in ('open', 'own'):
                filters[key] = '1' if request.POST.get(key) == '1' else '0'
            target = request.path + '?' + filters.urlencode()
        else:
            target = request.get_full_path()
        for key in ('open', 'own'):
            if key in filters:
                request.session[key] = filters.get(key) == '1'
            else:
                request.session.pop(key, None)
        return HttpResponseRedirect(target)


class ProblemTicketListView(TicketList):
    @cached_property
    def problem(self):
        return get_object_or_404(Problem, code=self.kwargs.get('problem'))

    def get_context_data(self, **kwargs):
        return super().get_context_data(problem=self.problem, **kwargs)

    def _get_queryset(self):
        problem = self.problem
        if problem.is_editable_by(self.request.user):
            return problem.tickets.order_by('-id')
        elif problem.is_accessible_by(self.request.user):
            return problem.tickets.filter(own_ticket_filter(self.profile.id)).order_by('-id')
        raise Http404()


class TicketListDataAjax(TicketMixin, SingleObjectMixin, View):
    def get(self, request, *args, **kwargs):
        try:
            self.kwargs['pk'] = int(request.GET['id'])
        except (KeyError, ValueError):
            return HttpResponseBadRequest()
        ticket = self.get_object()
        message = ticket.messages.first()
        return JsonResponse({
            'row': get_template('ticket/row.html').render({'ticket': ticket}, request),
            'notification': {
                'title': _('New Ticket: %s') % ticket.title,
                'body': '%s\n%s' % (_('#%(id)d, assigned to: %(users)s') % {
                    'id': ticket.id,
                    'users': (_(', ').join(ticket.assignees.values_list('user__username', flat=True)) or _('no one')),
                }, truncatechars(message.body, 200)),
            },
        })


class TicketMessageDataAjax(TicketMixin, SingleObjectMixin, View):
    def get(self, request, *args, **kwargs):
        try:
            message_id = int(request.GET['message'])
        except (KeyError, ValueError):
            return HttpResponseBadRequest()
        ticket = self.get_object()
        try:
            message = ticket.messages.get(id=message_id)
        except TicketMessage.DoesNotExist:
            return HttpResponseBadRequest()
        return JsonResponse({
            'message': get_template('ticket/message.html').render({'message': message, 'ticket': ticket}, request),
            'notification': {
                'title': _('New Ticket Message For: %s') % ticket.title,
                'body': truncatechars(message.body, 200)
                if message.action == TicketMessage.MESSAGE else _('Status changed'),
            },
        })
