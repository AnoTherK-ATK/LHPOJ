from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from examintegrity.models import ExamPrintJob, ExamRoleAssignment
from examintegrity.test_print_jobs import PrintJobRequests, _TEST_PROVIDER
from judge.models.tests.util import create_user


class PrintWizardTest(PrintJobRequests, TestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.contest.is_visible = True
        cls.contest.save(update_fields=['is_visible'])

    def test_archive_links_to_wizard_with_only_assigned_room(self):
        archive = self.client.get(reverse('exam_archive_contest', args=[self.contest.key]))
        self.assertContains(archive, reverse('exam_archive_print_jobs', args=[self.contest.key]))
        wizard_url = reverse('exam_archive_new_print_job', args=[self.contest.key])
        wizard = self.client.get(wizard_url)
        self.assertContains(wizard, 'data-print-wizard')
        self.assertContains(wizard, 'print-jobs.js')
        self.assertContains(wizard, 'value="A101"')
        self.assertNotContains(wizard, 'value="A102"')
        self.assertIn('no-store', wizard['Cache-Control'])
        self.assertFalse(ExamPrintJob.objects.exists())

    def test_candidate_cannot_open_wizard_or_list(self):
        self.client.force_login(self.first.confirmation.candidate_user)
        for name in ('exam_archive_print_jobs', 'exam_archive_new_print_job'):
            self.assertEqual(self.client.get(reverse(name, args=[self.contest.key])).status_code, 404)
        archive = self.client.get(reverse('exam_archive_contest', args=[self.contest.key]))
        self.assertNotContains(archive, reverse('exam_archive_print_jobs', args=[self.contest.key]))

    def test_proctor_can_view_own_room_but_cannot_create(self):
        self.role.role = 'PROCTOR'
        self.role.save(update_fields=['role'])
        history = self.client.get(reverse('exam_archive_print_jobs', args=[self.contest.key]))
        self.assertContains(history, 'data-print-history')
        self.assertNotContains(history, reverse('exam_archive_new_print_job', args=[self.contest.key]))
        self.assertEqual(self.client.get(reverse('exam_archive_new_print_job', args=[self.contest.key])).status_code,
                         404)

    def test_direct_job_page_is_room_scoped(self):
        with self.settings(EXAM_ARCHIVE_PRODUCTION_VERIFIER=_TEST_PROVIDER):
            response = self.create_job(self.preview_token([self.first, self.second]))
        self.assertEqual(response.status_code, 202, response.content)
        job_id = response.json()['job_id']
        path = reverse('exam_archive_print_job', args=[self.contest.key, job_id])
        self.assertContains(self.client.get(path), f'data-initial-job="{job_id}"')
        other_operator = create_user('other-print-operator')
        ExamRoleAssignment.objects.create(contest=self.contest, actor=other_operator, room=self.other_room,
                                          scope='ROOM', role='PRINT_OPERATOR', granted_at=timezone.now())
        other_client = Client()
        other_client.force_login(other_operator)
        self.assertEqual(other_client.get(path).status_code, 404)

    def test_one_room_lists_forty_candidates_with_search_metadata(self):
        for number in range(4, 42):
            self._artifact(create_user(f'print-batch-{number:03d}'), self.room, f'{number:03d}', self.problems[:1], 1,
                           mode='PER_SUBMISSION')
        response = self.client.get(self.lookup_url, {'room_code': self.room.room_code})
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        self.assertEqual(len(data['results']), 40)
        self.assertIsNone(data['next'])
        expected = {'001', '002'} | {f'{number:03d}' for number in range(4, 42)}
        self.assertEqual({row['exam_number'] for row in data['results']}, expected)
        self.assertTrue(all(row['candidate_name'] and row['status'] == 'VERIFIED' for row in data['results']))
        search = self.client.get(self.lookup_url, {
            'room_code': self.room.room_code, 'candidate': 'BATCH-039', 'mode': 'PER_SUBMISSION',
        })
        self.assertEqual(search.status_code, 200, search.content)
        self.assertEqual([row['exam_number'] for row in search.json()['results']], ['039'])
