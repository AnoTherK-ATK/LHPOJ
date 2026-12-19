"""Validate a test archive signature without loading private keys."""

import base64
import io
import logging
import resource
import sys
from datetime import datetime, timezone
from importlib.metadata import version

from asn1crypto import x509
from pyhanko.pdf_utils.reader import PdfFileReader
from pyhanko.sign.diff_analysis import DEFAULT_DIFF_POLICY, DiffResult, ModificationLevel
from pyhanko.sign.validation import SignatureCoverageLevel, validate_pdf_signature
from pyhanko_certvalidator import ValidationContext
from signing_contract import FIELD_NAME, MAX_SIGNED_BYTES, PYHANKO_VERSION, SigningError, TEST_REALM, fingerprint, \
    signing_envelope, validate_policy
from signing_pdf import prepare_pdf
from signing_protocol import read_frame, write_frame


def validate(request, unsigned, signed, policy, *, validation_utc=None):
    signing_envelope(request, unsigned)
    if validate_policy(policy) != request['policy_sha256']:
        raise SigningError('TRUST_POLICY_MISMATCH')
    prepared = prepare_pdf(unsigned)
    if len(signed) <= len(prepared) or len(signed) > MAX_SIGNED_BYTES or not signed.startswith(prepared):
        raise SigningError('SIGNED_INPUT_MISMATCH')
    original = PdfFileReader(io.BytesIO(prepared), strict=True)
    reader = PdfFileReader(io.BytesIO(signed), strict=True)
    if original.embedded_signatures or reader.total_revisions != original.total_revisions + 1:
        raise SigningError('UNEXPECTED_REVISION')
    if len(reader.embedded_signatures) != 1:
        raise SigningError('UNEXPECTED_SIGNATURE')
    signature = reader.embedded_signatures[0]
    if signature.field_name != FIELD_NAME or signature.sig_object.get('/SubFilter') != '/ETSI.CAdES.detached':
        raise SigningError('UNEXPECTED_SIGNATURE')
    if fingerprint(signature.signer_cert.dump()) != request['cert_fingerprint']:
        raise SigningError('CERTIFICATE_MISMATCH')

    # Review the update from the pinned unsigned revision, not merely changes after signing.
    delta = DEFAULT_DIFF_POLICY.review_file(reader, original.total_revisions - 1)
    if (not isinstance(delta, DiffResult) or delta.modification_level > ModificationLevel.FORM_FILLING or
            not delta.changed_form_fields <= {FIELD_NAME}):
        raise SigningError('SIGNED_CONTENT_CHANGED')
    now = datetime.now(timezone.utc)
    if validation_utc is not None:
        moment = datetime.fromisoformat(validation_utc)
        if moment.utcoffset() is None or moment > now:
            raise SigningError('CERTIFICATE_TIME')
        now = moment
    dates = signature.signer_cert['tbs_certificate']['validity']
    if not dates['not_before'].native <= now < dates['not_after'].native:
        raise SigningError('CERTIFICATE_TIME')
    roots = [x509.Certificate.load(base64.b64decode(root, validate=True), strict=True) for root in policy['roots_der']]
    context = ValidationContext(trust_roots=roots, moment=now, allow_fetching=False)
    status = validate_pdf_signature(signature, signer_validation_context=context, diff_policy=DEFAULT_DIFF_POLICY)
    if not status.intact or not status.valid or status.md_algorithm != 'sha256':
        raise SigningError('CMS_INVALID')
    if status.coverage != SignatureCoverageLevel.ENTIRE_FILE:
        raise SigningError('BYTE_RANGE_INVALID')
    if not status.trusted:
        raise SigningError('CHAIN_UNTRUSTED')
    return {
        'outcome': 'TEST_VERIFIED', 'realm': TEST_REALM, 'operation': request['operation'],
        'validation_utc': now.isoformat(), 'coverage': 'ENTIRE_FILE', 'signature': 'PAdES-B-B/SHA256',
        'signed_sha256': fingerprint(signed), 'unsigned_sha256': request['unsigned_sha256'],
        'prepared_sha256': fingerprint(prepared),
        'cert_fingerprint': request['cert_fingerprint'], 'policy_sha256': request['policy_sha256'],
        'policy_version': policy['version'], 'root_fingerprints': [fingerprint(root.dump()) for root in roots],
        'time_evidence': 'VERIFIER_CLOCK_FOR_TEST_ONLY', 'revocation': 'NOT_REQUIRED_BY_TEST_POLICY',
        'timestamp': 'NOT_REQUIRED_BY_TEST_POLICY', 'verifier': 'pyHanko ' + PYHANKO_VERSION,
    }


def main():
    logging.disable(logging.CRITICAL)
    resource.setrlimit(resource.RLIMIT_AS, (640 * 1024 * 1024,) * 2)
    resource.setrlimit(resource.RLIMIT_CPU, (12, 15))
    try:
        if version('pyHanko') != PYHANKO_VERSION:
            raise SigningError('VERIFIER_UNAVAILABLE')
        frame, unsigned = read_frame(sys.stdin.buffer)
        extra, signed = read_frame(sys.stdin.buffer)
        if extra or sys.stdin.buffer.read(1):
            raise SigningError('VERIFIER_PROTOCOL')
        report = validate(frame['request'], unsigned, signed, frame['policy'],
                          validation_utc=frame.get('validation_utc'))
    except SigningError as error:
        report = {'outcome': 'REJECTED', 'error': error.code}
    except Exception:
        report = {'outcome': 'REJECTED', 'error': 'PDF_INVALID'}
    write_frame(sys.stdout.buffer, report, b'')


if __name__ == '__main__':
    main()
