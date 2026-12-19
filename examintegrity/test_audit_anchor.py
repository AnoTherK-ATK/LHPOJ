import base64
import os
import socket
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from time import monotonic, sleep
from unittest import skipUnless
from unittest.mock import patch
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, PublicFormat
from django.db import close_old_connections, connections, transaction
from django.test import TestCase, TransactionTestCase, override_settings, skipUnlessDBFeature
from django.utils import timezone

from examintegrity.audit_anchor import AuditAnchor
from examintegrity.audit_delivery import deliver_audit_batch
from examintegrity.audit_wire import AuditIntegrityError
from examintegrity.integrity_scan import require_archive_integrity, run_integrity_scan
from examintegrity.models import ExamAuditChainHead, ExamAuditEvent, ExamAuditOutbox, ExamIntegrityIncident, \
    ExamIntegrityScan
from examintegrity.selection_audit import aggregate_tip, audit_commitment, event_digest_v1, record_selection_event
from judge.models.tests.util import create_contest


@skipUnless(sys.platform.startswith('linux'), 'Audit anchor requires Linux peer credentials')
class AuditAnchorTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.contest = create_contest('audit-checkpoint')

    def setUp(self):
        temporary = TemporaryDirectory(prefix='exam-audit-')
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.namespace = str(uuid4())
        self.ledger = self.directory / 'ledger'
        self.ledger.mkdir(mode=0o700)
        self.path = self.directory / 'anchor.sock'
        self.private = self.directory / 'key.pem'
        key = Ed25519PrivateKey.generate()
        self.private.touch(mode=0o600)
        self.private.write_bytes(key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
        self.public = base64.b64encode(key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode('ascii')
        self.server = None
        self.addCleanup(self.stop_server)
        self.start_server()
        config = override_settings(EXAM_ARCHIVE_AUDIT_SOCKET=str(self.path), EXAM_ARCHIVE_AUDIT_UID=os.geteuid(),
                                   EXAM_ARCHIVE_AUDIT_NAMESPACE=self.namespace,
                                   EXAM_ARCHIVE_AUDIT_PUBLIC_KEY=self.public, EXAM_ARCHIVE_AUDIT_ALLOW_SAME_UID=True)
        config.enable()
        self.addCleanup(config.disable)

    def start_server(self, *permissions):
        if not permissions:
            permissions = ('--uid', str(os.geteuid()))
        self.server = subprocess.Popen([
            sys.executable, '-m', 'examintegrity.audit_anchor_service', '--namespace', self.namespace,
            '--key', str(self.private), '--directory', str(self.ledger), '--socket', str(self.path),
            *permissions,
        ], stdout=subprocess.DEVNULL)
        deadline = monotonic() + 5
        while self.server.poll() is None and monotonic() < deadline:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                try:
                    client.connect(str(self.path))
                    return
                except (FileNotFoundError, ConnectionRefusedError):
                    pass
            sleep(0.02)
        self.fail('Audit authority did not listen')

    def stop_server(self):
        if self.server is not None:
            self.server.terminate()
            self.server.wait(5)
            self.server = None

    def record(self):
        return record_selection_event(
            contest_id=self.contest.pk, room_id=None, actor_id=None, aggregate_type='test',
            aggregate_id='1', event_type='SYNTHETIC', details={'caption': 'Synthetic audit checkpoint A07-03'},
        )

    @staticmethod
    def entries(event):
        return [[str(event.pk), audit_commitment(event)]]

    def test_delivery_is_idempotent_after_lost_ack_and_authority_restart(self):
        event = self.record()
        first = AuditAnchor().query('append', entries=self.entries(event))
        self.server.kill()
        self.server.wait(5)
        self.start_server()
        self.assertEqual(deliver_audit_batch(), 1)
        self.assertEqual(deliver_audit_batch(), 0)
        event.outbox.refresh_from_db()
        self.assertEqual(event.outbox.delivery_status, 'DELIVERED')
        head = AuditAnchor().query('head')
        self.assertEqual((head['number'], head['tip']), (1, first['tip']))
        self.assertTrue(run_integrity_scan())
        require_archive_integrity(self.contest.pk, [event])

    def test_sink_outage_leases_retry_and_gate_require_fresh_delivery(self):
        first = self.record()
        self.assertEqual(deliver_audit_batch(), 1)
        self.assertTrue(run_integrity_scan())
        event = self.record()
        with self.assertRaisesMessage(AuditIntegrityError, 'AUDIT_EVENTS_PENDING'):
            require_archive_integrity(self.contest.pk, [event])
        self.stop_server()
        with self.assertLogs('examintegrity.audit_delivery', level='ERROR'):
            self.assertEqual(deliver_audit_batch(), 0)
        event.outbox.refresh_from_db()
        self.assertEqual(event.outbox.delivery_status, 'PENDING')
        self.assertEqual(event.outbox.last_error, 'ANCHOR_UNAVAILABLE')
        self.assertGreater(event.outbox.next_attempt_at, timezone.now())
        with self.assertLogs('examintegrity.integrity_scan', level='ERROR'):
            self.assertFalse(run_integrity_scan())
        self.assertFalse(ExamIntegrityIncident.objects.exists())
        self.start_server()
        with self.assertRaisesMessage(AuditIntegrityError, 'INTEGRITY_SCAN_REQUIRED'):
            require_archive_integrity(self.contest.pk, [first])
        ExamAuditOutbox.objects.filter(event=event).update(next_attempt_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(deliver_audit_batch(), 1)
        self.assertTrue(run_integrity_scan())
        require_archive_integrity(self.contest.pk, [first, event])

    def test_precheckpoint_db_restore_raises_hold(self):
        first = self.record()
        self.assertEqual(deliver_audit_batch(), 1)
        self.assertTrue(run_integrity_scan())
        with transaction.atomic():
            self.record()
            self.assertEqual(deliver_audit_batch(), 1)
            transaction.set_rollback(True)
        self.assertEqual(ExamAuditEvent.objects.count(), 1)
        self.assertEqual(AuditAnchor().query('head')['number'], 2)
        with self.assertLogs('examintegrity.audit_delivery', level='CRITICAL'):
            self.assertFalse(run_integrity_scan())
        self.assertTrue(ExamIntegrityIncident.objects.filter(code='ANCHORED_EVENT_MISSING').exists())
        self.assertTrue(ExamIntegrityScan.objects.filter(verified=False).exists())
        with self.assertRaisesMessage(AuditIntegrityError, 'ARCHIVE_INTEGRITY_HOLD'):
            require_archive_integrity(self.contest.pk, [first])

    def test_valid_local_rehash_does_not_match_checkpoint(self):
        event = self.record()
        self.assertEqual(deliver_audit_batch(), 1)
        event.sanitized_details['caption'] = 'Edited fixture'
        event.event_hash = event_digest_v1(event)
        event.save(update_fields=('sanitized_details', 'event_hash'))
        with self.assertLogs('examintegrity.audit_delivery', level='CRITICAL'):
            self.assertFalse(run_integrity_scan())
        self.assertTrue(ExamIntegrityIncident.objects.filter(
            contest=self.contest, code='ANCHORED_EVENT_MISMATCH',
        ).exists())

    def test_same_uid_default_and_wrong_pinned_key_are_rejected(self):
        with override_settings(EXAM_ARCHIVE_AUDIT_ALLOW_SAME_UID=False):
            with self.assertRaisesMessage(AuditIntegrityError, 'ANCHOR_UNAVAILABLE'):
                AuditAnchor()
        wrong_key = base64.b64encode(bytes(32)).decode('ascii')
        with override_settings(EXAM_ARCHIVE_AUDIT_PUBLIC_KEY=wrong_key):
            with self.assertRaisesMessage(AuditIntegrityError, 'ANCHOR_SIGNATURE_INVALID'):
                AuditAnchor().query('head')

    def test_reader_can_check_release_but_cannot_append(self):
        first = self.record()
        self.assertEqual(deliver_audit_batch(), 1)
        self.assertTrue(run_integrity_scan())
        second = self.record()
        self.assertEqual(deliver_audit_batch(), 1)
        pending = self.record()
        pending_entries = self.entries(pending)
        self.stop_server()
        self.start_server('--uid', str(os.geteuid() ^ 1), '--read-uid', str(os.geteuid()))

        anchor = AuditAnchor()
        head = anchor.query('head')
        self.assertEqual(head['number'], 2)
        require_archive_integrity(self.contest.pk, [first, second])
        with self.assertRaisesMessage(AuditIntegrityError, 'ANCHOR_OPERATION_FORBIDDEN'):
            anchor.query('append', entries=pending_entries)
        with self.assertRaisesMessage(AuditIntegrityError, 'ANCHOR_OPERATION_FORBIDDEN'):
            anchor.query('unsupported')
        observed = anchor.query('observe', entries=pending_entries)
        self.assertEqual((observed['number'], observed['tip'], observed['matches']), (2, head['tip'], []))

    def test_unlisted_peer_cannot_read(self):
        self.stop_server()
        self.start_server('--uid', str(os.geteuid() ^ 1))
        with self.assertRaisesMessage(AuditIntegrityError, 'ANCHOR_UNAVAILABLE'):
            AuditAnchor().query('head')

    def test_running_authority_detects_missing_checkpoint_file(self):
        first = self.record()
        self.assertEqual(deliver_audit_batch(), 1)
        self.record()
        self.assertEqual(deliver_audit_batch(), 1)
        self.assertTrue(run_integrity_scan())
        (self.ledger / '0000000000000001.checkpoint').unlink()
        with self.assertRaisesMessage(AuditIntegrityError, 'ANCHOR_STORAGE_INVALID'):
            require_archive_integrity(self.contest.pk, [first])
        with self.assertLogs('examintegrity.audit_delivery', level='CRITICAL'):
            self.assertFalse(run_integrity_scan())
        self.assertTrue(ExamIntegrityIncident.objects.filter(code='ANCHOR_STORAGE_INVALID').exists())

    def test_scan_accepts_new_checkpoint_and_release_checks_multiple_batches(self):
        events = [self.record() for _ in range(101)]
        self.assertEqual(deliver_audit_batch(), 100)

        def extend_head():
            self.assertEqual(deliver_audit_batch(), 1)
            return True

        with patch('examintegrity.integrity_scan._verify_chains', side_effect=extend_head):
            self.assertTrue(run_integrity_scan())
        self.assertEqual(ExamIntegrityScan.objects.get().checkpoint_number, 1)
        self.assertEqual(AuditAnchor().query('head')['number'], 2)
        require_archive_integrity(self.contest.pk, events)


@skipUnlessDBFeature('has_select_for_update')
class AuditWriterConcurrencyTest(TransactionTestCase):
    def test_first_writers_share_one_aggregate_chain(self):
        contest = create_contest('audit-writer-lock')
        ready = Barrier(2)

        def append(number):
            close_old_connections()
            try:
                ready.wait(timeout=5)
                record_selection_event(contest_id=contest.pk, room_id=None, actor_id=None, aggregate_type='test',
                                       aggregate_id='1', event_type='SYNTHETIC', details={'counter': number})
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as executor:
            writes = [executor.submit(append, number) for number in range(2)]
            for write in writes:
                write.result(timeout=10)
        events = list(ExamAuditEvent.objects.filter(contest=contest))
        self.assertEqual(len(events), 2)
        self.assertEqual(ExamAuditOutbox.objects.count(), 2)
        self.assertEqual(ExamAuditChainHead.objects.get().tip_id, aggregate_tip(events).pk)
