import hashlib
from uuid import uuid4

from django.db import transaction
from django.utils import timezone

from examintegrity.bundles import require_candidate_confirmation_window
from examintegrity.candidate_review import frozen_review_manifest, review_sources
from examintegrity.confirmation_auth import ArchiveAuthError, CANDIDATE_CONSENT_VERSION, require_confirmation_session, \
    verify_confirmation_challenge
from examintegrity.models import ContestExamSettings, ExamCandidateConfirmation, ExamCandidateInk, \
    ExamConfirmationReplay, ExamPdfRenderJob, ExamSelectionBundle
from examintegrity.pdf_preview import preview_audit_fields, require_pdf_preview
from examintegrity.policy import ArchiveAction, can_access
from examintegrity.selection_audit import canonical_json, digest_json, record_selection_event
from examintegrity.selection_mutations import lock_selection_scope
from examintegrity.signature_ink import render_signature


def confirmation_receipt(confirmation):
    return {
        'confirmation_id': str(confirmation.pk),
        'bundle_id': str(confirmation.bundle_id),
        'status': 'CONFIRMED_PENDING_PDF',
    }


def lock_confirmation_bundle(actor, config, bundle):
    config, enrollment = lock_selection_scope(actor, config, bundle.enrollment)
    config = ContestExamSettings.objects.select_for_update().filter(pk=config.pk, enabled=True).first()
    bundle = ExamSelectionBundle.objects.select_for_update().filter(
        pk=bundle.pk, enrollment=enrollment, contest_id=enrollment.contest_id,
    ).first()
    if config is None or bundle is None:
        raise ArchiveAuthError('NOT_FOUND')
    return config, enrollment, bundle


def confirmation_replay(actor, bundle, key, payload):
    scope = {
        'actor': actor, 'contest_id': bundle.contest_id, 'key_digest': hashlib.sha256(key.encode('ascii')).hexdigest(),
    }
    fingerprint = digest_json({'bundle': str(bundle.pk), 'request': payload})
    replay = ExamConfirmationReplay.objects.select_related('confirmation').filter(**scope).first()
    if replay is not None and replay.fingerprint != fingerprint:
        raise ArchiveAuthError('IDEMPOTENCY_CONFLICT')
    return dict(scope, fingerprint=fingerprint), replay.confirmation if replay else None


def unused_nonce_digest(nonce):
    digest = hashlib.sha256(nonce.encode('ascii')).hexdigest()
    if ExamConfirmationReplay.objects.filter(challenge_nonce_digest=digest).exists():
        raise ArchiveAuthError('CONFIRMATION_CHALLENGE_INVALID')
    return digest


@transaction.atomic
def confirm_candidate(request, config, bundle, *, key, payload, normalized_strokes):
    actor = request.user
    config, enrollment, bundle = lock_confirmation_bundle(actor, config, bundle)
    if enrollment.profile.user_id != actor.pk or not can_access(
        actor, ArchiveAction.OWN_REVIEW, contest=config.contest, enrollment=enrollment,
    ):
        raise ArchiveAuthError('NOT_FOUND')
    session_proof = require_confirmation_session(request)
    replay_fields, previous = confirmation_replay(actor, bundle, key, payload)
    if previous is not None:
        return confirmation_receipt(previous)

    require_candidate_confirmation_window(actor, config, enrollment)
    if ExamSelectionBundle.objects.filter(supersedes_bundle=bundle).exists():
        raise ArchiveAuthError('BUNDLE_SUPERSEDED')
    if bundle.status == ExamSelectionBundle.BundleStatus.CONFIRMED:
        raise ArchiveAuthError('CONFIRMATION_ALREADY_RECORDED')
    if payload['selection_digest'] != bundle.selection_digest:
        raise ArchiveAuthError('CONFIRMATION_CHALLENGE_INVALID')
    proof = require_pdf_preview(request, bundle)
    nonce = verify_confirmation_challenge(
        request, ArchiveAction.OWN_CONFIRM, bundle, payload['challenge_token'], pdf_context=proof.get('context_sha256'),
    )
    nonce_digest = unused_nonce_digest(nonce)
    review_sources(bundle, frozen_review_manifest(bundle))

    confirmation_id = uuid4()
    png = render_signature(normalized_strokes)
    strokes = canonical_json(normalized_strokes)
    png_digest = hashlib.sha256(png).hexdigest()
    confirmation = ExamCandidateConfirmation.objects.create(
        pk=confirmation_id, bundle=bundle, selection_digest=bundle.selection_digest, candidate_user=actor,
        method=ExamCandidateConfirmation.ConfirmationMethod.CANDIDATE,
        signature_ref=f'db:exam-candidate-ink:{confirmation_id}', signature_sha256=png_digest,
        consent_version=CANDIDATE_CONSENT_VERSION, confirmed_at=timezone.now(),
        auth_proof_hash=digest_json({'session': session_proof, 'challenge_nonce_digest': nonce_digest}),
    )
    ExamCandidateInk.objects.create(confirmation=confirmation, png_bytes=png, strokes_bytes=strokes)
    ExamConfirmationReplay.objects.create(
        **replay_fields, confirmation=confirmation, challenge_nonce_digest=nonce_digest,
    )
    bundle.status = ExamSelectionBundle.BundleStatus.CONFIRMED
    bundle.save(update_fields=['status'])
    # The transactional outbox records the committed confirmation for the PDF pipeline.
    event = record_selection_event(
        contest_id=bundle.contest_id, room_id=enrollment.room_id, actor_id=actor.pk,
        aggregate_type='bundle', aggregate_id=str(bundle.pk), event_type='CONFIRM_CANDIDATE',
        details={'confirmation_id': str(confirmation.pk), 'selection_digest': bundle.selection_digest,
                 'signature_sha256': png_digest, 'strokes_sha256': hashlib.sha256(strokes).hexdigest(),
                 'consent_text_version': CANDIDATE_CONSENT_VERSION, 'template_version': bundle.template_version,
                 **preview_audit_fields(proof)},
    )
    ExamPdfRenderJob.objects.create(event=event, confirmation=confirmation)
    return confirmation_receipt(confirmation)
