import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('examintegrity', '0004_examscorerevision_score_scope'),
    ]

    operations = [
        migrations.CreateModel(
            name='ExamSelection',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('version', models.PositiveIntegerField(default=1)),
                ('selection_policy', models.CharField(choices=[('MANUAL', 'Manual'), ('LAST_BEFORE_DEADLINE', 'Last before deadline'), ('HIGHEST_SCORE', 'Highest score')], max_length=24)),
                ('reason', models.CharField(max_length=1000)),
                ('score_snapshot', models.CharField(blank=True, max_length=64)),
                ('updated_at', models.DateTimeField()),
                ('actor', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('contest_problem', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='judge.contestproblem')),
                ('enrollment', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='selections', to='examintegrity.candidateexamenrollment')),
                ('score_revision', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='examintegrity.examscorerevision')),
                ('snapshot', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='examintegrity.examsourcesnapshot')),
            ],
        ),
        migrations.CreateModel(
            name='ExamSelectionReplay',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('key_digest', models.CharField(max_length=64)),
                ('fingerprint', models.CharField(max_length=64)),
                ('response', models.JSONField()),
                ('actor', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('contest', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='judge.contest')),
            ],
        ),
        migrations.AddConstraint(
            model_name='examselection',
            constraint=models.UniqueConstraint(fields=('enrollment', 'contest_problem'), name='exm_selection_cell_uq'),
        ),
        migrations.AddConstraint(
            model_name='examselection',
            constraint=models.CheckConstraint(check=models.Q(('version__gte', 1)), name='exm_selection_version_ck'),
        ),
        migrations.AddConstraint(
            model_name='examselectionreplay',
            constraint=models.UniqueConstraint(fields=('actor', 'contest', 'key_digest'), name='exm_selection_replay_uq'),
        ),
        migrations.AddConstraint(
            model_name='examselectionbundle',
            constraint=models.UniqueConstraint(fields=('supersedes_bundle',), name='exm_bdl_successor_uq'),
        ),
        # Selection versions and replay receipts are retained when rolling back the feature flag.
        migrations.RunPython(migrations.RunPython.noop),
    ]
