from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Case, CharField, Count, Exists, F, Func, Max, OuterRef, Q, Subquery, Value, When
from django.db.models.functions import Cast, Concat
from django.utils import timezone

from examintegrity.confirmation_auth import ArchiveAuthError
from examintegrity.models import ContestExamSettings, ExamArtifact, ExamArtifactEvidence, ExamAuditEvent, \
    ExamPdfRenderAttempt, ExamSelectionBundle
from examintegrity.pdf_document import pdf_html
from examintegrity.pdf_profiles import PdfRenderError
from examintegrity.selection_audit import digest_json, record_selection_event
from examintegrity.signing_adapter import sign_pdf, verify_pdf
from examintegrity.signing_contract import SigningError, TEST_REALM, fingerprint, is_digest, owner_scope, valid_ref, \
    validate_policy

State = ExamArtifact.ArtifactState
ACTIVE = (State.SIGNING, State.VERIFYING)
SIGNING_PHASES = (ContestExamSettings.ExamPhase.EXAM_CLOSED, ContestExamSettings.ExamPhase.CONFIRMATION_OPEN)
LEASE = timedelta(seconds=90)
RETRY_DELAY = timedelta(seconds=60)
MAX_ATTEMPTS = 3
RETRY_CODES = {'LEASE_EXPIRED', 'SIGNER_UNAVAILABLE', 'VERIFIER_UNAVAILABLE', 'PROFILE_UNAVAILABLE', 'PROFILE_CHANGED',
               'TRUST_POLICY_UNAVAILABLE'}
VERIFIER_REJECTIONS = {
    'BYTE_RANGE_INVALID', 'CERTIFICATE_MISMATCH', 'CERTIFICATE_TIME', 'CHAIN_UNTRUSTED', 'CMS_INVALID',
    'PDF_INVALID', 'SIGNED_CONTENT_CHANGED', 'SIGNED_INPUT_MISMATCH', 'TRUST_POLICY_MISMATCH',
    'TRUST_POLICY_UNAVAILABLE', 'TIMESTAMP_REQUIRED', 'REVOCATION_REQUIRED', 'INVALID_UNSIGNED_PDF',
    'UNEXPECTED_REVISION',
    'UNEXPECTED_SIGNATURE', 'VERIFIER_UNAVAILABLE',
}


def _policies():
    return getattr(settings, 'EXAM_ARCHIVE_TEST_SIGNING_POLICIES', {})


def _locked_config(contest_id):
    return ContestExamSettings.objects.select_for_update().filter(contest_id=contest_id).first()


def _profile(config, bundle, now):
    if config is None or not config.enabled or config.phase not in SIGNING_PHASES:
        raise SigningError('PROFILE_UNAVAILABLE')
    profile = config.signing_profile if config is not None else None
    if profile is None or not profile.usable_from <= now < profile.usable_until:
        raise SigningError('PROFILE_UNAVAILABLE')
    if (profile.owner_scope != owner_scope(profile.mode, bundle.contest_id) or
            not valid_ref(profile.signer_key_ref) or not is_digest(profile.cert_fingerprint)):
        raise SigningError('PROFILE_SCOPE')
    policy = _policies().get(profile.trust_policy_version)
    digest = validate_policy(policy, profile.trust_policy_version)
    return profile, policy, digest


def _current(bundle, confirmation):
    return (
        bundle.status == ExamSelectionBundle.BundleStatus.CONFIRMED and
        bundle.selection_digest == confirmation.selection_digest and
        not ExamSelectionBundle.objects.filter(supersedes_bundle=bundle).exists()
    )


def _audit(artifact, event, **details):
    record_selection_event(
        contest_id=artifact.bundle.contest_id, room_id=artifact.bundle.enrollment.room_id, actor_id=None,
        aggregate_type='artifact', aggregate_id=str(artifact.pk), event_type=event,
        details=dict(details, bundle_id=str(artifact.bundle_id), version=artifact.version,
                     render_attempt_id=str(artifact.render_attempt_id), selection_digest=artifact.selection_digest,
                     profile_id=str(artifact.signing_profile_id), policy_sha256=artifact.trust_policy_sha256),
    )


def _failed(artifact, now, code):
    if not ExamArtifact.objects.filter(pk=artifact.pk, state__in=ACTIVE).update(
        state=State.FAILED, finished_at=now, failure_code=code,
    ):
        return False
    _audit(artifact, 'PDF_SIGNING_FAILED', error_code=code)
    return True


@transaction.atomic
def claim_signing_attempt(render_id):
    render = ExamPdfRenderAttempt.objects.select_related('job__confirmation').defer('unsigned_pdf_bytes').filter(
        pk=render_id, state=ExamPdfRenderAttempt.State.READY,
    ).first()
    if render is None:
        return None
    confirmation = render.job.confirmation
    config = _locked_config(confirmation.bundle.contest_id)
    bundle = ExamSelectionBundle.objects.select_for_update().get(pk=confirmation.bundle_id)
    now = timezone.now()
    artifacts = ExamArtifact.objects.filter(bundle=bundle)
    previous = artifacts.filter(render_attempt=render).order_by('-version').first()
    if previous is not None and previous.state in ACTIVE:
        if previous.lease_expires_at > now:
            return None
        _failed(previous, now, 'LEASE_EXPIRED')
        previous.state, previous.failure_code, previous.finished_at = State.FAILED, 'LEASE_EXPIRED', now
    if not _current(bundle, confirmation) or artifacts.filter(state__in=(State.TEST_VERIFIED, State.VERIFIED)).exists():
        return None
    try:
        profile, policy, policy_hash = _profile(config, bundle, now)
    except SigningError:
        return None
    if previous and previous.signing_profile_id == profile.pk and previous.trust_policy_sha256 == policy_hash:
        if previous.failure_code not in RETRY_CODES or previous.finished_at > now - RETRY_DELAY:
            return None
    if artifacts.filter(render_attempt=render, signing_profile=profile,
                        trust_policy_sha256=policy_hash).count() >= MAX_ATTEMPTS:
        return None
    version = (artifacts.aggregate(last=Max('version'))['last'] or 0) + 1
    artifact = ExamArtifact.objects.create(
        bundle=bundle, confirmation=confirmation, render_attempt=render, version=version, state=State.SIGNING,
        template_version=bundle.template_version, template_sha256=render.template_sha256,
        canonicalizer_version=bundle.canonicalizer_version, selection_digest=bundle.selection_digest,
        signing_profile=profile, cert_fingerprint=profile.cert_fingerprint, trust_policy_sha256=policy_hash,
        created_at=now, lease_expires_at=now + LEASE,
    )
    _audit(artifact, 'PDF_SIGNING_STARTED', unsigned_pdf_sha256=render.unsigned_pdf_sha256)
    return artifact, policy


def _pinned_unsigned(artifact):
    render = artifact.render_attempt
    if render.job.confirmation_id != artifact.confirmation_id:
        raise SigningError('UNSIGNED_MISMATCH')
    return verify_ready_render(render, artifact.bundle, artifact.confirmation, artifact.selection_digest)


def verify_ready_render(render, bundle, confirmation, selection_digest):
    data = bytes(render.unsigned_pdf_bytes or b'')
    if (render.state != ExamPdfRenderAttempt.State.READY or
            render.page_count < 1 or not data.startswith(b'%PDF-') or fingerprint(data) != render.unsigned_pdf_sha256):
        raise SigningError('UNSIGNED_MISMATCH')
    event = ExamAuditEvent.objects.filter(
        aggregate_type='pdf_render', aggregate_id=str(render.pk), event_type='PDF_RENDER_READY',
        contest_id=bundle.contest_id,
    ).first()
    _, _, template_hash, context_hash = pdf_html(
        bundle, confirmation=confirmation, event=render.job.event,
    )
    if (template_hash != render.template_sha256 or context_hash != render.source_context_sha256 or
            event is None or any(event.sanitized_details.get(key) != value for key, value in {
                'unsigned_pdf_sha256': render.unsigned_pdf_sha256, 'template_sha256': template_hash,
                'source_context_sha256': context_hash, 'job_id': str(render.job_id),
                'selection_digest': selection_digest, 'page_count': render.page_count,
            }.items())):
        raise SigningError('RENDER_EVIDENCE_MISMATCH')
    return data, event.sanitized_details.get('preview_matched') is True


def _request(artifact):
    profile = artifact.signing_profile
    return {
        'operation': str(artifact.pk), 'render_attempt': str(artifact.render_attempt_id),
        'unsigned_sha256': artifact.render_attempt.unsigned_pdf_sha256, 'cert_fingerprint': artifact.cert_fingerprint,
        'policy_sha256': artifact.trust_policy_sha256, 'mode': profile.mode, 'owner_scope': profile.owner_scope,
        'key_ref': profile.signer_key_ref, 'contest_id': artifact.bundle.contest_id, 'profile_version': profile.version,
        'realm': TEST_REALM,
    }


def _verify_report(artifact, request, signed, report):
    expected = {
        'outcome': State.TEST_VERIFIED, 'realm': TEST_REALM, 'operation': str(artifact.pk),
        'unsigned_sha256': request['unsigned_sha256'], 'cert_fingerprint': artifact.cert_fingerprint,
        'signed_sha256': fingerprint(signed), 'policy_sha256': artifact.trust_policy_sha256,
        'policy_version': artifact.signing_profile.trust_policy_version, 'coverage': 'ENTIRE_FILE',
    }
    if not is_digest(report.get('prepared_sha256')) or any(report.get(key) != value for key, value in expected.items()):
        error = report.get('error')
        raise SigningError(error if isinstance(error, str) and error in VERIFIER_REJECTIONS else 'VERIFIER_PROTOCOL')


@transaction.atomic
def _finish(artifact_id, *, error=None, signed=None, report=None):
    artifact = ExamArtifact.objects.select_related('confirmation').get(pk=artifact_id)
    config = _locked_config(artifact.bundle.contest_id)
    bundle = ExamSelectionBundle.objects.select_for_update().get(pk=artifact.bundle_id)
    artifact.refresh_from_db(fields=['state'])
    now = timezone.now()
    if artifact.state not in ACTIVE or artifact.lease_expires_at <= now:
        return False
    if not _current(bundle, artifact.confirmation):
        return _failed(artifact, now, 'BUNDLE_REPLACED')
    if error is not None:
        return _failed(artifact, now, error)
    if artifact.state != State.VERIFYING:
        return False
    try:
        profile, _, digest = _profile(config, bundle, now)
        if profile.pk != artifact.signing_profile_id or digest != artifact.trust_policy_sha256:
            raise SigningError('PROFILE_CHANGED')
    except SigningError as refused:
        return _failed(artifact, now, refused.code)
    validation_sha256 = digest_json(report)
    pdf_sha256 = fingerprint(signed)
    ExamArtifactEvidence.objects.create(
        artifact=artifact, signed_pdf_bytes=signed, signed_pdf_sha256=pdf_sha256,
        validation_report=report, validation_sha256=validation_sha256,
    )
    ExamArtifact.objects.filter(pk=artifact.pk).update(
        state=State.TEST_VERIFIED, finished_at=now, pdf_sha256=pdf_sha256,
        page_count=artifact.render_attempt.page_count,
        final_pdf_ref=f'db:archive-signed-pdf:{artifact.pk}', validation_report_ref=f'db:archive-verify:{artifact.pk}',
    )
    _audit(artifact, 'PDF_TEST_VERIFIED', pdf_sha256=pdf_sha256, validation_sha256=validation_sha256)
    return True


def sign_ready_render(render_id):
    job = claim_signing_attempt(render_id)
    if job is None:
        return
    artifact, policy = job
    try:
        unsigned, preview_matched = _pinned_unsigned(artifact)
        request = _request(artifact)
        signed = sign_pdf(request, unsigned)
        if not ExamArtifact.objects.filter(pk=artifact.pk, state=State.SIGNING,
                                           lease_expires_at__gt=timezone.now()).update(state=State.VERIFYING):
            return
        report = verify_pdf(request, unsigned, signed, policy)
        _verify_report(artifact, request, signed, report)
        report.update(render_attempt_id=str(artifact.render_attempt_id), template_sha256=artifact.template_sha256,
                      canonicalizer_version=artifact.canonicalizer_version, selection_digest=artifact.selection_digest,
                      source_context_sha256=artifact.render_attempt.source_context_sha256,
                      confirmation_id=str(artifact.confirmation_id), preview_matched=preview_matched,
                      profile_version=artifact.signing_profile.version, signing_mode=artifact.signing_profile.mode)
    except (SigningError, ArchiveAuthError, PdfRenderError) as error:
        _finish(artifact.pk, error=error.code)
    else:
        _finish(artifact.pk, signed=signed, report=report)


class _ExactSigningScope(Func):
    template = '%(expressions)s'

    def as_mysql(self, compiler, connection):
        # Match the Python scope check even when the column and connection use different collations.
        return self.as_sql(compiler, connection, template='CAST(%(expressions)s AS BINARY)')


def pending_signing_render_ids(limit=100):
    render = ExamPdfRenderAttempt
    now = timezone.now()
    bundle = 'job__confirmation__bundle'
    profile = f'{bundle}__contest__exam_settings__signing_profile'
    registry = []
    for version, policy in _policies().items():
        try:
            digest = validate_policy(policy, version)
        except SigningError:
            continue
        registry.append(When(**{f'{profile}__trust_policy_version': version}, then=Value(digest)))
    scope = Q(**{f'{profile}__mode': 'SYSTEM_MANAGED', f'{profile}__owner_scope': 'SYSTEM'}) | Q(**{
        f'{profile}__mode': 'ORGANIZER_MANAGED',
        f'{profile}__owner_scope': _ExactSigningScope(
            Concat(Value('CONTEST:'), Cast(F(f'{bundle}__contest_id'), CharField())),
        ),
    })
    configured = Q(**{
        f'{bundle}__contest__exam_settings__enabled': True,
        f'{bundle}__contest__exam_settings__phase__in': SIGNING_PHASES,
        f'{profile}__usable_from__lte': now, f'{profile}__usable_until__gt': now,
        f'{profile}__signer_key_ref__regex': r'^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$',
        f'{profile}__cert_fingerprint__regex': r'^[0-9a-f]{64}$',
    })
    latest = ExamArtifact.objects.filter(render_attempt=OuterRef('pk')).order_by('-version')
    tries = ExamArtifact.objects.filter(
        render_attempt=OuterRef('pk'), signing_profile_id=OuterRef(f'{profile}_id'),
        trust_policy_sha256=OuterRef('active_policy_hash'),
    )
    tries = tries.values('render_attempt').annotate(amount=Count('pk')).values('amount')
    superseded = ExamSelectionBundle.objects.filter(supersedes_bundle=OuterRef(f'{bundle}_id'))
    changed_policy = ~Q(last_profile=F(f'{profile}_id'), last_policy=F('active_policy_hash'))
    return render.objects.filter(state=render.State.READY).annotate(
        active_policy_hash=Case(*registry, output_field=CharField()),
        replaced=Exists(superseded), last_state=Subquery(latest.values('state')[:1]),
        last_profile=Subquery(latest.values('signing_profile_id')[:1]),
        last_lease=Subquery(latest.values('lease_expires_at')[:1]), current_tries=Subquery(tries[:1]),
        last_policy=Subquery(latest.values('trust_policy_sha256')[:1]),
        last_error=Subquery(latest.values('failure_code')[:1]),
        last_finished=Subquery(latest.values('finished_at')[:1]),
    ).filter(
        Q(last_state__in=ACTIVE, last_lease__lte=now) | (
            Q(replaced=False, active_policy_hash__isnull=False) & configured & scope &
            (Q(current_tries__isnull=True) | Q(current_tries__lt=MAX_ATTEMPTS)) & (
                Q(last_state__isnull=True) |
                Q(last_state=State.FAILED, last_error__in=RETRY_CODES, last_finished__lte=now - RETRY_DELAY) |
                (Q(last_state=State.FAILED) & changed_policy)
            )
        ),
    ).order_by('finished_at', 'pk').values_list('pk', flat=True)[:limit]
