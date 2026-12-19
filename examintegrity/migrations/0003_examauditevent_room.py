import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('examintegrity', '0002_examjudgedispatch')]

    operations = [
        migrations.AddField(
            model_name='examauditevent',
            name='room',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                                    related_name='+', to='examintegrity.examroom'),
        ),
        # Dropping the column removes the room scope of existing audit events.
        migrations.RunPython(migrations.RunPython.noop),
    ]
