import json
import re
from urllib.parse import urlencode
from uuid import uuid4

from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from examintegrity.assisted_confirmation import acknowledge_assistance, assisted_bundle, assisted_request, \
    confirm_assisted, issue_assisted_challenge, prepare_assisted_bundle, request_assistance
from examintegrity.bundles import require_candidate_confirmation_window
from examintegrity.candidate_review import frozen_review_manifest, review_sources
from examintegrity.confirmation_auth import ArchiveAuthError, confirmation_challenge_max_age, \
    require_confirmation_session
from examintegrity.models import ExamAssistanceRequest, ExamAssistanceWitness, ExamCandidateConfirmation, \
    ExamSelectionBundle
from examintegrity.pdf_preview import pdf_preview_url, serve_pdf_preview
from examintegrity.policy import ArchiveAction, can_access
from examintegrity.selection_requests import json_payload, request_uuid
from examintegrity.signature_ink import validate_signature_strokes

_UNABLE = ExamAssistanceRequest.Method.CANDIDATE_UNABLE_TO_SIGN
_DEVICE = ExamAssistanceRequest.Method.CANDIDATE_SIGNS_ON_PROCTOR_DEVICE
_METHODS = {
    _UNABLE: 'Thí sinh không thể ký tay',
    _DEVICE: 'Thí sinh tự ký trên thiết bị của giám thị',
}
_ERRORS = {
    'AUTHENTICATION_REQUIRED': 'Hãy đăng nhập bằng tài khoản giám thị hoặc nhân chứng.',
    'CONFIRMATION_SESSION_REQUIRED': 'Phiên đăng nhập không còn phù hợp. Hãy đăng nhập lại và mở lại hồ sơ.',
    'ARCHIVE_PERMISSION_DENIED': 'Tài khoản hoặc phiên đăng nhập này không có quyền thực hiện bước đã chọn.',
    'ASSISTED_WITNESS_PENDING': 'Hồ sơ đang chờ nhân chứng độc lập.',
    'ASSISTED_WITNESS_RECORDED': 'Yêu cầu này đã có xác nhận của nhân chứng.',
    'CONFIRMATION_ALREADY_RECORDED': 'Hồ sơ đã có xác nhận.',
    'CONFIRMATION_CHALLENGE_INVALID': 'Hồ sơ đã thay đổi. Hãy mở lại hồ sơ để kiểm tra.',
    'CONFIRMATION_NOT_OPEN': 'Đợt xác nhận chưa mở hoặc đã kết thúc.',
    'EXAM_NOT_CLOSED': 'Kỳ thi chưa kết thúc.',
    'INVALID_SELECTION': 'Hãy kiểm tra mã hồ sơ, lý do, ghi chú và chữ ký theo phương thức đã chọn.',
    'NOT_FOUND': 'Không tìm thấy hồ sơ trong kỳ thi này.',
    'PDF_PREVIEW_REQUIRED': 'Hãy mở PDF xem trước trước khi hoàn tất xác nhận.',
    'PDF_PREVIEW_UNAVAILABLE': 'PDF xem trước hiện không khả dụng.',
    'PDF_PREVIEW_CONTENT_LIMIT': 'PDF không thể hiển thị đầy đủ mã nguồn. Hãy báo ban tổ chức.',
}


def _note(value):
    if not isinstance(value, str) or not 5 <= len(value.strip()) <= len(value) <= 1000 or '\x00' in value:
        raise ArchiveAuthError('INVALID_SELECTION')
    return value.strip()


def _digest(value):
    if not isinstance(value, str) or not re.fullmatch('[0-9a-f]{64}', value):
        raise ArchiveAuthError('INVALID_SELECTION')
    return value


def _submit_request(request, config, bundle, data):
    method = data.get('method')
    if method not in ExamAssistanceRequest.Method.values:
        raise ArchiveAuthError('INVALID_SELECTION')
    strokes = None
    if method == _DEVICE:
        try:
            strokes = validate_signature_strokes(data.get('signature_strokes'))
        except ValueError:
            raise ArchiveAuthError('INVALID_SELECTION') from None
    elif 'signature_strokes' in data:
        raise ArchiveAuthError('INVALID_SELECTION')
    return request_assistance(
        request, config, bundle, method=method, reason=_note(data.get('reason')),
        presence=_note(data.get('candidate_presence_description')),
        digest=_digest(data['selection_digest']) if 'selection_digest' in data else None, strokes=strokes,
    )


def _assistance_url(contest_key, **params):
    url = reverse('exam_archive_assisted', args=[contest_key])
    return f'{url}?{urlencode(params)}' if params else url


@never_cache
@require_POST
@csrf_protect
def create_assistance(request, contest_key):
    try:
        require_confirmation_session(request)
        data = json_payload(
            request, max_bytes=768 * 1024,
            required=('bundle_id', 'reason', 'candidate_presence_description', 'method'),
            optional=('selection_digest', 'signature_strokes'),
        )
        config, bundle = assisted_bundle(contest_key, request_uuid(data['bundle_id']))
        assistance = _submit_request(request, config, bundle, data)
    except ArchiveAuthError as error:
        return error.as_response()
    return JsonResponse({
        'assisted_request_id': str(assistance.pk), 'status': 'AWAITING_WITNESS',
        'review_url': _assistance_url(contest_key, request=assistance.pk),
    }, status=201)


@never_cache
@require_POST
@csrf_protect
def witness_ack(request, contest_key, request_id):
    try:
        require_confirmation_session(request)
        config, assistance = assisted_request(contest_key, request_id)
        data = json_payload(request, required=('event_seen', 'note'), optional=('selection_digest',))
        if data['event_seen'] is not True:
            raise ArchiveAuthError('INVALID_SELECTION')
        digest = _digest(data['selection_digest']) if 'selection_digest' in data else None
        acknowledge_assistance(request, config, assistance, note=_note(data['note']), digest=digest)
    except ArchiveAuthError as error:
        return error.as_response()
    return JsonResponse({'assisted_request_id': str(assistance.pk), 'status': 'WITNESS_ACKNOWLEDGED'})


@never_cache
@require_POST
@csrf_protect
def assisted_challenge(request, contest_key, request_id):
    try:
        require_confirmation_session(request)
        config, assistance = assisted_request(contest_key, request_id)
        token = issue_assisted_challenge(request, config, assistance)
    except ArchiveAuthError as error:
        return error.as_response()
    return JsonResponse({
        'challenge_token': token, 'selection_digest': assistance.selection_digest,
        'expires_in_seconds': confirmation_challenge_max_age(),
    })


def _assisted_page_request(request, contest_key, request_id, context):
    config, assistance = assisted_request(contest_key, request_id)
    bundle = assistance.bundle
    proctor = request.user.pk == assistance.proctor_id
    action = ArchiveAction.ASSIST_INITIATE if proctor else ArchiveAction.ASSIST_WITNESS
    require_candidate_confirmation_window(request.user, config, bundle.enrollment, action=action)
    ack = ExamAssistanceWitness.objects.select_related('witness', 'event').filter(assistance=assistance).first()
    confirmation = None
    if ack is not None:
        confirmation = ExamCandidateConfirmation.objects.filter(bundle=bundle, witness_event_id=ack.event_id).first()
    if request.method == 'POST':
        if _digest(request.POST.get('selection_digest')) != assistance.selection_digest:
            raise ArchiveAuthError('CONFIRMATION_CHALLENGE_INVALID')
        if proctor and request.POST.get('action') == 'finalize' and request.POST.get('observed') == 'yes':
            if confirmation is None:
                token = issue_assisted_challenge(request, config, assistance)
                payload = {
                    'challenge_token': token, 'selection_digest': assistance.selection_digest,
                    'consent_accepted': True, 'confirmation_method': 'ASSISTED',
                    'assisted_request_id': str(assistance.pk),
                }
                confirm_assisted(request, config, assistance, key=uuid4().hex, payload=payload)
        elif not proctor and request.POST.get('action') == 'witness' and request.POST.get('observed') == 'yes':
            acknowledge_assistance(request, config, assistance, note=_note(request.POST.get('note')),
                                   digest=assistance.selection_digest)
        else:
            raise ArchiveAuthError('INVALID_SELECTION')
        return redirect(_assistance_url(contest_key, request=assistance.pk))
    if bundle.status != ExamSelectionBundle.BundleStatus.CONFIRMED:
        frozen_review_manifest(bundle)
    context.update(
        bundle=bundle, assistance=assistance, proctor=proctor, method_label=_METHODS[assistance.method],
        acknowledgement=ack, confirmation=confirmation, witness_url=_assistance_url(contest_key, request=assistance.pk),
        unavailable=ExamSelectionBundle.objects.filter(supersedes_bundle=bundle).exists() or
        (bundle.status == ExamSelectionBundle.BundleStatus.CONFIRMED and confirmation is None),
    )
    if proctor and bundle.status == ExamSelectionBundle.BundleStatus.FROZEN and not context['unavailable']:
        context['pdf_preview_url'] = pdf_preview_url(bundle, proctor=True)
    return None


def _assisted_page_bundle(request, contest_key, bundle_id, context):
    config, bundle = assisted_bundle(contest_key, bundle_id)
    require_candidate_confirmation_window(
        request.user, config, bundle.enrollment, action=ArchiveAction.ASSIST_INITIATE,
    )
    if ExamSelectionBundle.objects.filter(supersedes_bundle=bundle).exists():
        raise ArchiveAuthError('BUNDLE_SUPERSEDED')
    if request.method == 'POST':
        if request.POST.get('action') == 'prepare':
            prepare_assisted_bundle(request, config, bundle)
            return redirect(_assistance_url(contest_key, bundle=bundle.pk))
        if request.POST.get('action') != 'request' or request.POST.get('observed') != 'yes':
            raise ArchiveAuthError('INVALID_SELECTION')
        data = request.POST.dict()
        if data.get('signature_strokes'):
            try:
                data['signature_strokes'] = json.loads(data['signature_strokes'])
            except (ValueError, RecursionError):
                raise ArchiveAuthError('INVALID_SELECTION') from None
        else:
            data.pop('signature_strokes', None)
        assistance = _submit_request(request, config, bundle, data)
        return redirect(_assistance_url(contest_key, request=assistance.pk))
    context.update(bundle=bundle, proctor=True)
    if bundle.status == ExamSelectionBundle.BundleStatus.CONFIRMED:
        raise ArchiveAuthError('CONFIRMATION_ALREADY_RECORDED')
    if bundle.status == ExamSelectionBundle.BundleStatus.FROZEN:
        manifest = frozen_review_manifest(bundle)
        context.update(manifest=manifest, sources=review_sources(bundle, manifest),
                       methods=_METHODS, device_method=_DEVICE, pdf_preview_url=pdf_preview_url(bundle, proctor=True))
    return None


@never_cache
@require_GET
def assisted_pdf_preview(request, contest_key, bundle_id):
    def authorized_bundle():
        require_confirmation_session(request)
        config, bundle = assisted_bundle(contest_key, bundle_id)
        if not can_access(request.user, ArchiveAction.ASSIST_INITIATE, contest=config.contest,
                          enrollment=bundle.enrollment):
            raise ArchiveAuthError('NOT_FOUND')
        require_candidate_confirmation_window(
            request.user, config, bundle.enrollment, action=ArchiveAction.ASSIST_INITIATE,
        )
        if ExamSelectionBundle.objects.filter(supersedes_bundle=bundle).exists():
            raise ArchiveAuthError('BUNDLE_SUPERSEDED')
        frozen_review_manifest(bundle)
        return bundle

    try:
        bundle = authorized_bundle()

        def reauthorize():
            if authorized_bundle().selection_digest != bundle.selection_digest:
                raise ArchiveAuthError('CONFIRMATION_CHALLENGE_INVALID')

        return serve_pdf_preview(request, bundle, reauthorize)
    except ArchiveAuthError as error:
        return error.as_response()


@never_cache
@require_http_methods(['GET', 'POST'])
@csrf_protect
def assistance_page(request, contest_key):
    context = {'title': 'Xác nhận bài thi có hỗ trợ', 'entry_url': _assistance_url(contest_key)}
    template = 'examintegrity/assisted-confirmation.html'
    try:
        require_confirmation_session(request)
        if request.GET.get('request'):
            response = _assisted_page_request(request, contest_key, request_uuid(request.GET['request']), context)
        elif request.GET.get('bundle'):
            response = _assisted_page_bundle(request, contest_key, request_uuid(request.GET['bundle']), context)
        elif request.method == 'POST':
            raise ArchiveAuthError('INVALID_SELECTION')
        else:
            response = None
    except ArchiveAuthError as error:
        context['error'] = _ERRORS.get(error.code, error.message)
        return render(request, template, context, status=error.status_code)
    return response or render(request, template, context)
