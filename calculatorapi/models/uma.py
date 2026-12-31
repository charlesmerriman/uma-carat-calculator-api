import re

from django.core.files.storage import default_storage
from django.db import models

from calculatorapi.small_uma_art import small_layers_from_names, store_small_copy
from calculatorapi.webp_upload import as_webp

# The six-digit card id at the front of an uma image filename
# (`umas/102001-Seiun-Sky.png`). The optional leading `<digit>-` is the star
# rarity some newer uploads carry (`3-111801-Admire-Groove.png`); it is not part
# of the id. Anchored at the start so a stray six-digit run elsewhere in a name
# can never be mistaken for the id.
IMAGE_GAME_ID = re.compile(r"^(?:\d-)?(\d{6})-")


def layers_from_names(base_name, foreground_name):
    """Uma.portrait_layers from the two stored file names, for a query that
    reads columns rather than rows (views/skills.py). None unless both are set."""
    if not (base_name and foreground_name):
        return None
    return {"base": default_storage.url(base_name), "foreground": default_storage.url(foreground_name)}


def game_id_from_image(image_name):
    """The card id an uma image filename starts with, as an int, or None."""
    if not image_name:
        return None
    match = IMAGE_GAME_ID.match(image_name.rsplit("/", 1)[-1])
    return int(match.group(1)) if match else None


class Rarity(models.IntegerChoices):
    """An outfit's initial star count. The number IS the game's value."""
    ONE = 1, "★1"
    TWO = 2, "★2"
    THREE = 3, "★3"


class RunningStyle(models.IntegerChoices):
    """The game's `running_style` numbering, kept as-is so the import is a copy."""
    FRONT = 1, "Front runner"
    PACE = 2, "Pace chaser"
    LATE = 3, "Late surger"
    END = 4, "End closer"


class Aptitude(models.IntegerChoices):
    """Aptitude grades on the game's 1..8 scale, stored as the game stores them."""
    G = 1, "G"
    F = 2, "F"
    E = 3, "E"
    D = 4, "D"
    C = 5, "C"
    B = 6, "B"
    A = 7, "A"
    S = 8, "S"


# Columns the game-data import owns on Uma, in the order the admin shows them.
# Everything here is filled by `manage.py import_game_data` from the committed
# snapshot and is nullable so "not imported yet" is distinguishable from a
# real value (a growth bonus of 0 is real).
def _game_int(help_text, choices=None):
    return models.PositiveSmallIntegerField(
        null=True, blank=True, choices=choices, help_text=help_text,
    )


# The game's id ranges, by what kind of row an uma is (a teammate, 2026-11-10).
# Only a TRAINEE can be trained and raced, so only a trainee belongs in a
# PvP picker; the other two exist for their pictures (a favourite, an account
# picture, later a contributor's avatar):
#   1xxxxx  a trainee outfit (102001 = Special Week's first outfit)
#   2xxxxx  an NPC racer with racing silks (Happy Meek, 200101)
#   8xxxxx  an NPC from the school, not a racer (Tazuna Hayakawa, 800101)
#   9xxxxx  a trainee's casual clothes (Special Week (Casual), 901001)
TRAINEE_IDS = (100_000, 200_000)
CASUAL_IDS = (900_000, 1_000_000)


class UmaKind(models.TextChoices):
    """What an uma row is, worked out from its game id (`Uma.kind`)."""

    TRAINEE = "trainee", "Trainee"
    CASUAL = "casual", "Casual outfit"
    NPC = "npc", "NPC"
    # The one kind no game id says: a ticked `Uma.is_placeholder`.
    PLACEHOLDER = "placeholder", "Placeholder"


def uma_kind(game_id):
    """The UmaKind of a game id. No id (a hand-made row) counts as a trainee:
    an outfit entered before its number is known. The stand-in uma has none
    either, and `Uma.kind` reads her tick before asking here."""
    if game_id is None or TRAINEE_IDS[0] <= game_id < TRAINEE_IDS[1]:
        return UmaKind.TRAINEE
    if CASUAL_IDS[0] <= game_id < CASUAL_IDS[1]:
        return UmaKind.CASUAL
    return UmaKind.NPC


class Uma(models.Model):
    name = models.CharField(max_length=255)
    # The game's own id for this outfit: character `1020` outfit `01` is
    # `102001`, so `game_id // 100` is the character. Unique because it is the
    # join key for everything imported from the game data (skills, aptitudes,
    # base stats); nullable because placeholder rows like "(All)" have none.
    # Backfilled by 0059 from the image filename, which has always started
    # with it, and entered in the admin for new rows.
    game_id = models.PositiveIntegerField(
        unique=True,
        null=True,
        blank=True,
        help_text=(
            "Numeric card id from the game data (e.g. 102001). The first six "
            "digits of the image filename. Editors rarely need to touch this."
        ),
    )
    # When the outfit comes out on Global, by the game's own data: the first
    # gacha that offers it or main story chapter that gives it in the global
    # client (clamped to Global's launch), written by the import only. None
    # for an outfit nothing in the client gives yet, or one it doesn't hold. May be AHEAD of today: the client ships
    # outfits before their banners. One half of "on global"; the rule is
    # calculatorapi/global_release.py, never compared by hand.
    global_release_at = models.DateTimeField(
        null=True,
        blank=True,
        editable=False,
        help_text=(
            "When the outfit comes out on Global, by the game's own data (may be ahead "
            "of today). Set by the game-data import only."
        ),
    )
    image = models.ImageField(upload_to="umas/", blank=True, null=True)
    # A second art asset, not a replacement: the same card art without the
    # rarity border. Rendered by the oshi picker and the account picture, via
    # `portrait` below; attached to the row (matched on game_id) by
    # `manage.py link_borderless_umas`.
    # Its own folder in the Space, so the picker lists the two sets apart.
    image_borderless = models.ImageField(
        upload_to="umas_borderless/",
        blank=True,
        null=True,
        verbose_name="borderless image",
        help_text="The same art without the rarity border. Optional.",
    )
    # The layered art (notes/layered-uma-art-plan.md): the exported base portrait,
    # then the site's own frame, then a foreground holding whatever sticks out
    # past the frame (ears, hair, hats). Two more assets beside the borderless
    # one, which stays for the frameless places. The site draws them only as a
    # pair (`portrait_layers`). The foreground is the 392x420 canvas: the frame's
    # 360 box plus 60 px of headroom and 16 px each side. Linked from game_id by
    # `manage.py link_borderless_art --kind layers`; an upload becomes WebP.
    image_layer_base = models.ImageField(
        upload_to="umas_layered/base/",
        blank=True,
        null=True,
        verbose_name="layered base",
        help_text="The layered portrait's square base, drawn under the frame. Optional.",
    )
    image_layer_foreground = models.ImageField(
        upload_to="umas_layered/foreground/",
        blank=True,
        null=True,
        verbose_name="layered foreground",
        help_text=(
            "What sticks out past the frame, drawn over it: the 392x420 export from "
            "the same set as the base. Shown only when both are set."
        ),
    )
    # The names of the two layers' small copies (small_uma_art.py), blank until
    # there are any. Plain names and not ImageFields: nobody picks or uploads
    # one, and an ImageField would offer its folder in the picture library. The
    # database defaults are for the version still running during the deploy.
    small_layer_base = models.CharField(
        max_length=120, blank=True, default="", db_default="", editable=False,
        help_text="The layered base's small copy in storage. Set by the site.",
    )
    small_layer_foreground = models.CharField(
        max_length=120, blank=True, default="", db_default="", editable=False,
        help_text="The layered foreground's small copy in storage. Set by the site.",
    )
    # The game's own "trained character" icon (notes/team-trials-plan-2.md,
    # PR 3): her portrait already inside the game's horseshoe frame, gold
    # (`_02`) or silver (`_01`), 232x256. Only the Team Trials page draws it,
    # in place of its drawn gold ring (RoundPortrait), so it is the one uma
    # picture with a frame baked in. Linked from the outfit's race dress by
    # `manage.py link_borderless_art --kind trained`.
    trained_icon = models.ImageField(
        upload_to="umas_trained/",
        blank=True,
        null=True,
        verbose_name="trained icon",
        help_text="The game's round portrait in its horseshoe frame, for Team Trials. Optional.",
    )
    admin_comments = models.TextField(blank=True, null=True, help_text="Notes for editors.")

    # The uma twin of SupportCard.is_placeholder (0121): a stand-in for "any
    # filler uma", for a team slot. Not an uma of the game's: no game id, so no
    # character, aptitudes or skills. Unlike a stand-in card she is out of
    # `pickable()`, and so of every list of umas on the site; the two places
    # that want her ask for `placeholders()`. The PvP teams and the runs copied
    # from them take her, more than once if need be (pvp_teams.check_lineup).
    # The database default is for the version still running during the deploy.
    is_placeholder = models.BooleanField(
        default=False,
        db_default=False,
        verbose_name="placeholder",
        help_text=(
            "A stand-in for any filler uma. Always pickable in My team, more than "
            "once on a team, and shown nowhere else. Leave its game id blank."
        ),
    )

    # PUBLIC, and rendered -- unlike admin_comments above, which nothing on the
    # site displays. Shown as an overlay when a player hovers or focuses the uma's
    # art on the Timeline. It describes the uma itself ("Great pace parent"), so it
    # reads the same on every banner; advice about one particular banner belongs
    # on the UmasOnUmaBanner.recommendation junction instead.
    #
    # Capped at 100 because the overlay has to fit the narrowest tile the Timeline
    # draws. CharField rather than TextField so the admin form and the column both
    # enforce the cap; default "" rather than null so "no purpose" has exactly one
    # representation.
    purpose = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text=(
            "Shown publicly when a player hovers this uma's art on the Timeline, "
            "e.g. \"Great pace parent.\" Leave blank to show nothing. Notes for "
            "other editors go in Admin comments instead."
        ),
    )

    # Two INTRINSIC selector gates, stored because neither is derivable from
    # banner data: a time-limited unit and a non-★3 unit both appear on ordinary
    # banners and look exactly like a selectable unit from here. They are
    # independent of the JP cutoff and bite even under an unrestricted (null)
    # one -- see calculatorapi/eligibility.py. The ★ half is `rarity`, further
    # down with the rest of the game data, read through `is_three_star`.
    is_time_limited = models.BooleanField(
        default=False,
        help_text=(
            "Only obtainable during a limited window, so selector tickets and "
            "step-ups can never take them. Hides this uma from every selector "
            "picker and stops a selector funding a banner it is featured on."
        ),
    )
    # ---- Game data, imported. See the note above _game_int. ----
    title = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text="The outfit's title from the game, e.g. \"[Special Dreamer]\".",
    )
    rarity = _game_int(
        "Initial star count. Selectors and step-ups only grant ★3 umas, so ★1 "
        "and ★2 are hidden from the pickers. Blank counts as ★3. Imported for "
        "umas on global; set it by hand for one that is not there yet.",
        choices=Rarity.choices,
    )
    running_style = _game_int("Default strategy.", choices=RunningStyle.choices)
    apt_turf = _game_int("Turf aptitude.", choices=Aptitude.choices)
    apt_dirt = _game_int("Dirt aptitude.", choices=Aptitude.choices)
    apt_short = _game_int("Short distance aptitude.", choices=Aptitude.choices)
    apt_mile = _game_int("Mile aptitude.", choices=Aptitude.choices)
    apt_medium = _game_int("Medium distance aptitude.", choices=Aptitude.choices)
    apt_long = _game_int("Long distance aptitude.", choices=Aptitude.choices)
    apt_front = _game_int("Front runner aptitude.", choices=Aptitude.choices)
    apt_pace = _game_int("Pace chaser aptitude.", choices=Aptitude.choices)
    apt_late = _game_int("Late surger aptitude.", choices=Aptitude.choices)
    apt_end = _game_int("End closer aptitude.", choices=Aptitude.choices)
    base_speed = _game_int("Speed at the initial star count.")
    base_stamina = _game_int("Stamina at the initial star count.")
    base_power = _game_int("Power at the initial star count.")
    base_guts = _game_int("Guts at the initial star count.")
    base_wit = _game_int("Wit at the initial star count.")
    growth_speed = _game_int("Speed growth bonus, percent.")
    growth_stamina = _game_int("Stamina growth bonus, percent.")
    growth_power = _game_int("Power growth bonus, percent.")
    growth_guts = _game_int("Guts growth bonus, percent.")
    growth_wit = _game_int("Wit growth bonus, percent.")
    # Every star level's stats, not only the initial one the base_* columns
    # hold: the Encyclopedia's uma page switches between them (owner,
    # 2026-11-12). One JSON list rather than fifteen more columns, because
    # nothing filters or sorts by it: it is read whole with its outfit.
    # [{"star": 3, "speed": 83, "stamina": 88, ...}, ...], ascending, one entry
    # per star level the game lists (★1 outfits have five, ★3 outfits three).
    # Global's when the outfit is out there, else the JP client's.
    star_stats = models.JSONField(
        default=list,
        blank=True,
        help_text="Stats at every star level, from the game-data import.",
    )
    # The JP client's own name and title, shown beside the English ones on the
    # Encyclopedia page. From the JP snapshot for every outfit it holds, global
    # ones included. Blank when the import ran without it.
    jp_name = models.CharField(
        max_length=100, blank=True, default="", verbose_name="JP name",
        help_text="The character's name in the JP client, e.g. スペシャルウィーク.",
    )
    jp_title = models.CharField(
        max_length=100, blank=True, default="", verbose_name="JP title",
        help_text="The outfit's title in the JP client, e.g. [スペシャルドリーマー].",
    )
    # UmaTL's English title (scripts/data/umatl/), written by the import for
    # every id the JP snapshot holds. Shown only while `title` is blank: Global's
    # title and an editor's both win, and the page credits UmaTL when it shows
    # (`uses_translated_title`). Never read by an AI feature (UmaTL's terms).
    translated_title = models.CharField(
        max_length=100, blank=True, default="",
        help_text="UmaTL's English title, shown only while title is blank. Import-owned.",
    )
    # The character's career goals on the default route, as the game files
    # state them (scripts/data/master_snapshot/objectives.json). The game keys
    # them by CHARACTER; with no character row to hold them, the import writes
    # the same list to each of her outfits. Every kind is kept; the API shows
    # only the ones it can word (calculatorapi/career.py).
    career_objectives = models.JSONField(
        default=list,
        blank=True,
        help_text="Career goals from the game-data import, in order.",
    )

    @property
    def shown_title(self):
        """The title a reader sees: Global's or an editor's, else UmaTL's."""
        return self.title or self.translated_title

    @property
    def uses_translated_title(self):
        """Does the shown title come from UmaTL (so the page credits it)?"""
        return not self.title and bool(self.translated_title)

    @property
    def character_id(self):
        """The game's character id: an outfit id is `<character><outfit>`."""
        return self.game_id // 100 if self.game_id else None

    @classmethod
    def outfit_ids(cls, uma_ids):
        """Every uma id that shares a character with one of `uma_ids`, those
        ids included, sorted: a favourite Oguri Cap gives every Oguri Cap
        outfit. GET /account sends it so the rainbow frame goes on any outfit
        of a favourite, on every page, without each page needing to know about
        characters (owner, 2026-10-16).

        The character is `game_id // 100`, so one character's outfits are the
        game ids in [character * 100, character * 100 + 99]: a range per
        character rather than loading the whole catalogue to compare in
        Python. An uma with no game id (not imported yet) matches only itself.
        """
        ids = set(uma_ids)
        characters = {
            game_id // 100
            for game_id in cls.objects.filter(pk__in=ids, game_id__isnull=False)
            .values_list("game_id", flat=True)
        }
        if characters:
            same_character = models.Q()
            for character in characters:
                same_character |= models.Q(
                    game_id__gte=character * 100, game_id__lt=(character + 1) * 100
                )
            ids.update(cls.objects.filter(same_character).values_list("pk", flat=True))
        return sorted(ids)

    # The one catalogue row that is not a uma at all: a banner uses it to
    # mean "every uma". Matched by exact name so a real uma could never be
    # caught by it.
    ALL_PLACEHOLDER_NAME = "(All)"

    @classmethod
    def pickable(cls):
        """The umas anyone may be OFFERED as a favourite (an oshi).

        Three rules, in ONE place so GET /umas (the picker's catalogue) and
        PATCH /account (the write) cannot disagree about who is on offer:

          * With a picture. A pick has to render, and a tile that draws blank
            is a worse experience than a 400.
          * Not the "(All)" placeholder, which stands for every uma and none.
          * Not a stand-in for a team slot (`is_placeholder`), who is nobody.

        Costume variants ("Special Week (Summer)") ARE in this set; whether a
        given person may ADD one is a supporter perk decided per request
        (benefits.oshi_variants), not a property of the row, so the catalogue
        carries `is_costume_variant` and the picker locks those tiles for a
        free account. Owner's call, 2026-10-07.

        A pick made BEFORE a rule existed is kept, not refused: the account
        serializer tests only what a save ADDS against this.
        """
        return (
            cls.objects.exclude(image="")
            .exclude(image__isnull=True)
            .exclude(name__iexact=cls.ALL_PLACEHOLDER_NAME)
            .filter(is_placeholder=False)
        )

    @classmethod
    def placeholders(cls):
        """The stand-ins a PvP team slot may hold (`is_placeholder`), once they
        have a picture, the rule the stand-in cards follow."""
        return cls.objects.filter(is_placeholder=True).exclude(image="").exclude(image__isnull=True)

    @classmethod
    def trainees(cls):
        """The pickable umas that can race: what every PvP picker offers (the
        team builder, the guide editor, the Collection, CM Runs). Casual
        outfits and NPCs stay in `pickable()`, so they can still be a favourite.
        Worked out from the game id rather than stored, because the id already
        says it and a stored flag could disagree with it."""
        return cls.pickable().filter(
            models.Q(game_id__isnull=True) | models.Q(game_id__gte=TRAINEE_IDS[0], game_id__lt=TRAINEE_IDS[1])
        )

    @property
    def kind(self):
        """Trainee, casual outfit or NPC (UmaKind), from the game id, or a ticked stand-in."""
        return UmaKind.PLACEHOLDER if self.is_placeholder else uma_kind(self.game_id)

    @property
    def is_costume_variant(self):
        """An alternate outfit of a character ("Special Week (Summer)") rather
        than the base row. The game names every variant with a parenthesised
        outfit, and nothing else in the catalogue has one except the "(All)"
        placeholder, which `pickable()` removes first."""
        return "(" in self.name

    @property
    def portrait(self):
        """The art to draw when the uma stands for a PERSON: the borderless cut
        if there is one, else the bordered card art.

        The oshi picker and the account picture show the art as a small
        square, where the rarity border reads as a frame around a frame.
        Falling back keeps every uma pickable while the borderless set has
        gaps (a new outfit gets its bordered art first). One property so
        GET /umas and GET /account cannot disagree about which file a pick
        shows.
        """
        return self.image_borderless or self.image

    @property
    def portrait_layers(self):
        """The layered art as {"base": url, "foreground": url}, or None.

        Only when BOTH files are set: a foreground lines up only with the base
        from the same export, so half a pair never reaches a page (the site
        then draws `portrait` as before). The URLs are storage URLs, the same
        ones an ImageField serializer gives without a request in its context.
        """
        # str() of a FieldFile is its stored name ("" when unset).
        return layers_from_names(str(self.image_layer_base or ""), str(self.image_layer_foreground or ""))

    @property
    def portrait_layers_small(self):
        """`portrait_layers` in small copies, the base 192 px wide
        (small_uma_art.py), or None when either has none, and the full ones are
        drawn. The site picks between the two by the size she is drawn at."""
        return small_layers_from_names(
            str(self.image_layer_base or ""), str(self.image_layer_foreground or ""),
            self.small_layer_base, self.small_layer_foreground,
        )

    def save(self, *args, **kwargs):
        layers = {"small_layer_base": self.image_layer_base, "small_layer_foreground": self.image_layer_foreground}
        uploaded = [name for name, layer in layers.items() if layer and not getattr(layer, "_committed", True)]
        # A PNG uploaded to either layer is stored as lossless WebP
        # (webp_upload.py). Files picked from storage are left alone.
        as_webp(self.image_layer_base)
        as_webp(self.image_layer_foreground)
        super().save(*args, **kwargs)
        if uploaded:
            # After the save, which is what gives an upload its final name.
            for name in uploaded:
                setattr(self, name, store_small_copy(layers[name].name))
            super().save(update_fields=uploaded, using=self._state.db)

    @property
    def is_three_star(self):
        """Can a selector or step-up grant this uma, as far as stars go?

        Derived from `rarity` rather than stored. An unknown rarity counts as
        ★3 on purpose: an uma nobody has data for yet stays selectable, which
        is what the old default-ticked "Is ★3" box did. /calculator-data still
        sends this under the same name, so the client never saw the change.
        """
        return self.rarity is None or self.rarity == Rarity.THREE

    def __str__(self):
        return f"{self.name}"
