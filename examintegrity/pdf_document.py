from pathlib import Path
from unicodedata import east_asian_width

from django.template import TemplateDoesNotExist
from django.template.loader import get_template
from django_jinja.backend import Jinja2

from examintegrity.bundle_manifest import CANONICAL_VERSION, utc_stamp
from examintegrity.candidate_review import checked_manifest, review_sources
from examintegrity.confirmation_auth import ASSISTED_CONSENT_VERSION, CANDIDATE_CONSENT_VERSION
from examintegrity.models import ExamAssistanceRequest, ExamAssistanceWitness, ExamCandidateInk, ExamSelectionBundle
from examintegrity.pdf_profiles import FONT_SHA256, INK_URL, MAX_INK_BYTES, MAX_LINE_COLUMNS, MAX_SOURCE_BYTES, \
    MAX_SOURCE_LINES, PdfRenderError, RENDERER_VERSION, TEMPLATE_SHA256, hash_bytes
from examintegrity.selection_audit import digest_json

CONSENT_TEXTS = {
    CANDIDATE_CONSENT_VERSION: (
        'Tôi xác nhận đã kiểm tra mã nguồn và đồng ý ký xác nhận các bài nộp được liệt kê trong hồ sơ này.'
    ),
    ASSISTED_CONSENT_VERSION: 'Xác nhận có giám thị và người làm chứng.',
}
TEMPLATE_ASSETS = ('archive.html', 'archive.css.txt', 'sources.html', 'missing.html')


def pdf_template(version):
    if version not in TEMPLATE_SHA256:
        raise PdfRenderError('TEMPLATE_UNSUPPORTED')
    try:
        templates = [get_template(f'examintegrity/pdf/{version}/{name}') for name in TEMPLATE_ASSETS]
        if any(not isinstance(item.backend, Jinja2) for item in templates):
            raise PdfRenderError('TEMPLATE_UNSUPPORTED')
        fingerprints = [
            hash_bytes(Path(item.origin.name).read_bytes().replace(b'\r\n', b'\n')) for item in templates
        ]
    except (OSError, TemplateDoesNotExist) as error:
        raise PdfRenderError('TEMPLATE_UNAVAILABLE') from error
    fingerprint = digest_json({'files': fingerprints, 'fonts': FONT_SHA256, 'renderer': RENDERER_VERSION})
    if fingerprint != TEMPLATE_SHA256[version]:
        raise PdfRenderError('TEMPLATE_MISMATCH')
    return templates[0], fingerprint


def _display_lines(source):
    # Display has one newline convention. Hashes continue to refer to the accepted bytes.
    lines = source.replace('\r\n', '\n').replace('\r', '\n').split('\n')
    if len(lines) > MAX_SOURCE_LINES:
        raise PdfRenderError('SOURCE_LIMIT')
    for line in lines:
        expanded = line.expandtabs(4)
        if sum(2 if east_asian_width(char) in ('W', 'F') else 1 for char in expanded) > MAX_LINE_COLUMNS:
            raise PdfRenderError('SOURCE_LIMIT')
    return lines


def source_document(bundle, *, confirmed=False):
    states = ExamSelectionBundle.BundleStatus
    manifest = checked_manifest(bundle, states.CONFIRMED if confirmed else states.FROZEN)
    if bundle.canonicalizer_version != CANONICAL_VERSION:
        raise PdfRenderError('MANIFEST_UNSUPPORTED')
    pin = manifest.get('display', {}).get('template_sha256')
    if pin and pin != TEMPLATE_SHA256.get(bundle.template_version):
        raise PdfRenderError('TEMPLATE_MISMATCH')
    if sum(row['source_byte_length'] for row in manifest['problems'] if row['status'] == 'INCLUDED') > MAX_SOURCE_BYTES:
        raise PdfRenderError('SOURCE_LIMIT')
    sources = review_sources(bundle, manifest)
    problems = []
    for row in manifest['problems']:
        problem = dict(row)
        if row['status'] == 'INCLUDED':
            problem['lines'] = _display_lines(sources[row['ordinal']])
        problems.append(problem)
    display = manifest.get('display', {})
    document = {
        'bundle_id': str(bundle.pk), 'bundle_version': bundle.bundle_version,
        'template_version': bundle.template_version,
        'contest_id': manifest['contest_id'], 'contest_name': display.get('contest_name') or manifest['contest_key'],
        'organizer': display.get('organizer', ''), 'identity': manifest['identity_value'],
        'exam_number': manifest['exam_number'], 'room_code': manifest['room_code'], 'mode': bundle.mode,
        'selection_digest': bundle.selection_digest, 'short_id': str(bundle.pk)[:8],
        'short_digest': bundle.selection_digest[:12],
    }
    return document, problems


def _assisted_evidence(confirmation, event):
    witness = ExamAssistanceWitness.objects.select_related('assistance__proctor_event', 'event').filter(
        event_id=confirmation.witness_event_id, witness_id=confirmation.witness_id,
        assistance__bundle_id=confirmation.bundle_id, assistance__proctor_id=confirmation.proctor_id,
        assistance__selection_digest=confirmation.selection_digest,
    ).first()
    if witness is None:
        raise PdfRenderError('CONFIRMATION_MISMATCH')
    assistance = witness.assistance
    if (witness.witness_id == confirmation.proctor_id or witness.session_hash == assistance.proctor_session_hash or
            event.actor_id != confirmation.proctor_id or witness.event.actor_id != confirmation.witness_id or
            witness.event.event_type != 'WITNESS_ACK' or assistance.proctor_event.actor_id != confirmation.proctor_id or
            event.sanitized_details.get('assisted_request_id') != str(assistance.pk) or
            event.sanitized_details.get('witness_event_id') != str(witness.event_id) or
            event.sanitized_details.get('proctor_event_id') != str(assistance.proctor_event_id) or
            event.sanitized_details.get('method') != assistance.method or
            assistance.signature_sha256 != confirmation.signature_sha256):
        raise PdfRenderError('CONFIRMATION_MISMATCH')
    return assistance


def confirmation_document(confirmation, event):
    bundle = confirmation.bundle
    expected = {
        'confirmation_id': str(confirmation.pk), 'selection_digest': confirmation.selection_digest,
        'consent_text_version': confirmation.consent_version, 'template_version': bundle.template_version,
    }
    if (event.aggregate_type != 'bundle' or event.aggregate_id != str(bundle.pk) or
            event.contest_id != bundle.contest_id or event.room_id != bundle.enrollment.room_id or
            confirmation.selection_digest != bundle.selection_digest or
            confirmation.candidate_user_id != bundle.enrollment.profile.user_id or
            any(event.sanitized_details.get(key) != value for key, value in expected.items())):
        raise PdfRenderError('CONFIRMATION_MISMATCH')
    assisted = confirmation.method == 'ASSISTED'
    expected_event = 'CONFIRM_ASSISTED' if assisted else 'CONFIRM_CANDIDATE'
    expected_consent = ASSISTED_CONSENT_VERSION if assisted else CANDIDATE_CONSENT_VERSION
    if event.event_type != expected_event or confirmation.consent_version != expected_consent:
        raise PdfRenderError('CONFIRMATION_MISMATCH')
    evidence = {
        'confirmed_at': utc_stamp(confirmation.confirmed_at), 'consent_version': confirmation.consent_version,
        'consent_text': CONSENT_TEXTS[confirmation.consent_version], 'method': confirmation.method,
    }
    strokes_hash = event.sanitized_details.get('strokes_sha256')
    if assisted:
        assistance = _assisted_evidence(confirmation, event)
        evidence.update(assistance_method=assistance.method, reason=assistance.reason,
                        proctor_id=confirmation.proctor_id, witness_id=confirmation.witness_id)
        strokes_hash = assistance.proctor_event.sanitized_details.get('strokes_sha256')
    elif event.actor_id != confirmation.candidate_user_id or confirmation.method != 'CANDIDATE':
        raise PdfRenderError('CONFIRMATION_MISMATCH')

    ink = ExamCandidateInk.objects.filter(confirmation=confirmation).first()
    if evidence.get('assistance_method') == ExamAssistanceRequest.Method.CANDIDATE_UNABLE_TO_SIGN:
        if ink is not None or confirmation.signature_ref or confirmation.signature_sha256:
            raise PdfRenderError('INK_MISMATCH')
        return evidence, b''
    if (ink is None or confirmation.signature_ref != f'db:exam-candidate-ink:{confirmation.pk}' or
            len(ink.png_bytes) > MAX_INK_BYTES or not bytes(ink.png_bytes).startswith(b'\x89PNG\r\n\x1a\n') or
            hash_bytes(ink.png_bytes) != confirmation.signature_sha256 or
            confirmation.signature_sha256 != event.sanitized_details.get('signature_sha256') or
            hash_bytes(ink.strokes_bytes) != strokes_hash):
        raise PdfRenderError('INK_MISMATCH')
    evidence['ink_url'] = INK_URL
    return evidence, bytes(ink.png_bytes)


def pdf_html(bundle, *, confirmation=None, event=None):
    template, template_hash = pdf_template(bundle.template_version)
    document, problems = source_document(bundle, confirmed=confirmation is not None)
    context_hash = source_context_hash(document, problems, template_hash)
    evidence, ink = confirmation_document(confirmation, event) if confirmation is not None else (None, b'')
    html = template.render({'document': dict(document, preview=confirmation is None), 'problems': problems,
                            'confirmation': evidence})
    return html, ink, template_hash, context_hash


def source_context_hash(document, problems, template_hash):
    return digest_json({'document': document, 'problems': problems, 'template_sha256': template_hash})
