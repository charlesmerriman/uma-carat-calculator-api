"""
Patreon member-CSV import for the supporters list, and the reconcile both import
paths share.

TWO PRODUCERS, ONE RECONCILE
----------------------------
`parse_patreon_csv` (here) and `patreon_api.fetch_members` both emit the same row
dicts, and both hand them to `apply_patreon_import`. Keeping the reconcile in one
place is what stops the manual and automatic paths drifting into treating the
same data differently — and means the consent rule below is stated once and holds
for both.

MATCHING: THE PATREON USER ID FIRST, THE DISPLAY NAME AS A FALLBACK
-------------------------------------------------------------------
API rows carry `patreon_user_id` and are matched on it. That is what lets a
patron rename themselves without becoming a second row, and — since entitlement
now hangs off these rows — what stops two patrons who picked the same display
name being collapsed into one, which would cost one of them the thing they paid
for.

CSV and hand-entered rows have no id and are still matched on the casefolded
display name, which is why that uniqueness constraint survives on the model for
exactly those rows. A name match against a row that has no id yet ADOPTS it:
the id is written in, and from then on that patron is matched the reliable way.
That is the backfill — no data migration needed, just the first sync after
deploy.

WHY THIS EXISTS AS ITS OWN NARROW PARSER
----------------------------------------
Patreon's member export is a wide, PII-heavy file: email, Discord handle,
Patreon user ID, postal address, phone, charge history and lifetime totals.
Almost none of that belongs in this database, and the safest way to guarantee
it never lands there is to never read those columns at all.

`parse_patreon_csv` therefore names the four columns it wants and discards the
row's every other field before it is returned. There is no "extra data" dict
and no passthrough — if a future field is wanted it has to be added here
deliberately, which is the review point.

Email is the one contact column that IS read, so an editor can tell two
supporters with similar or changed display names apart. It is admin-only and
excluded from the public serializer; see the field comment on PatreonSupporter.
Discord, user id, address, phone and every money column stay unread.

CONSENT
-------
An import can never publish a name. The supporter list shows only the display
name a person set on their own site account (`NAMED_ON_SUPPORTER_LIST`), and
nothing here writes to an account. The `display_name` an import stores on the
supporter row is for the admin only, and never reaches the site.

This holds for the API sync too, which runs unattended on a schedule, so it is
the rule that keeps an automated job from publishing a real billing name at 6am
with nobody watching. Patreon has no field recording consent to be named on
someone else's website, so that decision cannot be automated from their data.
"""

import csv
import io

from django import forms
from django.db import transaction

from . import benefits
from .models import PatreonSupporter, PatreonTier

# The only four columns this importer will look at. Everything else in the
# Patreon export is billing or contact data — see the module docstring.
NAME_COLUMN = "Name"
EMAIL_COLUMN = "Email"
TIER_COLUMN = "Tier"
STATUS_COLUMN = "Patron Status"
REQUIRED_COLUMNS = (NAME_COLUMN, TIER_COLUMN, STATUS_COLUMN)
# Email is read but NOT required: a file exported before this column existed, or
# one an editor trimmed by hand, must still import. A missing column simply
# leaves every row's email empty, which the reconcile reads as "don't know".
OPTIONAL_COLUMNS = (EMAIL_COLUMN,)

# Patreon writes "Active patron", "Declined patron" or "Former patron".
ACTIVE_STATUS = "active patron"

# Gap left between generated tier orders so an editor can slot a new tier
# between two existing ones without renumbering the others.
TIER_ORDER_STEP = 10


class PatreonCsvImportForm(forms.Form):
    """Upload form for the members CSV."""

    csv_file = forms.FileField(
        label="Patreon members CSV",
        help_text=(
            "The members export from Patreon. Only the Name, Email, Tier and Patron "
            "Status columns are read — Discord, address and payment columns are ignored "
            "and never stored. The email is admin-only and never appears on the website."
        ),
    )
    deactivate_missing = forms.BooleanField(
        required=False,
        initial=False,
        label="Deactivate supporters missing from this file",
        help_text=(
            "Only tick this for a COMPLETE export. A partial or filtered file would "
            "otherwise deactivate everyone it happens to omit."
        ),
    )
    dry_run = forms.BooleanField(
        required=False,
        initial=True,
        label="Preview only (don't save)",
        help_text="Shows exactly what would change without writing anything.",
    )


class PatreonSyncForm(forms.Form):
    """Options for the API sync. No file — the server fetches the list itself."""

    # Defaults the OPPOSITE way to the CSV form's equivalent, and the difference
    # is deliberate: an uploaded file might have been filtered, but a paginated
    # API response is the complete member list, so a supporter it omits has
    # genuinely lapsed. See sync_patreon_supporters.py.
    deactivate_missing = forms.BooleanField(
        required=False,
        initial=True,
        label="Deactivate supporters Patreon no longer lists",
        help_text=(
            "Recommended. Patreon returns every member, so anyone missing from the "
            "response has cancelled. Untick only if you keep supporters here that "
            "Patreon doesn't know about."
        ),
    )
    dry_run = forms.BooleanField(
        required=False,
        initial=True,
        label="Preview only (don't save)",
        help_text="Shows exactly what would change without writing anything.",
    )


def parse_patreon_csv(uploaded_file):
    """Read the CSV down to `(display_name, tier_name, is_active)` triples.

    Raises ValueError with a human-readable message for anything an editor can
    fix themselves (wrong file, missing column).
    """
    # utf-8-sig strips the BOM Excel adds when a CSV is opened and re-saved,
    # which would otherwise corrupt the first header into "﻿Name".
    raw_bytes = uploaded_file.read()
    try:
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError(
            "That file isn't UTF-8 text. Re-download the export from Patreon "
            "rather than re-saving it from a spreadsheet app."
        ) from exc

    reader = csv.DictReader(io.StringIO(text))
    fieldnames = reader.fieldnames or []
    missing = [column for column in REQUIRED_COLUMNS if column not in fieldnames]
    if missing:
        raise ValueError(
            "This doesn't look like a Patreon members export — missing column(s): "
            + ", ".join(missing)
        )

    rows = []
    seen = set()
    for record in reader:
        # Only these four keys are ever touched. `record` is dropped here.
        name = (record.get(NAME_COLUMN) or "").strip()
        if not name:
            # A patron with no name can't be thanked and can't be matched to an
            # existing row; counting them would also double-count on re-import.
            continue
        key = name.casefold()
        if key in seen:
            continue
        seen.add(key)
        rows.append({
            # Truncated to the model's max_length rather than raising: a name
            # over 100 characters is a display problem, not an import failure.
            "display_name": name[:100],
            # No id from a CSV, ever. The export HAS a "User ID" column, and it
            # stays unread: the API path is where a linkable id comes from, and
            # reading one here would mean the wide PII export is what fills a
            # field entitlement depends on.
            "patreon_user_id": "",
            # Absent column or empty cell both give "", which the reconcile
            # treats as "don't know" rather than "clear the stored one".
            "email": (record.get(EMAIL_COLUMN) or "").strip(),
            "tier_name": (record.get(TIER_COLUMN) or "").strip(),
            "is_active": (record.get(STATUS_COLUMN) or "").strip().casefold() == ACTIVE_STATUS,
        })
    return rows


def _resolve_tier(tier_name, tiers_by_name, created_tiers):
    """Find or create the tier, caching by casefolded name."""
    if not tier_name:
        return None
    key = tier_name.casefold()
    tier = tiers_by_name.get(key)
    if tier is None:
        # New tiers land at the bottom; the editor reorders them afterwards.
        # Their pledge order isn't inferable from the CSV (see PatreonTier).
        next_order = (
            max((existing.order for existing in tiers_by_name.values()), default=0)
            + TIER_ORDER_STEP
        )
        tier = PatreonTier.objects.create(name=tier_name, order=next_order)
        tiers_by_name[key] = tier
        created_tiers.append(tier.name)
    return tier


def _update_supporter(supporter, row, tier, summary):
    """Bring one existing supporter into line with its row.

    Returns True if anything was written.
    """
    changed_fields = []

    # FILL ONLY, never overwrite — the same rule `patron_since` lives under, but
    # here it is load-bearing rather than courteous. Overwriting would let a
    # display-name collision reassign one patron's identity to another's row,
    # and entitlement follows the id.
    incoming_id = (row.get("patreon_user_id") or "").strip()
    if incoming_id and not supporter.patreon_user_id:
        supporter.patreon_user_id = incoming_id
        changed_fields.append("patreon_user_id")
        summary["ids_filled"].append(supporter.display_name)

    if supporter.tier_id != (tier.id if tier else None):
        supporter.tier = tier
        changed_fields.append("tier")
        summary["tier_changed"].append(supporter.display_name)

    if supporter.is_active != row["is_active"]:
        supporter.is_active = row["is_active"]
        changed_fields.append("is_active")
        bucket = "reactivated" if row["is_active"] else "deactivated"
        summary[bucket].append(supporter.display_name)

    # Unlike `patron_since` below, email IS overwritten: a patron who changes
    # their billing address on Patreon should show the new one here, and there
    # is no editorial judgement to preserve — nobody hand-corrects an email to
    # something Patreon disagrees with. But an EMPTY incoming value never wins:
    # a file with no Email column, or a member Patreon gave us no address for,
    # means "don't know", so the stored value stays.
    incoming_email = (row.get("email") or "").strip()
    if incoming_email and supporter.email != incoming_email:
        supporter.email = incoming_email
        changed_fields.append("email")
        summary["emails_updated"].append(supporter.display_name)

    # Fill only, never overwrite. Patreon is authoritative about when a pledge
    # started, but this field is also editable by hand, and a date an editor
    # corrected (a patron who resubscribed, say) should not be reset to
    # Patreon's version on the next sync. A row with no `patron_since` key at
    # all — every CSV row — means "don't know", never "clear it".
    if row.get("patron_since") and supporter.patron_since is None:
        supporter.patron_since = row["patron_since"]
        changed_fields.append("patron_since")
        summary["dates_filled"].append(supporter.display_name)

    if not changed_fields:
        return False
    supporter.save(update_fields=changed_fields)
    return True


# Returned by the name index when a name is held by more than one row, so a
# fallback match on it would be a coin flip between two people.
AMBIGUOUS = object()


def _index_existing():
    """The two tables the reconcile matches incoming rows against.

    `by_id` is the reliable one and only holds rows that have a Patreon id.
    `by_name` covers EVERY row, including those with an id, so that a CSV
    re-import of a patron the API already created updates them instead of
    adding a second row — but a name two rows share maps to AMBIGUOUS rather
    than to whichever was read last.
    """
    by_id = {}
    by_name = {}
    for supporter in PatreonSupporter.objects.select_related("tier"):
        if supporter.patreon_user_id:
            by_id[supporter.patreon_user_id] = supporter
        key = supporter.display_name.casefold()
        by_name[key] = AMBIGUOUS if key in by_name else supporter
    return by_id, by_name


def _remember(supporter, by_id, by_name):
    """Index a row created during this run, so a duplicate later in the same
    file updates it rather than trying to create it twice."""
    if supporter.patreon_user_id:
        by_id[supporter.patreon_user_id] = supporter
    key = supporter.display_name.casefold()
    by_name[key] = AMBIGUOUS if key in by_name else supporter


def _match_existing(row, by_id, by_name):
    """Find the row this one describes: `(supporter_or_None, refused)`.

    `refused` means "two stored rows share this name and the incoming row has
    no id to tell them apart" — the one case where guessing could move a pledge
    onto the wrong person, so nothing is written and the summary reports it for
    an editor to resolve by hand.
    """
    incoming_id = (row.get("patreon_user_id") or "").strip()
    if incoming_id:
        found = by_id.get(incoming_id)
        if found is not None:
            return found, False

    candidate = by_name.get(row["display_name"].casefold())
    if candidate is None:
        return None, False
    if candidate is AMBIGUOUS:
        # With an id in hand this is not ambiguous at all: the id missed every
        # stored row above, so this is a third person who happens to share the
        # name, and they get their own row.
        return None, not incoming_id
    if incoming_id and candidate.patreon_user_id and candidate.patreon_user_id != incoming_id:
        # Same display name, demonstrably a different person. Two patrons are
        # free to choose the same name, and before ids existed this branch was
        # where one of them silently became the other.
        return None, False
    return candidate, False


@transaction.atomic
def apply_patreon_import(rows, deactivate_missing=False, dry_run=False):
    """Reconcile parsed rows against the table. Returns a summary dict.

    Matching is on `patreon_user_id` where there is one, falling back to the
    casefolded display name — see the module docstring and `_match_existing`.

    Rows come from either source — `parse_patreon_csv` or `patreon_api.fetch_members`
    — and carry the same keys, with two the CSV cannot know: the API knows each
    patron's pledge start date and their Patreon id. A row may therefore include
    `patron_since` and `patreon_user_id`; an absent or empty value leaves the
    stored one alone.

    `email` behaves the same way when it is empty (an older CSV export has no
    such column, and Patreon does not always have an address for a member), but
    a NON-empty one overwrites — see _update_supporter.
    """
    summary = {
        "created": [],
        "reactivated": [],
        "tier_changed": [],
        "deactivated": [],
        "dates_filled": [],
        "emails_updated": [],
        "ids_filled": [],
        "linked": [],
        "ambiguous": [],
        "unchanged": 0,
        "tiers_created": [],
    }

    tiers_by_name = {tier.name.casefold(): tier for tier in PatreonTier.objects.all()}
    by_id, by_name = _index_existing()

    seen_pks = set()
    for row in rows:
        tier = _resolve_tier(row["tier_name"], tiers_by_name, summary["tiers_created"])
        supporter, refused = _match_existing(row, by_id, by_name)

        if refused:
            summary["ambiguous"].append(row["display_name"])
            continue

        if supporter is None:
            supporter = PatreonSupporter.objects.create(
                display_name=row["display_name"],
                patreon_user_id=(row.get("patreon_user_id") or "").strip(),
                # "" when the source had no email for them — the model's own
                # default, and a legitimate state for a hand-entered supporter.
                email=row.get("email") or "",
                tier=tier,
                is_active=row["is_active"],
                patron_since=row.get("patron_since"),
            )
            summary["created"].append(row["display_name"])
            _remember(supporter, by_id, by_name)
        elif not _update_supporter(supporter, row, tier, summary):
            summary["unchanged"] += 1

        seen_pks.add(supporter.pk)

        # The patron may already have an account here — someone who linked
        # their Patreon login before they pledged. Closing that gap is the
        # sync's job precisely because it is the half that happens later, and
        # it must cost them no second action.
        if benefits.link_user_to_supporter(supporter) is not None:
            summary["linked"].append(supporter.display_name)

    if deactivate_missing:
        for supporter in PatreonSupporter.objects.filter(is_active=True).exclude(
            pk__in=seen_pks
        ):
            supporter.is_active = False
            supporter.save(update_fields=["is_active"])
            summary["deactivated"].append(supporter.display_name)

    if dry_run:
        # Everything above ran for real inside this atomic block, so the
        # summary reflects exactly what a live run would do — then it is
        # rolled back. Cheaper and more honest than a parallel "what if" path
        # that could drift from the real one.
        transaction.set_rollback(True)

    return summary
