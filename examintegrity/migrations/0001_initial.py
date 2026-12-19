import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('judge', '0233_alter_contest_authors_alter_contest_curators_and_more'),
    ]

    operations = [
        migrations.CreateModel(
            name='CandidateExamEnrollment',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('exam_number', models.CharField(max_length=64)),
                ('real_name_snapshot', models.CharField(blank=True, max_length=255)),
                ('username_snapshot', models.CharField(max_length=150)),
                ('identity_snapshot_hash', models.CharField(max_length=64)),
            ],
        ),
        migrations.CreateModel(
            name='ContestExamSettings',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('enabled', models.BooleanField(default=False)),
                ('pdf_mode', models.CharField(choices=[('PER_CANDIDATE', 'PER_CANDIDATE'), ('PER_SUBMISSION', 'PER_SUBMISSION')], default='PER_CANDIDATE', max_length=32)),
                ('identity_mode', models.CharField(choices=[('USERNAME', 'USERNAME'), ('REAL_NAME', 'REAL_NAME')], default='USERNAME', max_length=32)),
                ('candidate_can_choose', models.BooleanField(default=False)),
                ('policy_version', models.CharField(max_length=64)),
                ('template_version', models.CharField(max_length=64)),
                ('phase', models.CharField(choices=[('SCHEDULED', 'Scheduled'), ('RUNNING', 'Running'), ('HOLD', 'HOLD'), ('EXAM_CLOSED', 'EXAM_CLOSED'), ('CONFIRMATION_OPEN', 'CONFIRMATION_OPEN'), ('ARCHIVED', 'ARCHIVED')], default='SCHEDULED', max_length=32)),
                ('effective_end_at', models.DateTimeField(blank=True, null=True)),
                ('phase_updated_at', models.DateTimeField(blank=True, null=True)),
            ],
            options={
                'verbose_name': 'Contest Exam Setting',
                'verbose_name_plural': 'Contest Exam Settings',
            },
        ),
        migrations.CreateModel(
            name='ExamArtifact',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('version', models.PositiveIntegerField()),
                ('template_version', models.CharField(max_length=64)),
                ('selection_digest', models.CharField(max_length=64)),
                ('final_pdf_ref', models.CharField(blank=True, max_length=512)),
                ('pdf_sha256', models.CharField(blank=True, max_length=64)),
                ('cert_fingerprint', models.CharField(blank=True, max_length=128)),
                ('validation_report_ref', models.CharField(blank=True, max_length=512)),
                ('state', models.CharField(choices=[('RENDERING', 'RENDERING'), ('SIGNING', 'SIGNING'), ('VERIFYING', 'VERIFYING'), ('VERIFIED', 'VERIFIED'), ('FAILED', 'FAILED')], max_length=32)),
                ('page_count', models.PositiveIntegerField(default=0)),
                ('created_at', models.DateTimeField()),
            ],
        ),
        migrations.CreateModel(
            name='ExamArtifactDisposition',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('kind', models.CharField(choices=[('SUPERSEDE', 'SUPERSEDE'), ('REVOKE', 'REVOKE'), ('HOLD', 'HOLD'), ('RELEASE', 'RELEASE')], max_length=32)),
                ('reason', models.TextField()),
                ('timestamp', models.DateTimeField()),
            ],
        ),
        migrations.CreateModel(
            name='ExamAuditEvent',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('aggregate_type', models.CharField(max_length=64)),
                ('aggregate_id', models.CharField(max_length=64)),
                ('role_snapshot', models.CharField(blank=True, max_length=64)),
                ('timestamp', models.DateTimeField()),
                ('event_type', models.CharField(max_length=64)),
                ('sanitized_details', models.JSONField(default=dict)),
                ('prev_hash', models.CharField(blank=True, max_length=64)),
                ('event_hash', models.CharField(max_length=64)),
                ('request_id', models.CharField(blank=True, max_length=64)),
            ],
        ),
        migrations.CreateModel(
            name='ExamAuditOutbox',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('delivery_status', models.CharField(choices=[('PENDING', 'PENDING'), ('DELIVERED', 'DELIVERED'), ('FAILED', 'FAILED')], default='PENDING', max_length=32)),
                ('attempts', models.PositiveIntegerField(default=0)),
                ('anchor_reference', models.CharField(blank=True, max_length=512)),
                ('last_error', models.TextField(blank=True)),
            ],
            options={
                'abstract': False,
            },
        ),
        migrations.CreateModel(
            name='ExamBundleItem',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('ordinal', models.PositiveIntegerField()),
                ('source_sha256', models.CharField(max_length=64)),
            ],
        ),
        migrations.CreateModel(
            name='ExamCandidateConfirmation',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('selection_digest', models.CharField(max_length=64)),
                ('method', models.CharField(choices=[('CANDIDATE', 'Candidate'), ('ASSISTED', 'ASSISTED')], max_length=32)),
                ('signature_ref', models.CharField(blank=True, max_length=512)),
                ('signature_sha256', models.CharField(blank=True, max_length=64)),
                ('consent_version', models.CharField(max_length=64)),
                ('confirmed_at', models.DateTimeField()),
                ('auth_proof_hash', models.CharField(max_length=64)),
            ],
        ),
        migrations.CreateModel(
            name='ExamPrintJob',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('selection_mode', models.CharField(choices=[('ALL_PROBLEMS', 'ALL_PROBLEMS'), ('SINGLE_PROBLEM', 'SINGLE_PROBLEM'), ('FILTER_CANDIDATES_WITH_PROBLEM', 'FILTER_CANDIDATES_WITH_PROBLEM')], max_length=32)),
                ('problem_code', models.CharField(blank=True, max_length=64)),
                ('request_fingerprint', models.CharField(max_length=64)),
                ('idempotency_key', models.CharField(max_length=128)),
                ('status', models.CharField(choices=[('CREATED', 'CREATED'), ('PREPARING', 'PREPARING'), ('READY_FOR_HANDOFF', 'READY_FOR_HANDOFF'), ('FAILED', 'FAILED'), ('CANCELLED', 'CANCELLED')], default='CREATED', max_length=32)),
                ('created_at', models.DateTimeField()),
            ],
        ),
        migrations.CreateModel(
            name='ExamPrintJobItem',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('ordinal', models.PositiveIntegerField()),
                ('pinned_artifact_version', models.PositiveIntegerField()),
                ('pinned_pdf_sha256', models.CharField(max_length=64)),
                ('candidate_exam_number', models.CharField(max_length=64)),
                ('copies', models.PositiveSmallIntegerField(default=1)),
                ('problem_scope_snapshot', models.JSONField(default=list)),
            ],
        ),
        migrations.CreateModel(
            name='ExamPrintPackage',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('zip_ref', models.CharField(max_length=512)),
                ('zip_sha256', models.CharField(max_length=64)),
                ('manifest_ref', models.CharField(max_length=512)),
                ('manifest_sha256', models.CharField(max_length=64)),
                ('manifest_signature_ref', models.CharField(max_length=512)),
                ('created_at', models.DateTimeField()),
            ],
            options={
                'abstract': False,
            },
        ),
        migrations.CreateModel(
            name='ExamRoleAssignment',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('role', models.CharField(max_length=64)),
                ('scope', models.CharField(choices=[('CONTEST', 'CONTEST'), ('ROOM', 'ROOM')], max_length=32)),
                ('granted_at', models.DateTimeField()),
                ('revoked_at', models.DateTimeField(blank=True, null=True)),
            ],
        ),
        migrations.CreateModel(
            name='ExamRoom',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('room_code', models.CharField(max_length=64)),
                ('display_name', models.CharField(blank=True, max_length=255)),
            ],
        ),
        migrations.CreateModel(
            name='ExamScoreRevision',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('revision', models.PositiveIntegerField()),
                ('points', models.FloatField(blank=True, null=True)),
                ('status', models.CharField(max_length=2)),
                ('result', models.CharField(blank=True, max_length=3)),
                ('created_at', models.DateTimeField()),
            ],
        ),
        migrations.CreateModel(
            name='ExamSelectionBundle',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('mode', models.CharField(choices=[('PER_CANDIDATE', 'PER_CANDIDATE'), ('PER_SUBMISSION', 'PER_SUBMISSION')], max_length=32)),
                ('bundle_version', models.PositiveIntegerField()),
                ('draft_version', models.PositiveIntegerField(default=1)),
                ('status', models.CharField(choices=[('DRAFT', 'DRAFT'), ('FROZEN', 'FROZEN'), ('CONFIRMED', 'CONFIRMED')], default='DRAFT', max_length=32)),
                ('policy_version', models.CharField(max_length=64)),
                ('template_version', models.CharField(max_length=64)),
                ('selection_digest', models.CharField(blank=True, max_length=64)),
                ('canonicalizer_version', models.CharField(max_length=64)),
                ('manifest', models.JSONField(default=dict)),
            ],
        ),
        migrations.CreateModel(
            name='ExamSigningProfile',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('owner_scope', models.CharField(max_length=64)),
                ('mode', models.CharField(choices=[('SYSTEM_MANAGED', 'SYSTEM_MANAGED'), ('ORGANIZER_MANAGED', 'ORGANIZER_MANAGED')], max_length=32)),
                ('version', models.PositiveIntegerField()),
                ('signer_key_ref', models.CharField(max_length=512)),
                ('cert_fingerprint', models.CharField(max_length=128)),
                ('trust_policy_version', models.CharField(max_length=64)),
                ('usable_from', models.DateTimeField()),
                ('usable_until', models.DateTimeField()),
            ],
        ),
        migrations.CreateModel(
            name='ExamSourceSnapshot',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('received_at', models.DateTimeField()),
                ('encoding', models.CharField(default='UTF-8', max_length=32)),
                ('source_sha256', models.CharField(max_length=64)),
                ('byte_length', models.PositiveIntegerField()),
                ('origin_metadata_hash', models.CharField(max_length=64)),
                ('origin_version', models.CharField(max_length=64)),
                ('storage_ref', models.CharField(blank=True, max_length=512)),
                ('source_bytes', models.BinaryField(blank=True, null=True)),
                ('contest', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='judge.contest')),
                ('problem', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='judge.problem')),
                ('profile', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='judge.profile')),
                ('submission', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='exam_source_snapshot', to='judge.submission')),
            ],
        ),
        migrations.AddConstraint(
            model_name='examsigningprofile',
            constraint=models.UniqueConstraint(fields=('owner_scope', 'mode', 'version'), name='exm_sign_prof_sc_md_vr_uq'),
        ),
        migrations.AddField(
            model_name='examselectionbundle',
            name='contest',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='judge.contest'),
        ),
        migrations.AddField(
            model_name='examselectionbundle',
            name='enrollment',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='bundles', to='examintegrity.candidateexamenrollment'),
        ),
        migrations.AddField(
            model_name='examselectionbundle',
            name='supersedes_bundle',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='examintegrity.examselectionbundle'),
        ),
        migrations.AddField(
            model_name='examscorerevision',
            name='snapshot',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='score_revisions', to='examintegrity.examsourcesnapshot'),
        ),
        migrations.AddField(
            model_name='examroom',
            name='contest',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='judge.contest'),
        ),
        migrations.AddField(
            model_name='examroleassignment',
            name='actor',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='examroleassignment',
            name='contest',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='judge.contest'),
        ),
        migrations.AddField(
            model_name='examroleassignment',
            name='room',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='examintegrity.examroom'),
        ),
        migrations.AddField(
            model_name='examprintpackage',
            name='job',
            field=models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='package', to='examintegrity.examprintjob'),
        ),
        migrations.AddField(
            model_name='examprintjobitem',
            name='artifact',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='examintegrity.examartifact'),
        ),
        migrations.AddField(
            model_name='examprintjobitem',
            name='job',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='items', to='examintegrity.examprintjob'),
        ),
        migrations.AddField(
            model_name='examprintjob',
            name='contest',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='judge.contest'),
        ),
        migrations.AddField(
            model_name='examprintjob',
            name='created_by',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='examprintjob',
            name='reprint_of',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='reprints', to='examintegrity.examprintjob'),
        ),
        migrations.AddField(
            model_name='examprintjob',
            name='room',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='examintegrity.examroom'),
        ),
        migrations.AddField(
            model_name='examcandidateconfirmation',
            name='bundle',
            field=models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='confirmation', to='examintegrity.examselectionbundle'),
        ),
        migrations.AddField(
            model_name='examcandidateconfirmation',
            name='candidate_user',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='examcandidateconfirmation',
            name='proctor',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='examcandidateconfirmation',
            name='witness',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='examcandidateconfirmation',
            name='witness_event',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='examintegrity.examauditevent'),
        ),
        migrations.AddField(
            model_name='exambundleitem',
            name='bundle',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='items', to='examintegrity.examselectionbundle'),
        ),
        migrations.AddField(
            model_name='exambundleitem',
            name='problem',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='judge.problem'),
        ),
        migrations.AddField(
            model_name='exambundleitem',
            name='score_revision',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='examintegrity.examscorerevision'),
        ),
        migrations.AddField(
            model_name='exambundleitem',
            name='snapshot',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='examintegrity.examsourcesnapshot'),
        ),
        migrations.AddField(
            model_name='exambundleitem',
            name='submission',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='judge.submission'),
        ),
        migrations.AddField(
            model_name='examauditoutbox',
            name='event',
            field=models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='outbox', to='examintegrity.examauditevent'),
        ),
        migrations.AddField(
            model_name='examauditevent',
            name='actor',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='examauditevent',
            name='contest',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='judge.contest'),
        ),
        migrations.AddField(
            model_name='examartifactdisposition',
            name='actor',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='examartifactdisposition',
            name='artifact',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='dispositions', to='examintegrity.examartifact'),
        ),
        migrations.AddField(
            model_name='examartifactdisposition',
            name='related_hold',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='examintegrity.examartifactdisposition'),
        ),
        migrations.AddField(
            model_name='examartifactdisposition',
            name='superseding_artifact',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='examintegrity.examartifact'),
        ),
        migrations.AddField(
            model_name='examartifact',
            name='bundle',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='artifacts', to='examintegrity.examselectionbundle'),
        ),
        migrations.AddField(
            model_name='examartifact',
            name='confirmation',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='artifacts', to='examintegrity.examcandidateconfirmation'),
        ),
        migrations.AddField(
            model_name='examartifact',
            name='signing_profile',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='examintegrity.examsigningprofile'),
        ),
        migrations.AddField(
            model_name='contestexamsettings',
            name='contest',
            field=models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='exam_settings', to='judge.contest'),
        ),
        migrations.AddField(
            model_name='contestexamsettings',
            name='signing_profile',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='examintegrity.examsigningprofile'),
        ),
        migrations.AddField(
            model_name='candidateexamenrollment',
            name='contest',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='judge.contest'),
        ),
        migrations.AddField(
            model_name='candidateexamenrollment',
            name='participation',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='judge.contestparticipation'),
        ),
        migrations.AddField(
            model_name='candidateexamenrollment',
            name='profile',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='judge.profile'),
        ),
        migrations.AddField(
            model_name='candidateexamenrollment',
            name='room',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='enrollments', to='examintegrity.examroom'),
        ),
        migrations.AddIndex(
            model_name='examsourcesnapshot',
            index=models.Index(fields=['contest', 'profile', 'problem', 'received_at', 'submission'], name='exm_src_lookup_idx'),
        ),
        migrations.AddConstraint(
            model_name='examsourcesnapshot',
            constraint=models.CheckConstraint(check=models.Q(models.Q(('storage_ref', ''), _negated=True), ('source_bytes__isnull', False), _connector='OR'), name='exm_src_inline_or_ref_ck'),
        ),
        migrations.AddConstraint(
            model_name='examselectionbundle',
            constraint=models.UniqueConstraint(fields=('contest', 'enrollment', 'mode', 'bundle_version'), name='exm_bdl_cnt_enr_mod_ver_uq'),
        ),
        migrations.AddConstraint(
            model_name='examselectionbundle',
            constraint=models.CheckConstraint(check=models.Q(('bundle_version__gte', 1), ('draft_version__gte', 1)), name='exm_bdl_versions_ck'),
        ),
        migrations.AddConstraint(
            model_name='examscorerevision',
            constraint=models.UniqueConstraint(fields=('snapshot', 'revision'), name='exm_scr_snap_rev_uq'),
        ),
        migrations.AddConstraint(
            model_name='examroom',
            constraint=models.UniqueConstraint(fields=('contest', 'room_code'), name='exm_room_cnt_code_uq'),
        ),
        migrations.AddIndex(
            model_name='examroleassignment',
            index=models.Index(fields=['actor', 'contest', 'room'], name='exm_role_act_cnt_rm_idx'),
        ),
        migrations.AddConstraint(
            model_name='examroleassignment',
            constraint=models.CheckConstraint(check=models.Q(models.Q(('room__isnull', True), ('scope', 'CONTEST')), models.Q(('room__isnull', False), ('scope', 'ROOM')), _connector='OR'), name='exm_role_scope_room_ck'),
        ),
        migrations.AddConstraint(
            model_name='examprintjobitem',
            constraint=models.UniqueConstraint(fields=('job', 'ordinal'), name='exm_pjitem_job_ord_uq'),
        ),
        migrations.AddConstraint(
            model_name='examprintjobitem',
            constraint=models.UniqueConstraint(fields=('job', 'artifact'), name='exm_pjitem_job_art_uq'),
        ),
        migrations.AddConstraint(
            model_name='examprintjobitem',
            constraint=models.CheckConstraint(check=models.Q(('copies__gte', 1), ('copies__lte', 10)), name='exm_pjitem_copies_1_10_ck'),
        ),
        migrations.AddIndex(
            model_name='examprintjob',
            index=models.Index(fields=['contest', 'room', 'status'], name='exm_pjob_cnt_rm_st_idx'),
        ),
        migrations.AddConstraint(
            model_name='examprintjob',
            constraint=models.UniqueConstraint(fields=('created_by', 'contest', 'idempotency_key'), name='exm_pjob_usr_cnt_idemp_uq'),
        ),
        migrations.AddConstraint(
            model_name='examprintjob',
            constraint=models.CheckConstraint(check=models.Q(models.Q(('problem_code', ''), ('selection_mode', 'ALL_PROBLEMS')), models.Q(('selection_mode__in', ('SINGLE_PROBLEM', 'FILTER_CANDIDATES_WITH_PROBLEM')), models.Q(('problem_code', ''), _negated=True)), _connector='OR'), name='exm_pjob_mode_prob_ck'),
        ),
        migrations.AddConstraint(
            model_name='examcandidateconfirmation',
            constraint=models.CheckConstraint(check=models.Q(models.Q(('method', 'CANDIDATE'), ('proctor__isnull', True), ('witness__isnull', True), ('witness_event__isnull', True), models.Q(('signature_ref', ''), _negated=True), models.Q(('signature_sha256', ''), _negated=True)), models.Q(('method', 'ASSISTED'), ('proctor__isnull', False), ('witness__isnull', False), ('witness_event__isnull', False), models.Q(('proctor', models.F('witness')), _negated=True)), _connector='OR'), name='exm_conf_method_witness_ck'),
        ),
        migrations.AddConstraint(
            model_name='examcandidateconfirmation',
            constraint=models.CheckConstraint(check=models.Q(models.Q(('signature_ref', ''), ('signature_sha256', '')), models.Q(models.Q(('signature_ref', ''), _negated=True), models.Q(('signature_sha256', ''), _negated=True)), _connector='OR'), name='exm_conf_signature_pair_ck'),
        ),
        migrations.AddConstraint(
            model_name='exambundleitem',
            constraint=models.UniqueConstraint(fields=('bundle', 'ordinal'), name='exm_bitm_bdl_ord_uq'),
        ),
        migrations.AddConstraint(
            model_name='exambundleitem',
            constraint=models.UniqueConstraint(fields=('bundle', 'snapshot'), name='exm_bitm_bdl_snap_uq'),
        ),
        migrations.AddConstraint(
            model_name='exambundleitem',
            constraint=models.UniqueConstraint(fields=('bundle', 'problem'), name='exm_bitm_bdl_prob_uq'),
        ),
        migrations.AddIndex(
            model_name='examauditevent',
            index=models.Index(fields=['contest', 'aggregate_type', 'aggregate_id', 'timestamp'], name='exm_audit_lookup_idx'),
        ),
        migrations.AddIndex(
            model_name='examartifactdisposition',
            index=models.Index(fields=['artifact', 'timestamp'], name='exm_art_disp_art_ts_idx'),
        ),
        migrations.AddConstraint(
            model_name='examartifact',
            constraint=models.UniqueConstraint(fields=('bundle', 'version'), name='exm_art_bdl_ver_uq'),
        ),
        migrations.AddConstraint(
            model_name='examartifact',
            constraint=models.CheckConstraint(check=models.Q(models.Q(('state', 'VERIFIED'), _negated=True), models.Q(models.Q(('final_pdf_ref', ''), _negated=True), models.Q(('pdf_sha256', ''), _negated=True), models.Q(('cert_fingerprint', ''), _negated=True), models.Q(('validation_report_ref', ''), _negated=True), ('page_count__gt', 0), ('signing_profile__isnull', False)), _connector='OR'), name='exm_art_verified_fields_ck'),
        ),
        migrations.AddConstraint(
            model_name='candidateexamenrollment',
            constraint=models.UniqueConstraint(fields=('contest', 'profile'), name='exm_enr_cnt_prof_uq'),
        ),
        migrations.AddConstraint(
            model_name='candidateexamenrollment',
            constraint=models.UniqueConstraint(fields=('contest', 'exam_number'), name='exm_enr_cnt_num_uq'),
        ),
        # Roll back the feature by disabling it. Reversing this migration would drop evidence tables.
        migrations.RunPython(migrations.RunPython.noop),
    ]
