from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('examintegrity', '0010_archive_audit_anchor'),
    ]

    operations = [
        migrations.AddField(
            model_name='examprintjob',
            name='lease_expires_at',
            field=models.DateTimeField(null=True),
        ),
        migrations.AddField(
            model_name='examprintjob',
            name='failure_code',
            field=models.CharField(blank=True, max_length=48),
        ),
    ]
