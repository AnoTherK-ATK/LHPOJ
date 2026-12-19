from datetime import timezone

CANONICAL_VERSION = 'lhpoj-json-v1'


def utc_stamp(value):
    return value.astimezone(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')


def build_manifest(config, enrollment, *, mode, policy, problems, pinned, eligible_problem_ids, cutoff, display=None):
    if (not pinned or not pinned.keys() <= {problem.problem_id for problem in problems} or
            mode not in ('PER_CANDIDATE', 'PER_SUBMISSION') or (mode == 'PER_SUBMISSION' and len(pinned) != 1)):
        raise ValueError('Invalid manifest scope')

    rows, included = [], []
    for problem in problems:
        entry = pinned.get(problem.problem_id)
        if entry is None and mode == 'PER_SUBMISSION':
            continue
        row = {'ordinal': len(rows) + 1, 'problem_id': problem.problem_id, 'problem_code': problem.problem.code}
        if entry is not None:
            row.update(entry, status='INCLUDED')
            included.append(problem.problem.code)
        else:
            row['status'] = 'NOT_SELECTED' if problem.problem_id in eligible_problem_ids else 'NO_SUBMISSION'
        rows.append(row)

    identity = enrollment.real_name_snapshot if config.identity_mode == 'REAL_NAME' else enrollment.username_snapshot
    manifest = {
        'canonical_version': CANONICAL_VERSION, 'contest_id': config.contest_id, 'contest_key': config.contest.key,
        'enrollment_id': str(enrollment.pk), 'exam_number': enrollment.exam_number,
        'identity_mode': config.identity_mode,
        'identity_value': identity, 'room_id': str(enrollment.room_id), 'room_code': enrollment.room.room_code,
        'cutoff': utc_stamp(cutoff), 'mode': mode, 'selection_policy': policy, 'resolver_version': 'v1',
        'tie_break': ['received_at_desc', 'submission_id_desc'],
        'policy_version': config.policy_version, 'template_version': config.template_version,
        'problem_scope': included, 'problems': rows,
    }
    if display is not None:
        manifest['display'] = display
    return manifest
