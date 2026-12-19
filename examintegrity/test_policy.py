from datetime import timedelta

from django.contrib.auth.models import AnonymousUser
from django.test import TestCase
from django.utils import timezone

from examintegrity.models import CandidateExamEnrollment, ContestExamSettings, ExamAuditEvent, ExamRoleAssignment, \
    ExamRoom
from examintegrity.policy import ArchiveAction, can_access
from judge.models.tests.util import create_contest, create_contest_participation, create_user


class ArchivePolicyTest(TestCase):
    fixtures = ['language_small.json']

    @classmethod
    def setUpTestData(cls):
        cls.ended_at = timezone.now() - timedelta(hours=1)
        cls.contest = create_contest('policy-main', end_time=cls.ended_at)
        cls.other_contest = create_contest('policy-other', end_time=cls.ended_at)
        cls.room = ExamRoom.objects.create(contest=cls.contest, room_code='A101')
        cls.other_room = ExamRoom.objects.create(contest=cls.contest, room_code='A102')
        cls.foreign_room = ExamRoom.objects.create(contest=cls.other_contest, room_code='A101')
        cls.config = ContestExamSettings.objects.create(
            contest=cls.contest, enabled=True, policy_version='v1', template_version='v1',
            phase=ContestExamSettings.ExamPhase.CONFIRMATION_OPEN,
        )
        cls.candidate = create_user('policy-candidate')
        cls.other_candidate = create_user('policy-other-candidate')
        cls.staff = create_user('policy-staff', is_staff=True)
        cls.superuser = create_user('policy-superuser', is_superuser=True, is_staff=True)
        cls.enrollment = cls._enroll(cls.candidate, cls.room, '001')
        cls.other_enrollment = cls._enroll(cls.other_candidate, cls.other_room, '002')

    @classmethod
    def _enroll(cls, candidate, room, exam_number):
        participation = create_contest_participation(cls.contest, candidate.profile)
        return CandidateExamEnrollment.objects.create(
            contest=cls.contest, participation=participation, profile=candidate.profile, room=room,
            exam_number=exam_number, username_snapshot=candidate.username, identity_snapshot_hash='0' * 64,
        )

    def _grant(self, actor, role, room=None, **overrides):
        return ExamRoleAssignment.objects.create(
            actor=actor, role=role, contest=self.contest, room=room,
            scope=ExamRoleAssignment.RoleScope.ROOM if room else ExamRoleAssignment.RoleScope.CONTEST,
            granted_at=timezone.now() - timedelta(minutes=1), **overrides,
        )

    def _allows(self, actor, action, **scope):
        return can_access(actor, action, contest=self.contest, **scope)

    def test_self_service_uses_live_enrollment_and_policy(self):
        self.assertTrue(self._allows(self.candidate, ArchiveAction.OWN_REVIEW, enrollment=self.enrollment))
        self.assertFalse(self._allows(self.candidate, ArchiveAction.OWN_REVIEW, enrollment=self.other_enrollment))
        self.assertTrue(self._allows(self.candidate, ArchiveAction.OWN_CONFIRM, enrollment=self.enrollment))
        self.assertFalse(self._allows(self.candidate, ArchiveAction.SELECTION_MANAGE, enrollment=self.enrollment))
        self.config.candidate_can_choose = True
        self.config.save(update_fields=['candidate_can_choose'])
        self.assertTrue(self._allows(self.candidate, ArchiveAction.SELECTION_MANAGE, enrollment=self.enrollment))
        self.enrollment.participation.virtual = 1
        self.assertFalse(self._allows(self.candidate, ArchiveAction.OWN_CONFIRM, enrollment=self.enrollment))

    def test_room_grants_do_not_widen_to_other_rooms_or_contests(self):
        self._grant(self.staff, 'PROCTOR', self.room)
        self.assertTrue(self._allows(self.staff, ArchiveAction.SELECTION_VIEW, enrollment=self.enrollment))
        self.assertFalse(self._allows(self.staff, ArchiveAction.OWN_REVIEW, enrollment=self.enrollment))
        self.assertFalse(self._allows(self.staff, ArchiveAction.SELECTION_VIEW, enrollment=self.other_enrollment))
        self.assertFalse(self._allows(self.staff, ArchiveAction.SELECTION_VIEW))
        self.assertFalse(self._allows(self.staff, ArchiveAction.SELECTION_VIEW, room=self.foreign_room))
        self.assertFalse(self._allows(self.staff, ArchiveAction.SELECTION_VIEW, room=self.room,
                                      enrollment=self.other_enrollment))

    def test_assisted_confirmation_requires_explicit_room_role_even_for_superuser(self):
        self._grant(self.superuser, 'PROCTOR')
        self.assertFalse(self._allows(self.superuser, ArchiveAction.ASSIST_INITIATE, enrollment=self.enrollment))
        self._grant(self.superuser, 'PROCTOR', self.room)
        self.assertTrue(self._allows(self.superuser, ArchiveAction.ASSIST_INITIATE, enrollment=self.enrollment))
        self.assertFalse(self._allows(self.superuser, ArchiveAction.OWN_CONFIRM, enrollment=self.enrollment))
        self.assertFalse(self._allows(self.superuser, ArchiveAction.ASSIST_WITNESS, enrollment=self.enrollment))
        self._grant(self.superuser, 'WITNESS', self.room)
        self.assertTrue(self._allows(self.superuser, ArchiveAction.ASSIST_WITNESS, enrollment=self.enrollment))
        self.superuser.is_impersonate = True
        self.assertFalse(self._allows(self.superuser, ArchiveAction.ASSIST_WITNESS, enrollment=self.enrollment))

    def test_print_actions_require_phase_time_and_scope(self):
        self._grant(self.staff, 'PRINT_OPERATOR', self.room)
        self.assertTrue(self._allows(self.staff, ArchiveAction.PRINT_CREATE, room=self.room))
        self.assertTrue(self._allows(self.staff, ArchiveAction.PRINT_DOWNLOAD, room=self.room))
        self.assertFalse(self._allows(self.staff, ArchiveAction.PRINT_DOWNLOAD, room=self.other_room))
        self.assertFalse(self._allows(self.staff, ArchiveAction.SELECTION_MANAGE, enrollment=self.enrollment))
        self.assertFalse(self._allows(self.superuser, ArchiveAction.PRINT_CREATE))
        self.config.effective_end_at = timezone.now() + timedelta(minutes=1)
        self.config.save(update_fields=['effective_end_at'])
        self.assertFalse(self._allows(self.staff, ArchiveAction.PRINT_CREATE, room=self.room))
        self.assertFalse(self._allows(self.candidate, ArchiveAction.OWN_CONFIRM, enrollment=self.enrollment))
        self.config.effective_end_at = self.ended_at
        self.config.phase = ContestExamSettings.ExamPhase.HOLD
        self.config.save(update_fields=['effective_end_at', 'phase'])
        self.assertFalse(self._allows(self.candidate, ArchiveAction.OWN_ARTIFACT_DOWNLOAD, enrollment=self.enrollment))

    def test_audit_binds_the_object_room_and_actor(self):
        event = ExamAuditEvent.objects.create(
            contest=self.contest, room=self.other_room, actor=self.candidate, aggregate_type='submission',
            aggregate_id='1', timestamp=timezone.now(), event_type='SOURCE_ACCEPTED', event_hash='0' * 64,
        )
        self._grant(self.staff, 'AUDITOR', self.room)
        self.assertTrue(self._allows(self.candidate, ArchiveAction.AUDIT_READ, audit_event=event))
        self.assertFalse(self._allows(self.staff, ArchiveAction.AUDIT_READ, audit_event=event, room=self.room))
        self.assertFalse(self._allows(self.staff, ArchiveAction.AUDIT_READ, audit_event=event))
        self._grant(self.staff, 'AUDITOR', self.other_room)
        self.assertTrue(self._allows(self.staff, ArchiveAction.AUDIT_READ, audit_event=event))
        self.assertFalse(self._allows(self.staff, ArchiveAction.PRINT_DOWNLOAD, room=self.other_room))
        self._grant(self.staff, 'AUDITOR_DOWNLOAD', self.other_room)
        self.assertTrue(self._allows(self.staff, ArchiveAction.PRINT_DOWNLOAD, room=self.other_room))
        self.assertFalse(can_access(self.superuser, ArchiveAction.AUDIT_READ,
                                    contest=self.other_contest, audit_event=event))

    def test_explicit_organizer_can_enable_and_manage_archive(self):
        self._grant(self.staff, 'ORGANIZER')
        self.config.enabled = False
        self.config.save(update_fields=['enabled'])
        self.assertTrue(self._allows(self.staff, ArchiveAction.MANAGE_POLICY))
        self.assertFalse(self._allows(self.staff, ArchiveAction.SELECTION_VIEW))
        self.assertFalse(self._allows(self.staff, ArchiveAction.MANAGE_POLICY, room=self.room))

    def test_unauthenticated_staff_revoked_and_unknown_actions_are_denied(self):
        self.assertFalse(self._allows(AnonymousUser(), ArchiveAction.SELECTION_VIEW, room=self.room))
        self.assertFalse(self._allows(self.staff, ArchiveAction.SELECTION_VIEW, room=self.room))
        self._grant(self.staff, 'SELECTOR', self.room, revoked_at=timezone.now())
        self.assertFalse(self._allows(self.staff, ArchiveAction.SELECTION_MANAGE, enrollment=self.enrollment))
        self.assertFalse(self._allows(self.superuser, 'archive.origin.update', enrollment=self.enrollment))
