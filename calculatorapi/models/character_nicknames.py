from django.core.exceptions import ValidationError
from django.db import models

# A nickname is a word or two, not a sentence.
NICKNAME_MAX_LENGTH = 60
# Enough for every spelling the community uses for one character.
NICKNAMES_MAX_COUNT = 30


class CharacterNicknames(models.Model):
    """
    The names players call one character by, so search finds her by any of
    them (a teammate's ask; notes/character-nicknames-plan.md).

    ONE RECORD PER CHARACTER, keyed by the game's 4-digit character id, so a
    nickname finds every outfit (`Uma.character_id`, `game_id // 100`) and
    every support card (`SupportCard.character_id`) of hers. There is no
    character table, so the key is a plain integer with no foreign key.
    One record rather than a row per nickname: adding a nickname to a
    character who has some is a CHANGE, which Admin mode's Ctrl+Z undoes,
    the editor is one box, and the Lab's Sheet takes a paste into it.

    NEVER SHOWN. Search matches a nickname and nothing on the site prints
    one, the skill aliases' rule. They travel only as the
    `character_nicknames` map beside a catalogue (views/pvp_catalogue.py),
    never as a field of an uma or a card, and never on a page's embedded
    payload (an Encyclopedia detail), so they reach no page's source.

    Typed by the team by hand, over time. No import and no starter list:
    a character nobody has typed for has no record.
    """

    character_id = models.PositiveIntegerField(
        unique=True,
        help_text="The game's 4-digit character id: an uma's outfit id without its last two digits "
                  "(Gold Ship's outfits are 1007xx, so 1007).",
    )
    names = models.TextField(
        blank=True,
        help_text="One nickname per line. Search finds every outfit and support card of this "
                  "character by any of them. Never shown on the site.",
    )

    class Meta:
        ordering = ("character_id",)
        verbose_name = "character nicknames"
        verbose_name_plural = "character nicknames"

    def __str__(self):
        # The id only: naming the character would be a query per row.
        return f"Character {self.character_id}"

    def clean(self):
        """Trim each line, drop blanks and repeats (ignoring case), and hold
        a line to NICKNAME_MAX_LENGTH and a record to NICKNAMES_MAX_COUNT."""
        super().clean()
        kept, seen = [], set()
        for line in (self.names or "").splitlines():
            name = " ".join(line.split())
            if not name or name.casefold() in seen:
                continue
            if len(name) > NICKNAME_MAX_LENGTH:
                raise ValidationError(
                    {"names": f"Keep each nickname to {NICKNAME_MAX_LENGTH} characters: \"{name[:20]}...\" is longer."}
                )
            seen.add(name.casefold())
            kept.append(name)
        if len(kept) > NICKNAMES_MAX_COUNT:
            raise ValidationError({"names": f"Up to {NICKNAMES_MAX_COUNT} nicknames per character."})
        self.names = "\n".join(kept)

    @classmethod
    def as_map(cls):
        """{character id (a string, as JSON keys are): [nickname, ...]} for
        every character with one, in one query. What /pvp-catalogue and
        /calculator-data send as `character_nicknames`."""
        return {
            str(record.character_id): names
            for record in cls.objects.all()
            if (names := record.as_list())
        }

    def as_list(self):
        """The nicknames as a list, in the order typed."""
        return [name for name in (self.names or "").splitlines() if name.strip()]
