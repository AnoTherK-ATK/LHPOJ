import re
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from judge.models.tests.util import (
    create_contest, create_contest_participation, create_contest_problem, create_organization, create_problem,
    create_user,
)
from judge.utils.views import generic_message
from judge.views.error import error403, error404, error500


@override_settings(LHPOJ_INK_ENABLED=True)
class StandaloneErrorTest(SimpleTestCase):
    def test_server_error_renders_without_request_context_processors(self):
        request = RequestFactory().get('/error-fixture/?token=private-query')
        request.COOKIES[settings.SITE_THEME_COOKIE_NAME] = 'dark'
        try:
            raise RuntimeError('Private diagnostic text')
        except RuntimeError:
            response = error500(request)
        self.assertContains(response, 'data-theme="dark"', status_code=500)
        self.assertContains(response, f'href="{reverse("status_all")}"', status_code=500)
        self.assertNotContains(response, 'Private diagnostic text', status_code=500)
        self.assertNotContains(response, 'private-query', status_code=500)
        self.assertEqual(response['Cache-Control'], 'private, no-store')

    def test_anonymous_403_has_local_login_destination(self):
        request = RequestFactory().get('/protected/lesson?code=private-query')
        response = error403(request)
        login = reverse('auth_login') + '?next=%2Fprotected%2Flesson'
        self.assertContains(response, f'class="button primary" href="{login}"', status_code=403)
        self.assertNotContains(response, 'private-query', status_code=403)

    def test_profile_theme_is_used_without_accessing_authenticated_user(self):
        request = RequestFactory().get('/protected/')
        request.profile = SimpleNamespace(site_theme='light')
        request.COOKIES[settings.SITE_THEME_COOKIE_NAME] = 'dark'
        response = error403(request)
        self.assertContains(response, 'data-theme="light"', status_code=403)
        self.assertNotContains(response, reverse('auth_login'), status_code=403)

    def test_generic_message_preserves_status_and_uses_ink(self):
        request = RequestFactory().get('/notice/')
        notice = generic_message(request, 'Notice', 'Already registered.')
        self.assertContains(notice, 'class="error-card message-card"')
        self.assertNotContains(notice, 'class="error-code"')
        conflict = generic_message(request, 'Conflict', 'Session changed.', status=409)
        self.assertContains(conflict, 'class="error-code">409', status_code=409)


@override_settings(LHPOJ_INK_ENABLED=True)
class InkErrorRoutesTest(TestCase):
    fixtures = ['language_all.json']

    def test_unknown_url_and_problem_use_shared_layout(self):
        unknown = error404(RequestFactory().get('/ink-error-fixture-missing/'))
        self.assertContains(unknown, 'class="error-card"', status_code=404)
        self.assertContains(unknown, f'href="{reverse("problem_list")}"', status_code=404)
        problem = self.client.get(reverse('problem_detail', args=['ink_error_missing']))
        self.assertContains(problem, 'class="error-card"', status_code=404)
        self.assertContains(problem, 'No such problem', status_code=404)

    def test_permission_error_keeps_status(self):
        user = create_user('ink_error_user')
        self.client.force_login(user)
        protected = reverse('user_comment', args=[user.username])
        self.assertContains(self.client.get(protected), 'class="error-card"', status_code=403)

    def test_organization_tabs_require_membership(self):
        org = create_organization('ink-error-org')
        url = reverse('contest_list_organization', args=[org.slug])
        self.assertContains(self.client.get(url), 'class="error-card"', status_code=403)

    def test_missing_contest_and_organization_use_shared_layout(self):
        for name in ('contest_view', 'organization_home'):
            with self.subTest(name=name):
                response = self.client.get(reverse(name, args=['ink-error-missing']))
                self.assertContains(response, 'class="error-card"', status_code=404)


@override_settings(
    DEBUG=False, LHPOJ_INK_ENABLED=False, STATIC_URL='/static/',
    COMPRESS_URL='/static/', COMPRESS_CSS_FILTERS=[], COMPRESS_JS_FILTERS=[],
    STATICFILES_FINDERS=tuple(dict.fromkeys((*settings.STATICFILES_FINDERS, 'compressor.finders.CompressorFinder'))),
)
class ClassicCompressionTest(TestCase):
    fixtures = ['language_all.json']

    def test_classic_home_message_and_contest_problem_with_compression(self):
        user = create_user('compress_user')
        problem = create_problem('compress_problem', is_public=True)
        contest = create_contest('compress-contest', is_visible=True)
        create_contest_problem(contest, problem)
        profile = user.profile
        profile.current_contest = create_contest_participation(contest, profile)
        profile.save(update_fields=['current_contest'])
        self.client.force_login(user)

        routes = (
            (reverse('home'), 200),
            (reverse('problem_detail', args=['compress_missing']), 404),
            (reverse('problem_detail', args=[problem.code]), 200),
        )
        with TemporaryDirectory() as directory, patch('judge.views.problem.generate_opengraph', return_value=('', '')):
            with self.settings(COMPRESS_ENABLED=False):
                for url, status in routes:
                    response = self.client.get(url)
                    self.assertEqual(response.status_code, status)
                    for asset in re.findall(r'(?:href|src)="/static/([^"?#]+\.(?:css|js))', response.content.decode()):
                        path = Path(directory, asset)
                        path.parent.mkdir(parents=True, exist_ok=True)
                        path.touch()

            with self.settings(COMPRESS_ENABLED=True, COMPRESS_OFFLINE=False, COMPRESS_ROOT=directory):
                for url, status in routes:
                    with self.subTest(url=url):
                        response = self.client.get(url)
                        self.assertContains(response, 'cdn.jsdelivr.net/npm/mathjax@3/es5/tex-chtml.js',
                                            status_code=status)
                        self.assertContains(response, '/static/' + settings.COMPRESS_OUTPUT_DIR + '/js/',
                                            status_code=status)
