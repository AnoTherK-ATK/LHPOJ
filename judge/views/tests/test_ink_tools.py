import re
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from uuid import uuid4
from zipfile import BadZipFile
from zoneinfo import ZoneInfo

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from judge.models import BlogPost, Language, LanguageLimit, Problem, Submission, SubmissionSource
from judge.models.tests.util import (
    create_blogpost, create_contest, create_contest_participation, create_problem, create_problem_type, create_user,
)


@override_settings(LHPOJ_INK_ENABLED=True, MOSS_API_KEY=1)
class InkToolsTest(TestCase):
    fixtures = ['language_all.json']

    @classmethod
    def setUpTestData(cls):
        cls.editor = create_user('ink_tools_editor', is_superuser=True, is_staff=True)
        cls.reader = create_user('ink_tools_reader')
        cls.problem = create_problem('ink_tool_problem', is_public=True, authors=(cls.editor.username,))
        cls.contest = create_contest('ink_tool_contest', is_visible=True, authors=(cls.editor.username,))
        cls.article = create_blogpost('Editable post', slug='ink-tool-post', visible=False,
                                      authors=(cls.editor.username,))
        create_problem_type('uncategorized')
        cls.language = Language.get_python3()

    def setUp(self):
        self.client.force_login(self.editor)
        patcher = patch('django_vite.templatetags.django_vite.vite_asset', return_value='')
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_authoring_pages_and_classic_option(self):
        problem = (self.problem.code,)
        contest = (self.contest.key,)
        blog = (self.article.pk, self.article.slug)
        pages = (
            ('problem_create', ()), ('problem_edit', problem), ('problem_edit_type_group', problem),
            ('problem_clone', problem), ('problem_data', problem), ('contest_new', ()),
            ('contest_edit', contest), ('contest_clone', contest), ('contest_announce', contest),
            ('blog_post_new', ()), ('blog_post_edit', blog), ('problem_import_polygon', ()),
            ('problem_update_polygon', problem),
        )
        for name, args in pages:
            with self.subTest(view=name):
                self.assertContains(self.client.get(reverse(name, args=args)), 'data-ink-tool-form')
        edit_url = reverse('problem_edit', args=problem)
        edit = self.client.get(edit_url)
        self.assertContains(edit, 'data-formset-template')
        self.assertContains(edit, 'data-ink-math-preview')
        self.assertContains(edit, 'id="martor-description"')
        self.assertContains(edit, 'martor-toolbar')
        self.assertContains(edit, 'markdown-bold')
        self.assertContains(edit, 'martor/js/martor.js')
        self.assertNotContains(edit, 'data-community-preview')
        self.assertNotContains(self.client.get(edit_url + '?ui=classic'), 'data-ink-tool-form')
        contest_edit = self.client.get(reverse('contest_edit', args=contest))
        self.assertContains(contest_edit, 'cp-editor-table')
        self.assertContains(contest_edit, 'data-order-mode-toggle')
        self.assertContains(contest_edit, 'ui-subnav-bar')
        announce = self.client.get(reverse('contest_announce', args=contest))
        self.assertContains(announce, 'data-ink-math-preview')
        self.assertContains(announce, 'martor-toolbar')
        self.client.force_login(self.reader)
        self.assertEqual(self.client.get(edit_url).status_code, 403)
        self.assertEqual(self.client.get(reverse('blog_post_edit', args=blog)).status_code, 403)

    def test_blog_create_and_delete_through_native_forms(self):
        with patch('judge.views.blog.on_new_blogpost'):
            result = self.client.post(reverse('blog_post_new'), {
                'title': 'Ink workflow', 'content': '**Markdown**', 'publish_on': '2026-01-01 12:00:00',
            })
        self.assertEqual(result.status_code, 302)
        article = BlogPost.objects.get(title='Ink workflow')
        self.assertEqual(article.content, '**Markdown**')
        published = timezone.localtime(article.publish_on, ZoneInfo(self.editor.profile.timezone))
        self.assertEqual(published.strftime('%Y-%m-%d %H:%M:%S'), '2026-01-01 12:00:00')
        edit_url = reverse('blog_post_edit', args=[article.pk, article.slug])
        self.assertContains(self.client.get(edit_url), 'Are you sure you want to delete this blog post?')
        delete_url = reverse('blog_post_delete', args=[article.pk, article.slug])
        self.assertContains(self.client.get(delete_url), 'class="error-card"', status_code=403)
        self.assertTrue(BlogPost.objects.filter(pk=article.pk).exists())
        self.assertEqual(self.client.post(delete_url).status_code, 302)
        self.assertFalse(BlogPost.objects.filter(pk=article.pk).exists())

    def test_regular_user_can_publish_without_solved_problems(self):
        self.client.force_login(self.reader)
        url = reverse('blog_post_new')
        self.assertEqual(self.reader.profile.problem_count, 0)
        self.assertContains(self.client.get(url), 'data-ink-tool-form')
        with patch('judge.views.blog.on_new_blogpost') as notify:
            response = self.client.post(url, {
                'title': 'First blog post', 'content': 'My first post', 'visible': 'on',
                'publish_on': '2026-01-01 12:00:00',
            })
        article = BlogPost.objects.get(title='First blog post')
        self.assertRedirects(response, article.get_absolute_url(), fetch_redirect_response=False)
        self.assertTrue(article.visible)
        self.assertEqual(list(article.authors.all()), [self.reader.profile])
        notify.assert_called_once_with(article.pk)

    def test_clone_copies_limits_and_delete_validates_return_path(self):
        limit = LanguageLimit.objects.create(
            problem=self.problem, language=self.language, time_limit=1.5, memory_limit=65536,
        )
        clone_url = reverse('problem_clone', args=[self.problem.code])
        cloned = self.client.post(clone_url, {'code': 'ink_tool_clone'})
        self.assertEqual(cloned.status_code, 302)
        copy = Problem.objects.get(code='ink_tool_clone')
        self.assertEqual(copy.language_limits.get().time_limit, limit.time_limit)
        limit.refresh_from_db()
        self.assertEqual(limit.problem_id, self.problem.pk)
        deleted = self.client.post(reverse('problem_delete', args=[copy.code]), {'next': '//example.com/'})
        self.assertEqual(deleted['Location'], reverse('problem_list'))

    def test_archive_file_errors_stay_in_the_form(self):
        data_url = reverse('problem_data', args=[self.problem.code])
        response = self.client.post(data_url, {
            'problem-data-zipfile': SimpleUploadedFile('test.zip', b'invalid zip'),
            'problem-data-checker_type': 'default',
            'cases-TOTAL_FORMS': '0', 'cases-INITIAL_FORMS': '0',
        })
        self.assertContains(response, 'Your zip file is invalid!')
        self.assertContains(response, 'data-ink-tool-form')

        with patch('judge.views.problem.PolygonImporter', side_effect=BadZipFile):
            response = self.client.post(reverse('problem_import_polygon'), {
                'code': 'ink_polygon_fixture', 'package': SimpleUploadedFile('problem.zip', b'invalid zip'),
                'statements-TOTAL_FORMS': '0', 'statements-INITIAL_FORMS': '0',
            })
        self.assertContains(response, 'Not valid Polygon package', status_code=400)
        self.assertFalse(Problem.objects.filter(code='ink_polygon_fixture').exists())

    def test_contest_actions_use_scoped_fixtures(self):
        now = timezone.now()
        contest = create_contest('ink_tools_ended', is_visible=True, start_time=now - timezone.timedelta(days=2),
                                 end_time=now - timezone.timedelta(days=1), authors=(self.editor.username,))
        args = [contest.key]
        part = create_contest_participation(contest=contest, user=self.reader.profile)
        action = reverse('contest_participation_disqualify', args=args)
        payload = {'participation': part.pk, 'disqualified': '1'}
        self.client.force_login(self.reader)
        self.assertEqual(self.client.post(action, payload).status_code, 404)
        self.client.force_login(self.editor)
        for _ in range(2):
            self.assertEqual(self.client.post(action, payload).status_code, 302)
        part.refresh_from_db()
        self.assertTrue(part.is_disqualified)

        moss = reverse('contest_moss', args=args)
        self.assertContains(self.client.get(moss), 'Submit contest solutions to MOSS')
        fake = Mock(id=str(uuid4()))
        with patch('judge.views.contests.run_moss.delay', return_value=fake) as run_moss:
            self.assertEqual(self.client.post(moss).status_code, 302)
            run_moss.assert_called_once_with(contest.key)
        with TemporaryDirectory() as cache_dir, override_settings(DMOJ_CONTEST_DATA_DOWNLOAD=True,
                                                                  DMOJ_CONTEST_DATA_CACHE=cache_dir):
            export = reverse('contest_prepare_data', args=args)
            self.assertContains(self.client.get(export), 'Prepare download')
            with patch('judge.views.contests.prepare_contest_data.delay', return_value=fake) as prepare:
                response = self.client.post(export, {'submission_download': 'on', 'submission_problem_glob': '*'})
                self.assertEqual(response.status_code, 302)
                prepare.assert_called_once()

    def test_source_diff_rechecks_visibility_for_both_submissions(self):
        self.problem.submission_source_visibility_mode = 'O'
        self.problem.save(update_fields=['submission_source_visibility_mode'])
        rows = []
        for user, code in ((self.reader, '<visible source>'), (self.editor, '<private source>')):
            submission = Submission.objects.create(
                user=user.profile, problem=self.problem, language=self.language, status='D', result='WA', points=0,
            )
            SubmissionSource.objects.create(submission=submission, source=code)
            rows.append(submission.pk)
        diff_url = reverse('diff_submissions')
        ids = dict(first_id=rows[0], second_id=rows[1])
        self.assertContains(self.client.get(diff_url, ids), '&lt;private source&gt;')
        self.client.force_login(self.reader)
        denied = self.client.get(diff_url, ids)
        self.assertNotContains(denied, 'private source', status_code=403)

    def test_task_progress_failure_and_htmx_completion(self):
        url = reverse('task_status', args=[str(uuid4())]) + '?redirect=/problems/'
        with patch('judge.views.tasks.get_task_status') as state:
            state.return_value = {'code': 'PROGRESS', 'done': 1, 'total': 3, 'stage': 'Fixture phase'}
            self.assertContains(self.client.get(url), '<progress max="3" value="1"')
            state.return_value = {'code': 'FAILURE', 'error': 'worker detail'}
            failed = self.client.get(url)
            self.assertContains(failed, 'The task could not be completed.')
            self.assertNotContains(failed, 'worker detail')
            state.return_value = {'code': 'SUCCESS'}
            self.assertEqual(self.client.get(url, HTTP_HX_REQUEST='true')['HX-Redirect'], '/problems/')

    def test_rejudge_preview_is_authorized_and_uses_confirmed_scope(self):
        Submission.objects.create(user=self.reader.profile, problem=self.problem, language=self.language,
                                  status='D', result='WA', points=0, case_points=0, case_total=1)
        args = [self.problem.code]
        preview_url = reverse('problem_submissions_rejudge_preview', args=args)
        rejudge_url = reverse('problem_submissions_rejudge', args=args)
        selected = {'ink_manage': '1', 'language': [self.language.pk], 'result': ['WA']}
        fake_task = Mock(id=str(uuid4()))
        with patch('judge.views.problem_manage.rejudge_problem_filter.delay', return_value=fake_task) as task:
            preview = self.client.post(preview_url, selected)
            self.assertContains(preview, 'name="confirmation"')
            task.assert_not_called()
            token = re.search(r'name="confirmation" value="([^"]+)"', preview.content.decode()).group(1)
            payload = {'ink_manage': '1', 'confirmation': token}
            self.assertEqual(self.client.post(rejudge_url, {**payload, 'confirmation': 'bad'}).status_code, 400)
            self.assertEqual(self.client.post(rejudge_url, payload).status_code, 302)
            self.assertEqual(self.client.post(rejudge_url, payload)['Location'],
                             reverse('problem_manage_submissions', args=args))
            task.assert_called_once_with(self.problem.pk, None, [self.language.pk], ['WA'], user_id=self.editor.pk)
        self.client.force_login(self.reader)
        self.assertEqual(self.client.post(preview_url, selected).status_code, 403)
