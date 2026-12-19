from django.conf import settings
from django.utils.module_loading import import_string

from examintegrity.confirmation_auth import ArchiveAuthError
from examintegrity.print_artifacts import State, _production_evidence
from examintegrity.signing_contract import MAX_SIGNED_BYTES, MAX_UNSIGNED_BYTES, fingerprint


def get_production_verifier():
    path = getattr(settings, 'EXAM_ARCHIVE_PRODUCTION_VERIFIER', '')
    if isinstance(path, str) and path:
        try:
            verifier = import_string(path)
        except ImportError:
            return None
        if callable(verifier):
            return verifier
    return None


def verify_print_artifact(artifact):
    """Revalidate the exact signed and unsigned PDFs under the approved production policy."""
    verifier = get_production_verifier()
    if verifier is None or artifact.state != State.VERIFIED or not _production_evidence(artifact):
        raise ArchiveAuthError('SIGNING_NOT_VERIFIED')

    render, evidence = artifact.render_attempt, artifact.evidence
    unsigned = bytes(render.unsigned_pdf_bytes or b'')
    signed = bytes(evidence.signed_pdf_bytes or b'')
    if (len(unsigned) > MAX_UNSIGNED_BYTES or not unsigned.startswith(b'%PDF-') or
            fingerprint(unsigned) != render.unsigned_pdf_sha256 or
            len(signed) > MAX_SIGNED_BYTES or not signed.startswith(b'%PDF-') or
            fingerprint(signed) != artifact.pdf_sha256):
        raise ArchiveAuthError('ARTIFACT_INTEGRITY_FAILED')

    expected = {
        'artifact_id': str(artifact.pk),
        'unsigned_sha256': render.unsigned_pdf_sha256,
        'signed_sha256': artifact.pdf_sha256,
        'cert_fingerprint': artifact.cert_fingerprint,
        'policy_sha256': artifact.trust_policy_sha256,
        'policy_version': artifact.signing_profile.trust_policy_version,
        'realm': 'PRODUCTION',
    }
    try:
        report = verifier(signed_bytes=signed, unsigned_bytes=unsigned, expected=dict(expected))
    except Exception:
        raise ArchiveAuthError('SIGNING_NOT_VERIFIED') from None

    required = dict(expected, outcome=State.VERIFIED, coverage='ENTIRE_FILE')
    if not isinstance(report, dict) or any(report.get(field) != value for field, value in required.items()):
        raise ArchiveAuthError('SIGNING_NOT_VERIFIED')
    return signed
