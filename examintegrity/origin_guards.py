"""MariaDB trigger definitions for the archived submission lifecycle."""

SCORE_SEQUENCE = 'examintegrity_score_revision_seq'
_SNAPSHOT = 'examintegrity_examsourcesnapshot'
_SCORE = 'examintegrity_examscorerevision'
_BUNDLE = 'examintegrity_examselectionbundle'
_BUNDLE_ITEM = 'examintegrity_exambundleitem'
_CONFIRMATION = 'examintegrity_examcandidateconfirmation'
_INK = 'examintegrity_examcandidateink'
_CONFIRMATION_REPLAY = 'examintegrity_examconfirmationreplay'
_ASSISTANCE = 'examintegrity_examassistancerequest'
_WITNESS = 'examintegrity_examassistancewitness'
_PDF_JOB = 'examintegrity_exampdfrenderjob'
_PDF_ATTEMPT = 'examintegrity_exampdfrenderattempt'
_ARTIFACT = 'examintegrity_examartifact'
_ARTIFACT_EVIDENCE = 'examintegrity_examartifactevidence'
_SIGNING_PROFILE = 'examintegrity_examsigningprofile'
_AUDIT_OUTBOX = 'examintegrity_examauditoutbox'
_PRINT_JOB = 'examintegrity_examprintjob'
_PRINT_ITEM = 'examintegrity_examprintjobitem'
_PRINT_PACKAGE = 'examintegrity_examprintpackage'
_DENY = "SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Exam archive evidence is immutable';"


def _changed(columns, binary_columns=()):
    checks = []
    for column in columns:
        prefix = 'BINARY ' if column in binary_columns else ''
        checks.append(f'NOT ({prefix}OLD.{column} <=> {prefix}NEW.{column})')
    return ' OR '.join(checks)


def _snapshot_exists(where):
    return f'EXISTS (SELECT 1 FROM {_SNAPSHOT} AS s WHERE {where})'


def _contest_link_exists(column):
    return (
        f'EXISTS (SELECT 1 FROM judge_contestsubmission AS cs '
        f'JOIN {_SNAPSHOT} AS s ON s.submission_id = cs.submission_id '
        f'WHERE cs.{column} = {{row}}.id)'
    )


def _protect_link(table, columns, exists, binary_columns=()):
    old_link = exists.format(row='OLD')
    new_link = exists.format(row='NEW')
    changed = _changed(columns, binary_columns)
    return (
        (f'ea_{table}_bu', table, 'BEFORE', 'UPDATE',
         f'BEGIN IF ({changed}) AND ({old_link} OR {new_link}) THEN {_DENY} END IF; END'),
        (f'ea_{table}_bd', table, 'BEFORE', 'DELETE',
         f'BEGIN IF {old_link} THEN {_DENY} END IF; END'),
    )


def _append_only(table):
    body = f'BEGIN {_DENY} END'
    return (
        (f'ea_{table}_bu', table, 'BEFORE', 'UPDATE', body),
        (f'ea_{table}_bd', table, 'BEFORE', 'DELETE', body),
    )


def _pdf_attempt_guards():
    changed = _changed(('id', 'job_id', 'version', 'created_at', 'lease_expires_at'))
    return (
        ('ea_pdf_attempt_bi', _PDF_ATTEMPT, 'BEFORE', 'INSERT',
         f"BEGIN IF NEW.state <> 'RUNNING' THEN {_DENY} END IF; END"),
        ('ea_pdf_attempt_bu', _PDF_ATTEMPT, 'BEFORE', 'UPDATE',
         f"BEGIN IF OLD.state <> 'RUNNING' OR NEW.state NOT IN ('READY', 'FAILED') OR ({changed}) OR "
         "(NEW.state = 'READY' AND (NEW.finished_at < OLD.created_at OR "
         'NEW.finished_at >= OLD.lease_expires_at OR '
         'UTC_TIMESTAMP(6) >= OLD.lease_expires_at OR '
         'NOT (BINARY SHA2(NEW.unsigned_pdf_bytes, 256) <=> BINARY NEW.unsigned_pdf_sha256))) '
         f'THEN {_DENY} END IF; END'),
        ('ea_pdf_attempt_bd', _PDF_ATTEMPT, 'BEFORE', 'DELETE', f'BEGIN {_DENY} END'),
    )


def _print_job_guards():
    identity = _changed((
        'id', 'contest_id', 'room_id', 'created_by_id', 'selection_mode', 'problem_code', 'request_fingerprint',
        'idempotency_key', 'reprint_of_id', 'created_at',
    ), ('selection_mode', 'problem_code', 'request_fingerprint', 'idempotency_key'))
    valid_room = (
        'EXISTS (SELECT 1 FROM examintegrity_examroom r WHERE r.id = NEW.room_id AND r.contest_id = NEW.contest_id)'
    )
    transitions = (
        "(OLD.status = 'CREATED' AND NEW.status IN ('PREPARING', 'FAILED', 'CANCELLED')) OR "
        "(OLD.status = 'PREPARING' AND NEW.status IN ('READY_FOR_HANDOFF', 'FAILED', 'CANCELLED'))"
    )
    lineage = (
        f'EXISTS (SELECT 1 FROM {_PRINT_JOB} j JOIN {_ARTIFACT} a ON a.id = NEW.artifact_id '
        f'JOIN {_BUNDLE} b ON b.id = a.bundle_id '
        'JOIN examintegrity_candidateexamenrollment e ON e.id = b.enrollment_id '
        "WHERE j.id = NEW.job_id AND j.status = 'CREATED' AND a.state = 'VERIFIED' "
        'AND b.contest_id = j.contest_id AND e.contest_id = j.contest_id AND e.room_id = j.room_id '
        'AND a.version = NEW.pinned_artifact_version AND BINARY a.pdf_sha256 = BINARY NEW.pinned_pdf_sha256 '
        'AND BINARY e.exam_number = BINARY NEW.candidate_exam_number '
        'AND NOT EXISTS (SELECT 1 FROM examintegrity_examauditevent ev WHERE ev.contest_id = j.contest_id '
        "AND ev.aggregate_type = 'print_job' AND ev.event_type = 'PRINT_JOB_CREATED' "
        "AND ev.aggregate_id = LOWER(CONCAT_WS('-', SUBSTR(j.id, 1, 8), SUBSTR(j.id, 9, 4), "
        'SUBSTR(j.id, 13, 4), SUBSTR(j.id, 17, 4), SUBSTR(j.id, 21)))))'
    )
    return (
        ('ea_print_job_bi', _PRINT_JOB, 'BEFORE', 'INSERT',
         f"BEGIN IF NEW.status <> 'CREATED' OR NOT {valid_room} THEN {_DENY} END IF; END"),
        ('ea_print_job_bu', _PRINT_JOB, 'BEFORE', 'UPDATE',
         f'BEGIN IF ({identity}) OR (OLD.status <> NEW.status AND NOT ({transitions})) THEN {_DENY} END IF; END'),
        ('ea_print_job_bd', _PRINT_JOB, 'BEFORE', 'DELETE', f'BEGIN {_DENY} END'),
        ('ea_print_item_bi', _PRINT_ITEM, 'BEFORE', 'INSERT',
         f'BEGIN IF NEW.ordinal = 0 OR NOT {lineage} THEN {_DENY} END IF; END'),
        *_append_only(_PRINT_ITEM),
    )


def _print_package_guards():
    valid_job = f"EXISTS (SELECT 1 FROM {_PRINT_JOB} j WHERE j.id = NEW.job_id AND j.status = 'PREPARING')"
    has_package = f'EXISTS (SELECT 1 FROM {_PRINT_PACKAGE} p WHERE p.job_id = OLD.id)'
    return (
        ('ea_print_package_bi', _PRINT_PACKAGE, 'BEFORE', 'INSERT',
         f'BEGIN IF NOT {valid_job} THEN {_DENY} END IF; END'),
        ('ea_print_job_ready_bu', _PRINT_JOB, 'BEFORE', 'UPDATE',
         f"BEGIN IF NEW.status = 'READY_FOR_HANDOFF' AND NOT {has_package} THEN {_DENY} END IF; END"),
        *_append_only(_PRINT_PACKAGE),
    )


def _artifact_guards():
    changed = _changed((
        'id', 'bundle_id', 'confirmation_id', 'render_attempt_id', 'version', 'template_version', 'template_sha256',
        'canonicalizer_version', 'selection_digest', 'signing_profile_id', 'cert_fingerprint', 'trust_policy_sha256',
        'created_at', 'lease_expires_at',
    ), ('template_version', 'template_sha256', 'canonicalizer_version', 'selection_digest', 'cert_fingerprint',
        'trust_policy_sha256'))
    lineage = (
        f'EXISTS (SELECT 1 FROM {_PDF_ATTEMPT} r JOIN {_PDF_JOB} j ON j.id = r.job_id '
        f'JOIN {_CONFIRMATION} c ON c.id = j.confirmation_id JOIN {_BUNDLE} b ON b.id = c.bundle_id '
        f'JOIN {_SIGNING_PROFILE} p ON p.id = NEW.signing_profile_id '
        'JOIN examintegrity_contestexamsettings x ON x.contest_id = b.contest_id AND x.signing_profile_id = p.id '
        "WHERE r.id = NEW.render_attempt_id AND r.state = 'READY' AND c.id = NEW.confirmation_id "
        "AND b.id = NEW.bundle_id AND b.status = 'CONFIRMED' "
        "AND x.enabled AND x.phase IN ('EXAM_CLOSED', 'CONFIRMATION_OPEN') "
        'AND p.usable_from <= UTC_TIMESTAMP(6) AND UTC_TIMESTAMP(6) < p.usable_until '
        "AND ((p.mode = 'SYSTEM_MANAGED' AND BINARY p.owner_scope = 'SYSTEM') OR "
        "(p.mode = 'ORGANIZER_MANAGED' AND BINARY p.owner_scope = CONCAT('CONTEST:', b.contest_id))) "
        f'AND NOT EXISTS (SELECT 1 FROM {_BUNDLE} s WHERE s.supersedes_bundle_id = b.id) '
        'AND BINARY NEW.selection_digest = BINARY b.selection_digest '
        'AND BINARY NEW.selection_digest = BINARY c.selection_digest '
        'AND BINARY NEW.template_version = BINARY b.template_version '
        'AND BINARY NEW.template_sha256 = BINARY r.template_sha256 '
        'AND BINARY NEW.canonicalizer_version = BINARY b.canonicalizer_version '
        'AND BINARY NEW.cert_fingerprint = BINARY p.cert_fingerprint '
        "AND p.trust_policy_version LIKE 'test-%')"
    )
    evidence = (
        f'EXISTS (SELECT 1 FROM {_ARTIFACT_EVIDENCE} e JOIN {_PDF_ATTEMPT} r ON r.id = NEW.render_attempt_id '
        'WHERE e.artifact_id = OLD.id AND BINARY e.signed_pdf_sha256 = BINARY NEW.pdf_sha256 '
        'AND NEW.page_count = r.page_count)'
    )
    active = (
        "((OLD.state = 'SIGNING' AND NEW.state IN ('VERIFYING', 'FAILED')) OR "
        "(OLD.state = 'VERIFYING' AND NEW.state IN ('TEST_VERIFIED', 'FAILED')))"
    )
    settled = (
        "NEW.state = 'TEST_VERIFIED' AND (NEW.finished_at < OLD.created_at OR "
        'UTC_TIMESTAMP(6) >= OLD.lease_expires_at OR NOT ' + evidence + ')'
    )
    valid_report = (
        f'EXISTS (SELECT 1 FROM {_ARTIFACT} a JOIN {_PDF_ATTEMPT} r ON r.id = a.render_attempt_id '
        "WHERE a.id = NEW.artifact_id AND a.state = 'VERIFYING' "
        "AND JSON_UNQUOTE(JSON_EXTRACT(NEW.validation_report, '$.operation')) = "
        "LOWER(CONCAT_WS('-', SUBSTR(a.id, 1, 8), SUBSTR(a.id, 9, 4), SUBSTR(a.id, 13, 4), "
        'SUBSTR(a.id, 17, 4), SUBSTR(a.id, 21))) '
        "AND BINARY JSON_UNQUOTE(JSON_EXTRACT(NEW.validation_report, '$.signed_sha256')) = "
        'BINARY NEW.signed_pdf_sha256 '
        "AND BINARY JSON_UNQUOTE(JSON_EXTRACT(NEW.validation_report, '$.unsigned_sha256')) = "
        'BINARY r.unsigned_pdf_sha256 '
        "AND BINARY JSON_UNQUOTE(JSON_EXTRACT(NEW.validation_report, '$.policy_sha256')) = "
        'BINARY a.trust_policy_sha256 '
        "AND BINARY JSON_UNQUOTE(JSON_EXTRACT(NEW.validation_report, '$.cert_fingerprint')) = "
        'BINARY a.cert_fingerprint)'
    )
    return (
        ('ea_artifact_bi', _ARTIFACT, 'BEFORE', 'INSERT',
         f"BEGIN IF NEW.state <> 'SIGNING' OR NEW.lease_expires_at IS NULL OR "
         f'NEW.lease_expires_at <= NEW.created_at OR NOT {lineage} THEN {_DENY} END IF; END'),
        ('ea_artifact_bu', _ARTIFACT, 'BEFORE', 'UPDATE',
         f'BEGIN IF ({changed}) OR NOT {active} OR ({settled}) THEN {_DENY} END IF; END'),
        ('ea_artifact_bd', _ARTIFACT, 'BEFORE', 'DELETE', f'BEGIN {_DENY} END'),
        ('ea_artifact_evidence_bi', _ARTIFACT_EVIDENCE, 'BEFORE', 'INSERT',
         f'BEGIN IF NOT {valid_report} OR '
         'NOT (BINARY SHA2(NEW.signed_pdf_bytes, 256) <=> BINARY NEW.signed_pdf_sha256) OR '
         "NOT (JSON_UNQUOTE(JSON_EXTRACT(NEW.validation_report, '$.outcome')) <=> 'TEST_VERIFIED') OR "
         "NOT (JSON_UNQUOTE(JSON_EXTRACT(NEW.validation_report, '$.realm')) <=> 'TEST') "
         f'THEN {_DENY} END IF; END'),
    )


def _score_trigger(table, columns, submission, status, result, scope):
    changed = _changed(columns)
    body = (
        f'BEGIN IF ({changed}) THEN '
        f'INSERT INTO {_SCORE} (id, snapshot_id, revision, points, status, result, created_at, score_scope) '
        f"SELECT REPLACE(UUID(), '-', ''), s.id, NEXT VALUE FOR {SCORE_SEQUENCE}, "
        f"NEW.points, {status}, {result}, UTC_TIMESTAMP(6), '{scope}' FROM {_SNAPSHOT} AS s "
        f'WHERE s.submission_id = {submission}; END IF; END'
    )
    return (f'ea_{table}_au', table, 'AFTER', 'UPDATE', body)


def _bundle_guards():
    lock_fields = ('id', 'contest_id', 'enrollment_id', 'mode', 'bundle_version', 'draft_version', 'policy_version',
                   'template_version', 'selection_digest', 'supersedes_bundle_id', 'canonicalizer_version', 'manifest')
    binary_fields = (
        'mode', 'policy_version', 'template_version', 'selection_digest', 'canonicalizer_version', 'manifest',
    )
    changed = _changed(lock_fields, binary_fields)
    confirm = (
        "OLD.status = 'FROZEN' AND NEW.status = 'CONFIRMED' AND EXISTS ("
        'SELECT 1 FROM examintegrity_examcandidateconfirmation AS c WHERE c.bundle_id = OLD.id '
        'AND BINARY c.selection_digest = BINARY OLD.selection_digest)'
    )
    frozen = "OLD.status IN ('FROZEN', 'CONFIRMED')"
    item_exists = f"EXISTS (SELECT 1 FROM {_BUNDLE} AS b WHERE b.id = {{row}}.bundle_id AND b.status <> 'DRAFT')"
    old_item, new_item = item_exists.format(row='OLD'), item_exists.format(row='NEW')
    return (
        (f'ea_{_BUNDLE}_bi', _BUNDLE, 'BEFORE', 'INSERT', f"BEGIN IF NEW.status <> 'DRAFT' THEN {_DENY} END IF; END"),
        (f'ea_{_BUNDLE}_bu', _BUNDLE, 'BEFORE', 'UPDATE',
         f'BEGIN IF {frozen} AND (({changed}) OR NOT (OLD.status = NEW.status OR ({confirm}))) '
         f'THEN {_DENY} END IF; END'),
        (f'ea_{_BUNDLE}_bd', _BUNDLE, 'BEFORE', 'DELETE', f'BEGIN IF {frozen} THEN {_DENY} END IF; END'),
        (f'ea_{_BUNDLE_ITEM}_bi', _BUNDLE_ITEM, 'BEFORE', 'INSERT', f'BEGIN IF {new_item} THEN {_DENY} END IF; END'),
        (f'ea_{_BUNDLE_ITEM}_bu', _BUNDLE_ITEM, 'BEFORE', 'UPDATE',
         f'BEGIN IF {old_item} OR {new_item} THEN {_DENY} END IF; END'),
        (f'ea_{_BUNDLE_ITEM}_bd', _BUNDLE_ITEM, 'BEFORE', 'DELETE', f'BEGIN IF {old_item} THEN {_DENY} END IF; END'),
    )


def _confirmation_transition_guard():
    evidence = (
        f'EXISTS (SELECT 1 FROM {_CONFIRMATION} AS c WHERE c.bundle_id = OLD.id '
        'AND BINARY c.selection_digest = BINARY OLD.selection_digest AND ('
        f"c.method = 'ASSISTED' OR (c.method = 'CANDIDATE' AND EXISTS ("
        f'SELECT 1 FROM {_INK} AS i JOIN {_CONFIRMATION_REPLAY} AS r ON r.confirmation_id = i.confirmation_id '
        'WHERE i.confirmation_id = c.id AND r.actor_id = c.candidate_user_id AND r.contest_id = OLD.contest_id '
        'AND BINARY SHA2(i.png_bytes, 256) = BINARY c.signature_sha256))))'
    )
    return (
        'ea_bundle_confirmation_bu', _BUNDLE, 'BEFORE', 'UPDATE',
        "BEGIN IF NEW.status = 'CONFIRMED' AND OLD.status <> 'CONFIRMED' "
        f"AND (OLD.status <> 'FROZEN' OR NOT ({evidence})) THEN {_DENY} END IF; END",
    )


def _assisted_confirmation_guard():
    matching_proof = (
        f'SELECT 1 FROM {_CONFIRMATION} AS c '
        f'JOIN {_WITNESS} AS w ON w.event_id = c.witness_event_id '
        f'JOIN {_ASSISTANCE} AS a ON a.id = w.assistance_id '
        f'JOIN {_CONFIRMATION_REPLAY} AS r ON r.confirmation_id = c.id '
        'JOIN examintegrity_examauditevent AS pe ON pe.id = a.proctor_event_id '
        'JOIN examintegrity_examauditevent AS we ON we.id = w.event_id '
        'JOIN examintegrity_candidateexamenrollment AS e ON e.id = OLD.enrollment_id '
        'JOIN judge_profile AS p ON p.id = e.profile_id '
        f'LEFT JOIN {_INK} AS i ON i.confirmation_id = c.id '
        "WHERE c.bundle_id = OLD.id AND c.method = 'ASSISTED' AND a.bundle_id = OLD.id "
        'AND BINARY a.selection_digest = BINARY OLD.selection_digest '
        'AND c.proctor_id = a.proctor_id AND c.witness_id = w.witness_id AND c.candidate_user_id = p.user_id '
        'AND a.proctor_id <> w.witness_id AND BINARY a.proctor_session_hash <> BINARY w.session_hash '
        'AND r.actor_id = a.proctor_id AND r.contest_id = OLD.contest_id '
        "AND pe.event_type = 'CONFIRM_ASSIST_REQUESTED' AND we.event_type = 'WITNESS_ACK' "
        'AND pe.actor_id = a.proctor_id AND we.actor_id = w.witness_id '
        'AND pe.contest_id = OLD.contest_id AND we.contest_id = OLD.contest_id '
        'AND pe.room_id = e.room_id AND we.room_id = e.room_id '
        "AND ((a.method = 'CANDIDATE_UNABLE_TO_SIGN' AND c.signature_sha256 = '' AND i.confirmation_id IS NULL) OR "
        "(a.method = 'CANDIDATE_SIGNS_ON_PROCTOR_DEVICE' AND BINARY c.signature_sha256 = BINARY a.signature_sha256 "
        'AND BINARY SHA2(i.png_bytes, 256) = BINARY a.signature_sha256 '
        'AND BINARY SHA2(i.strokes_bytes, 256) = BINARY SHA2(a.strokes_bytes, 256)))'
    )
    return (
        'ea_bundle_assisted_confirmation_bu', _BUNDLE, 'BEFORE', 'UPDATE',
        "BEGIN IF NEW.status = 'CONFIRMED' AND OLD.status = 'FROZEN' "
        f"AND EXISTS (SELECT 1 FROM {_CONFIRMATION} WHERE bundle_id = OLD.id AND method = 'ASSISTED') "
        f'AND NOT EXISTS ({matching_proof}) THEN {_DENY} END IF; END',
    )


TRIGGERS = (
    *_append_only(_SNAPSHOT),
    *_append_only('examintegrity_examauditevent'),
    *_append_only('examintegrity_examintegrityincident'),
    *_append_only('examintegrity_examintegrityscan'),
    ('ea_audit_outbox_bd', _AUDIT_OUTBOX, 'BEFORE', 'DELETE', f'BEGIN {_DENY} END'),
    ('ea_audit_outbox_bu', _AUDIT_OUTBOX, 'BEFORE', 'UPDATE',
     f"BEGIN IF OLD.delivery_status = 'DELIVERED' OR {_changed(('id', 'event_id'))} THEN {_DENY} END IF; END"),
    *_append_only(_SCORE),
    *_append_only('examintegrity_examselectionreplay'),
    *_append_only('examintegrity_examartifactdisposition'),
    *_append_only(_CONFIRMATION),
    *_append_only(_INK),
    *_append_only(_CONFIRMATION_REPLAY),
    *_append_only(_ASSISTANCE),
    *_append_only(_WITNESS),
    *_append_only(_PDF_JOB),
    *_pdf_attempt_guards(),
    *_append_only(_SIGNING_PROFILE),
    *_append_only(_ARTIFACT_EVIDENCE),
    *_artifact_guards(),
    *_print_job_guards(),
    *_print_package_guards(),
    *_bundle_guards(),
    _confirmation_transition_guard(),
    _assisted_confirmation_guard(),
    *_protect_link(
        'judge_submission', ('id', 'user_id', 'problem_id', 'language_id', 'date', 'contest_object_id'),
        _snapshot_exists('s.submission_id = {row}.id'),
    ),
    *_protect_link(
        'judge_submissionsource', ('id', 'submission_id', 'source'),
        _snapshot_exists('s.submission_id = {row}.submission_id'), ('source',),
    ),
    *_protect_link(
        'judge_contestsubmission', ('id', 'submission_id', 'problem_id', 'participation_id'),
        _snapshot_exists('s.submission_id = {row}.submission_id'),
    ),
    *_protect_link(
        'judge_contestparticipation', ('id', 'contest_id', 'user_id', 'virtual'),
        _contest_link_exists('participation_id'),
    ),
    *_protect_link(
        'judge_contestproblem', ('id', 'contest_id', 'problem_id'),
        _contest_link_exists('problem_id'),
    ),
    *_protect_link(
        'judge_profile', ('id', 'user_id'), _snapshot_exists('s.profile_id = {row}.id'),
    ),
    *_protect_link(
        'examintegrity_candidateexamenrollment',
        ('id', 'contest_id', 'participation_id', 'profile_id', 'room_id', 'exam_number',
         'real_name_snapshot', 'username_snapshot', 'identity_snapshot_hash'),
        _snapshot_exists('s.contest_id = {row}.contest_id AND s.profile_id = {row}.profile_id'),
        ('exam_number', 'real_name_snapshot', 'username_snapshot', 'identity_snapshot_hash'),
    ),
    *_protect_link(
        'examintegrity_examroom', ('id', 'contest_id', 'room_code'),
        'EXISTS (SELECT 1 FROM examintegrity_candidateexamenrollment AS e '
        f'JOIN {_SNAPSHOT} AS s ON s.contest_id = e.contest_id AND s.profile_id = e.profile_id '
        'WHERE e.room_id = {row}.id)', ('room_code',),
    ),
    _score_trigger('judge_submission', ('points', 'status', 'result', 'rejudged_date'),
                   'NEW.id', 'NEW.status', "COALESCE(NEW.result, '')", 'SUBMISSION'),
    _score_trigger('judge_contestsubmission', ('points',),
                   'NEW.submission_id', "''", "''", 'CONTEST'),
)
