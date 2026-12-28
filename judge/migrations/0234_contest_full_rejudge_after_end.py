from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('judge', '0233_alter_contest_authors_alter_contest_curators_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='contest',
            name='full_rejudge_after_end',
            field=models.BooleanField(
                default=False,
                help_text='Only meaningful together with "run pretests only". When the contest ends, every '
                          'submission is automatically rejudged on the full test set so final scores reflect '
                          'all testcases.',
                verbose_name='rejudge in full after contest ends',
            ),
        ),
        migrations.AddField(
            model_name='contest',
            name='full_rejudge_done',
            field=models.BooleanField(
                default=False,
                db_index=True,
                editable=False,
                help_text='Internal flag: set once the post-contest full rejudge has been scheduled.',
            ),
        ),
    ]
