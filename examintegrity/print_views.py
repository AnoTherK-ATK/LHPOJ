from uuid import UUID

from django.core import signing
from django.db.models import Exists, OuterRef, Q
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_GET, require_POST

from examintegrity.confirmation_auth import ArchiveAuthError
from examintegrity.models import ExamBundleItem
from examintegrity.print_artifacts import State, checked_problem_code, describe_artifact, has_integrity_hold, \
    room_artifacts
from examintegrity.print_jobs import execute_create_print_job
from examintegrity.print_preview import MAX_PREVIEW_TOKEN, PREVIEW_AGE, PREVIEW_FIELDS, authorized_print_room, \
    issue_print_preview, print_session
from examintegrity.print_reprints import issue_reprint_preview
from examintegrity.print_requests import Mode, parse_reprint_reason, valid_code
from examintegrity.selection_requests import idempotency_key, json_payload

PAGE_SIZE = 40
_CURSOR_SALT = 'examintegrity.print_artifacts.v1'


def summarize_print(selection, items):
    mode, copies = selection['selection_mode'], selection['copies_per_item']
    return {
        'room_code': selection['room_code'], 'selection_mode': mode, 'copies_per_item': copies,
        'artifact_count': len(items), 'pdf_count': len(items),
        'total_pages': sum(item['page_count'] for item in items) * copies,
        'full_bundle_warning': mode == Mode.FILTER_CANDIDATES_WITH_PROBLEM and any(
            len(item['problem_scope']) > 1 for item in items
        ),
        'required_exact_artifact_scope': mode == Mode.SINGLE_PROBLEM,
    }


def _read_cursor(token, scope):
    try:
        if len(token) <= 4096:
            cursor = signing.loads(token, salt=_CURSOR_SALT)
            if cursor['scope'] == scope:
                return UUID(cursor['last'])
    except (signing.BadSignature, KeyError, TypeError, ValueError):
        pass
    raise ArchiveAuthError('INVALID_CURSOR')


@never_cache
@require_GET
def print_artifacts(request, contest_key):
    try:
        print_session(request)
        room_code = request.GET.get('room_code')
        eligibility = request.GET.get('eligibility', 'printable')
        problem = request.GET.get('problem_code', '')
        candidate = request.GET.get('candidate', '').strip()
        mode = request.GET.get('mode', '')
        if (not valid_code(room_code) or eligibility not in ('printable', 'all') or
                (problem and not valid_code(problem)) or len(candidate) > 128 or
                mode not in ('', 'PER_CANDIDATE', 'PER_SUBMISSION')):
            raise ArchiveAuthError('INVALID_SELECTION')
        room = authorized_print_room(request.user, contest_key, room_code)
        problem = checked_problem_code(room, problem)
        scope = [str(request.user.pk), str(room.pk), eligibility, problem, candidate, mode]
        cursor = _read_cursor(request.GET['cursor'], scope) if 'cursor' in request.GET else None
        held = has_integrity_hold(room.contest_id)
        queryset = room_artifacts(room).exclude(state=State.TEST_VERIFIED).order_by('pk')
        if eligibility == 'printable':
            queryset = queryset.filter(state=State.VERIFIED, revoked=False, superseded=False, held=False)
            if held:
                return JsonResponse({'results': [], 'next': None})
        if problem:
            included = ExamBundleItem.objects.filter(bundle_id=OuterRef('bundle_id'), problem__code=problem)
            queryset = queryset.filter(Exists(included))
        if candidate:
            queryset = queryset.filter(Q(bundle__enrollment__exam_number__icontains=candidate) |
                                       Q(bundle__manifest__identity_value__icontains=candidate))
        if mode:
            queryset = queryset.filter(bundle__mode=mode)
        if cursor:
            queryset = queryset.filter(pk__gt=cursor)
        artifacts = list(queryset[:PAGE_SIZE + 1])
        results = []
        for artifact in artifacts[:PAGE_SIZE]:
            try:
                item, name = describe_artifact(artifact, room, integrity_hold=held)
            except ArchiveAuthError:
                continue
            if eligibility == 'all' or item['print_eligible']:
                item['candidate_name'] = name
                results.append(item)
        next_cursor = None
        if len(artifacts) > PAGE_SIZE:
            next_cursor = signing.dumps({'scope': scope, 'last': str(artifacts[PAGE_SIZE - 1].pk)}, salt=_CURSOR_SALT)
        return JsonResponse({'results': results, 'next': next_cursor})
    except ArchiveAuthError as error:
        return error.as_response()


@never_cache
@require_POST
@csrf_protect
def preview_print_job(request, contest_key):
    try:
        data = json_payload(request, required=PREVIEW_FIELDS, optional=('problem_code',), max_bytes=32768)
        token, selection, items = issue_print_preview(request, contest_key, data)
    except ArchiveAuthError as error:
        return error.as_response()
    summary = summarize_print(selection, items)
    return JsonResponse({'eligible': True, 'preview_token': token, 'expires_in_seconds': PREVIEW_AGE,
                         'summary': summary, 'items': items})


@never_cache
@require_POST
@csrf_protect
def preview_reprint_job(request, contest_key, job_id):
    try:
        data = json_payload(request, required=('reason',), max_bytes=8192)
        reason = parse_reprint_reason(data['reason'])
        token, summary, items = issue_reprint_preview(request, contest_key, job_id, reason)
    except ArchiveAuthError as error:
        return error.as_response()
    return JsonResponse({'eligible': True, 'preview_token': token, 'expires_in_seconds': PREVIEW_AGE,
                         'summary': summary, 'items': items})


@never_cache
@require_POST
@csrf_protect
def create_print_job(request, contest_key):
    try:
        key = idempotency_key(request)
        data = json_payload(request, required=('preview_token',), optional=('reason',),
                            max_bytes=MAX_PREVIEW_TOKEN + 8192)
        kwargs = {'reason': data['reason']} if 'reason' in data else {}
        job = execute_create_print_job(request, contest_key, data['preview_token'], key, **kwargs)
    except ArchiveAuthError as error:
        return error.as_response()
    return JsonResponse(job, status=202)
