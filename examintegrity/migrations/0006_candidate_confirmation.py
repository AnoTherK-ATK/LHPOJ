import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('examintegrity', '0005_selection_and_replay'),
    ]

    operations = [
        migrations.CreateModel(
            name='ExamCandidateInk',
            fields=[
                ('confirmation', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, primary_key=True, related_name='ink', serialize=False, to='examintegrity.examcandidateconfirmation')),
                ('png_bytes', models.BinaryField()),
                ('strokes_bytes', models.BinaryField()),
            ],
        ),
        migrations.CreateModel(
            name='ExamConfirmationReplay',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('key_digest', models.CharField(max_length=64)),
                ('fingerprint', models.CharField(max_length=64)),
                ('challenge_nonce_digest', models.CharField(max_length=64, unique=True)),
                ('actor', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('confirmation', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='replay', to='examintegrity.examcandidateconfirmation')),
                ('contest', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='judge.contest')),
            ],
            options={
                'constraints': [models.UniqueConstraint(fields=('actor', 'contest', 'key_digest'), name='exm_con_replay_act_cnt_key_uq')],
            },
        ),
    ]
