"""An end of its own for a paid banner (notes/paid-banner-dates-plan.md): two new,
empty columns. Empty means the window's end, so nothing changes until one is
filled in on the site, and emptying it puts the window's end back."""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('calculatorapi', '0239_paid_game_banner'),
    ]

    operations = [
        migrations.AddField(
            model_name='bannerstepup',
            name='global_end_date',
            field=models.DateTimeField(blank=True, help_text="Leave empty until the game announces a Global end that isn't its banner's. The site then uses this date.", null=True, verbose_name='Global end date'),
        ),
        migrations.AddField(
            model_name='bannerstepup',
            name='jp_end_date',
            field=models.DateTimeField(blank=True, help_text='Leave empty when it ends with its banner. Otherwise the day it ended in the JP game: the site ends it as many days after (or before) its banner on Global as it did in JP.', null=True, verbose_name='JP end date'),
        ),
    ]
