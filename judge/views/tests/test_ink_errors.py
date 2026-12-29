from types import SimpleNamespace

from django.conf import settings
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from judge.models.tests.util import create_user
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

    def test_missing_contest_and_organization_use_shared_layout(self):
        for name in ('contest_view', 'organization_home'):
            with self.subTest(name=name):
                response = self.client.get(reverse(name, args=['ink-error-missing']))
                self.assertContains(response, 'class="error-card"', status_code=404)
