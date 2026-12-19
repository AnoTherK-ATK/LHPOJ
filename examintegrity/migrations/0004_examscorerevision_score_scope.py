from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('examintegrity', '0003_examauditevent_room')]

    operations = [
        migrations.AddField(
            model_name='examscorerevision',
            name='score_scope',
            field=models.CharField(choices=[('SUBMISSION', 'Submission'), ('CONTEST', 'Contest')],
                                   default='SUBMISSION', max_length=10),
        ),
        # Preserve the distinction between submission and contest scoring evidence.
        migrations.RunPython(migrations.RunPython.noop),
    ]
