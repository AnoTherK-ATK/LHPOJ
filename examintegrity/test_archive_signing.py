import base64
import io
import json
import os
import struct
import subprocess
import time
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import skipUnless
from unittest.mock import patch

from django.db import transaction
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from examintegrity import test_selection_matrix
from examintegrity.integrity_scan import _verify_rows, verify_artifact
from examintegrity.models import ExamArtifact, ExamArtifactEvidence, ExamIntegrityIncident, ExamPdfRenderAttempt, \
    ExamPdfRenderJob, ExamSigningProfile
from examintegrity.pdf_jobs import render_confirmed_pdf
from examintegrity.pdf_runner import render_pdf
from examintegrity.signing_adapter import sign_pdf, verify_pdf
from examintegrity.signing_contract import SigningError, fingerprint, policy_digest, validate_policy
from examintegrity.signing_jobs import _request, claim_signing_attempt, pending_signing_render_ids, sign_ready_render
from examintegrity.signing_protocol import MAX_PDF_BYTES, read_frame, write_frame

POLICY_VERSION = 'test-archive-signing-v1'
EXAMPLE_POLICY = {'version': POLICY_VERSION, 'realm': 'TEST', 'roots_der': ['AQ=='],
                  'require_timestamp': False, 'require_revocation': False}
PDF_ENV = os.environ.get('LHPOJ_TEST_ARCHIVE_PDF_PYTHON')
SYNTHETIC_PDF = b'%PDF-1.7\nsynthetic unsigned bytes'


def fake_report(request, unsigned, signed, policy):
    return {
        'outcome': 'TEST_VERIFIED', 'realm': 'TEST', 'operation': request['operation'],
        'coverage': 'ENTIRE_FILE', 'unsigned_sha256': fingerprint(unsigned), 'signed_sha256': fingerprint(signed),
        'prepared_sha256': '3' * 64, 'cert_fingerprint': request['cert_fingerprint'],
        'policy_version': policy['version'], 'policy_sha256': policy_digest(policy),
    }


class SigningProtocolTest(SimpleTestCase):
    def test_binary_framing_is_bounded_and_rejects_ambiguous_metadata(self):
        stream = io.BytesIO()
        write_frame(stream, {'operation': 'fixture'}, SYNTHETIC_PDF)
        self.assertEqual(read_frame(io.BytesIO(stream.getvalue())), ({'operation': 'fixture'}, SYNTHETIC_PDF))
        with self.assertRaises(ValueError):
            read_frame(io.BytesIO(stream.getvalue()[:-1]))
        with self.assertRaises(ValueError):
            read_frame(io.BytesIO(struct.pack('!II', 2, MAX_PDF_BYTES + 1) + b'{}'))
        duplicate = b'{"x":1,"x":2}'
        with self.assertRaises(ValueError):
            read_frame(io.BytesIO(struct.pack('!II', len(duplicate), 0) + duplicate))

    def test_offline_policy_never_downgrades_required_evidence(self):
        for key, reason in (('require_timestamp', 'TIMESTAMP_REQUIRED'), ('require_revocation', 'REVOCATION_REQUIRED')):
            with self.subTest(key=key), self.assertRaisesMessage(SigningError, reason):
                validate_policy(dict(EXAMPLE_POLICY, **{key: True}))
        with self.assertRaisesMessage(SigningError, 'TRUST_POLICY_UNAVAILABLE'):
            validate_policy(dict(EXAMPLE_POLICY, realm='PRODUCTION'))


@override_settings(EXAM_ARCHIVE_TEST_SIGNING_POLICIES={POLICY_VERSION: EXAMPLE_POLICY})
class SigningJobTest(TestCase):
    fixtures = ['language_small.json']

    @classmethod
    def setUpTestData(cls):
        test_selection_matrix.SelectionMatrixTest.setUpTestData()

    def _ready(self, *, real=False):
        matrix = test_selection_matrix.SelectionMatrixTest(
            'test_pdf_lease_recovery_creates_new_version_and_fences_expired_attempt',
        )
        matrix.client = Client()
        candidate = Client()
        url, _, payload, headers = matrix._confirmation_attempt(candidate)
        self.assertEqual(candidate.post(url, payload, **headers).status_code, 202)
        job = ExamPdfRenderJob.objects.get()
        if real:
            with override_settings(EXAM_ARCHIVE_PDF_PYTHON=PDF_ENV):
                render_confirmed_pdf(job.pk)
        else:
            with patch('examintegrity.pdf_jobs.render_pdf', return_value=(SYNTHETIC_PDF, 1)):
                render_confirmed_pdf(job.pk)
        render = job.attempts.get()
        self.assertEqual(render.state, ExamPdfRenderAttempt.State.READY, render.error_code)
        return matrix, render

    def _assign(self, matrix, mode='SYSTEM_MANAGED', cert='1' * 64, *, scope=None, expires=None):
        now = timezone.now()
        profile = ExamSigningProfile.objects.create(
            owner_scope=scope or ('SYSTEM' if mode == 'SYSTEM_MANAGED' else f'CONTEST:{matrix.contest.pk}'),
            mode=mode, version=1, signer_key_ref='system-test' if mode == 'SYSTEM_MANAGED' else 'organizer-test',
            cert_fingerprint=cert, trust_policy_version=POLICY_VERSION,
            usable_from=now - timedelta(hours=2), usable_until=expires or now + timedelta(hours=2),
        )
        matrix.config.signing_profile = profile
        matrix.config.save(update_fields=['signing_profile'])
        return profile

    def _reject_with_no_blob(self, render, code):
        artifact = ExamArtifact.objects.get(render_attempt=render)
        self.assertEqual(artifact.state, 'FAILED')
        self.assertEqual(artifact.failure_code, code)
        self.assertFalse(ExamArtifactEvidence.objects.filter(artifact=artifact).exists())

    def test_scope_and_expiry_fail_before_signer_call(self):
        matrix, render = self._ready()
        self._assign(matrix, mode='ORGANIZER_MANAGED', scope='CONTEST:999999')
        self.assertEqual(list(pending_signing_render_ids(limit=1)), [])
        with patch('examintegrity.signing_jobs.sign_pdf') as signer:
            sign_ready_render(render.pk)
        signer.assert_not_called()
        self.assertFalse(ExamArtifact.objects.exists())
        self._assign(matrix, mode='ORGANIZER_MANAGED')
        self.assertEqual(list(pending_signing_render_ids(limit=1)), [render.pk])
        self._assign(matrix, expires=timezone.now() - timedelta(hours=1))
        self.assertIsNone(claim_signing_attempt(render.pk))

    def test_handoff_rechecks_unsigned_pdf_hash(self):
        matrix, render = self._ready()
        self._assign(matrix)
        ExamPdfRenderAttempt.objects.filter(pk=render.pk).update(unsigned_pdf_bytes=b'%PDF-1.7\nwrong')
        with patch('examintegrity.signing_jobs.sign_pdf') as signer:
            sign_ready_render(render.pk)
        signer.assert_not_called()
        self._reject_with_no_blob(render, 'UNSIGNED_MISMATCH')

    def test_duplicate_delivery_publishes_one_private_test_version(self):
        matrix, render = self._ready()
        self._assign(matrix)
        self.assertEqual(list(pending_signing_render_ids()), [render.pk])
        with patch('examintegrity.signing_jobs.sign_pdf', return_value=b'test signed') as signer, \
                patch('examintegrity.signing_jobs.verify_pdf', side_effect=fake_report):
            sign_ready_render(render.pk)
            sign_ready_render(render.pk)
        signer.assert_called_once()
        artifact = ExamArtifact.objects.get()
        self.assertEqual(artifact.state, 'TEST_VERIFIED')
        self.assertEqual(artifact.evidence.signed_pdf_bytes, b'test signed')
        self.assertEqual(artifact.evidence.validation_report['selection_digest'], artifact.selection_digest)
        self.assertEqual(list(pending_signing_render_ids()), [])
        self.assertFalse(ExamArtifact.objects.filter(state='VERIFIED').exists())

    def test_expired_signing_lease_retries_as_new_version(self):
        matrix, render = self._ready()
        self._assign(matrix)
        first, _ = claim_signing_attempt(render.pk)
        self.assertIsNone(claim_signing_attempt(render.pk))
        now = first.lease_expires_at + timedelta(seconds=1)
        with patch('examintegrity.signing_jobs.timezone.now', return_value=now):
            self.assertEqual(list(pending_signing_render_ids()), [render.pk])
            self.assertIsNone(claim_signing_attempt(render.pk))
        with patch('examintegrity.signing_jobs.timezone.now', return_value=now + timedelta(seconds=61)):
            second, _ = claim_signing_attempt(render.pk)
        first.refresh_from_db()
        self.assertEqual(first.failure_code, 'LEASE_EXPIRED')
        self.assertEqual(second.version, first.version + 1)

    def test_supersession_during_signing_fences_publication(self):
        matrix, render = self._ready()
        self._assign(matrix)

        def replace(request, unsigned):
            bundle = render.job.confirmation.bundle
            api = reverse('examintegrity:supersede_selection_bundle', args=[matrix.contest.key, bundle.pk])
            response = matrix.client.post(
                api, {'reason': 'Synthetic version change', 'proposed_submission_ids': [matrix.latest.submission_id]},
                content_type='application/json', HTTP_IDEMPOTENCY_KEY='test-signing-replacement',
            )
            self.assertEqual(response.status_code, 201, response.content)
            return b'test signed'

        with patch('examintegrity.signing_jobs.sign_pdf', side_effect=replace), \
                patch('examintegrity.signing_jobs.verify_pdf', side_effect=fake_report):
            sign_ready_render(render.pk)
        self._reject_with_no_blob(render, 'BUNDLE_REPLACED')

    def test_hold_before_publication_fails_the_attempt(self):
        matrix, render = self._ready()
        self._assign(matrix)

        def pause(request, unsigned, signed, policy):
            matrix.config.phase = 'HOLD'
            matrix.config.save(update_fields=['phase'])
            return fake_report(request, unsigned, signed, policy)

        with patch('examintegrity.signing_jobs.sign_pdf', return_value=b'test signed'), \
                patch('examintegrity.signing_jobs.verify_pdf', side_effect=pause):
            sign_ready_render(render.pk)
        self._reject_with_no_blob(render, 'PROFILE_UNAVAILABLE')

    @skipUnless(PDF_ENV and os.name == 'posix', 'requires Linux, pyHanko and Poppler in the isolated environment')
    def test_two_actual_pades_profiles_and_rejections(self):
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import NameOID

        now = timezone.now()

        def certificate(name, key, issuer=None, issuer_key=None):
            subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
            authority = issuer is None
            return (
                x509.CertificateBuilder().subject_name(subject).issuer_name(subject if authority else issuer.subject)
                .public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(hours=1)).not_valid_after(now + timedelta(hours=1))
                .add_extension(x509.BasicConstraints(ca=authority, path_length=0 if authority else None), critical=True)
                .add_extension(x509.KeyUsage(
                    digital_signature=not authority, content_commitment=not authority, key_encipherment=False,
                    data_encipherment=False, key_agreement=False, key_cert_sign=authority, crl_sign=authority,
                    encipher_only=False, decipher_only=False,
                ), critical=True).sign(issuer_key or key, hashes.SHA256())
            )

        root_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        root = certificate('Synthetic Archive Test CA', root_key)

        def encode(cert):
            return base64.b64encode(cert.public_bytes(serialization.Encoding.DER)).decode('ascii')

        trusted = dict(EXAMPLE_POLICY, roots_der=[encode(root)])
        other_root = certificate('Unrelated Archive Test CA', root_key)
        untrusted = dict(trusted, roots_der=[encode(other_root)])
        with TemporaryDirectory(prefix='lhpoj-sign-test-') as temporary:
            directory = Path(temporary)
            for mode in ('SYSTEM_MANAGED', 'ORGANIZER_MANAGED'):
                with self.subTest(mode=mode), transaction.atomic():
                    matrix, render = self._ready(real=True)
                    leaf_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
                    leaf = certificate('Synthetic ' + mode, leaf_key, root, root_key)
                    profile = self._assign(matrix, mode=mode,
                                           cert=fingerprint(leaf.public_bytes(serialization.Encoding.DER)))
                    work = directory / mode
                    work.mkdir(mode=0o700)
                    config, endpoint = work / 'config.json', work / 'service.sock'
                    key_file, cert_file = work / 'key.pem', work / 'cert.pem'
                    key_file.touch(mode=0o600)
                    key_file.write_bytes(leaf_key.private_bytes(
                        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
                    ))
                    cert_file.write_bytes(leaf.public_bytes(serialization.Encoding.PEM))
                    config.touch(mode=0o600)
                    config.write_text(json.dumps({
                        'realm': 'TEST', 'allowed_uids': [os.geteuid()], 'credentials': {profile.signer_key_ref: {
                            'realm': 'TEST', 'owner_scope': profile.owner_scope, 'mode': mode, 'profile_version': 1,
                            'policy_sha256': policy_digest(trusted), 'cert_fingerprint': profile.cert_fingerprint,
                            'key_file': str(key_file), 'cert_file': str(cert_file),
                        }},
                    }), encoding='utf-8')
                    service = Path(__file__).with_name('signing_service.py')
                    process = subprocess.Popen(
                        [PDF_ENV, str(service), '--config', str(config), '--socket', str(endpoint)],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    )
                    try:
                        for _ in range(100):
                            if endpoint.is_socket() or process.poll() is not None:
                                break
                            time.sleep(0.02)
                        self.assertIsNone(process.poll())
                        self.assertTrue(endpoint.is_socket())
                        with override_settings(EXAM_ARCHIVE_SIGNER_SOCKET=str(endpoint),
                                               EXAM_ARCHIVE_SIGNER_UID=os.geteuid(),
                                               EXAM_ARCHIVE_VERIFIER_PYTHON=PDF_ENV,
                                               EXAM_ARCHIVE_TEST_SIGNING_POLICIES={POLICY_VERSION: trusted}):
                            with self.assertRaisesMessage(SigningError, 'SIGNER_UNAVAILABLE'):
                                sign_pdf({}, b'')
                            with override_settings(EXAM_ARCHIVE_TEST_SIGNING_ALLOW_SAME_UID=True):
                                sign_ready_render(render.pk)
                            artifact = ExamArtifact.objects.get(render_attempt=render)
                            self.assertEqual(artifact.state, 'TEST_VERIFIED', artifact.failure_code)
                            self.assertEqual(verify_artifact(artifact).event_type, 'PDF_TEST_VERIFIED')
                            signed = bytes(artifact.evidence.signed_pdf_bytes)
                            self.assertTrue(signed.startswith(bytes(render.unsigned_pdf_bytes)))
                            self.assertEqual(artifact.evidence.validation_report['signing_mode'], mode)
                            signed_file = work / 'signed.pdf'
                            signed_file.write_bytes(signed)
                            independent = subprocess.check_output(['pdfsig', '-nocert', str(signed_file)]).decode()
                            self.assertIn('Signature is Valid', independent)
                            self.assertIn('Total document signed', independent)
                            request = _request(artifact)
                            unsigned = bytes(render.unsigned_pdf_bytes)
                            pixel_args = ['pdftoppm', '-f', '1', '-l', '1', '-singlefile', '-png', '-r', '60', '-']
                            self.assertEqual(subprocess.check_output(pixel_args, input=unsigned),
                                             subprocess.check_output(pixel_args, input=signed))
                            for candidate in (unsigned, signed + b'unsigned trailing bytes', signed.replace(
                                b'%PDF-1.7', b'%PDF-1.6', 1,
                            )):
                                result = verify_pdf(request, unsigned, candidate, trusted)
                                self.assertEqual(result['outcome'], 'REJECTED')
                            wrong_leaf = dict(request, cert_fingerprint='0' * 64)
                            self.assertEqual(verify_pdf(wrong_leaf, unsigned, signed, trusted)['error'],
                                             'CERTIFICATE_MISMATCH')
                            wrong_root = dict(request, policy_sha256=policy_digest(untrusted))
                            self.assertEqual(verify_pdf(wrong_root, unsigned, signed, untrusted)['error'],
                                             'CHAIN_UNTRUSTED')
                            with override_settings(EXAM_ARCHIVE_TEST_SIGNING_ALLOW_SAME_UID=True,
                                                   EXAM_ARCHIVE_PDF_PYTHON=PDF_ENV):
                                alternate, _ = render_pdf('<html><body>Other synthetic document</body></html>')
                                other_signature = sign_pdf(dict(request, unsigned_sha256=fingerprint(alternate)),
                                                           alternate)
                            self.assertEqual(verify_pdf(request, unsigned, other_signature, trusted)['error'],
                                             'SIGNED_INPUT_MISMATCH')
                            ExamArtifactEvidence.objects.filter(artifact=artifact).update(
                                signed_pdf_bytes=signed + b'x',
                            )
                            with self.assertLogs('examintegrity.audit_delivery', level='CRITICAL'):
                                self.assertFalse(_verify_rows(ExamArtifact.objects.filter(pk=artifact.pk),
                                                              verify_artifact, 'artifact',
                                                              lambda row: row.bundle.contest_id))
                            self.assertTrue(ExamIntegrityIncident.objects.filter(
                                target_id=str(artifact.pk), code='SIGNED_EVIDENCE_MISMATCH',
                            ).exists())
                    finally:
                        process.terminate()
                        process.wait(timeout=10)
                    transaction.set_rollback(True)
