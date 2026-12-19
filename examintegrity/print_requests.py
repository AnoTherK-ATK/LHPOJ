from uuid import UUID

from examintegrity.confirmation_auth import ArchiveAuthError
from examintegrity.models import ExamPrintJob

Mode = ExamPrintJob.PrintSelectionMode


def valid_code(value):
    return isinstance(value, str) and 0 < len(value) <= 64 and value.strip() == value


def checked_print_note(value, minimum=5):
    if not isinstance(value, str) or not minimum <= len(value.strip()) <= 1000:
        raise ArchiveAuthError('INVALID_SELECTION')
    return value.strip()


def parse_reprint_reason(value):
    return checked_print_note(value, 5)


def parse_print_selection(data):
    room = data['room_code']
    raw_ids = data['artifact_ids']
    mode = data['selection_mode']
    problem = data.get('problem_code')
    copies = data['copies_per_item']
    sort_by = data['sort_by']
    if (not valid_code(room) or not isinstance(raw_ids, list) or not 1 <= len(raw_ids) <= 500 or
            mode not in Mode.values or type(copies) is not int or not 1 <= copies <= 10 or
            sort_by not in ('EXAM_NUMBER', 'CANDIDATE_NAME') or
            (problem is not None if mode == Mode.ALL_PROBLEMS else not valid_code(problem))):
        raise ArchiveAuthError('INVALID_SELECTION')
    try:
        if any(not isinstance(value, str) or len(value) != 36 for value in raw_ids):
            raise ValueError
        artifact_ids = [UUID(value) for value in raw_ids]
        if ([value.lower() for value in raw_ids] != [str(value) for value in artifact_ids] or
                len(set(artifact_ids)) != len(artifact_ids)):
            raise ValueError
    except ValueError:
        raise ArchiveAuthError('INVALID_SELECTION') from None
    return dict(room_code=room, artifact_ids=artifact_ids, selection_mode=mode, problem_code=problem or '',
                copies_per_item=copies, sort_by=sort_by)
