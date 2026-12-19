from datetime import datetime, timedelta, timezone
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from django.core.management import CommandError, call_command
from django.test import TestCase

from examintegrity.models import ContestExamSettings, ExamSigningProfile
from examintegrity.signing_contract import fingerprint
from judge.models.tests.util import create_contest

NOW = datetime(2026, 6, 1, tzinfo=timezone.utc)


class CertificateMonitoringTest(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.output = StringIO()
        self.errors = StringIO()

    def certificate(self, start, end):
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'Synthetic expiry fixture')])
        data = (
            x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(NOW + timedelta(days=start))
            .not_valid_after(NOW + timedelta(days=end)).sign(key, hashes.SHA256())
            .public_bytes(serialization.Encoding.DER)
        )
        sha = fingerprint(data)
        (self.directory / f'{sha}.der').write_bytes(data)
        return sha

    def profile(self, sha, start, end, **config):
        version = ExamSigningProfile.objects.count() + 1
        profile = ExamSigningProfile.objects.create(
            owner_scope='SYSTEM', mode='SYSTEM_MANAGED', version=version, signer_key_ref='synthetic-ref',
            cert_fingerprint=sha, trust_policy_version='test-fixture',
            usable_from=NOW + timedelta(days=start), usable_until=NOW + timedelta(days=end),
        )
        settings = dict(signing_profile=profile, enabled=True, policy_version='fixture', template_version='fixture')
        ContestExamSettings.objects.create(contest=create_contest(f'cert-monitor-{version}'), **(settings | config))
        return profile

    def run_check(self, *args):
        with patch('examintegrity.management.commands.exam_archive_cert_check.timezone.now', return_value=NOW):
            call_command('exam_archive_cert_check', '--certificate-dir', str(self.directory), *args,
                         stdout=self.output, stderr=self.errors)

    def test_earliest_deadline_controls_warning(self):
        sha = self.certificate(-30, 20)
        profile_first = self.profile(sha, -10, 7)
        cert_first = self.profile(sha, -10, 70)
        self.run_check('--warn-days', '30', '--warn-days', '7')
        self.assertIn(f'profile={profile_first.pk} expires=2026-06-08T00:00:00+00:00 threshold_days=7',
                      self.errors.getvalue())
        self.assertIn(f'profile={cert_first.pk} expires=2026-06-21T00:00:00+00:00 threshold_days=30',
                      self.errors.getvalue())
        self.assertEqual(self.output.getvalue().strip(), 'checked=2 warnings=2 errors=0')

    def test_future_profile_can_be_staged_and_inactive_contests_are_ignored(self):
        sha = self.certificate(5, 140)
        profile = self.profile(sha, 10, 130)
        ContestExamSettings.objects.create(
            contest=create_contest('cert-monitor-shared'), enabled=True, signing_profile=profile,
            policy_version='fixture', template_version='fixture',
        )
        self.profile('1' * 64, -10, 60, enabled=False)
        self.profile('2' * 64, -10, 60, phase=ContestExamSettings.ExamPhase.ARCHIVED)
        self.run_check()
        self.assertEqual(self.errors.getvalue(), '')
        self.assertEqual(self.output.getvalue().strip(), 'checked=1 warnings=0 errors=0')

    def test_expired_and_unverifiable_inputs_are_reported(self):
        cert_expired = self.profile(self.certificate(-30, 0), -10, 20)
        profile_expired = self.profile(self.certificate(-30, 20), -10, 0)
        premature = self.profile(self.certificate(2, 20), -10, 10)
        disjoint = self.profile(self.certificate(20, 40), -10, 10)
        mismatched = self.profile('1' * 64, -10, 20)
        (self.directory / f'{mismatched.cert_fingerprint}.der').write_bytes(b'wrong certificate')
        missing = self.profile('2' * 64, -10, 20)
        malformed_bytes = b'invalid DER'
        malformed = self.profile(fingerprint(malformed_bytes), -10, 20)
        (self.directory / f'{malformed.cert_fingerprint}.der').write_bytes(malformed_bytes)

        with self.assertRaisesMessage(CommandError, 'failed certificate monitoring'):
            self.run_check()
        for code, profile in (
            ('SIGNING_CERTIFICATE_EXPIRED', cert_expired), ('SIGNING_PROFILE_EXPIRED', profile_expired),
            ('SIGNING_CERTIFICATE_NOT_YET_VALID', premature), ('PROFILE_CERTIFICATE_WINDOWS_DISJOINT', disjoint),
            ('CERTIFICATE_PIN_MISMATCH', mismatched), ('CERTIFICATE_UNAVAILABLE', missing),
            ('CERTIFICATE_INVALID', malformed),
        ):
            self.assertIn(f'ERROR {code} profile={profile.pk}', self.errors.getvalue())
        self.assertEqual(self.output.getvalue().strip(), 'checked=7 warnings=0 errors=7')
