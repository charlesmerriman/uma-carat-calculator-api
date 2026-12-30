"""The banners a paid banner is sold as in the game (notes/paid-pictures-plan.md):
one new, empty table. Nothing else changes, and nothing is filled in here."""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('calculatorapi', '0238_retire_show_shared_plans_on_card'),
    ]

    operations = [
        migrations.CreateModel(
            name='PaidGameBanner',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('game_id', models.PositiveIntegerField(help_text="The game's own banner id, e.g. 50201. Its picture is named after it.", unique=True)),
                ('label', models.CharField(help_text='What tells it from the others in its row: "Mile", "Medium 2", "2024 releases", "Step-Up".', max_length=60)),
                ('image', models.ImageField(blank=True, help_text="The game's own banner picture, 696 x 256. Without one the site shows a plain tile.", null=True, upload_to='paid_banners/')),
                ('card_game_ids', models.JSONField(blank=True, default=list, help_text="Game ids of the ★3 umas or SSR cards a scout can give, from the game's file. Empty on a step-up or a Stamp Banner.", verbose_name='cards it can give')),
                ('order', models.PositiveIntegerField(default=0, help_text='Its place among the others in its row.')),
                ('banner', models.ForeignKey(help_text='The paid banner players plan, which this is one of.', on_delete=django.db.models.deletion.CASCADE, related_name='game_banners', to='calculatorapi.bannerstepup')),
            ],
            options={
                'verbose_name': 'banner in the game',
                'verbose_name_plural': 'banners in the game',
                'ordering': ['order', 'id'],
            },
        ),
    ]
