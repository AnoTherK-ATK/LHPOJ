from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from judge.jinja2.markdown import markdown
from judge.models import ContestSubmission, Judge, Language, Submission, SubmissionSource, SubmissionTestCase
from judge.models.problem import ProblemTestcaseAccess, ProblemTestcaseResultAccess, SubmissionSourceAccess
from judge.models.tests.util import create_contest, create_contest_participation, create_contest_problem, \
    create_organization, create_problem, create_user

INK_PRACTICE_VIEWS = (
    'home', 'problem_list', 'problem_detail', 'problem_submit', 'auth_login', 'registration_register',
    'submission_status', 'submission_source', 'ranked_submissions', 'contest_ranked_submissions',
    'all_submissions', 'all_user_submissions', 'all_user_submissions_old', 'chronological_submissions',
    'user_submissions',
)


@override_settings(LHPOJ_INK_ENABLED=True, LHPOJ_INK_VIEWS=INK_PRACTICE_VIEWS)
class InkPracticeTest(TestCase):
    fixtures = ['language_all.json']

    @classmethod
    def setUpTestData(cls):
        cls.student = create_user('student_t2')
        cls.other = create_user('other_t2')
        cls.author = create_user('author_t2')
        cls.python = Language.get_python3()
        cls.file_language = Language.objects.create(
            key='T2FILE', name='T2 upload', common_name='T2 upload', ace='text',
            pygments='text', file_only=True, extension='txt', file_size_limit=1,
        )
        cls.problem = create_problem(
            'ink_t2', name='Practice jump', description='Read **the statement**.',
            is_public=True, points=.45, allowed_languages=(cls.python.key, cls.file_language.key),
            authors=('author_t2',), submission_source_visibility_mode=SubmissionSourceAccess.ONLY_OWN,
            testcase_visibility_mode=ProblemTestcaseAccess.AUTHOR_ONLY,
        )
        cls.judge = Judge.objects.create(name='fixture-t2', online=True)
        cls.judge.problems.add(cls.problem)
        cls.judge.runtimes.add(cls.python, cls.file_language)

    def setUp(self):
        self.detail = reverse('problem_detail', args=[self.problem.code])
        self.submit = reverse('problem_submit', args=[self.problem.code])
        self.payload = {'language': self.python.pk, 'source': 'print(0)', 'ink_practice': '1'}
        for target, value in (
            ('django_vite.templatetags.django_vite.vite_asset', ''),
            ('judge.views.problem.generate_opengraph', ('', '')),
        ):
            patcher = patch(target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def sign_in(self):
        self.client.force_login(self.student)

    @override_settings(VNOJ_INTERACT_MIN_PROBLEM_COUNT=0)
    def test_blank_comment_keeps_practice_submission_form_unbound(self):
        self.sign_in()
        response = self.client.post(self.detail, {'body': ''})
        self.assertEqual(response.status_code, 200)
        self.assertIn('body', response.context_data['comment_form'].errors)
        self.assertFalse(response.context_data['form'].is_bound)
        self.assertEqual(Submission.objects.filter(problem=self.problem).count(), 0)

    @override_settings(LANGUAGE_CODE='en')
    def test_site_preferences_switch_language_for_guest_and_member(self):
        switch = reverse('set_language')
        location = self.detail + '?sample=1#comments'
        self.assertContains(self.client.get(self.detail), 'class="site-preferences ui-dropdown"')
        response = self.client.post(switch, {'language': 'vi', 'next': location})
        self.assertRedirects(response, location, fetch_redirect_response=False)
        self.assertContains(self.client.get(self.detail), '<html lang="vi"')
        self.sign_in()
        self.assertContains(self.client.get(self.detail), '<html lang="vi"')
        response = self.client.post(switch, {'language': 'en', 'next': location})
        self.assertRedirects(response, location, fetch_redirect_response=False)
        self.assertContains(self.client.get(self.detail), '<html lang="en"')

    @override_settings(DEFAULT_USER_LANGUAGE='NOT_IN_DB', REGISTRATION_OPEN=True, SEND_ACTIVATION_EMAIL=False,
                       EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
    def test_registration_accepts_imported_database_without_default_language(self):
        registration = reverse('registration_register')
        login = reverse('auth_login')
        self.assertContains(self.client.get(login), 'id="primary-nav"')
        registration_page = self.client.get(registration)
        self.assertContains(registration_page, 'name="language"')
        self.assertNotContains(registration_page, '&lt;ul&gt;')
        self.assertContains(registration_page, 'id="id_password1_helptext"', count=1)
        password = 'K2T!registration-synthetic'
        data = {
            'username': 'new_ink_member', 'full_name': 'New Ink member', 'email': 'new-ink-member@example.test',
            'password1': password, 'password2': password, 'timezone': 'UTC', 'language': self.python.pk,
        }
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(registration, data)
        self.assertRedirects(response, reverse('registration_complete'), fetch_redirect_response=False)
        account = get_user_model().objects.get(username=data['username'])
        self.assertTrue(account.is_active)
        self.assertEqual(account.profile.language, self.python)
        self.assertTrue(self.client.login(username=account.username, password=password))

    def test_python_label_handles_existing_malformed_names(self):
        for name in ('Python 3 3.', 'python3 3.'):
            language = Language(key='PY3', name=name, short_name=name, info='3.')
            self.assertEqual(language.short_display_name, 'Python 3')
            self.assertEqual(language.display_name, 'Python 3')

    def test_math_preserves_literal_dollars_and_code(self):
        source = r'Cost: \$5 and \$10. Raw prices: $5 and $10. Code: `\$5`. Equation: $n+1$.'
        for style in ('problem', 'solution'):
            with self.subTest(style=style):
                rendered = markdown(source, style)
                self.assertIn('Cost: $5 and $10. Raw prices: $5 and $10.', rendered)
                self.assertIn(r'<code>\$5</code>', rendered)
                self.assertEqual(rendered.count('<math '), 1)

    def test_ink_statement_formats_and_updates_the_cached_description(self):
        self.problem.description = (
            '> A quoted example\n>\n> > A nested quote\n\n>! A hidden example\n\n'
            '| Input | Output |\n| --- | --- |\n| `1` | **One** |\n\n```python\nprint(1)\n```'
        )
        self.problem.save(update_fields=['description'])
        page = self.client.get(self.detail)
        self.assertContains(page, '<blockquote>', count=2)
        self.assertContains(page, '<details class="ink-spoiler">')
        self.assertContains(page, '<table class="table">')
        self.assertContains(page, '<code>1</code>')
        self.assertContains(page, '<div class="codehilite">')
        preview = self.client.post(reverse('problem_preview'), {'content': '>! A hidden example', 'ink': '1'})
        self.assertContains(preview, '<details class="ink-spoiler">')
        self.problem.description = 'Revised description'
        self.problem.save(update_fields=['description'])
        revised = self.client.get(self.detail)
        self.assertContains(revised, 'Revised description')
        self.assertNotContains(revised, 'A quoted example')

    def test_source_keeps_line_links_and_existing_permissions(self):
        submission = Submission.objects.create(user=self.student.profile, problem=self.problem, language=self.python)
        SubmissionSource.objects.create(submission=submission, source='print(1)\nprint(2)')
        path = reverse('submission_source', args=[submission.pk])
        self.assertEqual(self.client.get(path).status_code, 302)
        self.sign_in()
        page = self.client.get(path)
        self.assertContains(page, 'class="ink-source-scroll"')
        self.assertContains(page, 'id="line-2" href="#line-2"')
        self.client.force_login(self.other)
        self.assertNotContains(self.client.get(path), 'class="ink-source-scroll"', status_code=403)

    def test_ranked_submissions_keep_filters_and_choose_best_visible_attempt(self):
        contest = create_contest('ink-rank', is_visible=True, format_config={})
        problem = create_contest_problem(contest, self.problem)
        participation = create_contest_participation(contest, self.student.profile)
        common = {'user': self.student.profile, 'problem': self.problem, 'status': 'D', 'result': 'AC'}
        faster_lower_score = Submission.objects.create(**common, language=self.python, points=.2, time=.1)
        best_practice = Submission.objects.create(**common, language=self.python, points=.45, time=.8)
        fastest_other_language = Submission.objects.create(**common, language=self.file_language, points=.45, time=.4)
        for submission, contest_points in ((faster_lower_score, 50), (best_practice, 30)):
            submission.contest_object = contest
            submission.save(update_fields=['contest_object'])
            ContestSubmission.objects.create(submission=submission, problem=problem, participation=participation,
                                             points=contest_points)

        self.client.force_login(self.author)
        practice = reverse('ranked_submissions', args=[self.problem.code])
        response = self.client.get(practice, {'language': self.python.key})
        self.assertContains(response, 'data-label="Rank"')
        self.assertEqual([row.pk for row in response.context_data['submissions']], [best_practice.pk])
        self.assertIn(self.python.key, response.context_data['selected_languages'])
        response = self.client.get(practice)
        self.assertEqual([row.pk for row in response.context_data['submissions']], [fastest_other_language.pk])

        self.sign_in()
        contest_rank = reverse('contest_ranked_submissions', args=[contest.key, self.problem.code])
        response = self.client.get(contest_rank)
        self.assertContains(response, 'data-label="Points">50')
        self.assertEqual([row.pk for row in response.context_data['submissions']], [faster_lower_score.pk])

    def post_wa(self, submission, *args, **kwargs):
        submission.status = 'D'
        submission.result = 'WA'
        submission.points = 0
        submission.case_total = 1
        submission.time = .007
        submission.memory = 2048
        submission.save(update_fields=['status', 'result', 'points', 'case_total', 'time', 'memory'])
        SubmissionTestCase.objects.create(
            submission=submission, case=1, batch=1, status='WA', time=.007,
            memory=2048, points=0, total=1, output='PRIVATE_OUTPUT',
        )

    def test_search_to_wa_and_edit_exact_source(self):
        self.assertContains(self.client.get(reverse('problem_list'), {'search': 'Practice jump'}), self.detail)
        self.assertContains(self.client.get(self.detail), 'the statement')
        self.assertContains(self.client.get(self.detail), reverse('auth_login'))
        self.sign_in()
        self.assertContains(self.client.get(self.detail), 'data-ink-submit')
        with patch.object(Submission, 'judge', autospec=True, side_effect=self.post_wa) as judge:
            response = self.client.post(self.detail, self.payload)
            judge.assert_called_once()
        submission = Submission.objects.get(problem=self.problem, user=self.student.profile)
        self.assertEqual(response['Location'], submission.get_absolute_url())
        result = self.client.get(response['Location'])
        self.assertContains(result, 'data-state="WA"')
        self.assertContains(result, 'data-complete="1"')
        self.assertNotContains(result, 'PRIVATE_OUTPUT')
        resubmit = reverse('problem_submit', args=[self.problem.code, submission.id])
        self.assertContains(result, resubmit)
        draft = self.client.get(resubmit)
        self.assertContains(draft, 'print(0)')
        self.assertContains(draft, 'data-ink-submit')
        with patch.object(Submission, 'judge', autospec=True, side_effect=self.post_wa):
            second = self.client.post(resubmit, {**self.payload, 'source': 'print(1)'})
        self.assertNotEqual(second['Location'], response['Location'])
        self.assertEqual(SubmissionSource.objects.get(submission=submission).source, 'print(0)')
        self.assertContains(self.client.get(reverse('user_submissions', args=[
            self.problem.code, self.student.username,
        ])), second['Location'])

    def test_invalid_form_retains_source_on_both_routes(self):
        self.sign_in()
        invalid = {**self.payload, 'language': self.file_language.pk}
        with patch.object(Submission, 'judge', autospec=True) as judge:
            for url in (self.detail, self.submit):
                with self.subTest(url=url):
                    response = self.client.post(url, invalid)
                    self.assertContains(response, 'print(0)')
                    self.assertTrue(response.context_data['form'].errors)
            judge.assert_not_called()

    def test_editor_keeps_configured_languages_when_no_judge_can_run_the_problem(self):
        self.judge.problems.remove(self.problem)
        self.sign_in()
        for url in (self.detail, self.submit):
            with self.subTest(url=url):
                page = self.client.get(url)
                self.assertContains(page, 'name="language" id="id_language"')
                self.assertContains(page, f'<option value="{self.python.pk}" data-language=')
                self.assertContains(page, f'<option value="{self.file_language.pk}" data-language=')
                self.assertContains(page, 'class="primary" disabled aria-describedby="judging-unavailable"')
                self.assertFalse(page.context_data['form'].fields['language'].queryset.exists())

                rejected = self.client.post(url, self.payload)
                self.assertContains(rejected, 'print(0)')
                self.assertTrue(rejected.context_data['form'].has_error('language', 'invalid_choice'))
        self.assertFalse(Submission.objects.filter(problem=self.problem).exists())

    def test_upload_validation_and_dispatch(self):
        self.sign_in()
        data = {'language': self.file_language.pk, 'ink_practice': '1'}
        wrong_ext = SimpleUploadedFile('wrong.py', b'test input')
        response = self.client.post(self.submit, {**data, 'submission_file': wrong_ext})
        self.assertTrue(response.context_data['form'].errors)
        with patch('judge.views.problem.submission_uploader', return_value='/uploads/example.txt') as store, \
                patch.object(Submission, 'judge', autospec=True) as judge:
            upload = SimpleUploadedFile('example.txt', b'test input')
            response = self.client.post(self.submit, {**data, 'submission_file': upload})
            store.assert_called_once()
            judge.assert_called_once()
        submission = Submission.objects.get(problem=self.problem, user=self.student.profile)
        self.assertEqual(submission.source.source, '/uploads/example.txt')
        self.assertEqual(response['Location'], submission.get_absolute_url())
        resubmit = reverse('problem_submit', args=[self.problem.code, submission.pk])
        self.assertEqual(self.client.get(resubmit).status_code, 404)

    def test_active_session_rejects_a_stale_practice_form(self):
        self.sign_in()
        contest = create_contest('ink-t2-contest', is_visible=True)
        participation = create_contest_participation(contest=contest, user=self.student.profile)
        profile = self.student.profile
        profile.current_contest = participation
        profile.save(update_fields=['current_contest'])
        self.assertNotContains(self.client.get(self.detail), 'name="ink_practice"')
        with patch.object(Submission, 'judge', autospec=True) as judge:
            self.assertEqual(self.client.post(self.detail, self.payload).status_code, 409)
            self.assertFalse(Submission.objects.filter(problem=self.problem).exists())
            judge.assert_not_called()

    @override_settings(DMOJ_SUBMISSION_LIMIT=5)
    def test_contest_ink_submits_through_both_forms_and_keeps_session_bound(self):
        self.sign_in()
        contest = create_contest('ink-t2-submit', is_visible=True)
        problem = create_contest_problem(contest, self.problem, max_submissions=2)
        profile = self.student.profile
        participation = create_contest_participation(contest, profile)
        profile.current_contest = participation
        profile.save(update_fields=['current_contest'])
        payload = {'language': self.python.pk, 'source': 'print(1)', 'ink_contest_session': str(participation.pk)}
        history = reverse('contest_user_submissions', args=(contest.key, self.student.username, self.problem.code))

        with patch.object(Submission, 'judge', autospec=True) as judge:
            for url in (self.detail, self.submit):
                with self.subTest(url=url):
                    page = self.client.get(url)
                    self.assertContains(page, 'data-ink-submit')
                    self.assertContains(page, f'name="ink_contest_session" value="{participation.pk}"')
                    self.assertNotContains(page, 'name="ink_practice"')
                    self.assertContains(page, f'data-return-url="{history}"')
                    response = self.client.post(url, payload)
                    submission = Submission.objects.latest('pk')
                    self.assertRedirects(response, submission.get_absolute_url(), fetch_redirect_response=False)
                    self.assertContains(self.client.get(response['Location']), 'data-submission-tracker')
                    self.assertEqual(submission.contest_object, contest)
                    self.assertEqual(submission.source.source, 'print(1)')
                    self.assertTrue(ContestSubmission.objects.filter(
                        submission=submission, problem=problem, participation=participation,
                    ).exists())
            self.assertContains(self.client.post(self.submit, payload), 'class="error-card"', status_code=403)
            self.assertEqual(judge.call_count, 2)

            profile.current_contest = None
            profile.save(update_fields=['current_contest'])
            stale = self.client.post(self.detail, payload)
            self.assertContains(stale, 'class="error-card"', status_code=409)
            self.assertEqual(Submission.objects.filter(problem=self.problem).count(), 2)
            self.assertEqual(judge.call_count, 2)

    @override_settings(LHPOJ_INK_VIEWS=settings.LHPOJ_INK_VIEWS)
    def test_contest_navigation_keeps_ink_on_community_and_problem_pages(self):
        self.sign_in()
        contest = create_contest('ink-t2-navigation', is_visible=True, name='Navigation contest')
        organization = create_organization('ink-navigation')
        profile = self.student.profile
        profile.organizations.add(organization)
        profile.current_contest = create_contest_participation(contest, profile)
        profile.save(update_fields=['current_contest'])

        pages = (
            ('home', ()), ('contest_view', (contest.key,)), ('contest_ranking', (contest.key,)),
            ('problem_list', ()), ('problem_detail', (self.problem.code,)), ('user_list', ()),
            ('user_page', (self.student.username,)), ('user_edit_profile', ()), ('status_all', ()),
            ('blog_modern_list', ()), ('organization_home', (organization.slug,)),
            ('contest_list_organization', (organization.slug,)), ('all_submissions', ()),
            ('blog_guidelines', ()), ('custom_checker_guide', ()),
        )
        for route, args in pages:
            with self.subTest(route=route):
                response = self.client.get(reverse(route, args=args))
                self.assertContains(response, 'id="primary-nav"')
                self.assertContains(response, 'data-contest-deadline')

        missing = self.client.get(reverse('problem_detail', args=['ink_navigation_missing']))
        self.assertContains(missing, 'class="error-card"', status_code=404)

    def test_get_refresh_rechecks_permissions_and_feedback_flags(self):
        self.sign_in()
        with patch.object(Submission, 'judge', autospec=True, side_effect=self.post_wa):
            response = self.client.post(self.submit, self.payload)
        submission = Submission.objects.get(problem=self.problem, user=self.student.profile)
        fragment_url = reverse('submission_testcases_query')
        query = {'id': submission.pk, 'ink': '1'}
        self.assertContains(self.client.get(fragment_url, query), 'data-state="WA"')
        self.assertNotContains(self.client.get(fragment_url, {'id': submission.pk}), 'data-submission-id')
        self.problem.testcase_result_visibility_mode = ProblemTestcaseResultAccess.ONLY_SUBMISSION_RESULT
        self.problem.save(update_fields=['testcase_result_visibility_mode'])
        hidden = self.client.get(fragment_url, query)
        self.assertNotContains(hidden, 'tests-panel')
        self.assertNotContains(hidden, 'PRIVATE_OUTPUT')
        self.client.force_login(self.other)
        self.assertNotContains(self.client.get(fragment_url, query), 'PRIVATE_OUTPUT', status_code=403)
        self.assertEqual(self.client.get(response['Location']).status_code, 403)
        self.assertEqual(self.client.get(reverse('submission_source_raw', args=[submission.pk])).status_code, 404)

    def test_problem_actions_have_a_single_primary_solution_link(self):
        anonymous = self.client.get(self.detail)
        self.assertNotContains(anonymous, 'data-open-solution')
        self.assertContains(anonymous, 'problem-submission-links')
        self.assertContains(anonymous, 'ui-layout-aside')
        self.assertContains(anonymous, 'data-copy-label=')
        self.sign_in()
        authenticated = self.client.get(self.detail)
        self.assertContains(authenticated, 'data-open-solution', count=1)
        self.assertContains(authenticated, 'ui-btn--primary')
        self.assertContains(authenticated, 'href="#statement" data-open-statement')

    def test_login_page_keeps_nav_drawer_and_text_links(self):
        login = self.client.get(reverse('auth_login'), {'next': self.detail})
        self.assertContains(login, 'id="primary-nav"')
        self.assertContains(login, 'data-nav-toggle')
        self.assertContains(login, 'ui-btn--link')

    @override_settings(AUTH_PASSWORD_VALIDATORS=[], EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
    def test_synthetic_registration_flow(self):
        with override_settings(DEFAULT_USER_LANGUAGE=self.python.key):
            form_page = self.client.get(reverse('registration_register'))
            self.assertContains(form_page, f'action="{reverse("registration_register")}"')
            invalid = self.client.post(reverse('registration_register'), {
                'username': 'bad user!',
                'email': 'invalid-email',
                'password1': 'pw123456',
                'password2': 'mismatch',
                'timezone': 'UTC',
                'language': self.python.pk,
            })
            self.assertEqual(invalid.status_code, 200)
            self.assertTrue(invalid.context_data['form'].errors)
            valid = self.client.post(reverse('registration_register'), {
                'username': 'synthetic_t2_user',
                'full_name': 'Synthetic User',
                'email': 'synthetic_t2@example.com',
                'password1': 'StrongPass123!',
                'password2': 'StrongPass123!',
                'timezone': 'UTC',
                'language': self.python.pk,
            })
            self.assertEqual(valid.status_code, 302)

    def test_public_pages_and_flag_can_render(self):
        self.assertContains(self.client.get(reverse('home')), 'home-start')
        self.assertContains(self.client.get(reverse('auth_login'), {'next': self.detail}), 'data-ink-login')
        with override_settings(DEFAULT_USER_LANGUAGE=self.python.key):
            self.assertContains(self.client.get(reverse('registration_register')), 'auth-form')
        self.assertContains(self.client.get(reverse('all_submissions')), 'ink-submission-list')
        with override_settings(LHPOJ_INK_ENABLED=False):
            self.assertNotContains(self.client.get(reverse('auth_login')), 'data-ink-login')

    def test_csrf_protection_is_unchanged(self):
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.student)
        denied = csrf_client.post(self.detail, self.payload)
        self.assertEqual(denied.status_code, 302)
        self.assertFalse(Submission.objects.filter(problem=self.problem).exists())
