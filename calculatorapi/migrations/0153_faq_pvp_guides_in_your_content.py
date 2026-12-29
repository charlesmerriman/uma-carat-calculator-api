"""
Adds ONE FAQ question on deploy: the team's permission to use the site's PvP
guides in your own content (2026-11-27, notes/community-guides-plan.md,
decision 6: "an FAQ section only, no links inside guides").

The FAQ is admin data, and a data migration normally never creates rows
(CLAUDE.md, "Safety & data"). This one does, on the owner's explicit call
(2026-11-29: "have the faq entry fix itself on the next go live"), kept as
narrow as a row-adding migration can be:

  - it adds exactly one question, keyed by its slug, and does nothing if that
    slug is already there (an editor added it by hand, or this ran before);
  - it never edits or deletes anything else, and reversing it leaves the row
    (an editor may have reworded it by then; their words are theirs);
  - it goes in "About the Site" (the live FAQ's last section on 2026-11-29),
    else the last section, and does nothing on a database with no FAQ at all.

After this runs the question is ordinary admin data: reword, move or delete
it in the admin like any other.
"""

from django.db import migrations

SLUG = "can-i-use-the-pvp-guides-in-my-own-content"
QUESTION = "Can I use the PvP guides in my own videos or posts?"
ANSWER = (
    "Yes. You can copy from the site's PvP guides and use the site in your own content, "
    "like videos, streams and posts. Please credit Uma Carat Calculator and link to "
    "umacaratcalculator.com."
)
SECTION = "about-the-site"


def add_question(apps, schema_editor):
    FaqCategory = apps.get_model("calculatorapi", "FaqCategory")
    FaqItem = apps.get_model("calculatorapi", "FaqItem")
    if FaqItem.objects.filter(slug=SLUG).exists():
        return
    category = FaqCategory.objects.filter(slug=SECTION).first() or FaqCategory.objects.order_by("-order", "-id").first()
    if category is None:
        return
    last = category.items.order_by("-order").values_list("order", flat=True).first()
    FaqItem.objects.create(
        category=category,
        slug=SLUG,
        question=QUESTION,
        answer=ANSWER,
        order=(last or 0) + 1,
    )


class Migration(migrations.Migration):
    dependencies = [
        ("calculatorapi", "0152_skill_global_since_version"),
    ]

    operations = [
        migrations.RunPython(add_question, migrations.RunPython.noop),
    ]
