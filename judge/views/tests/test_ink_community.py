from contextlib import nullcontext
from unittest.mock import patch
from urllib.parse import urlsplit

from django.contrib.flatpages.models import FlatPage
from django.contrib.sites.models import Site
from django.core import mail
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from reversion import revisions

from judge.models import Badge, Comment, CommentLock, GeneralIssue, Judge, Language, NavigationBar, Notification, \
    OrganizationRequest, Rating, Submission, Tag, TagGroup, TagProblem, Ticket
from judge.models.tests.util import (
    create_blogpost, create_contest, create_contest_participation, create_organization, create_problem, create_solution,
    create_user,
)
from judge.views.user import UserList


@override_settings(LHPOJ_INK_ENABLED=True, VNOJ_MAGAZINE_TAG_SLUG='', VNOJ_INTERACT_MIN_PROBLEM_COUNT=0,
                   VNOJ_COMMENT_MIN_LENGTH=1, VNOJ_COMMENT_MIN_CONTRIBUTION=-10, VNOJ_COMMENT_RATE_LIMIT_COUNT=None)
class InkCommunityTest(TestCase):
    fixtures = ['language_all.json']

    @classmethod
    def setUpTestData(cls):
        now = timezone.now()
        cls.writer = create_user('ink_writer', user_permissions=('see_private_solution',))
        cls.reader = create_user('ink_reader')
        cls.assignee = create_user('ink_assignee')
        cls.org = create_organization('ink_org')
        cls.writer.profile.organizations.add(cls.org)
        cls.post = create_blogpost('Accessible editorial news', slug='ink-news', visible=True, authors=('ink_writer',),
                                   summary='Public summary', content='An **example** with ~x^2~.', sticky=True)
        cls.draft = create_blogpost('Private draft fixture', slug='ink-draft', authors=('ink_writer',), visible=False)
        cls.future = create_blogpost('Unscheduled fixture', slug='ink-future', visible=True, authors=('ink_writer',),
                                     publish_on=now + timezone.timedelta(days=1))
        cls.org_post = create_blogpost('Member bulletin fixture', slug='ink-org', visible=True, authors=('ink_writer',),
                                       organization=cls.org)
        cls.problem = create_problem('ink_public_problem', is_public=True, authors=('ink_writer',))
        cls.solution = create_solution(problem=cls.problem, is_public=False, content='Restricted solution fixture')
        cls.ticket = Ticket.objects.create(
            user=cls.reader.profile, title='Fixture help request', notes='Restricted assignee notes fixture',
            linked_item=GeneralIssue.objects.create(issue_url='https://example.com/help'),
        )
        cls.ticket.assignees.add(cls.assignee.profile)

    def setUp(self):
        # MariaDB table locks implicitly commit the transaction opened by TestCase.
        for target, value in (
            ('judge.comments.LockModel', nullcontext()),
            ('django_vite.templatetags.django_vite.vite_asset', ''),
            ('judge.views.blog.generate_opengraph', ('', '')),
        ):
            patcher = patch(target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        comment_delivery = patch('judge.signals.on_new_comment.delay')
        self.enqueue_comment = comment_delivery.start()
        self.addCleanup(comment_delivery.stop)

    def test_home_shows_open_tickets_to_authorized_staff(self):
        home = reverse('home')
        self.assertNotContains(self.client.get(home), self.ticket.title)
        unrelated = create_user('ink_unrelated_staff', is_staff=True)
        self.client.force_login(unrelated)
        self.assertNotContains(self.client.get(home), self.ticket.title)

        self.assignee.is_staff = True
        self.assignee.save(update_fields=['is_staff'])
        self.client.force_login(self.assignee)
        page = self.client.get(home)
        self.assertContains(page, 'id="home-tickets-title"')
        self.assertContains(page, reverse('ticket', args=[self.ticket.id]))
        self.assertContains(page, self.ticket.title)
        self.assertNotContains(page, self.ticket.notes)

        Ticket.objects.filter(id=self.ticket.id).update(is_open=False)
        self.assertNotContains(self.client.get(home), self.ticket.title)

    def test_user_search_handles_case_and_missing_users(self):
        path = reverse('user_ranking_redirect')
        matched = self.client.get(path, {'handle': 'INK_READER'})
        self.assertEqual(matched.status_code, 302)
        self.assertTrue(matched.url.endswith('#!ink_reader'))
        partial = self.client.get(path, {'handle': 'ink_'}, follow=True)
        self.assertEqual(partial.status_code, 200)
        self.assertContains(partial, 'ink_reader')
        self.assertContains(partial, 'ink_writer')
        missing = self.client.get(path, {'handle': 'missing_ui_feedback_user'}, follow=True)
        self.assertContains(missing, 'No matching users for')

    def test_member_search_finds_unranked_active_accounts(self):
        self.reader.profile.is_unlisted = True
        self.reader.profile.save(update_fields=['is_unlisted'])
        path = reverse('user_list')
        self.assertNotContains(self.client.get(path), 'id="!ink_reader"')
        results = self.client.get(path, {'search': 'INK_READER'})
        self.assertContains(results, 'id="!ink_reader"')
        self.assertTrue(results.context_data['ink_hide_ranks'])

    def test_home_blog_and_direct_fragments_share_visibility(self):
        for path in (reverse('home'), reverse('blog_modern_list'), reverse('blog_post_list')):
            with self.subTest(path=path):
                page = self.client.get(path)
                self.assertContains(page, self.post.title)
                self.assertNotContains(page, self.draft.title)
                self.assertNotContains(page, self.future.title)
                self.assertNotContains(page, self.org_post.title)
        rss = self.client.get(reverse('blog_rss'))
        self.assertContains(rss, self.post.title)
        for post in (self.draft, self.future, self.org_post):
            self.assertNotContains(rss, post.title)
            self.assertEqual(self.client.get(post.get_absolute_url()).status_code, 404)
            fragment = reverse('blog_post_comments', args=[post.pk, post.slug]) + '?ink=1'
            self.assertEqual(self.client.get(fragment).status_code, 404)
        self.client.force_login(self.writer)
        self.assertContains(self.client.get(self.draft.get_absolute_url()), 'Unpublished post')
        self.assertContains(self.client.get(reverse('user_blog', args=[self.writer.username])), self.draft.title)

    def test_organization_pages_keep_their_scope_and_membership_controls(self):
        self.org.admins.add(self.writer.profile)
        private_problem = create_problem('ink_private_org_problem', name='Organization-only fixture', is_public=True,
                                         organization=self.org, is_organization_private=True)
        submission = Submission.objects.create(problem=private_problem, user=self.writer.profile,
                                               language=Language.get_python3(), status='D', result='AC')
        home = reverse('organization_home', args=[self.org.slug])
        members = reverse('organization_users', args=[self.org.slug])
        problems = reverse('problem_list_organization', args=[self.org.slug])
        submissions = reverse('submission_list_organization', args=[self.org.slug])

        self.assertNotContains(self.client.get(home), self.org_post.title)
        self.assertNotContains(self.client.get(problems), private_problem.name, status_code=403)
        self.assertNotContains(self.client.get(submissions), f'/submission/{submission.pk}', status_code=403)
        self.client.force_login(self.writer)
        self.assertContains(self.client.get(home), self.org_post.title)
        self.assertContains(self.client.get(members), 'class="problem-table members-table"')
        problem_page = self.client.get(problems, {'search': 'Organization-only'})
        self.assertContains(problem_page, private_problem.name)
        self.assertContains(problem_page, f'action="{problems}"')
        self.assertContains(problem_page, f'href="{problems}?search=#result-summary"')
        self.assertContains(self.client.get(submissions, {'status': 'AC'}), f'/submission/{submission.pk}')

    def test_organization_join_form_and_request_approval_are_scoped(self):
        self.org.admins.add(self.writer.profile)
        self.org.is_open = False
        self.org.save(update_fields=['is_open'])
        request_url = reverse('request_organization', args=[self.org.slug])
        pending = reverse('organization_requests_pending', args=[self.org.slug])
        home = reverse('organization_home', args=[self.org.slug])
        self.client.force_login(self.reader)
        self.assertContains(self.client.get(request_url), 'name="reason"')
        response = self.client.post(request_url, {'reason': 'Membership fixture'})
        entry = OrganizationRequest.objects.get(user=self.reader.profile, organization=self.org)
        target = reverse('request_organization_detail', args=[self.org.slug, entry.pk])
        self.assertRedirects(response, target)
        self.assertContains(self.client.get(home), target)
        self.assertContains(self.client.get(target), 'Membership fixture')
        self.assertEqual(self.client.get(pending).status_code, 403)
        self.client.force_login(self.assignee)
        self.assertEqual(self.client.get(target).status_code, 403)
        self.client.force_login(self.writer)
        self.assertContains(self.client.get(pending), 'name="form-0-state"')
        self.assertRedirects(self.client.post(pending, {
            'form-TOTAL_FORMS': '1', 'form-INITIAL_FORMS': '1', 'form-0-id': entry.pk, 'form-0-state': 'A',
        }), pending)
        approved = reverse('organization_requests_approved', args=[self.org.slug])
        self.assertContains(self.client.get(approved), 'Membership fixture')
        self.assertIn(self.reader.profile, self.org)

    def test_tag_assignment_shows_bound_values_and_requires_permission(self):
        editor = create_user('ink_tag_editor', user_permissions=('add_tagproblem',))
        group = TagGroup.objects.create(code='ink-group', name='Algorithms')
        tag = Tag.objects.create(group=group, code='ink-tag', name='Implementation')
        tagged = TagProblem.objects.create(code='ink_tag_fixture', name='Tag fixture', link='https://example.test/task')
        assign = reverse('tagproblem_assign', args=[tagged.code])
        self.assertEqual(self.client.get(assign).status_code, 302)
        self.client.force_login(editor)
        self.assertContains(self.client.get(reverse('tagproblem_create')), 'name="problem_url"')
        self.assertContains(self.client.get(assign), 'name="tags" value="ink-tag"')
        invalid = self.client.post(assign, {'tags': [tag.code, 'invalid']})
        self.assertContains(invalid, 'value="ink-tag" checked')
        with patch('judge.views.tag.on_new_tag.delay'):
            self.assertRedirects(self.client.post(assign, {'tags': [tag.code]}), tagged.get_absolute_url())
        self.assertIn(tag, tagged.tag.all())

    def test_public_comment_post_and_history_preserve_host_scope(self):
        self.client.force_login(self.reader)
        draft = self.client.post(self.post.get_absolute_url(), {'body': ''})
        self.assertContains(draft, 'id="comments"', count=1)
        self.assertTrue(draft.context_data['comment_form'].errors)
        response = self.client.post(self.post.get_absolute_url(), {'body': 'An answer in **public**.'})
        comment = Comment.objects.get(page=f'b:{self.post.pk}')
        self.enqueue_comment.assert_called_once_with(comment.pk)
        self.assertEqual(response['Location'], comment.get_ink_url())
        fragment = reverse('blog_post_comments', args=[self.post.pk, self.post.slug]) + '?ink=1'
        page = self.client.get(fragment)
        self.assertContains(page, '<strong>public</strong>')
        self.assertContains(page, 'class="ink-avatar ink-avatar-32"')
        history = reverse('comment_revision_ajax', args=[comment.pk]) + '?ink=1'
        self.assertContains(self.client.get(history), '<strong>public</strong>')
        self.client.force_login(self.writer)
        vote = self.client.post(reverse('comment_upvote'), {'id': comment.pk, 'ink_vote': '1'})
        self.assertEqual(vote['Location'], comment.get_ink_url())

    def test_home_renders_blog_content_and_ink_colours_user_references(self):
        self.writer.profile.rating = 1500
        self.writer.profile.save(update_fields=['rating'])
        self.reader.profile.display_rank = 'admin'
        self.reader.profile.save(update_fields=['display_rank'])
        content = '**Full announcement** [user:ink_writer] [ruser:ink_reader] [Details](https://example.com/details)'
        self.post.content = content
        self.post.save(update_fields=['content'])
        self.problem.description = content
        self.problem.save(update_fields=['description'])
        problems = reverse('problem_list')
        NavigationBar.objects.create(key='problems', label='Problems', path=problems, order=1)

        home = self.client.get(reverse('home'))
        self.assertContains(home, f'href="{problems}"', count=1)
        self.assertNotContains(self.client.get(reverse('blog_modern_list')), 'Full announcement')
        for page in (home, self.client.get(self.post.get_absolute_url()),
                     self.client.get(self.problem.get_absolute_url())):
            self.assertContains(page, '<strong>Full announcement</strong>')
            self.assertContains(page, 'class="user-reference"', count=2)
            self.assertContains(page, 'class="handle role-handle--admin role-handle-name"')
            self.assertContains(page, '<a href="https://example.com/details">Details</a>', html=True)

    def test_new_comment_redirect_loads_its_page(self):
        self.client.force_login(self.reader)
        page = f'b:{self.post.pk}'
        for i in range(26):
            Comment.objects.create(page=page, author=self.writer.profile, body=f'Existing comment {i}')
        last_root = Comment.objects.filter(page=page, parent=None).order_by('tree_id').last()
        post = self.client.post(self.post.get_absolute_url(), {
            'body': 'A reply on the last page.',
            'parent': last_root.id,
        })
        response = self.client.get(post['Location'])
        self.assertEqual(response.context_data['comments_page_obj'].number, 2)
        self.assertContains(response, 'A reply on the last page.')

    def test_problem_discussion_keeps_statement_and_paginates_in_place(self):
        path = self.problem.get_absolute_url()
        fragment_url = reverse('problem_comments', args=[self.problem.code])
        page = 'p:' + self.problem.code
        for number in range(26):
            Comment.objects.create(page=page, author=self.writer.profile, body=f'Problem comment {number:02d}')
        last = Comment.objects.filter(page=page).order_by('-tree_id').first()

        home = self.client.get(path, {'discussion': '1'})
        self.assertContains(home, 'id="statement"')
        self.assertContains(home, 'problem-discussion')
        self.assertContains(home, 'Log in to comment')
        self.assertNotContains(home, last.body)
        link = self.client.get(last.get_ink_url())
        self.assertContains(link, 'id="statement"')
        self.assertContains(link, f'id="comment-{last.pk}"')
        fragment = self.client.get(fragment_url, {'ink': '1', 'page': 2})
        self.assertContains(fragment, last.body)
        self.assertNotContains(fragment, 'id="statement"')

        self.client.force_login(self.reader)
        rejected = self.client.post(path + '?page=2', {'parent': last.pk, 'body': ''})
        self.assertContains(rejected, 'id="statement"')
        self.assertContains(rejected, 'id="reply-%d"' % last.pk)
        self.assertContains(rejected, 'form-errors')
        reply = self.client.post(path + '?page=2', {'parent': last.pk, 'body': 'Reply from the problem page'})
        comment = Comment.objects.get(parent=last)
        self.assertEqual(reply['Location'], comment.get_ink_url())
        self.assertContains(self.client.get(reply['Location']), 'Reply from the problem page')

        CommentLock.objects.create(page=page)
        locked = self.client.get(fragment_url, {'ink': '1', 'page': 2})
        self.assertContains(locked, 'Comments are disabled on this page.')
        self.assertNotContains(locked, last.body)
        self.assertEqual(self.client.post(path, {'body': 'Blocked comment'}).status_code, 403)
        self.problem.is_public = False
        self.problem.save(update_fields=['is_public'])
        self.assertNotContains(self.client.get(fragment_url, {'ink': '1'}), 'Problem comment', status_code=404)

    def test_locked_editorial_and_private_post_block_writes_and_revisions(self):
        with revisions.create_revision():
            comment = Comment.objects.create(page='s:' + self.problem.code, author=self.writer.profile,
                                             body='Restricted comment fixture')
        self.client.force_login(self.reader)
        editorial = reverse('problem_editorial', args=[self.problem.code])
        fragment = reverse('problem_editorial_comments', args=[self.problem.code]) + '?ink=1'
        for path in (editorial, fragment):
            self.assertEqual(self.client.get(path).status_code, 404)
            self.assertEqual(self.client.post(path, {'body': 'Unauthorized reply'}).status_code, 404)
        self.assertEqual(self.client.get(reverse('comment_revision_ajax', args=[comment.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse('comment_upvote'), {'id': comment.pk}).status_code, 404)
        self.assertEqual(self.client.post(reverse('blog_upvote'), {'id': self.draft.pk}).status_code, 404)
        self.assertEqual(Comment.objects.filter(page=comment.page).count(), 1)
        self.client.force_login(self.writer)
        self.assertContains(self.client.get(editorial), 'Restricted solution fixture')

    def test_rank_uses_the_selected_metric_and_keeps_ties_across_pages(self):
        members = [('leader', 2300, 1), ('tie_a', 2156, 8), ('tie_b', 2156, 5), ('last', 1500, 3)]
        for username, rating, pp in members:
            profile = create_user(username).profile
            profile.rating = rating
            profile.points = 20 - pp
            profile.performance_points = pp
            profile.save(update_fields=['rating', 'points', 'performance_points'])
        with patch.object(UserList, 'paginate_by', 2):
            first = self.client.get(reverse('user_list'))
            second = self.client.get(reverse('user_list'), {'page': 2})
            self.assertEqual([(rank, user.user.username) for rank, user in first.context_data['users']],
                             [(1, 'leader'), (2, 'tie_a')])
            self.assertEqual([(rank, user.user.username) for rank, user in second.context_data['users']],
                             [(2, 'tie_b'), (4, 'last')])
            self.assertContains(second, 'rate-candidate-master')
            sorted_by_pp = self.client.get(reverse('user_list'), {'order': '-performance_points'})
            names = [user.user.username for _, user in sorted_by_pp.context_data['users']]
            self.assertEqual(names, ['tie_a', 'tie_b'])
            self.assertContains(sorted_by_pp, 'title="Performance points">PP')
            self.assertNotContains(sorted_by_pp, 'data-label="Points"')
            old_link = self.client.get(reverse('user_list'), {'order': '-points'})
            self.assertEqual(old_link.context_data['ink_sort_field'], 'performance_points')
            self.assertEqual([user.user.username for _, user in old_link.context_data['users']], names)
            self.assertRedirects(
                self.client.get(reverse('user_ranking_redirect'), {'handle': 'tie_b'}),
                reverse('user_list') + '?page=2#!tie_b',
            )

    def test_rating_effects_can_be_disabled_for_the_ink_shell(self):
        url = reverse('user_list')
        with override_settings(LHPOJ_INK_RATING_EFFECTS=True):
            self.assertContains(self.client.get(url), 'hx-history="false" data-rating-effects')
        with override_settings(LHPOJ_INK_RATING_EFFECTS=False):
            self.assertNotContains(self.client.get(url), 'data-rating-effects')

    def test_member_ranking_keeps_public_affiliation_in_the_user_cell(self):
        listed = create_organization('Ink listed organization', slug='ink-listed-org',
                                     short_name='INK-LISTED', is_unlisted=False)
        hidden = create_organization('Ink hidden organization', slug='ink-hidden-org',
                                     short_name='INK-HIDDEN', is_unlisted=True)
        self.writer.profile.organizations.add(listed, hidden)
        response = self.client.get(reverse('user_list'))
        self.assertContains(response, 'class="ranking-organizations"')
        self.assertContains(response, 'INK-LISTED')
        self.assertNotContains(response, 'INK-HIDDEN')
        self.assertNotContains(response, '<th scope="col" role="columnheader">Organizations</th>')

    def test_profile_renders_awarded_badges_with_image_fallbacks(self):
        path = reverse('user_page', args=[self.writer.username])
        self.assertNotContains(self.client.get(path), 'profile-awards-heading')
        featured = Badge.objects.create(name='Featured prize', mini='https://example.com/mini.png',
                                        full_size='https://example.com/full.png')
        small = Badge.objects.create(name='Mini prize', mini='https://example.com/mini-only.png')
        text_only = Badge.objects.create(name='Text prize')
        unawarded = Badge.objects.create(name='Unawarded prize')
        self.writer.profile.badges.add(featured, small, text_only)
        self.writer.profile.display_badge = featured
        self.writer.profile.save(update_fields=['display_badge'])
        response = self.client.get(path)
        self.assertContains(response, 'profile-award-selected', count=1)
        self.assertContains(response, 'src="https://example.com/full.png"')
        self.assertContains(response, 'src="https://example.com/mini-only.png"')
        self.assertContains(response, 'class="profile-award-initial">T</span>')
        self.assertNotContains(response, unawarded.name)

    def test_profile_excludes_private_history_and_keeps_account_actions_personal(self):
        now = timezone.now()
        for name, is_private in (('ink-public-2024', False), ('ink-private-2024', True)):
            contest = create_contest(name, is_visible=True, is_private=is_private,
                                     start_time=now - timezone.timedelta(days=2),
                                     end_time=now - timezone.timedelta(days=1))
            participation = create_contest_participation(contest=contest, user=self.writer.profile)
            Rating.objects.create(user=self.writer.profile, contest=contest, participation=participation, rank=1,
                                  rating=2156, mean=2156, performance=2156, last_rated=contest.end_time)
        path = reverse('user_page', args=[self.writer.username])
        public = self.client.get(path)
        self.assertContains(public, 'ink-public-2024')
        self.assertNotContains(public, 'ink-private-2024')
        self.assertNotContains(public, 'Account settings')
        self.client.force_login(self.writer)
        self.assertNotContains(self.client.get(path), 'Account settings')
        self.assertContains(self.client.get(reverse('user_edit_profile')), 'Account settings')
        language = Language.get_python3()
        submissions = [
            Submission.objects.create(user=self.writer.profile, problem=self.problem, language=language,
                                      status='D', points=points)
            for points in (5, 5, 3)
        ]
        Submission.objects.filter(pk__in=[submission.pk for submission in submissions[:2]]).update(date=now)
        solved = self.client.get(reverse('user_problems', args=[self.writer.username]))
        self.assertContains(solved, 'Solved problems')
        self.assertEqual([(row.sub_id, row.points) for row in solved.context_data['pp_breakdown']],
                         [(submissions[1].pk, 5)])

    def test_ticket_notes_and_activity_require_the_right_roles(self):
        url = reverse('ticket', args=[self.ticket.pk])
        notes = reverse('ticket_notes', args=[self.ticket.pk]) + '?ink=1'
        self.client.force_login(self.writer)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.get(notes).status_code, 403)
        self.client.force_login(self.reader)
        self.assertNotContains(self.client.get(url), 'Restricted assignee notes fixture')
        self.assertEqual(self.client.get(notes).status_code, 403)
        self.assertEqual(self.client.post(notes, {'notes': 'Invalid update', 'ink_ticket': '1'}).status_code, 403)
        self.assertEqual(self.client.post(reverse('ticket_good', args=[self.ticket.pk])).status_code, 403)
        with patch('judge.views.ticket.on_new_ticket_message.delay'):
            reply = self.client.post(url, {'body': 'Private reply fixture'})
        self.assertEqual(reply.status_code, 302)
        self.client.force_login(self.assignee)
        self.assertContains(self.client.get(url), 'Private reply fixture')
        self.assertContains(self.client.get(notes), 'Restricted assignee notes fixture')
        self.assertRedirects(self.client.post(notes, {'notes': 'Updated private notes', 'ink_ticket': '1'}), url)
        self.assertRedirects(self.client.post(reverse('ticket_close', args=[self.ticket.pk]), {'ink_ticket': '1'}), url)
        self.ticket.refresh_from_db()
        self.assertFalse(self.ticket.is_open)
        self.assertEqual(self.ticket.notes, 'Updated private notes')
        self.client.force_login(self.reader)
        self.assertNotContains(self.client.get(url), 'Updated private notes')

    @override_settings(AUTH_PASSWORD_VALIDATORS=[], EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
                       DEFAULT_FROM_EMAIL='accounts@example.test', SERVER_EMAIL='errors@example.test')
    def test_password_forms_keep_validation_and_reset_link_flow(self):
        old_password = 'old-local-fixture-password'
        new_password = 'new-local-fixture-password'
        self.reader.email = 'reader@example.test'
        self.reader.set_password(old_password)
        self.reader.save(update_fields=['email', 'password'])
        self.client.force_login(self.reader)
        change = reverse('password_change')
        fields = {'new_password1': new_password, 'new_password2': new_password}
        self.assertContains(self.client.get(change), 'class="auth-form password-form"')
        invalid = self.client.post(change, {**fields, 'old_password': 'incorrect'})
        self.assertIn('old_password', invalid.context_data['form'].errors)
        self.assertRedirects(self.client.post(change, {**fields, 'old_password': old_password}),
                             reverse('password_change_done'))
        self.assertEqual(int(self.client.session['_auth_user_id']), self.reader.pk)

        anonymous = Client()
        reset = reverse('password_reset')
        self.assertContains(anonymous.get(reset), 'class="auth-form password-form"')
        self.assertRedirects(anonymous.post(reset, {'email': self.reader.email}), reverse('password_reset_done'))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].from_email, 'accounts@example.test')
        reset_link = next(line for line in mail.outbox[0].body.splitlines() if '/password/reset/confirm/' in line)
        confirm = anonymous.get(urlsplit(reset_link).path)
        self.assertEqual(confirm.status_code, 302)
        self.assertContains(anonymous.get(confirm['Location']), 'name="new_password1"')
        reset_password = 'reset-local-fixture-password'
        self.assertRedirects(anonymous.post(confirm['Location'], {
            'new_password1': reset_password, 'new_password2': reset_password,
        }), reverse('password_reset_complete'))
        self.reader.refresh_from_db()
        self.assertTrue(self.reader.check_password(reset_password))
        invalid_link = reverse('password_reset_confirm', args=['invalid', 'invalid'])
        self.assertContains(anonymous.get(invalid_link), 'Invalid password reset link.')

    def test_notifications_read_and_open_are_recipient_scoped(self):
        path = reverse('notification_list')
        action = reverse('notification_mark_read')
        target = self.post.get_absolute_url()
        own = Notification.objects.create(recipient=self.reader.profile, title='Own fixture note', url=target)
        other = Notification.objects.create(recipient=self.writer.profile, title='Private fixture note', url=target)
        self.client.force_login(self.reader)
        self.assertContains(self.client.get(path), 'Own fixture note')
        self.assertNotContains(self.client.get(path), 'Private fixture note')
        denied = self.client.post(action, {'id': other.pk, 'open': '1', 'ink_notification': '1'})
        self.assertEqual(denied['Location'], path + '?status=all')
        other.refresh_from_db()
        self.assertFalse(other.read)
        self.assertRedirects(self.client.post(action, {'id': own.pk, 'open': '1', 'ink_notification': '1'}), target)
        own.refresh_from_db()
        self.assertTrue(own.read)
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.reader)
        self.assertEqual(csrf.post(action, {'id': own.pk, 'read': '0'}).status_code, 302)
        own.refresh_from_db()
        self.assertTrue(own.read)

    def test_public_information_and_offline_judge_scope(self):
        Judge.objects.create(name='ink-offline-fixture', online=False)
        flat = FlatPage.objects.create(url='/ink-fixture-info/', title='Community information fixture',
                                       content='Public **sample** body.', template_name='flatpages/markdown.html')
        flat.sites.add(Site.objects.get_current())
        self.assertContains(self.client.get(flat.url), 'community-reading')
        self.assertNotContains(self.client.get(reverse('status_all')), 'ink-offline-fixture')
        for name in ('runtime_list', 'version_matrix'):
            with self.subTest(name=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)
        for name in ('tagproblem_list', 'tagproblem_random', 'tagproblem_find'):
            with self.subTest(name=name):
                self.assertRedirects(self.client.get(reverse(name)), reverse('problem_list'),
                                     fetch_redirect_response=False)
        admin = create_user('ink_staff_fixture', is_staff=True)
        self.client.force_login(admin)
        self.assertContains(self.client.get(reverse('status_all')), 'ink-offline-fixture')
