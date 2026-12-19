import uuid

from django.conf import settings
from django.db import models
from django.db.models import F, Q


class UUIDBaseModel(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    class Meta:
        abstract = True


class ContestExamSettings(UUIDBaseModel):
    class PdfMode(models.TextChoices):
        PER_CANDIDATE = 'PER_CANDIDATE', 'PER_CANDIDATE'
        PER_SUBMISSION = 'PER_SUBMISSION', 'PER_SUBMISSION'

    class IdentityMode(models.TextChoices):
        USERNAME = 'USERNAME', 'USERNAME'
        REAL_NAME = 'REAL_NAME', 'REAL_NAME'

    class ExamPhase(models.TextChoices):
        SCHEDULED = 'SCHEDULED', 'Scheduled'
        RUNNING = 'RUNNING', 'Running'
        HOLD = 'HOLD', 'HOLD'
        EXAM_CLOSED = 'EXAM_CLOSED', 'EXAM_CLOSED'
        CONFIRMATION_OPEN = 'CONFIRMATION_OPEN', 'CONFIRMATION_OPEN'
        ARCHIVED = 'ARCHIVED', 'ARCHIVED'

    contest = models.OneToOneField('judge.Contest', on_delete=models.PROTECT, related_name='exam_settings')
    enabled = models.BooleanField(default=False)
    pdf_mode = models.CharField(max_length=32, choices=PdfMode.choices, default=PdfMode.PER_CANDIDATE)
    identity_mode = models.CharField(max_length=32, choices=IdentityMode.choices, default=IdentityMode.USERNAME)
    candidate_can_choose = models.BooleanField(default=False)
    policy_version = models.CharField(max_length=64)
    template_version = models.CharField(max_length=64)
    signing_profile = models.ForeignKey(
        'ExamSigningProfile',
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name='+',
    )
    phase = models.CharField(max_length=32, choices=ExamPhase.choices, default=ExamPhase.SCHEDULED)
    effective_end_at = models.DateTimeField(null=True, blank=True)
    phase_updated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = 'Contest Exam Setting'
        verbose_name_plural = 'Contest Exam Settings'


class ExamRoom(UUIDBaseModel):
    contest = models.ForeignKey('judge.Contest', on_delete=models.PROTECT, related_name='+')
    room_code = models.CharField(max_length=64)
    display_name = models.CharField(max_length=255, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['contest', 'room_code'],
                name='exm_room_cnt_code_uq',
            ),
        ]


class CandidateExamEnrollment(UUIDBaseModel):
    contest = models.ForeignKey('judge.Contest', on_delete=models.PROTECT, related_name='+')
    participation = models.ForeignKey('judge.ContestParticipation', on_delete=models.PROTECT, related_name='+')
    profile = models.ForeignKey('judge.Profile', on_delete=models.PROTECT, related_name='+')
    room = models.ForeignKey('ExamRoom', on_delete=models.PROTECT, related_name='enrollments')
    exam_number = models.CharField(max_length=64)
    real_name_snapshot = models.CharField(max_length=255, blank=True)
    username_snapshot = models.CharField(max_length=150)
    identity_snapshot_hash = models.CharField(max_length=64)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['contest', 'profile'],
                name='exm_enr_cnt_prof_uq',
            ),
            models.UniqueConstraint(
                fields=['contest', 'exam_number'],
                name='exm_enr_cnt_num_uq',
            ),
        ]


class ExamRoleAssignment(UUIDBaseModel):
    class RoleScope(models.TextChoices):
        CONTEST = 'CONTEST', 'CONTEST'
        ROOM = 'ROOM', 'ROOM'

    contest = models.ForeignKey('judge.Contest', on_delete=models.PROTECT, related_name='+')
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    room = models.ForeignKey('ExamRoom', null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    role = models.CharField(max_length=64)
    scope = models.CharField(max_length=32, choices=RoleScope.choices)
    granted_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                check=Q(scope='CONTEST', room__isnull=True) | Q(scope='ROOM', room__isnull=False),
                name='exm_role_scope_room_ck',
            ),
        ]
        indexes = [
            models.Index(
                fields=['actor', 'contest', 'room'],
                name='exm_role_act_cnt_rm_idx',
            ),
        ]


class ExamSourceSnapshot(UUIDBaseModel):
    submission = models.OneToOneField(
        'judge.Submission',
        on_delete=models.PROTECT,
        related_name='exam_source_snapshot',
    )
    contest = models.ForeignKey('judge.Contest', on_delete=models.PROTECT, related_name='+')
    profile = models.ForeignKey('judge.Profile', on_delete=models.PROTECT, related_name='+')
    problem = models.ForeignKey('judge.Problem', on_delete=models.PROTECT, related_name='+')
    received_at = models.DateTimeField()
    encoding = models.CharField(max_length=32, default='UTF-8')
    source_sha256 = models.CharField(max_length=64)
    byte_length = models.PositiveIntegerField()
    origin_metadata_hash = models.CharField(max_length=64)
    origin_version = models.CharField(max_length=64)
    storage_ref = models.CharField(max_length=512, blank=True)
    source_bytes = models.BinaryField(null=True, blank=True, editable=False)

    class Meta:
        constraints = [
            models.CheckConstraint(
                check=~Q(storage_ref='') | Q(source_bytes__isnull=False),
                name='exm_src_inline_or_ref_ck',
            ),
        ]
        indexes = [
            models.Index(
                fields=['contest', 'profile', 'problem', 'received_at', 'submission'],
                name='exm_src_lookup_idx',
            ),
        ]


class ExamScoreRevision(UUIDBaseModel):
    class ScoreScope(models.TextChoices):
        SUBMISSION = 'SUBMISSION', 'Submission'
        CONTEST = 'CONTEST', 'Contest'

    snapshot = models.ForeignKey('ExamSourceSnapshot', on_delete=models.PROTECT, related_name='score_revisions')
    revision = models.PositiveIntegerField()
    score_scope = models.CharField(max_length=10, choices=ScoreScope.choices, default=ScoreScope.SUBMISSION)
    points = models.FloatField(null=True, blank=True)
    status = models.CharField(max_length=2)
    result = models.CharField(max_length=3, blank=True)
    created_at = models.DateTimeField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['snapshot', 'revision'],
                name='exm_scr_snap_rev_uq',
            ),
        ]


class ExamJudgeDispatch(UUIDBaseModel):
    snapshot = models.OneToOneField('ExamSourceSnapshot', on_delete=models.PROTECT, related_name='judge_dispatch')
    preferred_judge = models.CharField(max_length=50, blank=True)
    next_attempt_at = models.DateTimeField(null=True)
    dispatched_at = models.DateTimeField(null=True)

    class Meta:
        indexes = [models.Index(fields=['dispatched_at', 'next_attempt_at'], name='exm_judge_pending_idx')]


class ExamSelection(UUIDBaseModel):
    class Policy(models.TextChoices):
        MANUAL = 'MANUAL', 'Manual'
        LAST_BEFORE_DEADLINE = 'LAST_BEFORE_DEADLINE', 'Last before deadline'
        HIGHEST_SCORE = 'HIGHEST_SCORE', 'Highest score'

    enrollment = models.ForeignKey('CandidateExamEnrollment', on_delete=models.PROTECT, related_name='selections')
    contest_problem = models.ForeignKey('judge.ContestProblem', on_delete=models.PROTECT, related_name='+')
    snapshot = models.ForeignKey('ExamSourceSnapshot', on_delete=models.PROTECT, related_name='+')
    version = models.PositiveIntegerField(default=1)
    selection_policy = models.CharField(max_length=24, choices=Policy.choices)
    reason = models.CharField(max_length=1000)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    score_snapshot = models.CharField(max_length=64, blank=True)
    score_revision = models.ForeignKey('ExamScoreRevision', null=True, blank=True,
                                       on_delete=models.PROTECT, related_name='+')
    updated_at = models.DateTimeField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['enrollment', 'contest_problem'], name='exm_selection_cell_uq'),
            models.CheckConstraint(check=Q(version__gte=1), name='exm_selection_version_ck'),
        ]


class ExamSelectionReplay(UUIDBaseModel):
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    contest = models.ForeignKey('judge.Contest', on_delete=models.PROTECT, related_name='+')
    key_digest = models.CharField(max_length=64)
    fingerprint = models.CharField(max_length=64)
    response = models.JSONField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['actor', 'contest', 'key_digest'], name='exm_selection_replay_uq'),
        ]


class ExamSelectionBundle(UUIDBaseModel):
    class BundleStatus(models.TextChoices):
        DRAFT = 'DRAFT', 'DRAFT'
        FROZEN = 'FROZEN', 'FROZEN'
        CONFIRMED = 'CONFIRMED', 'CONFIRMED'

    contest = models.ForeignKey('judge.Contest', on_delete=models.PROTECT, related_name='+')
    enrollment = models.ForeignKey('CandidateExamEnrollment', on_delete=models.PROTECT, related_name='bundles')
    mode = models.CharField(max_length=32, choices=ContestExamSettings.PdfMode.choices)
    bundle_version = models.PositiveIntegerField()
    draft_version = models.PositiveIntegerField(default=1)
    status = models.CharField(max_length=32, choices=BundleStatus.choices, default=BundleStatus.DRAFT)
    policy_version = models.CharField(max_length=64)
    template_version = models.CharField(max_length=64)
    selection_digest = models.CharField(max_length=64, blank=True)
    supersedes_bundle = models.ForeignKey(
        'self',
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name='+',
    )
    canonicalizer_version = models.CharField(max_length=64)
    manifest = models.JSONField(default=dict)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['contest', 'enrollment', 'mode', 'bundle_version'],
                name='exm_bdl_cnt_enr_mod_ver_uq',
            ),
            models.CheckConstraint(
                check=Q(bundle_version__gte=1, draft_version__gte=1),
                name='exm_bdl_versions_ck',
            ),
            models.UniqueConstraint(fields=['supersedes_bundle'], name='exm_bdl_successor_uq'),
        ]


class ExamBundleItem(UUIDBaseModel):
    bundle = models.ForeignKey('ExamSelectionBundle', on_delete=models.PROTECT, related_name='items')
    ordinal = models.PositiveIntegerField()
    snapshot = models.ForeignKey('ExamSourceSnapshot', on_delete=models.PROTECT, related_name='+')
    problem = models.ForeignKey('judge.Problem', on_delete=models.PROTECT, related_name='+')
    submission = models.ForeignKey('judge.Submission', on_delete=models.PROTECT, related_name='+')
    source_sha256 = models.CharField(max_length=64)
    score_revision = models.ForeignKey(
        'ExamScoreRevision',
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name='+',
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['bundle', 'ordinal'],
                name='exm_bitm_bdl_ord_uq',
            ),
            models.UniqueConstraint(
                fields=['bundle', 'snapshot'],
                name='exm_bitm_bdl_snap_uq',
            ),
            models.UniqueConstraint(
                fields=['bundle', 'problem'],
                name='exm_bitm_bdl_prob_uq',
            ),
        ]


class ExamCandidateConfirmation(UUIDBaseModel):
    class ConfirmationMethod(models.TextChoices):
        CANDIDATE = 'CANDIDATE', 'Candidate'
        ASSISTED = 'ASSISTED', 'ASSISTED'

    bundle = models.OneToOneField('ExamSelectionBundle', on_delete=models.PROTECT, related_name='confirmation')
    selection_digest = models.CharField(max_length=64)
    method = models.CharField(max_length=32, choices=ConfirmationMethod.choices)
    candidate_user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    proctor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name='+',
    )
    witness = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name='+',
    )
    signature_ref = models.CharField(max_length=512, blank=True)
    signature_sha256 = models.CharField(max_length=64, blank=True)
    consent_version = models.CharField(max_length=64)
    confirmed_at = models.DateTimeField()
    auth_proof_hash = models.CharField(max_length=64)
    witness_event = models.ForeignKey(
        'ExamAuditEvent',
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name='+',
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                check=(
                    Q(
                        method='CANDIDATE',
                        proctor__isnull=True,
                        witness__isnull=True,
                        witness_event__isnull=True,
                    ) & ~Q(signature_ref='') & ~Q(signature_sha256='') | (
                        Q(
                            method='ASSISTED',
                            proctor__isnull=False,
                            witness__isnull=False,
                            witness_event__isnull=False,
                        ) & ~Q(proctor=F('witness'))
                    )
                ),
                name='exm_conf_method_witness_ck',
            ),
            models.CheckConstraint(
                check=(Q(signature_ref='', signature_sha256='') | (~Q(signature_ref='') & ~Q(signature_sha256=''))),
                name='exm_conf_signature_pair_ck',
            ),
        ]


class ExamCandidateInk(models.Model):
    confirmation = models.OneToOneField(
        ExamCandidateConfirmation, on_delete=models.PROTECT, primary_key=True, related_name='ink',
    )
    png_bytes = models.BinaryField(editable=False)
    strokes_bytes = models.BinaryField(editable=False)


class ExamConfirmationReplay(UUIDBaseModel):
    confirmation = models.OneToOneField(ExamCandidateConfirmation, on_delete=models.PROTECT, related_name='replay')
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    contest = models.ForeignKey('judge.Contest', on_delete=models.PROTECT, related_name='+')
    key_digest = models.CharField(max_length=64)
    fingerprint = models.CharField(max_length=64)
    challenge_nonce_digest = models.CharField(max_length=64, unique=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['actor', 'contest', 'key_digest'], name='exm_con_replay_act_cnt_key_uq'),
        ]


class ExamAssistanceRequest(UUIDBaseModel):
    class Method(models.TextChoices):
        CANDIDATE_SIGNS_ON_PROCTOR_DEVICE = 'CANDIDATE_SIGNS_ON_PROCTOR_DEVICE', 'Candidate signs on proctor device'
        CANDIDATE_UNABLE_TO_SIGN = 'CANDIDATE_UNABLE_TO_SIGN', 'Candidate unable to sign'

    bundle = models.ForeignKey(ExamSelectionBundle, on_delete=models.PROTECT, related_name='assistance_requests')
    proctor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    proctor_event = models.OneToOneField('ExamAuditEvent', on_delete=models.PROTECT, related_name='assistance_request')
    proctor_session_hash = models.CharField(max_length=64)
    selection_digest = models.CharField(max_length=64)
    method = models.CharField(max_length=40, choices=Method.choices)
    reason = models.CharField(max_length=1000)
    candidate_presence_description = models.CharField(max_length=1000)
    fingerprint = models.CharField(max_length=64)
    png_bytes = models.BinaryField(null=True)
    strokes_bytes = models.BinaryField(null=True)
    signature_sha256 = models.CharField(max_length=64, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['bundle', 'proctor', 'fingerprint'], name='exm_assist_request_fingerprint_uq',
            ),
            models.CheckConstraint(
                check=(
                    Q(method='CANDIDATE_UNABLE_TO_SIGN', png_bytes__isnull=True, strokes_bytes__isnull=True,
                      signature_sha256='') |
                    (Q(method='CANDIDATE_SIGNS_ON_PROCTOR_DEVICE',
                       png_bytes__isnull=False, strokes_bytes__isnull=False) & ~Q(signature_sha256=''))
                ),
                name='exm_assist_request_method_ink_ck',
            ),
        ]


class ExamAssistanceWitness(models.Model):
    assistance = models.OneToOneField(ExamAssistanceRequest, on_delete=models.PROTECT, primary_key=True,
                                      related_name='witness_ack')
    event = models.OneToOneField('ExamAuditEvent', on_delete=models.PROTECT, related_name='assistance_witness')
    witness = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    session_hash = models.CharField(max_length=64)
    note = models.CharField(max_length=1000)


class ExamSigningProfile(UUIDBaseModel):
    class SigningMode(models.TextChoices):
        SYSTEM_MANAGED = 'SYSTEM_MANAGED', 'SYSTEM_MANAGED'
        ORGANIZER_MANAGED = 'ORGANIZER_MANAGED', 'ORGANIZER_MANAGED'

    owner_scope = models.CharField(max_length=64)
    mode = models.CharField(max_length=32, choices=SigningMode.choices)
    version = models.PositiveIntegerField()
    signer_key_ref = models.CharField(max_length=512)
    cert_fingerprint = models.CharField(max_length=128)
    trust_policy_version = models.CharField(max_length=64)
    usable_from = models.DateTimeField()
    usable_until = models.DateTimeField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['owner_scope', 'mode', 'version'],
                name='exm_sign_prof_sc_md_vr_uq',
            ),
        ]


class ExamPdfRenderJob(UUIDBaseModel):
    confirmation = models.OneToOneField(ExamCandidateConfirmation, on_delete=models.PROTECT, related_name='pdf_job')
    event = models.OneToOneField('ExamAuditEvent', on_delete=models.PROTECT, related_name='pdf_job')


class ExamPdfRenderAttempt(UUIDBaseModel):
    class State(models.TextChoices):
        RUNNING = 'RUNNING', 'Running'
        READY = 'READY', 'Ready for signing'
        FAILED = 'FAILED', 'Failed'

    job = models.ForeignKey(ExamPdfRenderJob, on_delete=models.PROTECT, related_name='attempts')
    version = models.PositiveIntegerField()
    state = models.CharField(max_length=16, choices=State.choices, default=State.RUNNING)
    created_at = models.DateTimeField()
    lease_expires_at = models.DateTimeField()
    finished_at = models.DateTimeField(null=True)
    error_code = models.CharField(max_length=40, blank=True)
    page_count = models.PositiveIntegerField(default=0)
    template_sha256 = models.CharField(max_length=64, blank=True)
    source_context_sha256 = models.CharField(max_length=64, blank=True)
    unsigned_pdf_sha256 = models.CharField(max_length=64, blank=True)
    unsigned_pdf_bytes = models.BinaryField(null=True, editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['job', 'version'], name='exm_pdf_job_version_uq'),
            models.CheckConstraint(check=Q(version__gte=1, lease_expires_at__gt=F('created_at')),
                                   name='exm_pdf_version_lease_ck'),
            models.CheckConstraint(
                check=(
                    Q(state='READY', finished_at__isnull=False, unsigned_pdf_bytes__isnull=False, page_count__gt=0,
                      error_code='') & ~Q(template_sha256='') & ~Q(source_context_sha256='') &
                    ~Q(unsigned_pdf_sha256='') |
                    (Q(unsigned_pdf_bytes__isnull=True, page_count=0, unsigned_pdf_sha256='', template_sha256='',
                       source_context_sha256='') & (Q(state='RUNNING', finished_at__isnull=True, error_code='') |
                                                    (Q(state='FAILED', finished_at__isnull=False) & ~Q(error_code=''))))
                ),
                name='exm_pdf_attempt_state_ck',
            ),
        ]


class ExamArtifact(UUIDBaseModel):
    class ArtifactState(models.TextChoices):
        RENDERING = 'RENDERING', 'RENDERING'
        SIGNING = 'SIGNING', 'SIGNING'
        VERIFYING = 'VERIFYING', 'VERIFYING'
        VERIFIED = 'VERIFIED', 'VERIFIED'
        TEST_VERIFIED = 'TEST_VERIFIED', 'Test verified'
        FAILED = 'FAILED', 'FAILED'

    bundle = models.ForeignKey('ExamSelectionBundle', on_delete=models.PROTECT, related_name='artifacts')
    confirmation = models.ForeignKey(
        'ExamCandidateConfirmation',
        on_delete=models.PROTECT,
        related_name='artifacts',
    )
    render_attempt = models.ForeignKey(ExamPdfRenderAttempt, on_delete=models.PROTECT, null=True,
                                       related_name='artifacts')
    version = models.PositiveIntegerField()
    template_version = models.CharField(max_length=64)
    template_sha256 = models.CharField(max_length=64, blank=True)
    canonicalizer_version = models.CharField(max_length=64, blank=True)
    selection_digest = models.CharField(max_length=64)
    final_pdf_ref = models.CharField(max_length=512, blank=True)
    pdf_sha256 = models.CharField(max_length=64, blank=True)
    signing_profile = models.ForeignKey(
        'ExamSigningProfile',
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name='+',
    )
    cert_fingerprint = models.CharField(max_length=128, blank=True)
    trust_policy_sha256 = models.CharField(max_length=64, blank=True)
    validation_report_ref = models.CharField(max_length=512, blank=True)
    state = models.CharField(max_length=32, choices=ArtifactState.choices)
    page_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField()
    lease_expires_at = models.DateTimeField(null=True)
    finished_at = models.DateTimeField(null=True)
    failure_code = models.CharField(max_length=48, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['bundle', 'version'],
                name='exm_art_bdl_ver_uq',
            ),
            models.CheckConstraint(
                check=(
                    ~Q(state='VERIFIED') | (
                        ~Q(final_pdf_ref='') & ~Q(pdf_sha256='') & ~Q(cert_fingerprint='') &
                        ~Q(validation_report_ref='') & Q(page_count__gt=0, signing_profile__isnull=False)
                    )
                ),
                name='exm_art_verified_fields_ck',
            ),
            models.CheckConstraint(
                check=(
                    ~Q(state='TEST_VERIFIED') | (
                        Q(render_attempt__isnull=False, signing_profile__isnull=False, finished_at__isnull=False,
                          page_count__gt=0, failure_code='') & ~Q(final_pdf_ref='') & ~Q(pdf_sha256='') &
                        ~Q(cert_fingerprint='') & ~Q(validation_report_ref='') & ~Q(template_sha256='') &
                        ~Q(canonicalizer_version='') & ~Q(trust_policy_sha256='')
                    )
                ),
                name='exm_art_test_verified_ck',
            ),
        ]


class ExamArtifactEvidence(models.Model):
    artifact = models.OneToOneField(ExamArtifact, on_delete=models.PROTECT, primary_key=True, related_name='evidence')
    signed_pdf_bytes = models.BinaryField(editable=False)
    signed_pdf_sha256 = models.CharField(max_length=64)
    validation_report = models.JSONField()
    validation_sha256 = models.CharField(max_length=64)


class ExamArtifactDisposition(UUIDBaseModel):
    class DispositionKind(models.TextChoices):
        SUPERSEDE = 'SUPERSEDE', 'SUPERSEDE'
        REVOKE = 'REVOKE', 'REVOKE'
        HOLD = 'HOLD', 'HOLD'
        RELEASE = 'RELEASE', 'RELEASE'

    artifact = models.ForeignKey('ExamArtifact', on_delete=models.PROTECT, related_name='dispositions')
    kind = models.CharField(max_length=32, choices=DispositionKind.choices)
    reason = models.TextField()
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    timestamp = models.DateTimeField()
    superseding_artifact = models.ForeignKey(
        'ExamArtifact',
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name='+',
    )
    related_hold = models.ForeignKey('self', null=True, blank=True, on_delete=models.PROTECT, related_name='+')

    class Meta:
        indexes = [
            models.Index(
                fields=['artifact', 'timestamp'],
                name='exm_art_disp_art_ts_idx',
            ),
        ]


class ExamPrintJob(UUIDBaseModel):
    class PrintSelectionMode(models.TextChoices):
        ALL_PROBLEMS = 'ALL_PROBLEMS', 'ALL_PROBLEMS'
        SINGLE_PROBLEM = 'SINGLE_PROBLEM', 'SINGLE_PROBLEM'
        FILTER_CANDIDATES_WITH_PROBLEM = (
            'FILTER_CANDIDATES_WITH_PROBLEM',
            'FILTER_CANDIDATES_WITH_PROBLEM',
        )

    class PrintJobStatus(models.TextChoices):
        CREATED = 'CREATED', 'CREATED'
        PREPARING = 'PREPARING', 'PREPARING'
        READY_FOR_HANDOFF = 'READY_FOR_HANDOFF', 'READY_FOR_HANDOFF'
        FAILED = 'FAILED', 'FAILED'
        CANCELLED = 'CANCELLED', 'CANCELLED'

    contest = models.ForeignKey('judge.Contest', on_delete=models.PROTECT, related_name='+')
    room = models.ForeignKey('ExamRoom', on_delete=models.PROTECT, related_name='+')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    selection_mode = models.CharField(max_length=32, choices=PrintSelectionMode.choices)
    problem_code = models.CharField(max_length=64, blank=True)
    request_fingerprint = models.CharField(max_length=64)
    idempotency_key = models.CharField(max_length=128)
    reprint_of = models.ForeignKey(
        'self',
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name='reprints',
    )
    status = models.CharField(max_length=32, choices=PrintJobStatus.choices, default=PrintJobStatus.CREATED)
    created_at = models.DateTimeField()
    lease_expires_at = models.DateTimeField(null=True)
    failure_code = models.CharField(max_length=48, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['created_by', 'contest', 'idempotency_key'],
                name='exm_pjob_usr_cnt_idemp_uq',
            ),
            models.CheckConstraint(
                check=(
                    Q(
                        selection_mode='ALL_PROBLEMS',
                        problem_code='',
                    ) | (
                        Q(selection_mode__in=('SINGLE_PROBLEM', 'FILTER_CANDIDATES_WITH_PROBLEM')) &
                        ~Q(problem_code='')
                    )
                ),
                name='exm_pjob_mode_prob_ck',
            ),
        ]
        indexes = [
            models.Index(
                fields=['contest', 'room', 'status'],
                name='exm_pjob_cnt_rm_st_idx',
            ),
        ]


class ExamPrintJobItem(UUIDBaseModel):
    job = models.ForeignKey('ExamPrintJob', on_delete=models.PROTECT, related_name='items')
    ordinal = models.PositiveIntegerField()
    artifact = models.ForeignKey('ExamArtifact', on_delete=models.PROTECT, related_name='+')
    pinned_artifact_version = models.PositiveIntegerField()
    pinned_pdf_sha256 = models.CharField(max_length=64)
    candidate_exam_number = models.CharField(max_length=64)
    copies = models.PositiveSmallIntegerField(default=1)
    problem_scope_snapshot = models.JSONField(default=list)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['job', 'ordinal'],
                name='exm_pjitem_job_ord_uq',
            ),
            models.UniqueConstraint(
                fields=['job', 'artifact'],
                name='exm_pjitem_job_art_uq',
            ),
            models.CheckConstraint(
                check=Q(copies__gte=1, copies__lte=10),
                name='exm_pjitem_copies_1_10_ck',
            ),
        ]


class ExamPrintPackage(UUIDBaseModel):
    job = models.OneToOneField('ExamPrintJob', on_delete=models.PROTECT, related_name='package')
    zip_ref = models.CharField(max_length=512)
    zip_sha256 = models.CharField(max_length=64)
    manifest_ref = models.CharField(max_length=512)
    manifest_sha256 = models.CharField(max_length=64)
    manifest_signature_ref = models.CharField(max_length=512)
    created_at = models.DateTimeField()


class ExamAuditEvent(UUIDBaseModel):
    contest = models.ForeignKey('judge.Contest', on_delete=models.PROTECT, related_name='+')
    room = models.ForeignKey('ExamRoom', null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    aggregate_type = models.CharField(max_length=64)
    aggregate_id = models.CharField(max_length=64)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name='+',
    )
    role_snapshot = models.CharField(max_length=64, blank=True)
    timestamp = models.DateTimeField()
    event_type = models.CharField(max_length=64)
    sanitized_details = models.JSONField(default=dict)
    prev_hash = models.CharField(max_length=64, blank=True)
    event_hash = models.CharField(max_length=64)
    request_id = models.CharField(max_length=64, blank=True)

    class Meta:
        indexes = [
            models.Index(
                fields=['contest', 'aggregate_type', 'aggregate_id', 'timestamp'],
                name='exm_audit_lookup_idx',
            ),
        ]


class ExamAuditOutbox(UUIDBaseModel):
    class OutboxDeliveryStatus(models.TextChoices):
        PENDING = 'PENDING', 'PENDING'
        DELIVERED = 'DELIVERED', 'DELIVERED'
        FAILED = 'FAILED', 'FAILED'

    event = models.OneToOneField('ExamAuditEvent', on_delete=models.PROTECT, related_name='outbox')
    delivery_status = models.CharField(
        max_length=32,
        choices=OutboxDeliveryStatus.choices,
        default=OutboxDeliveryStatus.PENDING,
    )
    attempts = models.PositiveIntegerField(default=0)
    anchor_reference = models.CharField(max_length=512, blank=True)
    last_error = models.TextField(blank=True)
    next_attempt_at = models.DateTimeField(null=True)

    class Meta:
        indexes = [models.Index(fields=['delivery_status', 'next_attempt_at'], name='exm_outbox_delivery_idx')]


class ExamAuditChainHead(models.Model):
    scope = models.CharField(max_length=64, primary_key=True)
    tip = models.OneToOneField(ExamAuditEvent, on_delete=models.PROTECT, null=True, related_name='+')


class ExamIntegrityIncident(models.Model):
    fingerprint = models.CharField(max_length=64, primary_key=True)
    contest = models.ForeignKey('judge.Contest', on_delete=models.PROTECT, null=True, related_name='+')
    target_kind = models.CharField(max_length=32)
    target_id = models.CharField(max_length=64, blank=True)
    code = models.CharField(max_length=48)
    detected_at = models.DateTimeField()


class ExamIntegrityScan(UUIDBaseModel):
    namespace = models.CharField(max_length=36, db_index=True)
    checkpoint_number = models.PositiveBigIntegerField()
    checkpoint_sha256 = models.CharField(max_length=64)
    verified = models.BooleanField(default=False)
    started_at = models.DateTimeField(db_index=True)
    completed_at = models.DateTimeField()
