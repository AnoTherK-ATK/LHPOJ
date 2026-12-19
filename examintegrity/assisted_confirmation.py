import hashlib
from uuid import uuid4

from django.db import transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare

from examintegrity.bundle_manifest import CANONICAL_VERSION
from examintegrity.bundles import freeze_bundle, require_candidate_confirmation_window
from examintegrity.candidate_confirmation import confirmation_receipt, confirmation_replay, lock_confirmation_bundle, \
    unused_nonce_digest
from examintegrity.candidate_review import frozen_review_manifest, review_sources
from examintegrity.confirmation_auth import ASSISTED_CONSENT_VERSION, ArchiveAuthError, issue_confirmation_challenge, \
    require_confirmation_session, require_independent_witness, verify_confirmation_challenge
from examintegrity.models import ExamAssistanceRequest, ExamAssistanceWitness, ExamCandidateConfirmation, \
    ExamCandidateInk, ExamConfirmationReplay, ExamPdfRenderJob, ExamSelectionBundle
from examintegrity.pdf_preview import preview_audit_fields, require_pdf_preview
from examintegrity.policy import ArchiveAction
from examintegrity.selection_audit import canonical_json, digest_json, record_selection_event
from examintegrity.signature_ink import render_signature


def assisted_bundle(contest_key, bundle_id):
    bundle = ExamSelectionBundle.objects.select_related(
        'contest__exam_settings', 'enrollment__profile', 'enrollment__room', 'enrollment__participation',
    ).filter(pk=bundle_id, contest__key=contest_key, contest__exam_settings__enabled=True,
             canonicalizer_version=CANONICAL_VERSION).first()
    if bundle is None:
        raise ArchiveAuthError('NOT_FOUND')
    return bundle.contest.exam_settings, bundle


def assisted_request(contest_key, request_id):
    assistance = ExamAssistanceRequest.objects.select_related(
        'bundle__contest__exam_settings', 'bundle__enrollment__profile',
        'bundle__enrollment__room', 'bundle__enrollment__participation', 'proctor', 'proctor_event',
    ).defer('png_bytes', 'strokes_bytes').filter(
        pk=request_id, bundle__contest__key=contest_key, bundle__contest__exam_settings__enabled=True,
        bundle__canonicalizer_version=CANONICAL_VERSION,
    ).first()
    if assistance is None:
        raise ArchiveAuthError('NOT_FOUND')
    return assistance.bundle.contest.exam_settings, assistance


def _validate_frozen_assistance(bundle, digest):
    if bundle.status == ExamSelectionBundle.BundleStatus.CONFIRMED:
        raise ArchiveAuthError('CONFIRMATION_ALREADY_RECORDED')
    if ExamSelectionBundle.objects.filter(supersedes_bundle=bundle).exists():
        raise ArchiveAuthError('BUNDLE_SUPERSEDED')
    if digest != bundle.selection_digest:
        raise ArchiveAuthError('CONFIRMATION_CHALLENGE_INVALID')
    return frozen_review_manifest(bundle)


@transaction.atomic
def prepare_assisted_bundle(request, config, bundle):
    require_confirmation_session(request)
    config, enrollment, bundle = lock_confirmation_bundle(request.user, config, bundle)
    require_candidate_confirmation_window(request.user, config, enrollment, action=ArchiveAction.ASSIST_INITIATE)
    bundle = freeze_bundle(
        request.user, config, enrollment, bundle.pk, confirmation_action=ArchiveAction.ASSIST_INITIATE,
    )
    manifest = _validate_frozen_assistance(bundle, bundle.selection_digest)
    review_sources(bundle, manifest)
    return bundle


@transaction.atomic
def request_assistance(request, config, bundle, *, method, reason, presence, digest, strokes):
    session_hash = require_confirmation_session(request)
    require_candidate_confirmation_window(
        request.user, config, bundle.enrollment, action=ArchiveAction.ASSIST_INITIATE,
    )
    if strokes is not None and (bundle.status != ExamSelectionBundle.BundleStatus.FROZEN or digest is None):
        raise ArchiveAuthError('CONFIRMATION_CHALLENGE_INVALID')
    bundle = prepare_assisted_bundle(request, config, bundle)
    if digest is not None and bundle.selection_digest != digest:
        raise ArchiveAuthError('CONFIRMATION_CHALLENGE_INVALID')
    fingerprint = digest_json({'method': method, 'reason': reason, 'presence': presence, 'strokes': strokes})
    prior = ExamAssistanceRequest.objects.filter(
        bundle=bundle, proctor=request.user, fingerprint=fingerprint,
    ).defer('png_bytes', 'strokes_bytes').first()
    if prior is not None:
        return prior
    assistance_id = uuid4()
    png = render_signature(strokes) if strokes is not None else None
    stroke_bytes = canonical_json(strokes) if strokes is not None else None
    signature_digest = hashlib.sha256(png).hexdigest() if png is not None else ''
    stroke_digest = hashlib.sha256(stroke_bytes).hexdigest() if stroke_bytes is not None else ''
    event = record_selection_event(
        contest_id=bundle.contest_id, room_id=bundle.enrollment.room_id, actor_id=request.user.pk,
        aggregate_type='bundle', aggregate_id=str(bundle.pk), event_type='CONFIRM_ASSIST_REQUESTED',
        details={'assisted_request_id': str(assistance_id), 'method': method,
                 'selection_digest': bundle.selection_digest, 'template_version': bundle.template_version,
                 'evidence_digest': fingerprint, 'signature_sha256': signature_digest, 'strokes_sha256': stroke_digest},
    )
    return ExamAssistanceRequest.objects.create(
        pk=assistance_id, bundle=bundle, proctor=request.user, proctor_event=event, proctor_session_hash=session_hash,
        selection_digest=bundle.selection_digest, method=method, reason=reason, candidate_presence_description=presence,
        fingerprint=fingerprint, png_bytes=png, strokes_bytes=stroke_bytes,
        signature_sha256=signature_digest,
    )


@transaction.atomic
def acknowledge_assistance(request, config, assistance, *, note, digest=None):
    actor = request.user
    session_hash = require_independent_witness(
        request, initiator_id=assistance.proctor_id, initiator_session_fingerprint=assistance.proctor_session_hash,
    )
    config, enrollment, bundle = lock_confirmation_bundle(actor, config, assistance.bundle)
    require_confirmation_session(request)
    require_candidate_confirmation_window(actor, config, enrollment, action=ArchiveAction.ASSIST_WITNESS)
    require_candidate_confirmation_window(assistance.proctor, config, enrollment, action=ArchiveAction.ASSIST_INITIATE)
    if digest is not None and digest != assistance.selection_digest:
        raise ArchiveAuthError('CONFIRMATION_CHALLENGE_INVALID')
    ack = ExamAssistanceWitness.objects.filter(assistance=assistance).first()
    if ack is not None:
        if ack.witness_id != actor.pk or ack.note != note:
            raise ArchiveAuthError('ASSISTED_WITNESS_RECORDED')
        return ack
    _validate_frozen_assistance(bundle, assistance.selection_digest)
    event = record_selection_event(
        contest_id=bundle.contest_id, room_id=enrollment.room_id, actor_id=actor.pk,
        aggregate_type='bundle', aggregate_id=str(bundle.pk), event_type='WITNESS_ACK',
        details={'assisted_request_id': str(assistance.pk), 'proctor_id': assistance.proctor_id,
                 'proctor_event_id': str(assistance.proctor_event_id), 'method': assistance.method,
                 'selection_digest': assistance.selection_digest, 'note_digest': digest_json(note)},
    )
    return ExamAssistanceWitness.objects.create(
        assistance=assistance, event=event, witness=actor, session_hash=session_hash, note=note,
    )


def _witness_proof(request, config, bundle, assistance, session_hash):
    require_candidate_confirmation_window(
        request.user, config, bundle.enrollment, action=ArchiveAction.ASSIST_INITIATE,
    )
    ack = ExamAssistanceWitness.objects.select_related('witness').filter(assistance=assistance).first()
    if ack is None:
        raise ArchiveAuthError('ASSISTED_WITNESS_PENDING')
    if (ack.witness_id == request.user.pk or constant_time_compare(session_hash, ack.session_hash) or
            constant_time_compare(assistance.proctor_session_hash, ack.session_hash)):
        raise ArchiveAuthError('ARCHIVE_PERMISSION_DENIED')
    require_candidate_confirmation_window(ack.witness, config, bundle.enrollment, action=ArchiveAction.ASSIST_WITNESS)
    return ack


@transaction.atomic
def issue_assisted_challenge(request, config, assistance):
    session_hash = require_confirmation_session(request)
    if request.user.pk != assistance.proctor_id:
        raise ArchiveAuthError('ARCHIVE_PERMISSION_DENIED')
    config, _, bundle = lock_confirmation_bundle(request.user, config, assistance.bundle)
    _validate_frozen_assistance(bundle, assistance.selection_digest)
    _witness_proof(request, config, bundle, assistance, session_hash)
    proof = require_pdf_preview(request, bundle)
    token = issue_confirmation_challenge(
        request, ArchiveAction.ASSIST_INITIATE, bundle, assisted_request_id=assistance.pk,
        pdf_context=proof.get('context_sha256'),
    )
    record_selection_event(
        contest_id=bundle.contest_id, room_id=bundle.enrollment.room_id, actor_id=request.user.pk,
        aggregate_type='bundle', aggregate_id=str(bundle.pk), event_type='CONFIRM_CHALLENGE_ISSUED',
        details={'assisted_request_id': str(assistance.pk), 'selection_digest': assistance.selection_digest,
                 'template_version': bundle.template_version, **preview_audit_fields(proof)},
    )
    return token


@transaction.atomic
def confirm_assisted(request, config, assistance, *, key, payload):
    actor = request.user
    session_hash = require_confirmation_session(request)
    if actor.pk != assistance.proctor_id:
        raise ArchiveAuthError('ARCHIVE_PERMISSION_DENIED')
    config, enrollment, bundle = lock_confirmation_bundle(actor, config, assistance.bundle)
    replay_fields, previous = confirmation_replay(actor, bundle, key, payload)
    if previous is not None:
        return confirmation_receipt(previous)
    manifest = _validate_frozen_assistance(bundle, payload['selection_digest'])
    if payload['selection_digest'] != assistance.selection_digest:
        raise ArchiveAuthError('CONFIRMATION_CHALLENGE_INVALID')
    proof = require_pdf_preview(request, bundle)
    ack = _witness_proof(request, config, bundle, assistance, session_hash)
    nonce = verify_confirmation_challenge(
        request, ArchiveAction.ASSIST_INITIATE, bundle, payload['challenge_token'], assisted_request_id=assistance.pk,
        pdf_context=proof.get('context_sha256'),
    )
    nonce_digest = unused_nonce_digest(nonce)
    review_sources(bundle, manifest)

    confirmation_id = uuid4()
    ink = {}
    if assistance.method == ExamAssistanceRequest.Method.CANDIDATE_SIGNS_ON_PROCTOR_DEVICE:
        png, stroke_bytes = assistance.png_bytes, assistance.strokes_bytes
        if (png is None or stroke_bytes is None or hashlib.sha256(png).hexdigest() != assistance.signature_sha256 or
                hashlib.sha256(stroke_bytes).hexdigest() !=
                assistance.proctor_event.sanitized_details.get('strokes_sha256')):
            raise ArchiveAuthError('INVALID_SELECTION')
        ink = {
            'signature_ref': f'db:exam-candidate-ink:{confirmation_id}',
            'signature_sha256': assistance.signature_sha256,
        }
    confirmation = ExamCandidateConfirmation.objects.create(
        pk=confirmation_id, bundle=bundle, selection_digest=bundle.selection_digest,
        method=ExamCandidateConfirmation.ConfirmationMethod.ASSISTED, candidate_user_id=enrollment.profile.user_id,
        proctor=actor, witness=ack.witness, witness_event_id=ack.event_id,
        consent_version=ASSISTED_CONSENT_VERSION, confirmed_at=timezone.now(),
        auth_proof_hash=digest_json({'session': session_hash, 'witness_event': str(ack.event_id),
                                     'challenge_nonce_digest': nonce_digest}), **ink,
    )
    if ink:
        ExamCandidateInk.objects.create(
            confirmation=confirmation, png_bytes=assistance.png_bytes, strokes_bytes=assistance.strokes_bytes,
        )
    ExamConfirmationReplay.objects.create(
        **replay_fields, confirmation=confirmation, challenge_nonce_digest=nonce_digest,
    )
    bundle.status = ExamSelectionBundle.BundleStatus.CONFIRMED
    bundle.save(update_fields=['status'])
    event = record_selection_event(
        contest_id=bundle.contest_id, room_id=enrollment.room_id, actor_id=actor.pk,
        aggregate_type='bundle', aggregate_id=str(bundle.pk), event_type='CONFIRM_ASSISTED',
        details={'confirmation_id': str(confirmation.pk), 'assisted_request_id': str(assistance.pk),
                 'proctor_event_id': str(assistance.proctor_event_id), 'witness_event_id': str(ack.event_id),
                 'method': assistance.method, 'selection_digest': bundle.selection_digest,
                 'consent_text_version': ASSISTED_CONSENT_VERSION, 'template_version': bundle.template_version,
                 'signature_sha256': assistance.signature_sha256, **preview_audit_fields(proof)},
    )
    ExamPdfRenderJob.objects.create(event=event, confirmation=confirmation)
    return confirmation_receipt(confirmation)
