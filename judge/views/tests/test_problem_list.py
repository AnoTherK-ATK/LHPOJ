from unittest.mock import patch

from django.template.loader import get_template
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from judge.models.tests.util import create_contest, create_contest_participation, create_organization, \
    create_problem, create_problem_type, create_user


@override_settings(LHPOJ_INK_ENABLED=True, LHPOJ_INK_VIEWS=('problem_list',))
class ProblemListInkTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.graphs = create_problem_type('graphs')
        cls.dp = create_problem_type('dp')
        cls.student = create_user('student')
        cls.author = create_user('author')
        create_problem('graphs_1', name='Space Jump', is_public=True, points=0, types=('graphs',))
        create_problem('dp_1', is_public=True, points=0.45, types=('dp',))
        create_problem('hidden_ink_fixture', authors=('author',), types=('dp',))

    def setUp(self):
        self.url = reverse('problem_list')
        # The integration jobs build the real bundle. Rendering contracts do not depend on it.
        self.asset_patch = patch('django_vite.templatetags.django_vite.vite_asset', return_value='')
        self.asset_patch.start()
        self.addCleanup(self.asset_patch.stop)

    def test_flag_switches_the_template_with_same_queryset(self):
        query = {'type': [self.graphs.id, self.dp.id], 'order': 'points', 'show_types': 1}
        ink = self.client.get(self.url, query)
        with override_settings(LHPOJ_INK_ENABLED=False):
            legacy = self.client.get(self.url, query)
        self.assertContains(ink, 'id="problem-results"', count=1)
        self.assertNotContains(legacy, 'id="problem-results"')
        self.assertContains(ink, 'id="problem-graphs_1"')
        self.assertContains(ink, 'id="problem-dp_1"')
        self.assertNotContains(ink, 'hidden_ink_fixture')
        self.assertEqual(
            [p.pk for p in ink.context_data['problems']],
            [p.pk for p in legacy.context_data['problems']],
        )
        self.assertIn('no-store', ink['Cache-Control'])

    def test_search_by_problem_code_ranks_exact_match_first(self):
        create_problem('graphs_10', name='Another problem', is_public=True)
        create_problem('graphs_100', name='Private problem')
        response = self.client.get(self.url, {'search': 'GRAPHS_1'})
        self.assertEqual([problem.code for problem in response.context_data['problems']], ['graphs_1', 'graphs_10'])

    def test_advanced_filters_count_only_active_advanced_options(self):
        response = self.client.get(self.url, {'type': self.dp.pk})
        self.assertContains(response, 'data-advanced-filters>')
        self.assertContains(response, 'data-advanced-count hidden>0</span>')
        response = self.client.get(self.url, {'has_public_editorial': '1', 'show_types': '1'})
        self.assertContains(response, 'data-advanced-filters open>')
        self.assertContains(response, 'data-advanced-count>2</span>')

    def test_tag_modal_filters_with_and_and_or(self):
        create_problem('both_tags', is_public=True, types=('graphs', 'dp'))
        query = {'type': [self.graphs.id, self.dp.id], 'type_mode': 'and'}
        page = self.client.get(self.url, query)
        self.assertContains(page, 'id="problem-types-modal"')
        self.assertContains(page, 'id="problem-both_tags"')
        self.assertNotContains(page, 'id="problem-graphs_1"')
        self.assertNotContains(page, 'id="problem-dp_1"')
        page = self.client.get(self.url, {**query, 'type_mode': 'or'})
        self.assertContains(page, 'id="problem-graphs_1"')
        self.assertContains(page, 'id="problem-dp_1"')

    def test_hx_get_is_a_full_document_and_keeps_repeated_types_in_links(self):
        response = self.client.get(
            self.url, {'type': [self.graphs.id, self.dp.id], 'point_start': '0'}, HTTP_HX_REQUEST='true',
        )
        self.assertContains(response, '<!doctype html>')
        self.assertContains(response, 'id="problem-results"', count=1)
        self.assertContains(response, f'type={self.graphs.id}&amp;type={self.dp.id}')
        self.assertContains(response, 'type="hidden" name="point_start" value="0.0"')
        self.assertNotContains(response, 'Tag problem list')

    def test_removing_type_chip_preserves_the_other_filters(self):
        response = self.client.get(self.url, {
            'type': [self.graphs.id, self.dp.id], 'point_start': '0', 'show_types': '1',
        })
        chips = dict(response.context_data['ink_filter_chips'])
        target = self.url + f'?type={self.dp.id}&point_start=0&show_types=1#result-summary'
        self.assertEqual(chips[self.graphs.full_name], target)
        updated = self.client.get(target)
        self.assertContains(updated, 'id="problem-dp_1"')
        self.assertNotContains(updated, 'id="problem-graphs_1"')

    def test_save_preferences_requires_csrf_and_round_trips(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.student)
        payload = {'ink_preferences': '1', 'hide_solved': '1', 'show_types': '1'}
        denied = client.post(self.url, payload)
        self.assertRedirects(denied, self.url, fetch_redirect_response=False)
        self.assertNotIn('hide_solved', client.session)
        client.get(self.url)
        payload['csrfmiddlewaretoken'] = client.cookies['csrftoken'].value
        response = client.post(self.url + f'?type={self.graphs.id}&type={self.dp.id}&page=2', payload)
        self.assertEqual(
            response['Location'],
            self.url + f'?type={self.graphs.id}&type={self.dp.id}&hide_solved=1&show_types=1',
        )
        self.assertTrue(client.session['hide_solved'])
        self.assertTrue(client.get(self.url).context_data['show_types'])
        self.assertFalse(client.get(self.url, {'search': ''}).context_data['show_types'])
        self.assertEqual(client.post(self.url, {
            'ink_preferences': '1', 'csrfmiddlewaretoken': payload['csrfmiddlewaretoken'],
        })['Location'], self.url)
        self.assertNotIn('show_types', client.session)

    def test_legacy_preferences_post_preserves_url(self):
        target = self.url + '?show_types=1&search=dp'
        self.assertRedirects(self.client.post(target), target)
        self.assertTrue(self.client.session['show_types'])

    def test_author_sees_own_private_problem_and_student_does_not(self):
        self.client.force_login(self.student)
        self.assertNotContains(self.client.get(self.url), 'hidden_ink_fixture')
        self.client.force_login(self.author)
        self.assertContains(self.client.get(self.url), 'hidden_ink_fixture')

    def test_organization_uses_its_own_template(self):
        org = create_organization('ink-org', is_unlisted=False)
        create_problem('class_ink_problem', organization=org, is_public=True, is_organization_private=True)
        org_url = reverse('problem_list_organization', args=[org.slug])
        self.assertNotContains(self.client.get(org_url), 'class_ink_problem', status_code=403)
        self.student.profile.organizations.add(org)
        self.client.force_login(self.student)
        response = self.client.get(org_url)
        self.assertContains(response, 'class_ink_problem')
        self.assertNotContains(response, 'id="problem-results"')
        self.assertNotContains(self.client.get(self.url), 'class_ink_problem')

    def test_active_participation_uses_ink_without_random_problem(self):
        contest = create_contest('active', is_visible=True)
        participation = create_contest_participation(contest=contest, user=self.student.profile)
        profile = self.student.profile
        profile.current_contest = participation
        profile.save(update_fields=['current_contest'])
        self.client.force_login(self.student)
        response = self.client.get(self.url)
        self.assertTrue(response.wsgi_request.in_contest)
        self.assertContains(response, 'id="problem-results"')
        self.assertNotContains(response, reverse('problem_random'))


class InkRatingMacroTest(SimpleTestCase):
    def test_handle_uses_the_server_rating_class(self):
        macro = get_template('ink/components/macros.html').template.module.handle
        thresholds = (1200, 1400, 1600, 1900, 2200, 2300, 2400, 2600, 2900)
        classes = (
            'newbie', 'pupil', 'specialist', 'expert', 'candidate-master', 'master',
            'international-master', 'grandmaster', 'international-grandmaster', 'legendary-grandmaster',
        )
        self.assertIn('rate-none', macro('student', None))
        self.assertIn('rate-candidate-master', macro('student', 2156))
        for index, threshold in enumerate(thresholds):
            with self.subTest(threshold=threshold):
                self.assertIn(f'class="handle rate-{classes[index]}"', macro('student', threshold - 1))
                self.assertIn(f'class="handle rate-{classes[index + 1]}"', macro('student', threshold))

    def test_display_roles_take_precedence_over_handle_rating(self):
        macros = get_template('ink/components/macros.html').template.module
        for rank, role, shows_flame in (
            ('admin', 'admin', False),
            ('staff', 'contributor', True),
            ('contributor', 'contributor', True),
        ):
            with self.subTest(rank=rank):
                handle = macros.handle('<member>', 2156, rank)
                standings_handle = macros.display_handle('<member>', f'rating rate-candidate-master {rank}')
                for rendered in (handle, standings_handle):
                    self.assertIn(f'class="role-handle role-handle--{role}"', rendered)
                    self.assertIn('&lt;member&gt;', rendered)
                    self.assertNotIn('rate-candidate-master', rendered)
                    self.assertEqual('🔥' in rendered, shows_flame)

        self.assertIn('rate-candidate-master', macros.handle('student', 2156, 'user'))
