from collections import Counter, defaultdict
from uuid import UUID

from django.core import signing
from django.db.models import F, Q
from django.http import JsonResponse
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from examintegrity.confirmation_auth import ArchiveAuthError
from examintegrity.models import ContestExamSettings, ExamBundleItem, ExamSelection, ExamSelectionBundle
from examintegrity.policy import ArchiveAction, bundle_management_rooms, can_access, selection_enrollments
from examintegrity.selection_mutations import save_selection, selection_is_frozen
from examintegrity.selection_queries import eligible_snapshots, matrix_recommendations, serialize_revision
from examintegrity.selection_requests import idempotency_key, is_submission_id, json_payload, selection_version
from judge.models import ContestProblem

MATRIX_PAGE_SIZE = 40
_CURSOR_SALT = 'examintegrity.selection_matrix.v1'
_SELECTION_STATES = {'NONE', 'DRAFT', 'FROZEN', 'CONFIRMED'}


def _selection_scope(request, contest_key, *, bundle_metadata=False):
    if not request.user.is_authenticated or not request.user.is_active:
        raise ArchiveAuthError('AUTHENTICATION_REQUIRED')
    config = ContestExamSettings.objects.select_related('contest').filter(
        contest__key=contest_key, enabled=True,
    ).first()
    if config is None:
        raise ArchiveAuthError('NOT_FOUND')
    roster = selection_enrollments(request.user, config.contest, bundle_metadata=bundle_metadata)
    if roster is None:
        raise ArchiveAuthError('ARCHIVE_PERMISSION_DENIED')
    return config, roster.select_related('room', 'participation')


def _cursor_filter(token, scope):
    if len(token) > 4096:
        raise ArchiveAuthError('INVALID_CURSOR')
    try:
        data = signing.loads(token, salt=_CURSOR_SALT)
        if data['scope'] == scope and isinstance(data['exam_number'], str):
            last_id = UUID(data['id'])
            exam_number = data['exam_number']
            return Q(exam_number__gt=exam_number) | Q(exam_number=exam_number, pk__gt=last_id)
    except (signing.BadSignature, KeyError, TypeError, AttributeError, ValueError):
        pass
    raise ArchiveAuthError('INVALID_CURSOR')


def _selected_items(config, enrollments, problem_ids):
    choices = ExamSelection.objects.filter(
        enrollment__in=enrollments, contest_problem__contest_id=config.contest_id,
        contest_problem__problem_id__in=problem_ids, snapshot__contest_id=config.contest_id,
        snapshot__profile_id=F('enrollment__profile_id'), snapshot__problem_id=F('contest_problem__problem_id'),
    ).values_list('enrollment_id', 'contest_problem__problem_id', 'version', 'snapshot__submission_id')
    by_cell = {
        (enrollment_id, problem_id): ('DRAFT', version, submission_id)
        for enrollment_id, problem_id, version, submission_id in choices
    }
    bundles = ExamSelectionBundle.objects.filter(
        contest_id=config.contest_id, mode=config.pdf_mode, enrollment__in=enrollments,
        status__in=(ExamSelectionBundle.BundleStatus.FROZEN, ExamSelectionBundle.BundleStatus.CONFIRMED),
    )
    frozen_defaults = {}
    if config.pdf_mode == ContestExamSettings.PdfMode.PER_CANDIDATE:
        for bundle in bundles.order_by('-bundle_version').only('enrollment_id', 'status', 'draft_version'):
            frozen_defaults.setdefault(bundle.enrollment_id, bundle)
        bundles = bundles.filter(pk__in=[bundle.pk for bundle in frozen_defaults.values()])
    items = ExamBundleItem.objects.filter(
        bundle__in=bundles, problem_id__in=problem_ids, snapshot__contest_id=config.contest_id,
        snapshot__profile_id=F('bundle__enrollment__profile_id'), snapshot__problem_id=F('problem_id'),
        snapshot__submission_id=F('submission_id'),
    ).order_by('-bundle__bundle_version', 'pk').values_list(
        'bundle__enrollment_id', 'problem_id', 'bundle__status', 'bundle__draft_version', 'submission_id',
    )
    frozen = {}
    for enrollment_id, problem_id, state, version, submission_id in items:
        existing = by_cell.get((enrollment_id, problem_id))
        frozen.setdefault((enrollment_id, problem_id), (state, existing[1] if existing else version, submission_id))
    for enrollment_id, bundle in frozen_defaults.items():
        for problem_id in problem_ids:
            cell = (enrollment_id, problem_id)
            version = by_cell[cell][1] if cell in by_cell else bundle.draft_version
            frozen.setdefault(cell, (bundle.status, version, None))
    by_cell.update(frozen)
    return by_cell


def selection_target(request, contest_key, enrollment_id, problem_code):
    config, roster = _selection_scope(request, contest_key)
    enrollment = roster.filter(pk=enrollment_id).first()
    if enrollment is None:
        raise ArchiveAuthError('NOT_FOUND')
    problem = ContestProblem.objects.filter(contest_id=config.contest_id, problem__code=problem_code).first()
    if problem is None:
        raise ArchiveAuthError('NOT_FOUND')
    return config, enrollment, problem


@never_cache
@require_GET
def selection_matrix(request, contest_key):
    try:
        config, roster = _selection_scope(request, contest_key)
        room_code, exam_number, problem_code, display_name, selection_state = (request.GET.get(key, '') for key in (
            'room_code', 'exam_number', 'problem_code', 'display_name', 'selection_state',
        ))
        if len(display_name) > 255 or (selection_state and selection_state not in _SELECTION_STATES):
            raise ArchiveAuthError('INVALID_SELECTION')
        if room_code:
            roster = roster.filter(room__room_code=room_code)
        if exam_number:
            roster = roster.filter(exam_number=exam_number)
        use_real_name = config.identity_mode == ContestExamSettings.IdentityMode.REAL_NAME
        if display_name:
            field = 'real_name_snapshot' if use_real_name else 'username_snapshot'
            roster = roster.filter(**{f'{field}__icontains': display_name})
        scope = [config.contest_id, str(request.user.pk), room_code, exam_number, problem_code,
                 display_name, selection_state]
        if 'cursor' in request.GET:
            roster = roster.filter(_cursor_filter(request.GET['cursor'], scope))

        problems = ContestProblem.objects.filter(contest_id=config.contest_id)
        if problem_code:
            problems = problems.filter(problem__code=problem_code)
        columns = list(problems.order_by('order', 'pk').values_list('pk', 'problem_id', 'problem__code'))
        if problem_code and not columns:
            raise ArchiveAuthError('NOT_FOUND')
    except ArchiveAuthError as error:
        return error.as_response()

    problem_ids = [column[1] for column in columns]
    if selection_state and columns:
        scoped_states = _selected_items(config, roster, problem_ids)
        if selection_state == 'NONE':
            selected_counts = Counter(enrollment_id for enrollment_id, _ in scoped_states)
            roster = roster.exclude(pk__in=[pk for pk, count in selected_counts.items() if count == len(columns)])
        else:
            matching = {enrollment_id for (enrollment_id, _), values in scoped_states.items()
                        if values[0] == selection_state}
            roster = roster.filter(pk__in=matching)
    elif selection_state:
        roster = roster.none()

    page = list(roster.order_by('exam_number', 'pk')[:MATRIX_PAGE_SIZE + 1])
    enrollments = page[:MATRIX_PAGE_SIZE]
    next_cursor = None
    if len(page) > MATRIX_PAGE_SIZE:
        last = enrollments[-1]
        cursor_data = {'scope': scope, 'exam_number': last.exam_number, 'id': str(last.pk)}
        next_cursor = signing.dumps(cursor_data, salt=_CURSOR_SALT)

    revisions = defaultdict(list)
    for snapshot in eligible_snapshots(config, enrollments, [column[0] for column in columns]):
        revisions[(snapshot.profile_id, snapshot.problem_id)].append(snapshot)
    selected = _selected_items(config, enrollments, problem_ids)
    management_rooms = bundle_management_rooms(request.user, config.contest)
    results = []
    for enrollment in enrollments:
        cells = []
        for _, problem_id, code in columns:
            options = revisions[(enrollment.profile_id, problem_id)]
            state, version, submission_id = selected.get((enrollment.pk, problem_id), ('NONE', 0, None))
            cells.append({
                'problem_code': code,
                'selection_state': state,
                'selection_version': version,
                'selected_submission_id': submission_id,
                'revision_count': len(options),
                'eligible': bool(options),
                'recommendations': matrix_recommendations(options),
                'source_verified': None,
            })
        row = {
            'enrollment_id': str(enrollment.pk),
            'exam_number': enrollment.exam_number,
            'room_code': enrollment.room.room_code,
            'display_name': enrollment.real_name_snapshot if use_real_name else enrollment.username_snapshot,
            'cells': cells,
        }
        if management_rooms is None or enrollment.room_id in management_rooms:
            row['manage_bundles_url'] = reverse('exam_archive_bundle_management', args=[contest_key, enrollment.pk])
        results.append(row)
    return JsonResponse({'problem_codes': [column[2] for column in columns], 'results': results, 'next': next_cursor})


@never_cache
@require_GET
def eligible_submission_revisions(request, contest_key, enrollment_id, problem_code):
    try:
        config, enrollment, problem = selection_target(request, contest_key, enrollment_id, problem_code)
    except ArchiveAuthError as error:
        return error.as_response()

    state, version, selected_id = _selected_items(config, [enrollment], [problem.problem_id]).get(
        (enrollment.pk, problem.problem_id), ('NONE', 0, None),
    )
    revisions = list(eligible_snapshots(config, [enrollment], [problem.pk]))
    etag = f'"{version}"'
    can_manage = can_access(request.user, ArchiveAction.SELECTION_MANAGE, contest=config.contest,
                            enrollment=enrollment) and not selection_is_frozen(config, enrollment, problem)
    response = JsonResponse({
        'results': [serialize_revision(snapshot) for snapshot in revisions], 'selection_version': version,
        'etag': etag, 'selected_submission_id': selected_id, 'selection_state': state, 'can_manage': can_manage,
        'recommendations': matrix_recommendations(revisions),
    })
    response['ETag'] = etag
    return response


@never_cache
@require_POST
def save_submission_selection(request, contest_key, enrollment_id, problem_code):
    try:
        config, enrollment, problem = selection_target(request, contest_key, enrollment_id, problem_code)
        data = json_payload(request, required=('submission_id', 'selection_policy', 'reason'))
        if (not is_submission_id(data['submission_id']) or
                data['selection_policy'] not in ExamSelection.Policy.values or
                not isinstance(data['reason'], str) or len(data['reason']) > 1000):
            raise ArchiveAuthError('INVALID_SELECTION')
        result = save_selection(
            request.user, config, enrollment, problem, version=selection_version(request), key=idempotency_key(request),
            submission_id=data['submission_id'], policy=data['selection_policy'], reason=data['reason'],
        )
    except ArchiveAuthError as error:
        return error.as_response()
    response = JsonResponse(result)
    response['ETag'] = result['etag']
    return response
