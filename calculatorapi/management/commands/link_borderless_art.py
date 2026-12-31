"""
Points every uma or support card without a borderless image at its file in the
media storage.

The borderless art sits in the storage one folder per kind, one file per row,
each filename starting with the row's game id:

    umas   umas_borderless/114901-Phalaenopsis.png            six-digit outfit id
    cards  support_cards_borderless/30024-Oguri-Cap-pwr.webp  five-digit card id

scripts/upload_borderless_umas.py and scripts/upload_borderless_cards.py put
them there. This lists the kind's folder once, reads the id off each filename,
and sets `image_borderless` on the row with that `game_id`.

A row that already has a borderless image is left alone, so a hand pick in the
admin survives every re-run. Both kinds of leftover are reported, because each
one is something to chase: a file whose id matches no row (a typo in the
filename, or an outfit or card the site has no row for yet), and a row with a
game id and no file (art not uploaded yet).

Cards run on every deploy (the run command in .do/app.yaml), so a new card's
art links itself once its file is in the Space. Placeholder cards ("your best
SSR Speed card") have a made-up id and never have a file, so they are skipped.

`--kind layers` links the layered uma art the same way, from two folders
(umas_layered/base/ and umas_layered/foreground/, put there by
scripts/upload_layered_umas.py), setting both fields of a row together. Then it
points every uma at the small copies of her two layers (small_uma_art.py), the
ones linked long ago included.

`--kind trained` links `Uma.trained_icon`, the game's portrait in its
horseshoe frame (Team Trials), from umas_trained/. Those files keep the game's
own names, `trained_chr_icon_<character>_<dress>_<variant>.png` (or .webp,
and with or without the `__<number>` the Drive export adds before the dot),
and the dress is the outfit's RACE DRESS, not its card id: the two differ on
some outfits (card 102602 races in dress 102613). The dress comes from the
committed snapshots' cards.json (`race_dress_id`, global first, JP for an
outfit global doesn't have yet). Variant `_02` is the gold frame and `_01` the
silver one; gold is linked where there is one, silver otherwise (the owner,
2026-12-17). Like every kind it only fills a blank, so an outfit linked silver
stays silver when its gold file arrives later: clear the field to relink.

Usage:
    python manage.py link_borderless_art --kind trained --dry-run
    python manage.py link_borderless_art --kind layers --dry-run
    python manage.py link_borderless_art --kind cards --dry-run
    python manage.py link_borderless_art --kind cards
    python manage.py link_borderless_umas    # the older name, umas only
"""

import json
import re
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass

from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand
from django.db import transaction

from calculatorapi import pvp_catalogue_cache, pvp_guide_cache
from calculatorapi.game_data_sources import SNAPSHOT_DIR
from calculatorapi.models import SupportCard, Uma
from calculatorapi.small_uma_art import LAYERS, SMALL_ROOT, files_in, small_name

# A deploy log should stay readable while a whole set waits for its upload.
REPORT_LIMIT = 20


@dataclass(frozen=True)
class Kind:
    noun: str
    folder: str
    # The id's digits and then anything that is not one more digit, so a
    # five-digit card file never matches the six-digit uma pattern or back.
    leading_game_id: re.Pattern
    # The rows that should have a file: every one with a game id.
    rows: Callable


KINDS = {
    "umas": Kind(
        "uma", "umas_borderless", re.compile(r"^(\d{6})(?!\d)"),
        lambda: Uma.objects.exclude(game_id__isnull=True),
    ),
    "cards": Kind(
        "card", "support_cards_borderless", re.compile(r"^(\d{5})(?!\d)"),
        lambda: SupportCard.objects.exclude(game_id__isnull=True).exclude(is_placeholder=True),
    ),
}


def files_by_game_id(kind):
    """Map game_id -> storage path for every file in the kind's folder.

    One listing call, not one `exists()` per row: against the Space that is a
    single paginated request instead of hundreds of round trips.
    """
    try:
        _folders, filenames = default_storage.listdir(kind.folder)
    except FileNotFoundError:
        # Local file storage raises when the folder was never created; the
        # Space just returns an empty listing. Same meaning either way.
        return {}
    found = {}
    # Sorted so that if two files ever share an id, which one wins is stable.
    for filename in sorted(filenames):
        match = kind.leading_game_id.match(filename)
        if match:
            found.setdefault(int(match.group(1)), f"{kind.folder}/{filename}")
    return found


def _listed(items):
    """A comma list, cut short past REPORT_LIMIT with a count of the rest."""
    shown = ", ".join(items[:REPORT_LIMIT])
    rest = len(items) - REPORT_LIMIT
    return f"{shown} and {rest} more" if rest > 0 else shown


def link(kind_name, dry_run, stdout, style):
    """The whole run for one kind. Shared with the link_borderless_umas alias."""
    kind = KINDS[kind_name]
    try:
        files = files_by_game_id(kind)
    except Exception as error:  # pylint: disable=broad-except
        # This runs in the deploy's run command, before gunicorn: a Space that
        # can't be listed right now skips the link, never the deploy (the rule
        # snapshot_analytics follows). The next deploy links whatever waited.
        stdout.write(style.WARNING(f"Link skipped, {kind.folder}/ could not be listed: {error!r}"))
        return
    rows = {row.game_id: row for row in kind.rows()}

    planned = [
        (row, files[game_id])
        for game_id, row in sorted(rows.items())
        if game_id in files and not row.image_borderless
    ]
    without_file = [row for game_id, row in sorted(rows.items()) if game_id not in files]
    without_row = [path for game_id, path in sorted(files.items()) if game_id not in rows]

    verb = "Would link" if dry_run else "Linking"
    stdout.write(f"{verb} {len(planned)} {kind.noun}(s) from {len(files)} file(s) in {kind.folder}/.")
    if without_row:
        stdout.write(style.WARNING(
            f"{len(without_row)} file(s) match no {kind.noun}: {_listed(without_row)}"
        ))
    if without_file:
        stdout.write(style.WARNING(
            f"{len(without_file)} {kind.noun}(s) have no borderless file: "
            f"{_listed([f'{row.name} ({row.game_id})' for row in without_file])}"
        ))

    if dry_run or not planned:
        return

    with transaction.atomic():
        for row, path in planned:
            row.image_borderless = path
            row.save(update_fields=["image_borderless"])
    # The saves above fire the signals; a writer still drops the catalogue it
    # feeds itself, so a later switch to bulk_update cannot go stale (the rule
    # link_skill_images follows).
    pvp_catalogue_cache.invalidate()
    pvp_guide_cache.invalidate()
    stdout.write(style.SUCCESS(f"Linked {len(planned)} {kind.noun}(s)."))


# The layered uma art (notes/layered-uma-art-plan.md): two folders, one file
# each per uma under the same name, and the two fields set together. A pair is
# linked only when BOTH files are there and BOTH fields are empty: half a pair
# never draws (Uma.portrait_layers), and a hand pick of either is never touched.
LAYER_FOLDERS = {
    "image_layer_base": "umas_layered/base",
    "image_layer_foreground": "umas_layered/foreground",
}
UMA_GAME_ID = KINDS["umas"].leading_game_id


def _layer_files(stdout, style):
    """{field: {game_id: path}} for both layer folders, or None (and a
    warning) when either can't be listed."""
    files = {}
    for field, folder in LAYER_FOLDERS.items():
        try:
            files[field] = files_by_game_id(Kind("uma", folder, UMA_GAME_ID, None))
        except Exception as error:  # pylint: disable=broad-except
            # The deploy rule above: a Space that can't be listed skips the link.
            stdout.write(style.WARNING(f"Link skipped, {folder}/ could not be listed: {error!r}"))
            return None
    return files


def link_layers(dry_run, stdout, style):
    """The whole run for --kind layers."""
    _link_full_layers(dry_run, stdout, style)
    link_small_layers(dry_run, stdout, style)


def link_small_layers(dry_run, stdout, style):
    """Point every uma with both layers at their small copies, where both are in
    storage and she doesn't name them yet. A layer an editor swapped gets its
    own copy's name here, over the old one's."""
    try:
        copies = {name for layer in LAYERS for name in files_in(f"{SMALL_ROOT}/{layer}")}
    except Exception as error:  # pylint: disable=broad-except
        # The deploy rule in link(): a Space that can't be listed skips the link.
        stdout.write(style.WARNING(f"Link skipped, {SMALL_ROOT}/ could not be listed: {error!r}"))
        return
    planned, without = [], 0
    for row in Uma.objects.order_by("game_id"):
        if not (row.image_layer_base and row.image_layer_foreground):
            continue
        names = (small_name(row.image_layer_base.name), small_name(row.image_layer_foreground.name))
        if not copies.issuperset(names):
            without += 1
        elif names != (row.small_layer_base, row.small_layer_foreground):
            planned.append((row, *names))

    verb = "Would link" if dry_run else "Linking"
    stdout.write(f"{verb} {len(planned)} uma(s) to their small copies. {without} have none in storage.")
    if dry_run or not planned:
        return
    with transaction.atomic():
        for row, base, foreground in planned:
            row.small_layer_base, row.small_layer_foreground = base, foreground
            row.save(update_fields=["small_layer_base", "small_layer_foreground"])
    pvp_catalogue_cache.invalidate()
    pvp_guide_cache.invalidate()


def _link_full_layers(dry_run, stdout, style):
    files = _layer_files(stdout, style)
    if files is None:
        return
    base_files, foreground_files = files["image_layer_base"], files["image_layer_foreground"]
    rows = {row.game_id: row for row in KINDS["umas"].rows()}

    paired = base_files.keys() & foreground_files.keys()
    planned = [
        (row, base_files[game_id], foreground_files[game_id])
        for game_id, row in sorted(rows.items())
        if game_id in paired and not row.image_layer_base and not row.image_layer_foreground
    ]
    verb = "Would link" if dry_run else "Linking"
    stdout.write(f"{verb} {len(planned)} uma(s) from {len(paired)} layered pair(s).")
    _report_leftovers(stdout, style, files, rows)

    if dry_run or not planned:
        return

    with transaction.atomic():
        for row, base, foreground in planned:
            row.image_layer_base = base
            row.image_layer_foreground = foreground
            row.save(update_fields=["image_layer_base", "image_layer_foreground"])
    pvp_catalogue_cache.invalidate()
    pvp_guide_cache.invalidate()
    stdout.write(style.SUCCESS(f"Linked {len(planned)} uma(s)."))


def _report_leftovers(stdout, style, files, rows):
    """Each leftover of --kind layers worth chasing: half pairs, pairs with no
    uma, umas with no pair."""
    base_files, foreground_files = files["image_layer_base"], files["image_layer_foreground"]
    paired = base_files.keys() & foreground_files.keys()
    half_pairs = sorted((base_files.keys() | foreground_files.keys()) - paired)
    without_file = [row for game_id, row in sorted(rows.items()) if game_id not in paired]
    without_row = [base_files[game_id] for game_id in sorted(paired) if game_id not in rows]

    if half_pairs:
        stdout.write(style.WARNING(
            f"{len(half_pairs)} id(s) have a base or a foreground but not both: "
            f"{_listed([str(game_id) for game_id in half_pairs])}"
        ))
    if without_row:
        stdout.write(style.WARNING(f"{len(without_row)} pair(s) match no uma: {_listed(without_row)}"))
    if without_file:
        stdout.write(style.WARNING(
            f"{len(without_file)} uma(s) have no layered pair: "
            f"{_listed([f'{row.name} ({row.game_id})' for row in without_file])}"
        ))


# The game's trained-character icons (notes/team-trials-plan-2.md, PR 3).
TRAINED_FOLDER = "umas_trained"
# The Drive export adds "__<a long number>" before the extension; a file
# uploaded as it came from there matches as well as one renamed.
TRAINED_FILE = re.compile(r"^trained_chr_icon_(\d{4})_(\d{6})_(\d{2})(?:__\d+)?\.(?:png|webp)$")
# Gold first, silver when an outfit has no gold. `_03` exists on a few
# outfits and is never linked.
TRAINED_VARIANTS = ("02", "01")
# Where each outfit's race dress is read from, in order: the first that names
# a card wins (the two agree on every card both have).
DRESS_SNAPSHOTS = (SNAPSHOT_DIR / "cards.json", SNAPSHOT_DIR.parent / "jp_snapshot" / "cards.json")


def race_dresses(paths=None):
    """{card id: race dress id} from the snapshots' cards.json.

    A snapshot that is missing, unreadable or from before the extractor wrote
    `race_dress_id` adds nothing; the caller reports the outfits left without
    a dress, so a gap shows in the log instead of failing the deploy.
    """
    dresses = {}
    # Read at call time, so a test can point it at a cards.json of its own.
    for path in paths or DRESS_SNAPSHOTS:
        try:
            with open(path, encoding="utf-8") as handle:
                cards = json.load(handle)
        except (OSError, ValueError):
            continue
        for card in cards:
            if card.get("race_dress_id") is not None:
                dresses.setdefault(card["id"], card["race_dress_id"])
    return dresses


def trained_files():
    """{(character, dress): {variant: path}} for every icon in umas_trained/."""
    try:
        _folders, filenames = default_storage.listdir(TRAINED_FOLDER)
    except FileNotFoundError:
        return {}
    found = defaultdict(dict)
    for filename in sorted(filenames):
        match = TRAINED_FILE.match(filename)
        if match:
            character, dress, variant = (int(match.group(1)), int(match.group(2)), match.group(3))
            # Sorted, so a .png wins over a .webp of the same icon, stably.
            found[(character, dress)].setdefault(variant, f"{TRAINED_FOLDER}/{filename}")
    return found


def trained_pick(row, dresses, files):
    """(path, variant) for the icon an uma should get, or None.

    The character is the outfit id without its last two digits (Gold Ship's
    outfits are 1007xx); the file must name both her character and the dress
    her top star races in.
    """
    dress = dresses.get(row.game_id)
    variants = files.get((row.game_id // 100, dress), {}) if dress is not None else {}
    for variant in TRAINED_VARIANTS:
        if variant in variants:
            return variants[variant], variant
    return None


def link_trained(dry_run, stdout, style):
    """The whole run for --kind trained."""
    try:
        files = trained_files()
    except Exception as error:  # pylint: disable=broad-except
        # The deploy rule in link(): a Space that can't be listed skips the link.
        stdout.write(style.WARNING(f"Link skipped, {TRAINED_FOLDER}/ could not be listed: {error!r}"))
        return
    dresses = race_dresses()
    rows = {row.game_id: row for row in KINDS["umas"].rows()}

    picks = {game_id: trained_pick(row, dresses, files) for game_id, row in rows.items()}
    planned = [
        (row, picks[game_id]) for game_id, row in sorted(rows.items())
        if picks[game_id] and not row.trained_icon
    ]
    gold = sum(1 for _row, (_path, variant) in planned if variant == "02")

    verb = "Would link" if dry_run else "Linking"
    stdout.write(
        f"{verb} {len(planned)} uma(s) ({gold} gold, {len(planned) - gold} silver) "
        f"from {sum(len(v) for v in files.values())} file(s) in {TRAINED_FOLDER}/."
    )
    _report_trained(stdout, style, rows, dresses, picks)

    if dry_run or not planned:
        return

    with transaction.atomic():
        for row, (path, _variant) in planned:
            row.trained_icon = path
            row.save(update_fields=["trained_icon"])
    pvp_catalogue_cache.invalidate()
    pvp_guide_cache.invalidate()
    stdout.write(style.SUCCESS(f"Linked {len(planned)} uma(s)."))


def _report_trained(stdout, style, rows, dresses, picks):
    """Each leftover of --kind trained worth chasing: umas the snapshots give
    no dress (an outfit newer than both), and umas with a dress and no file."""
    no_dress = [row for game_id, row in sorted(rows.items()) if game_id not in dresses]
    no_file = [
        row for game_id, row in sorted(rows.items()) if game_id in dresses and not picks[game_id]
    ]
    if no_dress:
        stdout.write(style.WARNING(
            f"{len(no_dress)} uma(s) have no race dress in the snapshots: "
            f"{_listed([f'{row.name} ({row.game_id})' for row in no_dress])}"
        ))
    if no_file:
        stdout.write(style.WARNING(
            f"{len(no_file)} uma(s) have no trained icon: "
            f"{_listed([f'{row.name} ({row.game_id}, dress {dresses[row.game_id]})' for row in no_file])}"
        ))


class Command(BaseCommand):
    help = (
        "Set image_borderless from game_id for every uma or support card that has none yet, "
        "or (--kind layers) both layered uma images, or (--kind trained) the game's "
        "trained icon for Team Trials."
    )

    def add_arguments(self, parser):
        parser.add_argument("--kind", choices=sorted([*KINDS, "layers", "trained"]), required=True)
        parser.add_argument(
            "--dry-run", action="store_true",
            help="Report what would change without writing anything.",
        )

    def handle(self, *args, **options):
        if options["kind"] == "layers":
            link_layers(options["dry_run"], self.stdout, self.style)
        elif options["kind"] == "trained":
            link_trained(options["dry_run"], self.stdout, self.style)
        else:
            link(options["kind"], options["dry_run"], self.stdout, self.style)
