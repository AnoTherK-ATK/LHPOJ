import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('examintegrity', '0001_initial')]

    operations = [
        migrations.CreateModel(
            name='ExamJudgeDispatch',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('preferred_judge', models.CharField(blank=True, max_length=50)),
                ('next_attempt_at', models.DateTimeField(null=True)),
                ('dispatched_at', models.DateTimeField(null=True)),
                ('snapshot', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT,
                                                  related_name='judge_dispatch', to='examintegrity.examsourcesnapshot')),
            ],
            options={
                'indexes': [models.Index(fields=['dispatched_at', 'next_attempt_at'], name='exm_judge_pending_idx')],
            },
        ),
        # A downgrade would discard judge requests that have been accepted but not delivered.
        migrations.RunPython(migrations.RunPython.noop),
    ]
