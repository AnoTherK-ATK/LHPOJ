import csv
import io
import json
from datetime import timedelta
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from judge.contest_format import formats
from judge.models import Contest, ContestProblem, ContestSubmission, Language, Submission, SubmissionTestCase
from judge.models.tests.util import create_contest, create_contest_participation, create_organization, create_problem, \
    create_user
from judge.views.contests import build_contest_replay_data

T3_VIEWS = (
    'contest_list', 'contest_calendar', 'contest_view', 'contest_all_problems', 'contest_register', 'contest_join',
    'contest_ranking', 'contest_public_ranking', 'contest_official_ranking', 'contest_list_organization',
    'contest_all_submissions', 'contest_all_user_submissions', 'contest_user_submissions', 'organization_list',
    'contest_stats',
)
OFFICIAL_CSV = 'Username,User,A,A time,Global,Penalty\nfinal_fixture,Final fixture,300,30,300,0\n'


@override_settings(LHPOJ_INK_ENABLED=True, LHPOJ_INK_VIEWS=T3_VIEWS)
class InkContestTest(TestCase):
    fixtures = ['language_all.json']

    @classmethod
    def setUpTestData(cls):
        now = timezone.now()
        cls.editor = create_user('t3_editor', user_permissions=('edit_own_contest',))
        cls.student = create_user('t3_student')
        cls.peer = create_user('t3_peer')
        cls.org = create_organization('t3-class')
        cls.student.profile.organizations.add(cls.org)
        cls.contest = create_contest(
            't3_round', is_visible=True, authors=('t3_editor',), format_name='icpc',
            start_time=now - timedelta(hours=1), end_time=now + timedelta(minutes=10),
            frozen_last_minutes=20, scoreboard_cache_timeout=60, ranking_access_code='fixture-code',
            csv_ranking=OFFICIAL_CSV,
        )
        cls.first_problem = None
        for i in range(1, 13):
            problem = create_problem(f't3_task_{i}', points=.45, is_public=i != 12)
            cp = ContestProblem.objects.create(contest=cls.contest, problem=problem, points=300, order=i)
            if i == 1:
                cls.first_problem = cp
        cls.student_row = create_contest_participation(
            contest=cls.contest, user=cls.student.profile, real_start=cls.contest.start_time,
            score=300, cumtime=55, tiebreaker=55, frozen_score=0,
            format_data={str(cls.first_problem.pk): {
                'points': 300, 'time': 3333, 'tries': 2, 'frozen_points': 0, 'frozen_tries': 2, 'is_frozen': True,
            }},
        )
        cls.peer_row = create_contest_participation(
            contest=cls.contest, user=cls.peer.profile, real_start=cls.contest.start_time,
            score=150, cumtime=35, tiebreaker=35, frozen_score=0,
        )

    def setUp(self):
        self.ranking = reverse('contest_ranking', args=[self.contest.key])
        self.room = reverse('contest_view', args=[self.contest.key])
        for target, value in (
            ('django_vite.templatetags.django_vite.vite_asset', ''),
            ('judge.views.contests.generate_opengraph', ('', '')),
        ):
            patcher = patch(target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_private_filter_respects_access_and_remembers_choice(self):
        now = timezone.now()
        private = create_contest('p3_private', is_visible=True, is_private=True,
                                 start_time=now - timedelta(days=2), end_time=now - timedelta(days=1))
        private.private_contestants.add(self.student.profile)
        url = reverse('contest_list')
        self.assertNotContains(self.client.get(url), 'p3_private')
        self.client.force_login(self.peer)
        self.assertNotContains(self.client.get(url), 'p3_private')
        self.client.force_login(self.student)
        self.assertContains(self.client.get(url), 'p3_private')
        self.assertNotContains(self.client.get(url, {'hide_private_contests': 'true'}), 'p3_private')
        self.assertTrue(self.client.session['hide_private_contests'])
        self.assertNotContains(self.client.get(url), 'p3_private')
        self.assertContains(self.client.get(url, {'hide_private_contests': 'false'}), 'p3_private')
        self.assertContains(self.client.get(url), 'p3_private')

    def test_contest_breadcrumb_is_above_the_title(self):
        page = self.client.get(reverse('contest_view', args=[self.contest.key]))
        self.assertContains(page, 'class="contest-breadcrumb"')
        html = page.content.decode()
        self.assertLess(html.index('class="contest-breadcrumb"'), html.index('<h1>'))
        nav = html.split('contest-local-nav', 1)[1].split('</nav>', 1)[0]
        self.assertNotIn('href="' + reverse('contest_list') + '"', nav)

    def test_frozen_ssr_json_csv_share_the_public_snapshot(self):
        response = self.client.get(self.ranking)
        self.assertContains(response, 'data-rank-ssr')
        self.assertNotContains(response, '3333')
        self.assertNotContains(response, 't3_task_12')
        data = self.client.get(self.ranking, {'data': 1}).json()
        self.assertTrue(data['contest']['is_frozen'])
        self.assertIsNone(data['contest']['url_templates'])
        self.assertEqual(data['problems'][-1]['name'], '')
        self.assertEqual([row['rank'] for row in data['participations']], [1, 1])
        self.assertEqual([row['score'] for row in data['participations']], [0, 0])
        cell = data['participations'][0]['format_data'][str(self.first_problem.pk)]
        self.assertEqual(cell, {'points': 0, 'tries': 2, 'is_frozen': True})
        csv_response = self.client.get(self.ranking, {'csv': 1})
        table = list(csv.reader(io.StringIO(csv_response.content.decode())))
        self.assertEqual([row[2] for row in table[1:]], ['0.0', '0.0'])
        self.assertEqual(table[1][5], '0 (pending)')
        self.assertEqual(csv_response['Cache-Control'], 'private, no-store')
        Contest.objects.filter(pk=self.contest.pk).update(
            end_time=timezone.now() + timedelta(minutes=40),
        )
        early = self.client.get(self.ranking, {'data': 1}).json()
        self.assertFalse(early['contest']['is_frozen'])
        self.assertEqual(early['participations'][0]['score'], 300)

    def test_editor_gets_live_snapshot_then_release_updates_the_public_board(self):
        self.client.get(self.ranking, {'data': 1})
        self.client.force_login(self.editor)
        editor = self.client.get(self.ranking, {'data': 1}).json()
        self.assertFalse(editor['contest']['is_frozen'])
        self.assertEqual(editor['participations'][0]['score'], 300)
        self.assertIsNotNone(editor['contest']['url_templates'])
        self.client.logout()
        self.assertEqual(self.client.get(self.ranking, {'data': 1}).json()['participations'][0]['score'], 0)
        Contest.objects.filter(pk=self.contest.pk).update(frozen_last_minutes=0)
        released = self.client.get(self.ranking, {'data': 1}).json()
        self.assertFalse(released['contest']['is_frozen'])
        self.assertEqual([row['rank'] for row in released['participations']], [1, 2])
        self.assertEqual([row['score'] for row in released['participations']], [300, 150])

    def test_contest_statistics_require_editor_and_show_data_and_empty_state(self):
        stats = reverse('contest_stats', args=[self.contest.key])
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(stats).status_code, 404)
        self.client.force_login(self.editor)
        self.assertContains(self.client.get(stats), 'No submissions yet.')
        language = Language.get_python3()
        for result in ('AC', 'WA'):
            submission = Submission.objects.create(problem=self.first_problem.problem, user=self.student.profile,
                                                   language=language, status='D', result=result,
                                                   contest_object=self.contest)
            ContestSubmission.objects.create(submission=submission, problem=self.first_problem,
                                             participation=self.student_row, points=0)
        page = self.client.get(stats)
        self.assertContains(page, 'Problem Status Distribution')
        self.assertEqual(page.context_data['language_statistics'], [(language.name, 2, 50)])
        self.assertContains(page, '50.0%')

    def test_public_code_and_official_ranking_authorize_before_returning_data(self):
        public = reverse('contest_public_ranking', args=[self.contest.key])
        official = reverse('contest_official_ranking', args=[self.contest.key])
        self.assertContains(self.client.get(public), 'ranking-code')
        for variant in ('data', 'csv'):
            denied = self.client.get(public, {variant: 1, 'code': 'wrong'})
            self.assertNotContains(denied, 't3_student', status_code=403)
            self.assertEqual(denied['Cache-Control'], 'private, no-store')
        opened = self.client.get(public, {'data': 1, 'code': 'fixture-code'})
        self.assertEqual(opened['Referrer-Policy'], 'no-referrer')
        self.assertTrue(opened.json()['contest']['is_frozen'])
        self.assertNotContains(self.client.get(official), 'final_fixture', status_code=403)
        self.client.force_login(self.editor)
        self.assertContains(self.client.get(official), 'final_fixture')
        self.client.logout()
        Contest.objects.filter(pk=self.contest.pk).update(
            end_time=timezone.now() - timedelta(minutes=1), frozen_last_minutes=0,
        )
        self.assertContains(self.client.get(official), 'final_fixture')

    def test_vnoj_freeze_preserves_the_pre_freeze_partial_score(self):
        Contest.objects.filter(pk=self.contest.pk).update(format_name='vnoj')
        part = self.student_row
        part.refresh_from_db()
        for minute, points in ((20, 120), (55, 300)):
            submission = Submission.objects.create(
                user=part.user, problem=self.first_problem.problem, contest_object=part.contest,
                language=Language.get_python3(), status='D', result='AC' if points == 300 else 'PAC',
            )
            Submission.objects.filter(pk=submission.pk).update(
                date=part.contest.start_time + timedelta(minutes=minute),
            )
            ContestSubmission.objects.create(
                submission=submission, problem=self.first_problem, participation=part, points=points,
            )
        part.recompute_results()
        public = self.client.get(self.ranking, {'data': 1}).json()
        row = next(row for row in public['participations'] if row['id'] == part.pk)
        entry = row['format_data'][str(self.first_problem.pk)]
        self.assertEqual(row['score'], 120)
        self.assertEqual(entry, {'points': 120, 'time': 1200.0, 'penalty': 0, 'pending': 1})
        self.client.force_login(self.editor)
        editor = self.client.get(self.ranking, {'data': 1}).json()
        row = next(row for row in editor['participations'] if row['id'] == part.pk)
        self.assertEqual(row['score'], 300)
        self.assertEqual(row['format_data'][str(self.first_problem.pk)]['time'], 3300)

    def test_hidden_board_has_only_own_row_and_no_replay(self):
        Contest.objects.filter(pk=self.contest.pk).update(scoreboard_visibility=Contest.SCOREBOARD_AFTER_CONTEST)
        self.assertEqual(self.client.get(self.ranking, {'data': 1}).status_code, 404)
        self.client.force_login(self.student)
        profile = self.student.profile
        profile.current_contest = self.student_row
        profile.save(update_fields=['current_contest'])
        data = self.client.get(self.ranking, {'data': 1}).json()
        self.assertEqual([row['user']['username'] for row in data['participations']], ['t3_student'])
        self.assertEqual(data['participations'][0]['rank'], '???')
        self.assertNotIn('replay_url', data['contest'])
        self.assertNotContains(self.client.get(self.ranking, {'csv': 1}), 't3_peer')
        other_url = reverse('contest_all_user_submissions', args=[self.contest.key, self.peer.username])
        self.assertEqual(self.client.get(other_url).status_code, 404)

    def test_replay_lifecycle_and_virtual_row(self):
        replay_url = reverse('contest_replay_data', args=[self.contest.key, self.contest.replay_version])
        self.assertEqual(self.client.get(replay_url).status_code, 404)
        Contest.objects.filter(pk=self.contest.pk).update(
            frozen_last_minutes=0, end_time=timezone.now() - timedelta(minutes=1),
        )
        self.assertEqual(self.client.get(self.ranking, {'data': 1}).json()['contest']['replay_url'], replay_url)
        with TemporaryDirectory() as path, override_settings(MEDIA_ROOT=path, DMOJ_CONTEST_REPLAY_INTERNAL=None):
            data = self.client.get(replay_url)
            self.assertEqual(data.status_code, 200)
            self.assertEqual(data['Cache-Control'], 'private, no-store')
            self.assertEqual(json.loads(data.content)['problems'][0], self.first_problem.pk)
            wrong = reverse('contest_replay_data', args=[self.contest.key, self.contest.replay_version + 1])
            self.assertEqual(self.client.get(wrong).status_code, 404)
            Contest.objects.filter(pk=self.contest.pk).update(is_private=True)
            self.assertEqual(self.client.get(replay_url).status_code, 403)
            Contest.objects.filter(pk=self.contest.pk).update(is_private=False)
        self.client.force_login(self.student)
        join = reverse('contest_join', args=[self.contest.key])
        self.assertRedirects(self.client.post(join), self.room, fetch_redirect_response=False)
        virtual = self.client.get(self.ranking, {'data': 1}).json()
        self.assertEqual(virtual['own_row']['user']['username'], self.student.username)
        self.assertNotIn('participations', virtual)
        self.assertRedirects(self.client.post(reverse('contest_leave', args=[self.contest.key])), self.room)

    def test_entry_checks_terms_and_code_before_register_join_leave(self):
        now = timezone.now()
        signup = create_contest(
            't3_signup', is_visible=True, start_time=now + timedelta(minutes=15),
            end_time=now + timedelta(hours=1), registration_start=now - timedelta(minutes=5),
            registration_end=now + timedelta(minutes=5), access_code='fixture-entry', terms='Contest rules.',
        )
        self.client.force_login(self.student)
        register = reverse('contest_register', args=[signup.key])
        self.assertContains(self.client.get(register), 'Contest rules.')
        self.assertContains(self.client.post(register, {'access_code': 'fixture-entry'}), 'data-contest-entry')
        self.assertContains(self.client.post(register, {'access_code': 'wrong', 'terms_agreed': 'on'}),
                            'data-contest-entry')
        self.assertFalse(signup.users.exists())
        room = reverse('contest_view', args=[signup.key])
        valid = {'access_code': 'fixture-entry', 'terms_agreed': 'on'}
        self.assertRedirects(self.client.post(register, valid), room, fetch_redirect_response=False)
        self.assertTrue(signup.users.get().pre_registered)
        Contest.objects.filter(pk=signup.pk).update(start_time=now - timedelta(minutes=1))
        join = reverse('contest_join', args=[signup.key])
        self.assertRedirects(self.client.post(join, valid), room, fetch_redirect_response=False)
        self.assertFalse(signup.users.get().pre_registered)
        self.assertRedirects(self.client.post(reverse('contest_leave', args=[signup.key])), room)

    def test_org_access_calendar_and_contest_points(self):
        Contest.objects.filter(pk=self.contest.pk).update(is_organization_private=True, organization=self.org)
        org_url = reverse('contest_list_organization', args=[self.org.slug])
        self.assertNotContains(self.client.get(org_url), self.contest.name, status_code=403)
        self.assertEqual(self.client.get(self.room).status_code, 403)
        self.client.force_login(self.student)
        self.assertContains(self.client.get(org_url), self.room)
        month = timezone.localtime(self.contest.start_time)
        calendar_url = reverse('contest_calendar', args=[month.year, month.month])
        self.assertContains(self.client.get(calendar_url), self.room)
        join = reverse('contest_join', args=[self.contest.key])
        self.assertContains(self.client.get(join), 'data-contest-entry')
        self.assertRedirects(self.client.post(join), self.room, fetch_redirect_response=False)
        room = self.client.get(self.room)
        self.assertContains(room, 'Contest points')
        self.assertContains(room, '>300<')
        self.assertNotContains(room, '>0.45<')
        self.assertContains(self.client.get(reverse('contest_all_problems', args=[self.contest.key])), 't3_task_1')
        self.assertContains(self.client.get(reverse('organization_list')), self.org.name)

    def test_replay_uses_existing_format_recompute_for_the_live_final_score(self):
        now = timezone.now()
        lang = Language.get_python3()
        for index, name in enumerate(formats):
            with self.subTest(format=name):
                contest = create_contest(
                    f't3_format_{index}', is_visible=True, format_name=name,
                    start_time=now - timedelta(hours=3), end_time=now - timedelta(hours=2),
                )
                part = create_contest_participation(contest=contest, user=self.student.profile,
                                                    real_start=contest.start_time)
                task = ContestProblem.objects.create(contest=contest, problem=self.first_problem.problem,
                                                     points=300, order=1)
                submission = Submission.objects.create(
                    user=part.user, problem=task.problem, contest_object=contest, language=lang, status='D',
                    result='AC', case_points=1, case_total=1, points=.45,
                )
                Submission.objects.filter(pk=submission.pk).update(date=contest.start_time + timedelta(minutes=12))
                ContestSubmission.objects.create(submission=submission, problem=task, participation=part, points=300)
                if name == 'ioi16':
                    SubmissionTestCase.objects.bulk_create([
                        SubmissionTestCase(submission=submission, case=case, batch=batch, points=points, status='AC')
                        for case, batch, points in ((1, 1, 100), (2, 1, 60), (3, 2, 150))
                    ])
                part.recompute_results()
                board = reverse('contest_ranking', args=[contest.key])
                data = self.client.get(board, {'data': 1}).json()
                self.assertEqual(data['participations'][0]['score'], part.score)
                self.assertEqual(data['participations'][0]['cumtime'], part.cumtime)
                self.assertEqual(data['participations'][0]['tiebreaker'], part.tiebreaker)
                if name == 'ioi16':
                    self.assertEqual(part.score, 210)
                    self.assertNotIn('replay_url', data['contest'])
                else:
                    self.assertIn('replay_url', data['contest'])
                    self.assertEqual(build_contest_replay_data(contest)['subs'], [[part.pk, task.pk, 300.0, 720.0]])
