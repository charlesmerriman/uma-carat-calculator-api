"""
Moderation cards: one Discord message per reported post or comment, in the
moderators' private #calc-mod-queue, kept up to date as the item's reports move.

WHAT A CARD SHOWS, AND WHEN
---------------------------
* **Open** (at least one report waiting): the reported text, the author's
  display name, whether it is hidden, and every open report with its reason,
  note, and who made it (display name and account handle). Links to the post and
  to the admin's report queue. While BOT_API_SECRET is set, three buttons too:
  Keep, Remove, Block author, which the bot worker answers through
  views/bot_api.py. Without it the card has no buttons and the decision is made
  in the admin: a button nothing listens to would answer "This interaction
  failed", so the secret goes in with the worker (discord-bot-plan.md, Step 4).
* **Decided** (every report resolved): ONE line, "Comment reported 2 times:
  removed by Zac on 2026/10/20", or "by name (Discord)" for a click on the card.
  No text, no names but the moderator's. While the buttons are on, one Undo
  button (gallery_moderation.undo_last_decision), for a misclick. The full record stays in
  the admin; Discord keeps only the outcome (owner's call, 2026-10-20).
* **Deleted** (the author took it down, deleted their account, or staff deleted
  it): "Post reported, then deleted." Nothing else.

A new report on a decided item opens its card again. Every change EDITS the one
card (key `card:post:<id>` / `card:comment:<id>`, discord_messages' never-twice
rule); only an item's first open report sends.

WHY SO LITTLE STAYS IN DISCORD
------------------------------
The admin is our database; a Discord channel is somebody else's server, which
keeps what we send. So the text and the names are there only while a moderator
needs them to decide, and an account deletion takes them back out: the author's
items through the delete hooks, a reporter's name by rebuilding the card
without it. Never on a card: an email, a provider, a linked account, a user id.
The privacy policy's "Reports" bullet describes this; change both together.

An edit Discord refused (it was down, or slow) leaves the old text there, so the
bot worker asks for `retry_failed` every hour until the edit lands.

User text is shown inside a code block and names are markdown-escaped, so a
caption can't render as a link or a heading in the moderators' channel.
"""

import re

from django.conf import settings
from django.db.models.signals import post_delete
from django.urls import reverse

from calculatorapi import discord_messages
from calculatorapi import community_guide_document
from calculatorapi.models import (
    DiscordMessage, GalleryComment, GalleryHiddenReason, GalleryPost, GalleryPostKind, GalleryReportResolution,
)

CONTENT_LIMIT = 1000
FIELD_LIMIT = 1024
OPEN_COLOUR = 0xE5484D
DONE_COLOUR = 0x6B7280
# Cards retried in one call. Each can take Discord's whole timeout, and the call
# holds one of the server's four threads.
RETRY_LIMIT = 5


def card_key(kind, item_id):
    return f"card:{kind}:{item_id}"


def _kind(item):
    """"post" or "comment": the card's KEY and the bot's routes use it, so it
    never says which kind of post. _what() is the word a moderator reads."""
    return "post" if isinstance(item, GalleryPost) else "comment"


def _what(item):
    """The item as a card's title names it: "Post" for a team (as it always
    has), "Plan" for a pull plan post, "Guide" for a community guide,
    "Comment"."""
    if isinstance(item, GalleryPost) and item.is_plan:
        return "Plan"
    if isinstance(item, GalleryPost) and item.is_guide:
        return "Guide"
    return _kind(item).capitalize()


def item_ref(item):
    """(kind, ref) as the bot names an item: a post by its public id, the one
    a moderator can read in its link, and a comment by its row id, since a
    comment has no public id. Button ids and the bot API's routes both use it."""
    if isinstance(item, GalleryPost):
        return "post", item.public_id
    return "comment", str(item.pk)


def buttons_enabled():
    """Cards carry buttons only while the bot API they lead to is switched on."""
    return bool(settings.BOT_API_SECRET)


def _buttons(item):
    """Keep / Remove / Block author. The custom id is the whole instruction,
    `mod:<action>:<kind>:<ref>` (at most 100 characters; ours stay under 40),
    so the worker needs nothing but the click to act. Block asks again in the
    worker before it calls the site (decision 5)."""
    kind, ref = item_ref(item)
    styles = (("keep", "Keep", 3), ("remove", "Remove", 4), ("block", "Block author", 4))
    return [{
        "type": 1,  # an action row
        "components": [
            {"type": 2, "style": style, "label": label, "custom_id": f"mod:{action}:{kind}:{ref}"}
            for action, label, style in styles
        ],
    }]


def _undo_button(item):
    """A decided card's one button: undo the decision, for a misclick."""
    kind, ref = item_ref(item)
    return [{
        "type": 1,
        "components": [{"type": 2, "style": 2, "label": "Undo", "custom_id": f"mod:undo:{kind}:{ref}"}],
    }]


def decided_by(report, *, markdown=False):
    """Who closed `report`: a staff member's display name, a Discord
    moderator's name with "(Discord)", or "a moderator" when neither is known
    (a staff account with no display name, or one since deleted). Never a
    staff handle: those name admin logins. `markdown` escapes the name for a
    card; the bot API sends it plain and the worker escapes its own."""
    escape = _escape if markdown else (lambda text: text)
    if report.resolved_by_discord:
        # Stored "name (id)"; the id is for the record, the name for people.
        return f"{escape(report.resolved_by_discord.rsplit(' (', 1)[0])} (Discord)"
    moderator = report.resolved_by
    if moderator and moderator.display_name:
        return escape(moderator.display_name)
    return "a moderator"


def _channel():
    return settings.DISCORD_MOD_QUEUE_CHANNEL_ID


def _escape(text):
    """Display names and notes as plain text: no bold, links or mentions."""
    return re.sub(r"([\\*_`~|>\[\]()#<@-])", r"\\\1", text or "")


def _quoted(text):
    """User text in a code block, cut to fit. Three backticks in the text
    would close the block early, so they are broken up first."""
    text = (text or "").replace("```", "`\u200b``").strip() or "(empty)"
    if len(text) > CONTENT_LIMIT:
        text = text[: CONTENT_LIMIT - 1].rstrip() + "…"
    return f"```\n{text}\n```"


def _name(user):
    return _escape(user.display_name) if user.display_name else "no display name"


def _person(user):
    """A reporter: their name and handle, so one person reporting many things
    can be spotted. The author gets _name() alone: deciding on what they wrote
    doesn't need their handle, and the admin has it."""
    if user is None:
        return "an account that was deleted"
    return f"{_name(user)} ({user.username})"


def _site_date(moment):
    return f"{moment.year}/{moment.month}/{moment.day}"


def item_text(item):
    """The reported text as written: a team's caption and strategy, a plan's
    title and description, or the comment."""
    if isinstance(item, GalleryPost):
        # The same two columns hold every kind's text; only their names differ.
        first, second, what = {
            GalleryPostKind.PVP_TEAM: ("Caption", "Strategy", "a team with no caption or strategy"),
            GalleryPostKind.PLAN: ("Title", "About this plan", "a plan with no title or description"),
            GalleryPostKind.PVP_GUIDE: ("Title", "About this guide", "a guide with no title"),
        }[item.kind]
        parts = [
            f"{first}: {item.caption}" if item.caption else "",
            f"{second}: {item.strategy}" if item.strategy else "",
        ]
        if item.is_guide:
            # Every word of the guide, in section order, cut to the card.
            words = community_guide_document.card_text(item)
            if words:
                parts.append(f"Guide: {words}")
        if item.is_plan:
            # Notes are public text when the author posted them. Never the
            # income or the balances: numbers, not words, and nothing to moderate.
            # Campaign notes are the same kind of text (plan_gallery.posted_purchases).
            snapshot = item.plan_snapshot or {}
            rows = snapshot.get("rows", []) + snapshot.get("campaign_notes", [])
            notes = [row["note"].strip() for row in rows if row.get("note", "").strip()]
            if notes:
                parts.append("Notes: " + " / ".join(notes))
        return "\n\n".join(part for part in parts if part) or f"({what})"
    if item.is_deleted:
        return "(deleted by its author)"
    return item.body


def status_text(item):
    if not item.is_hidden:
        return "Visible"
    if item.hidden_reason == GalleryHiddenReason.REPORTS:
        return "Hidden after reports, waiting for a moderator"
    return "Hidden by a moderator"


def _links(item):
    site = settings.FRONTEND_URL.rstrip("/")
    admin = site + reverse("admin:calculatorapi_galleryreport_changelist")
    if isinstance(item, GalleryPost):
        return f"[View the post]({site}/post/{item.public_id}) · [Open in admin]({admin})"
    # A comment is on a post or on a PvP guide's section (GalleryComment.link_path).
    label = "View the post" if item.post_id else "View the guide"
    return f"[{label}]({site}{item.link_path()}) · [Open in admin]({admin})"


def _open_card(item, open_reports):
    lines = []
    for report in open_reports:
        line = f"**{report.get_reason_display()}**, by {_person(report.reporter)}"
        if report.note:
            line += f': "{_escape(report.note)}"'
        lines.append(line)
    reports = discord_messages.cut_lines(lines, FIELD_LIMIT, lambda hidden: f"…and {hidden} more in the admin")
    count = len(open_reports)
    return {
        "title": f"{_what(item)} reported",
        "color": OPEN_COLOUR,
        "description": _quoted(item_text(item)),
        "fields": [
            {"name": "Author", "value": _name(item.author) if item.author else "deleted", "inline": True},
            {"name": "Status", "value": status_text(item), "inline": True},
            {"name": f"{count} open report{'' if count == 1 else 's'}", "value": reports, "inline": False},
            {"name": "Links" if buttons_enabled() else "Decide", "value": _links(item), "inline": False},
        ],
    }


def _decided_card(item, reports):
    last = max(reports, key=lambda report: report.resolved_at)
    who = decided_by(last, markdown=True)
    if last.resolution == GalleryReportResolution.KEPT:
        outcome = "kept"
    elif item.author is not None and item.author.publishing_blocked:
        outcome = "removed and its author blocked"
    else:
        outcome = "removed"
    times = f"{len(reports)} time{'' if len(reports) == 1 else 's'}"
    return {
        "title": f"{_what(item)} reported {times}: {outcome} by {who} on {_site_date(last.resolved_at)}",
        "color": DONE_COLOUR,
    }


def refresh(item):
    """Bring the item's card up to date: send it on the first open report,
    edit it on every change after. An item never reported has no card."""
    channel = _channel()
    if not discord_messages.is_configured(channel):
        return
    # A "[deleted]" placeholder keeps its row and its open reports. Its card was
    # cut down when the comment went, and rebuilding it (a reporter deleting
    # their account does) would bring the other reporters' names back.
    if getattr(item, "is_deleted", False):
        mark_deleted("comment", item.pk)
        return
    reports = list(item.reports.select_related("reporter", "resolved_by").order_by("created_at"))
    open_reports = [report for report in reports if report.resolved_at is None]
    key = card_key(_kind(item), item.pk)
    if open_reports:
        embed = _open_card(item, open_reports)
        components = _buttons(item) if buttons_enabled() else []
    elif reports:
        embed = _decided_card(item, reports)
        components = _undo_button(item) if buttons_enabled() else []
    else:
        return
    if discord_messages.has_message(key):
        discord_messages.edit(key, embed=embed, components=components)
    elif open_reports:
        discord_messages.send(key, channel, embed=embed, components=components)


def mark_deleted(kind, item_id):
    """Strip an item's card down to "reported, then deleted". A no-op when it
    never had one, which is most items."""
    if not settings.DISCORD_BOT_TOKEN:
        return
    key = card_key(kind, item_id)
    if discord_messages.has_message(key):
        discord_messages.edit(
            key,
            embed={"title": f"{kind.capitalize()} reported, then deleted", "color": DONE_COLOUR},
            components=[],
        )


def retry_failed():
    """Send again the card edits that never reached Discord. Returns how many
    were tried. Each card is rebuilt from the item as it is now, so nothing
    about the failed edit has to be remembered."""
    # In random order, so a few cards that can never be edited don't stay at the
    # front and keep the rest waiting.
    keys = DiscordMessage.objects.filter(
        edit_failed=True, key__startswith="card:",
    ).order_by("?").values_list("key", flat=True)[:RETRY_LIMIT]
    tried = 0
    for key in list(keys):
        _, kind, item_id = key.split(":")
        item = (GalleryPost if kind == "post" else GalleryComment).objects.filter(pk=item_id).first()
        if item is None:
            mark_deleted(kind, item_id)
        else:
            refresh(item)
        tried += 1
    return tried


# Module-level receivers: Signal.connect() holds only a WEAK reference, so a
# receiver defined inside connect_signals() would be garbage collected and
# silently stop firing (the bug public_payload_cache.py describes).
def _post_deleted(sender, instance, **kwargs):  # pylint: disable=unused-argument
    mark_deleted("post", instance.pk)


def _comment_deleted(sender, instance, **kwargs):  # pylint: disable=unused-argument
    mark_deleted("comment", instance.pk)


def connect_signals():
    """Every deletion strips its card: the author's take-down, account
    deletion, the purge, a staff delete in the admin, and a post's comments
    going with it. Called from CalculatorapiConfig.ready()."""
    post_delete.connect(_post_deleted, sender=GalleryPost, dispatch_uid="moderation-card-post")
    post_delete.connect(_comment_deleted, sender=GalleryComment, dispatch_uid="moderation-card-comment")
