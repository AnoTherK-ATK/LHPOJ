"""Run explicitly with manage.py test scripts.exam_archive_print_capacity on an isolated DB."""

import json
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from time import perf_counter, process_time

from django.db import connection
from django.test import TestCase
from django.utils import timezone

from examintegrity.models import CandidateExamEnrollment, ContestExamSettings, ExamPrintJob, ExamRoleAssignment, \
    ExamRoom, ExamSigningProfile
from examintegrity.print_package import open_verified_print_package
from examintegrity.print_worker import package_print_job
from examintegrity.test_print_jobs import PrintJobRequests
from examintegrity.test_print_release import PrintPackageFixtures
from judge.models.tests.util import create_contest, create_contest_participation, create_contest_problem, \
    create_problem, create_user

try:
    import resource

    def _ru_maxrss_kb():
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
except ImportError:
    def _ru_maxrss_kb():
        return 0

_UNSIGNED_MIN = b'%PDF-1.7 test unsigned'
_SIGNED_128K = b'%PDF-1.7 ' + b'A' * (128 * 1024 - 9)
_SIGNED_32K = b'%PDF-1.7 ' + b'B' * (32 * 1024 - 9)


class PrintCapacityTest(PrintPackageFixtures, PrintJobRequests, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.now = timezone.now() - timedelta(hours=1)
        cls.contest = create_contest('print-capacity', end_time=cls.now)
        cls.config = ContestExamSettings.objects.create(
            contest=cls.contest, enabled=True, phase='EXAM_CLOSED', policy_version='v1', template_version='v1',
        )
        cls.operator = create_user('cap-operator')
        cls.problems = [
            create_contest_problem(cls.contest, create_problem(f'cap{i}'), order=i)
            for i in range(1, 7)
        ]
        cls.profile = ExamSigningProfile.objects.create(
            owner_scope='SYSTEM', mode='SYSTEM_MANAGED', version=1, signer_key_ref='synthetic-fixture',
            cert_fingerprint='1' * 64, trust_policy_version='fixture-policy-v1', usable_from=cls.now,
            usable_until=cls.now + timedelta(days=1),
        )
        cls.agg_room = cls._make_room('AGG01')
        cls.contest_rooms = [cls._make_room(f'R{r:02d}') for r in range(1, 26)]
        cls.room = cls.agg_room

        agg_count = 0
        for c in range(1, 41):
            user = create_user(f'cap-agg-{c:02d}')
            cls._artifact(
                user, cls.agg_room, f'A{c:04d}', cls.problems, 18,
                mode='PER_CANDIDATE', unsigned=_UNSIGNED_MIN, signed=_SIGNED_128K,
            )
            agg_count += 1

        per_sub_count = 0
        for r_idx, room in enumerate(cls.contest_rooms, 1):
            for c_idx in range(1, 41):
                user = create_user(f'cap-r{r_idx:02d}-c{c_idx:02d}')
                exam_no = f'C{r_idx:02d}{c_idx:02d}'
                enrollment = CandidateExamEnrollment.objects.create(
                    contest=cls.contest, room=room, profile=user.profile, exam_number=exam_no,
                    participation=create_contest_participation(cls.contest, user.profile),
                    username_snapshot=user.username, identity_snapshot_hash='2' * 64,
                )
                for ordinal, cp in enumerate(cls.problems, 1):
                    cls._artifact(
                        user, room, exam_no, [cp], 3, mode='PER_SUBMISSION',
                        enrollment=enrollment, bundle_version=ordinal,
                        unsigned=_UNSIGNED_MIN, signed=_SIGNED_32K,
                    )
                    per_sub_count += 1

        print(json.dumps({
            'label': 'fixtures',
            'problems': len(cls.problems),
            'agg_rooms': 1,
            'contest_rooms': len(cls.contest_rooms),
            'agg_artifacts': agg_count,
            'per_submission_artifacts': per_sub_count,
        }, sort_keys=True))

    @classmethod
    def _make_room(cls, code):
        room = ExamRoom.objects.create(contest=cls.contest, room_code=code)
        ExamRoleAssignment.objects.create(
            contest=cls.contest, actor=cls.operator, room=room, scope='ROOM', role='PRINT_OPERATOR',
            granted_at=cls.now,
        )
        return room

    def setUp(self):
        super().setUp()
        self._job_seq = 0

    @contextmanager
    def _measure(self):
        stats = {'queries': 0}

        def wrapper(execute, sql, params, many, context):
            stats['queries'] += 1
            return execute(sql, params, many, context)

        wall_start = perf_counter()
        cpu_start = process_time()
        try:
            with connection.execute_wrapper(wrapper):
                yield stats
        finally:
            stats['wall_ms'] = round((perf_counter() - wall_start) * 1000.0, 3)
            stats['cpu_ms'] = round((process_time() - cpu_start) * 1000.0, 3)

    def _run_room_case(self, label, room, *, expected_listed, pages_per_pdf, lookup=None, problem=None):
        listed = []
        cursor = None
        with self._measure() as list_m:
            while True:
                params = {'room_code': room.room_code, **(lookup or {})}
                if cursor:
                    params['cursor'] = cursor
                resp = self.client.get(self.lookup_url, params)
                self.assertEqual(resp.status_code, 200, resp.content)
                page = resp.json()
                listed.extend(page['results'])
                cursor = page.get('next')
                if not cursor:
                    break
        self.assertEqual(len(listed), expected_listed)

        artifact_ids = [item['artifact_id'] for item in listed]
        self.assertEqual(len(set(artifact_ids)), expected_listed)
        problem_fields = {'problem_code': problem} if problem else {}

        with self._measure() as preview_m:
            prev_resp = self.client.post(
                self.preview_url,
                {
                    'room_code': room.room_code,
                    'artifact_ids': artifact_ids,
                    'selection_mode': 'SINGLE_PROBLEM' if problem else 'ALL_PROBLEMS',
                    **problem_fields,
                    'copies_per_item': 1,
                    'sort_by': 'EXAM_NUMBER',
                },
                content_type='application/json',
            )
        self.assertEqual(prev_resp.status_code, 200, prev_resp.content)
        prev_body = prev_resp.json()
        self.assertEqual(prev_body['summary']['total_pages'], expected_listed * pages_per_pdf)
        self.assertEqual(prev_body['summary']['pdf_count'], expected_listed)

        self._job_seq += 1
        with self._measure() as create_m:
            create_resp = self.create_job(prev_body['preview_token'], key=f'cap-{label}-{self._job_seq:04d}')
        self.assertEqual(create_resp.status_code, 202, create_resp.content)
        job = ExamPrintJob.objects.get(pk=create_resp.json()['job_id'])

        with self._measure() as pkg_m:
            self.assertTrue(package_print_job(job.pk))
        job.refresh_from_db()
        zip_size = (Path(self.storage) / job.package.zip_ref).stat().st_size

        with self._measure() as read_m:
            with open_verified_print_package(job.package.zip_ref, zip_sha256=job.package.zip_sha256,
                                             manifest_sha256=job.package.manifest_sha256) as (_, manifest):
                manifest_items = manifest['items']
                self.assertEqual(len(manifest_items), expected_listed)
                self.assertEqual([item['artifact_id'] for item in manifest_items],
                                 [item['artifact_id'] for item in prev_body['items']])
                self.assertEqual(sum(item['page_count'] for item in manifest_items), expected_listed * pages_per_pdf)

        print(json.dumps({
            'label': label,
            'room_code': room.room_code,
            'sample_count': len(artifact_ids),
            'manifest_item_count': len(manifest_items),
            'pdf_pages': prev_body['summary']['total_pages'],
            'zip_size_bytes': zip_size,
            'ru_maxrss_kb': _ru_maxrss_kb(),
            'phases': {
                'list': list_m,
                'preview': preview_m,
                'create': create_m,
                'package': pkg_m,
                'readback': read_m,
            },
        }, sort_keys=True))

    def test_aggregates_40(self):
        self._run_room_case('aggregates_40', self.agg_room, expected_listed=40, pages_per_pdf=18)

    def test_room_240_subsets_and_full(self):
        room = self.contest_rooms[0]
        self._run_room_case('room_240_1_candidate', room, lookup={'candidate': 'C0101'},
                            expected_listed=6, pages_per_pdf=3)
        problem = self.problems[0].problem.code
        self._run_room_case('room_240_40_one_problem', room, lookup={'problem_code': problem}, problem=problem,
                            expected_listed=40, pages_per_pdf=3)
        self._run_room_case('room_240_full', room, expected_listed=240, pages_per_pdf=3)

    def test_contest_25x240(self):
        for room in self.contest_rooms:
            with self.subTest(room=room.room_code):
                self._run_room_case(f'contest_{room.room_code}', room, expected_listed=240, pages_per_pdf=3)
