"""Star Pieces on the Legend Races page: a player's counts and goals in a new,
empty table, and what the two star goals cost. The costs' defaults fill the one
constants row as the columns are added, so nothing is left to enter by hand."""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('calculatorapi', '0240_paid_banner_ends'),
    ]

    operations = [
        migrations.AddField(
            model_name='calculationconstants',
            name='star_pieces_to_star_4',
            field=models.PositiveIntegerField(blank=True, default=200, help_text='Star Pieces it takes to raise an uma from 3 to 4 stars. Leave blank to not offer that goal.', null=True),
        ),
        migrations.AddField(
            model_name='calculationconstants',
            name='star_pieces_to_star_5',
            field=models.PositiveIntegerField(blank=True, default=300, help_text='Star Pieces it takes to raise an uma from 4 to 5 stars. Leave blank to not offer that goal.', null=True),
        ),
        migrations.CreateModel(
            name='UserStarPieces',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('pieces', models.PositiveIntegerField(blank=True, help_text='How many the player said they have. Blank until they type it.', null=True)),
                ('pieces_at', models.DateTimeField(blank=True, help_text='When that count was true. Blank exactly when the count is.', null=True)),
                ('goal_kind', models.CharField(choices=[('unlock', 'Unlock her'), ('star', 'A star level'), ('number', 'A number of pieces')], default='unlock', max_length=8)),
                ('goal', models.PositiveIntegerField(blank=True, help_text='Blank to unlock her (her stars say how many), the star level (4 or 5), or the number of pieces.', null=True)),
                ('position', models.PositiveSmallIntegerField(default=0, help_text="Her place in the player's order, from 0.")),
                ('revision', models.PositiveIntegerField(default=0, help_text='The save that last changed this row.')),
                ('uma', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='star_pieces', to='calculatorapi.uma')),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='star_pieces', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'verbose_name': 'Star Piece count',
                'verbose_name_plural': 'Star Piece counts',
                'constraints': [models.UniqueConstraint(fields=('user', 'uma'), name='one_star_piece_count_per_uma')],
            },
        ),
    ]
