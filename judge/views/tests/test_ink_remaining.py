import json
from unittest.mock import patch

import pyotp
from django.conf import settings
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from judge.models import Language, MiscConfig, Organization, OrganizationQuota, WebAuthnCredential
from judge.models.tests.util import create_organization, create_problem, create_user
from urlshortener.models import URLShortener


@override_settings(LHPOJ_INK_ENABLED=True, VNOJ_INTERACT_MIN_PROBLEM_COUNT=0)
class InkRemainingViewsTest(TestCase):
    fixtures = ['language_all.json']

    @classmethod
    def setUpTestData(cls):
        cls.user = create_user('ink_settings_user')
        cls.admin = create_user('ink_settings_admin', is_staff=True, is_superuser=True)
        cls.org = create_organization('settings-club', admins=(cls.admin.username,))
        cls.second_org = create_organization('another-club', is_open=True)
        cls.user.profile.organizations.add(cls.org, cls.second_org)
        cls.problem = create_problem('ink_settings_task', organization=cls.org, authors=(cls.admin.username,))

    def setUp(self):
        asset = patch('django_vite.templatetags.django_vite.vite_asset', return_value='')
        asset.start()
        self.addCleanup(asset.stop)

    def test_profile_preserves_editor_affiliation_order_and_unexposed_settings(self):
        path = reverse('user_edit_profile')
        self.assertEqual(self.client.get(path).status_code, 302)
        self.user.profile.user_script = 'window.settingsFixture = true;'
        self.user.profile.save(update_fields=['user_script'])
        self.client.force_login(self.user)
        page = self.client.get(path)
        self.assertContains(page, 'id="martor-about"')
        self.assertContains(page, 'id="account-security"')
        self.assertContains(page, reverse('enable_2fa'))
        self.assertNotContains(page, 'window.settingsFixture')
        self.assertIn('no-store', page['Cache-Control'])
        data = {
            'first_name': 'Ink profile fixture', 'about': '**New bio**', 'site_theme': 'dark',
            'language': Language.get_python3().pk, 'timezone': 'UTC', 'ace_theme': 'auto',
            'organizations': f'{self.second_org.pk},{self.org.pk}', 'user_script': 'ignored',
            'test_site': 'on',
        }
        self.assertRedirects(self.client.post(path, data), path)
        self.user.profile.refresh_from_db()
        self.user.refresh_from_db()
        self.assertEqual(self.user.first_name, data['first_name'])
        self.assertEqual(self.user.profile.about, data['about'])
        self.assertEqual(self.user.profile.site_theme, 'dark')
        self.assertEqual(self.user.profile.user_script, 'window.settingsFixture = true;')
        self.assertEqual([org.pk for org in self.user.profile.organizations.all()], [self.second_org.pk, self.org.pk])
        self.assertTrue(self.user.has_perm('judge.test_site'))
        invalid = self.client.post(path, {**data, 'first_name': 'x' * 40})
        self.assertContains(invalid, 'Your full name is too long!')

    def test_two_factor_setup_refresh_login_recovery_and_disable(self):
        self.client.force_login(self.user)
        enable = reverse('enable_2fa')
        refresh = reverse('refresh_2fa')
        profile = reverse('user_edit_profile')
        login = reverse('login_2fa')
        disable = reverse('disable_2fa')
        field = 'totp_or_scratch_code'
        self.assertEqual(self.client.post(enable, {field: '123456'}).status_code, 400)
        page = self.client.get(enable)
        self.assertContains(page, 'class="auth-qr"')
        self.assertContains(page, 'id="recovery-setup-codes"')
        self.assertIn('no-store', page['Cache-Control'])
        self.assertContains(self.client.post(enable, {field: 'a'}), 'form-errors')
        key = self.client.session['totp_enable_key']
        self.assertRedirects(self.client.post(enable, {field: pyotp.TOTP(key).now()}), profile)
        self.assertContains(self.client.get(profile), reverse('generate_scratch_codes'))
        before = self.client.post(reverse('generate_scratch_codes')).json()['data']['codes']
        self.assertTrue(before)
        refresh_page = self.client.get(refresh)
        self.assertContains(refresh_page, 'class="auth-qr"')
        self.assertNotContains(refresh_page, 'id="recovery-setup-codes"')
        new_key = self.client.session['totp_enable_key']
        self.assertNotEqual(new_key, key)
        self.assertRedirects(self.client.post(refresh, {field: pyotp.TOTP(new_key).now()}), profile)
        self.client.logout()
        self.client.force_login(self.user)
        protected = self.client.get(profile)
        self.assertEqual(protected.status_code, 302)
        self.assertTrue(protected.url.startswith(login))
        self.assertContains(self.client.get(login), 'data-two-factor-form')
        self.assertContains(self.client.post(login, {field: 'bad-token'}), 'form-errors')
        self.assertRedirects(self.client.post(login + '?next=' + profile, {field: before[0]}), profile)
        self.user.profile.refresh_from_db()
        self.assertNotIn(before[0], json.loads(self.user.profile.scratch_codes))
        self.assertContains(self.client.get(disable), 'data-two-factor-form')
        self.assertRedirects(self.client.post(disable, {field: pyotp.TOTP(new_key).now()}), profile)
        self.user.profile.refresh_from_db()
        self.assertFalse(self.user.profile.is_totp_enabled)

    @override_settings(DMOJ_REQUIRE_STAFF_2FA=True, WEBAUTHN_RP_ID='localhost')
    def test_two_factor_security_key_and_required_staff_controls(self):
        self.admin.profile.is_totp_enabled = True
        self.admin.profile.totp_key = pyotp.random_base32(length=32)
        self.admin.profile.save(update_fields=['is_totp_enabled', 'totp_key'])
        self.client.force_login(self.admin)
        session = self.client.session
        session['2fa_passed'] = True
        session.save()
        profile = reverse('user_edit_profile')
        self.assertRedirects(self.client.get(reverse('disable_2fa')), profile)
        self.assertContains(self.client.get(profile), 'id="new-webauthn"')
        self.assertNotContains(self.client.get(profile), f'href="{reverse("disable_2fa")}"')
        self.admin.profile.is_webauthn_enabled = True
        self.admin.profile.save(update_fields=['is_webauthn_enabled'])
        credential = WebAuthnCredential.objects.create(user=self.admin.profile, name='Fixture key',
                                                       cred_id='fixture', public_key='fixture', counter=0)
        self.assertContains(self.client.get(profile), reverse('webauthn_delete', args=[credential.pk]))
        self.client.logout()
        self.client.force_login(self.admin)
        challenge = self.client.get(reverse('login_2fa'))
        self.assertContains(challenge, 'name="webauthn_response"')
        self.assertContains(challenge, 'id="use-webauthn"')
        self.assertNotContains(challenge, 'Fixture key')

    def test_account_status_screens_and_logout_post(self):
        routes = [('registration_complete', []), ('registration_disallowed', []),
                  ('registration_activate', ['not-a-real-key']), ('registration_activation_complete', []),
                  ('social_auth_error', [])]
        for route, args in routes:
            with self.subTest(route=route):
                self.assertContains(self.client.get(reverse(route, args=args)), 'class="site-main auth-main"')
        self.client.force_login(self.user)
        logout = reverse('auth_logout')
        self.assertRedirects(self.client.post(logout), logout)
        self.assertNotIn('_auth_user_id', self.client.session)
        self.assertContains(self.client.get(logout), 'See you later!')

    @override_settings(DMOJ_USER_DATA_DOWNLOAD=True)
    def test_data_export_and_moderation_keep_authorization(self):
        export = reverse('user_prepare_data')
        ban = reverse('user_ban', args=[self.user.username])
        unban = reverse('user_unban', args=[self.user.username])
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(ban).status_code, 403)
        self.assertContains(self.client.get(export), 'data-data-export')
        self.assertContains(self.client.post(export, {'submission_problem_glob': '*'}),
                            'Please select at least one thing to download.')
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(ban), 'name="ban_reason"')
        self.assertContains(self.client.get(unban), '>Unban</button>')

    def test_organization_administration_and_quota_actions(self):
        Group.objects.get_or_create(name=settings.GROUP_PERMISSION_FOR_ORG_ADMIN)
        create = reverse('organization_create')
        edit = reverse('edit_organization', args=[self.org.slug])
        usage = reverse('organization_monthly_usage', args=[self.org.slug])
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(create).status_code, 403)
        self.assertEqual(self.client.get(usage).status_code, 403)
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(create), 'id="martor-about"')
        response = self.client.post(create, {'name': 'New settings club', 'slug': 'new-settings-club',
                                             'about': 'Fixture organization',
                                             'paid_credit': '0', 'monthly_free_credit_limit': '10',
                                             'admins': self.admin.profile.pk})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Organization.objects.filter(slug='new-settings-club').exists())
        self.assertContains(self.client.get(edit), 'data-quota-form')
        date = timezone.localdate()
        self.assertRedirects(self.client.post(reverse('organization_quota_add', args=[self.org.slug]), {
            'start_date': date.isoformat(), 'end_date': (date + timezone.timedelta(days=1)).isoformat(), 'packages': 1,
        }), edit)
        quota = OrganizationQuota.objects.get(organization=self.org)
        remove = reverse('organization_quota_delete', args=[self.org.slug, quota.pk])
        self.assertContains(self.client.get(edit), remove)
        self.assertContains(self.client.get(usage), 'ink-dashboard organization-dashboard')
        self.assertContains(self.client.get(usage), self.problem.code)
        self.assertRedirects(self.client.post(remove), edit)
        self.assertFalse(OrganizationQuota.objects.filter(pk=quota.pk).exists())

    def test_admin_site_settings_and_status_chart_render_at_original_routes(self):
        options = reverse('misc_config')
        status = reverse('status_oj')
        self.assertEqual(self.client.get(options).status_code, 404)
        self.assertEqual(self.client.get(status).status_code, 400)
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(options), 'enctype="multipart/form-data"')
        upload = SimpleUploadedFile('fixture.png', b'fixture', 'image/png')
        with patch('judge.views.misc_config.static_uploader', return_value='/static/logo-fixture.png'):
            self.assertRedirects(self.client.post(options, {'logo': upload, 'meta_keywords': 'ink fixture'}), options)
        self.assertEqual(MiscConfig.objects.get(key='meta_keywords').value, 'ink fixture')
        self.assertContains(self.client.get(options), '/static/logo-fixture.png')
        self.assertContains(self.client.get(status), 'class="oj-chart-grid"')
        self.assertContains(self.client.get(status), reverse('stats_data_all'))

    def test_shortener_views_keep_management_permissions_and_writes(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse('urlshortener_list')).status_code, 403)
        self.client.force_login(self.admin)
        create = reverse('urlshortener_create')
        self.assertContains(self.client.get(create), 'generateShortCode')
        data = {'original_url': 'https://example.test/original', 'short_code': 'ink-short', 'is_active': 'on'}
        detail = reverse('urlshortener_detail', args=['ink-short'])
        self.assertRedirects(self.client.post(create, data), detail)
        self.assertContains(self.client.get(reverse('urlshortener_list')), 'data-ink-copy')
        self.assertContains(self.client.get(detail), 'https://example.test/original')
        edit = reverse('urlshortener_edit', args=['ink-short'])
        self.assertContains(self.client.get(edit), 'value="ink-short"')
        self.assertRedirects(self.client.post(edit, {**data, 'original_url': 'https://example.test/edited'}), detail)
        delete = reverse('urlshortener_delete', args=['ink-short'])
        self.assertContains(self.client.get(delete), 'https://example.test/edited')
        self.assertRedirects(self.client.post(delete), reverse('urlshortener_list'))
        self.assertFalse(URLShortener.objects.filter(short_code='ink-short').exists())
