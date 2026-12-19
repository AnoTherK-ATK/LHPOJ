from urllib.parse import urlencode

from django.db import transaction
from django.http import JsonResponse
from django.middleware.csrf import get_token
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from examintegrity.bundles import freeze_bundle, require_candidate_confirmation_window
from examintegrity.candidate_confirmation import confirmation_receipt
from examintegrity.candidate_review import candidate_bundle, frozen_review_manifest, review_sources
from examintegrity.confirmation_auth import ArchiveAuthError, CANDIDATE_CONSENT_VERSION, \
    confirmation_challenge_max_age, issue_confirmation_challenge
from examintegrity.models import ExamAssistanceWitness, ExamCandidateConfirmation, ExamSelectionBundle
from examintegrity.pdf_preview import pdf_preview_url, preview_audit_fields, preview_info, require_pdf_preview, \
    serve_pdf_preview
from examintegrity.policy import ArchiveAction
from examintegrity.selection_audit import record_selection_event

_REVIEW_ERRORS = {
    'AUTHENTICATION_REQUIRED': 'Hãy đăng nhập bằng tài khoản dự thi để mở bản xem trước.',
    'CONFIRMATION_SESSION_REQUIRED': 'Hãy đăng nhập lại bằng tài khoản dự thi, rồi mở lại liên kết này.',
    'ARCHIVE_PERMISSION_DENIED': 'Tài khoản này không có quyền xác nhận hồ sơ.',
    'EXAM_NOT_CLOSED': 'Bạn có thể xem trước và ký sau khi kỳ thi kết thúc và ban tổ chức mở đợt xác nhận.',
    'CONFIRMATION_NOT_OPEN': 'Đợt xác nhận chưa mở hoặc đã kết thúc. Hãy liên hệ ban tổ chức.',
    'NOT_FOUND': 'Không tìm thấy hồ sơ dự thi.',
    'BUNDLE_SUPERSEDED': 'Hồ sơ này đã được thay thế. Hãy mở liên kết hồ sơ mới.',
    'SELECTION_STALE': 'Danh sách bài nộp đã thay đổi. Hãy mở lại hồ sơ mới nhất.',
    'SELECTION_FROZEN': 'Đã có hồ sơ khác được chốt. Hãy mở liên kết hồ sơ mới nhất.',
    'CONFIRMATION_CHALLENGE_INVALID': 'Bản xem trước không còn khớp với hồ sơ. Hãy mở lại liên kết hồ sơ.',
    'CONFIRMATION_ALREADY_RECORDED': 'Hồ sơ đã được xác nhận. Hãy mở lại hồ sơ để xem biên nhận.',
    'INVALID_SELECTION': 'Không thể kiểm tra mã nguồn của hồ sơ này. Hãy liên hệ ban tổ chức.',
    'PDF_PREVIEW_CONTENT_LIMIT': 'PDF không thể hiển thị đầy đủ mã nguồn. Hãy báo giám thị.',
}


def _require_confirmable(request, config, bundle):
    require_candidate_confirmation_window(request.user, config, bundle.enrollment)
    if ExamSelectionBundle.objects.filter(supersedes_bundle=bundle).exists():
        raise ArchiveAuthError('BUNDLE_SUPERSEDED')
    if bundle.status == ExamSelectionBundle.BundleStatus.CONFIRMED:
        raise ArchiveAuthError('CONFIRMATION_ALREADY_RECORDED')


def _preview_url(contest_key, bundle):
    path = reverse('exam_archive_candidate_review', args=[contest_key, bundle.pk])
    return f'{path}?{urlencode({"digest": bundle.selection_digest})}'


@transaction.atomic
def _prepare_review(request, config, bundle, *, issue_challenge=False):
    expected = request.headers.get('If-Match') if issue_challenge else None
    if expected is not None and expected != f'"{bundle.selection_digest}"':
        raise ArchiveAuthError('CONFIRMATION_CHALLENGE_INVALID')
    bundle = freeze_bundle(
        request.user, config, bundle.enrollment, bundle.pk, confirmation_action=ArchiveAction.OWN_CONFIRM,
    )
    manifest = frozen_review_manifest(bundle)
    if expected is not None and expected != f'"{bundle.selection_digest}"':
        raise ArchiveAuthError('CONFIRMATION_CHALLENGE_INVALID')
    review_sources(bundle, manifest)
    if not issue_challenge:
        return bundle, None

    proof = require_pdf_preview(request, bundle)
    token = issue_confirmation_challenge(request, ArchiveAction.OWN_CONFIRM, bundle,
                                         pdf_context=proof.get('context_sha256'))
    record_selection_event(
        contest_id=bundle.contest_id, room_id=bundle.enrollment.room_id, actor_id=request.user.pk,
        aggregate_type='bundle', aggregate_id=str(bundle.pk), event_type='CONFIRM_CHALLENGE_ISSUED',
        details={'selection_digest': bundle.selection_digest, 'template_version': bundle.template_version,
                 'consent_text_version': CANDIDATE_CONSENT_VERSION, **preview_audit_fields(proof)},
    )
    return bundle, token


@never_cache
@require_POST
@csrf_protect
def confirmation_challenge(request, contest_key, bundle_id):
    try:
        config, bundle = candidate_bundle(request, contest_key, bundle_id)
        _require_confirmable(request, config, bundle)
        bundle, token = _prepare_review(request, config, bundle, issue_challenge=True)
    except ArchiveAuthError as error:
        return error.as_response()
    response = {
        'challenge_token': token,
        'selection_digest': bundle.selection_digest,
        'template_version': bundle.template_version,
        'consent_text_version': CANDIDATE_CONSENT_VERSION,
        'expires_in_seconds': confirmation_challenge_max_age(),
        'preview_url': _preview_url(contest_key, bundle),
    }
    url = pdf_preview_url(bundle)
    if url:
        proof = preview_info(request, bundle)
        response.update(pdf_preview_url=url, preview_page_count=proof['pages'],
                        preview_context_sha256=proof['context_sha256'])
    return JsonResponse(response)


@never_cache
@require_GET
def candidate_pdf_preview(request, contest_key, bundle_id):
    try:
        config, bundle = candidate_bundle(request, contest_key, bundle_id)
        _require_confirmable(request, config, bundle)

        def reauthorize():
            current_config, current_bundle = candidate_bundle(request, contest_key, bundle_id)
            _require_confirmable(request, current_config, current_bundle)
            if current_bundle.selection_digest != bundle.selection_digest:
                raise ArchiveAuthError('CONFIRMATION_CHALLENGE_INVALID')

        return serve_pdf_preview(request, bundle, reauthorize)
    except ArchiveAuthError as error:
        return error.as_response()


@never_cache
@require_http_methods(['GET', 'POST'])
@csrf_protect
def candidate_review(request, contest_key, bundle_id):
    context = {'title': 'Xem trước hồ sơ bài thi'}
    template = 'examintegrity/candidate-review.html'
    try:
        config, bundle = candidate_bundle(request, contest_key, bundle_id)
        context.update(contest=config.contest,
                       effective_end=timezone.localtime(config.effective_end_at or config.contest.end_time))
        digest = request.GET.get('digest')
        if request.method == 'GET' and bundle.status == ExamSelectionBundle.BundleStatus.CONFIRMED:
            if digest is not None and digest != bundle.selection_digest:
                raise ArchiveAuthError('CONFIRMATION_CHALLENGE_INVALID')
            confirmation = ExamCandidateConfirmation.objects.filter(
                bundle=bundle, selection_digest=bundle.selection_digest, candidate_user=request.user,
            ).first()
            if confirmation is None:
                raise ArchiveAuthError('NOT_FOUND')
            context.update(receipt=confirmation_receipt(confirmation), selection_digest=bundle.selection_digest)
            if confirmation.method == ExamCandidateConfirmation.ConfirmationMethod.ASSISTED:
                method = ExamAssistanceWitness.objects.filter(event_id=confirmation.witness_event_id).values_list(
                    'assistance__method', flat=True,
                ).first()
                context.update(assisted=True, assisted_method=method)
            return render(request, template, context)
        _require_confirmable(request, config, bundle)
        if request.method == 'POST':
            bundle, _ = _prepare_review(request, config, bundle)
            return redirect(_preview_url(contest_key, bundle))
        if bundle.status == ExamSelectionBundle.BundleStatus.DRAFT and digest is None:
            return render(request, template, context)
        manifest = frozen_review_manifest(bundle)
        if digest is None:
            return redirect(_preview_url(contest_key, bundle))
        if digest != bundle.selection_digest:
            raise ArchiveAuthError('CONFIRMATION_CHALLENGE_INVALID')
        sources = review_sources(bundle, manifest)
        context.update(
            preview_url=_preview_url(contest_key, bundle), selection_digest=digest, manifest=manifest, sources=sources,
            pdf_preview_url=pdf_preview_url(bundle), preview_pages=preview_info(request, bundle).get('pages'),
            challenge_url=reverse('examintegrity:confirmation_challenge', args=[contest_key, bundle_id]),
            confirm_url=reverse('examintegrity:confirm_bundle', args=[contest_key, bundle_id]),
            consent_text_version=CANDIDATE_CONSENT_VERSION, csrf_token=get_token(request),
        )
    except ArchiveAuthError as error:
        context['error'] = _REVIEW_ERRORS.get(error.code, error.message)
        return render(request, template, context, status=error.status_code)
    return render(request, template, context)
