"""What changed between two states of a PvP guide (pvp_guide_changes.py): every sentence, every
silent change, the keys, the roll-up, the names and who sees what."""
# One long table of sentences, and one small test per rule around it.
# pylint: disable=too-many-public-methods,unnecessary-lambda-assignment

import copy
import json
from unittest.mock import patch

from calculatorapi import pvp_guide_changes, pvp_guide_document
from calculatorapi.models import Skill, SupportCard, Uma
from calculatorapi.pvp_guide_changes import Names, compared, diff, every_line, known, lines, with_names
from calculatorapi.pvp_guides import guide_queryset
from calculatorapi.tests.base import CalculatorTestCase
from calculatorapi.tests.factories import make_scenario
from calculatorapi.tests.test_pvp_guide_editor import build_guide
from calculatorapi.tests.test_pvp_guides import make_skill


def document(**sections):
    """A guide document with nothing in it but `sections`."""
    empty = {
        "id": 1, "version": 1, "visibility": "public", "tools_public": False, "under_construction": False,
        "admin_comments": "", "scenario": None, "style_ranking": "", "short_description": "", "meta_analysis": "",
        "stat_configs": [], "team_comps": [], "uma_recommendations": [], "skill_recommendations": [],
        "style_notes": [], "decks": [],
    }
    return {**empty, **sections}


def uma_row(uma, style="late", stars=3, role="", note=""):
    return {"style": style, "uma": uma.pk, "stars": stars, "role": role, "note": note}


def skill_row(skill, style="front", category="speed", tier=None, note=""):
    return {"style": style, "category": category, "tier": tier, "skill": skill.pk, "note": note}


def slot(number, card=None, order=0, note="", **extra):
    return {
        "slot": number, "order": order, "is_borrow": number == 6, "support_card": card.pk if card else None,
        "note": note, "limit_break": None, **extra,
    }


def deck(*slots, pk=5, style="front", label="Standard", note="", is_highlighted=False):
    return {
        "id": pk, "style": style, "label": label, "note": note, "is_highlighted": is_highlighted, "slots": list(slots),
    }


def stat_row(style="front", label="", footnote="", **stats):
    blank = {"speed": "", "stamina": "", "power": "", "guts": "", "wit": ""}
    return {"style": style, "label": label, "footnote": footnote, **blank, **stats}


class ChangesTestCase(CalculatorTestCase):
    """A small catalogue, and one way to ask for the sentences."""

    maxDiff = None

    def setUp(self):
        self.shakur = Uma.objects.create(name="Air Shakur")
        self.oguri = Uma.objects.create(name="Oguri Cap (Christmas)")
        self.groundwork = make_skill("Groundwork", 200011)
        self.creek = self.card("Super Creek", "stamina")
        self.cafe = self.card("Manhattan Cafe", "stamina")
        self.kitasan = self.card("Kitasan Black", "speed")
        self.fine = self.card("Fine Motion", "wit")

    @staticmethod
    def card(name, card_type, rarity=3, **fields):
        return SupportCard.objects.create(name=name, card_type=card_type, rarity=rarity, **fields)

    def said(self, before, after, preview=True, edits=None):
        # Through JSON, because that is how the changes will be stored.
        changes = json.loads(json.dumps(diff(document(**before), document(**after))))
        return lines(changes, edits, preview=preview)

    def assert_says(self, section, before, after, *expected):
        """`section` going from one list of rows to another."""
        self.assertEqual(self.said({section: before}, {section: after}), list(expected))

    def assert_cards(self, before, after, *expected, **fields):
        """One deck's slots going from one list to another."""
        self.assert_says("decks", [deck(*before, **fields)], [deck(*after, **fields)], *expected)


class SentenceTests(ChangesTestCase):
    """Every row of the plan's sentence table."""

    def test_umas(self):
        row = lambda **fields: [uma_row(self.shakur, **fields)]
        section = "uma_recommendations"
        self.assert_says(section, [], row(), "Added ((Air Shakur)) to Late with 3 stars.")
        self.assert_says(section, [], row(stars=1, role="Ace", note="x"), "Added ((Air Shakur)) to Late with 1 star.")
        self.assert_says(section, row(), [], "Removed ((Air Shakur)) from Late.")
        self.assert_says(section, row(stars=2), row(), "Raised ((Air Shakur)) from 2 to 3 stars on Late.")
        self.assert_says(section, row(), row(stars=1), "Lowered ((Air Shakur)) from 3 to 1 star on Late.")
        self.assert_says(
            section, row(), row(role="Runaway blocker"), 'Changed ((Air Shakur))\'s role on Late to "Runaway blocker".',
        )
        self.assert_says(section, row(role="Ace"), row(), "Removed ((Air Shakur))'s role on Late.")
        self.assert_says(section, row(), row(note="Go early"), "Updated the note for ((Air Shakur)) on Late.")

    def test_an_outfit_keeps_its_own_brackets(self):
        self.assert_says(
            "uma_recommendations", [], [uma_row(self.oguri)], "Added ((Oguri Cap (Christmas))) to Late with 3 stars.",
        )

    def test_skills(self):
        row = lambda **fields: [skill_row(self.groundwork, **fields)]
        for before, after, expected in (
            ([], row(tier=1), "Added [[Groundwork]] to Front in Tier 1."),
            ([], row(tier=0), "Added [[Groundwork]] to Front in Tier 0."),
            ([], row(), "Added [[Groundwork]] to Front."),
            (row(), [], "Removed [[Groundwork]] from Front."),
            (row(tier=2), row(tier=1), "Raised [[Groundwork]] from Tier 2 to Tier 1 on Front."),
            (row(tier=1), row(tier=0), "Raised [[Groundwork]] from Tier 1 to Tier 0 on Front."),
            (row(tier=0), row(tier=2), "Lowered [[Groundwork]] from Tier 0 to Tier 2 on Front."),
            (row(), row(tier=0), "Put [[Groundwork]] in Tier 0 on Front."),
            (row(tier=0), row(), "Took [[Groundwork]] out of the tiers on Front."),
            (row(), row(category="acceleration"), "Moved [[Groundwork]] from Speed to Acceleration on Front."),
            (row(tier=2), row(category="acceleration", tier=1),
             "Moved [[Groundwork]] from Speed to Acceleration on Front, now Tier 1."),
            (row(tier=2), row(category="acceleration"),
             "Moved [[Groundwork]] from Speed to Acceleration on Front, now without a tier."),
            (row(), row(note="Must have"), "Updated the note for [[Groundwork]] on Front."),
        ):
            with self.subTest(expected):
                self.assert_says("skill_recommendations", before, after, expected)

    def test_general_skills(self):
        row = lambda **fields: [skill_row(self.groundwork, style="everyone", **fields)]
        for before, after, expected in (
            ([], row(), "Added [[Groundwork]] to General skills."),
            ([], row(tier=1), "Added [[Groundwork]] to General skills in Tier 1."),
            (row(), [], "Removed [[Groundwork]] from General skills."),
            (row(tier=2), row(tier=1), "Raised [[Groundwork]] from Tier 2 to Tier 1 in General skills."),
            (row(), row(category="green"), "Moved [[Groundwork]] from Speed to Green in General skills."),
            (row(), row(note="x"), "Updated the note for [[Groundwork]] in General skills."),
        ):
            with self.subTest(expected):
                self.assert_says("skill_recommendations", before, after, expected)

    def test_a_skill_in_two_categories_keeps_both(self):
        both = [skill_row(self.groundwork), skill_row(self.groundwork, category="recovery")]
        self.assert_says("skill_recommendations", both[:1], both, "Added [[Groundwork]] to Front.")
        self.assert_says("skill_recommendations", both, both[1:], "Removed [[Groundwork]] from Front.")

    def test_cards(self):
        creek, cafe = slot(1, self.creek), slot(1, self.cafe)
        self.assert_cards(
            [creek], [cafe], "Changed Super Creek (Stamina) to Manhattan Cafe (Stamina) on the Front Standard.",
        )
        self.assert_cards([], [creek], "Added Super Creek (Stamina) to the Front Standard.")
        self.assert_cards([creek], [], "Removed Super Creek (Stamina) from the Front Standard.")
        self.assert_cards(
            [creek], [slot(1, self.creek, note="2SP")],
            "Updated the note for Super Creek (Stamina) on the Front Standard.",
        )

    def test_a_card_out_of_one_slot_and_one_into_another_is_one_change(self):
        self.assert_cards(
            [slot(1, self.creek), slot(2, self.kitasan)], [slot(1, self.kitasan), slot(2, self.cafe)],
            "Changed Super Creek (Stamina) to Manhattan Cafe (Stamina) on the Front Standard.",
        )

    def test_alternatives(self):
        main, other = slot(1, self.kitasan), slot(1, self.creek, order=1)
        self.assert_cards([main], [main, other], "Added Super Creek (Stamina) as an alternative on the Front Standard.")
        self.assert_cards(
            [main, other], [main],
            "Removed Super Creek (Stamina) as an alternative on the Front Standard.",
        )
        self.assert_cards(
            [main, other], [main, slot(1, self.creek, order=1, note="or this")],
            "Updated the note for Super Creek (Stamina) on the Front Standard.",
        )

    def test_a_main_card_and_an_alternative_trading_places(self):
        made = "Made Manhattan Cafe (Stamina) the main pick over Super Creek (Stamina) on the Front Standard."
        after = [slot(1, self.cafe), slot(1, self.creek, order=1)]
        self.assert_cards([slot(1, self.creek), slot(1, self.cafe, order=1)], after, made)
        # The new main card was nowhere in the deck: still the main pick over the old one.
        self.assert_cards([slot(1, self.creek)], after, made)

    def test_a_card_changing_role_without_a_trade(self):
        creek, cafe = slot(1, self.creek), slot(1, self.cafe, order=1)
        # The alternative took the place, and the old main card left the deck.
        self.assert_cards(
            [creek, cafe], [slot(1, self.cafe)],
            "Changed Super Creek (Stamina) to Manhattan Cafe (Stamina) on the Front Standard.",
        )
        self.assert_cards(
            [creek, cafe], [creek, slot(2, self.cafe)],
            "Made Manhattan Cafe (Stamina) a main pick on the Front Standard.",
        )
        self.assert_cards(
            [creek, slot(2, self.cafe)], [creek, cafe],
            "Made Manhattan Cafe (Stamina) an alternative on the Front Standard.",
        )

    def test_decks(self):
        standard, whale = deck(slot(1, self.creek)), deck(slot(1, self.cafe), pk=6, label="Whale", note="Pricey")
        self.assert_says("decks", [standard], [standard, whale], "Added Whale to the Front decks.")
        self.assert_says("decks", [standard, whale], [standard], "Removed Whale from the Front decks.")
        self.assert_says("decks", [standard], [{**standard, "label": "Budget"}],
                         'Renamed "Standard" to "Budget" in the Front decks.')
        self.assert_says("decks", [standard], [{**standard, "style": "pace"}], "Moved Standard from Front to Pace.")
        self.assert_says(
            "decks", [standard], [deck(slot(1, self.cafe), style="pace", label="Budget")],
            "Moved Standard from Front to Pace.",
            'Renamed "Standard" to "Budget" in the Pace decks.',
            "Changed Super Creek (Stamina) to Manhattan Cafe (Stamina) on the Pace Budget.",
        )

    def test_a_deck_for_every_style(self):
        before, after = deck(style="everyone"), deck(slot(1, self.creek), style="everyone")
        self.assert_says("decks", [], [before], "Added Standard to the general decks.")
        self.assert_says("decks", [before], [after], "Added Super Creek (Stamina) to the Standard.")
        self.assert_says("decks", [before], [deck()], "Moved Standard from every style to Front.")

    def test_a_deck_named_after_its_style_says_it_once(self):
        for label, name in (
            ("Front", "Front"), ("Xoguri FRONT deck", "Xoguri FRONT deck"), ("Frontier", "Front Frontier"),
        ):
            with self.subTest(label):
                self.assert_cards([], [slot(1, self.creek)], f"Added Super Creek (Stamina) to the {name}.", label=label)

    def test_a_decks_own_notes_make_one_line(self):
        said = "Updated the notes on the Front Standard."
        text = slot(2, note="any speed")
        self.assert_says("decks", [deck(text)], [deck(text, note="Budget picks")], said)
        self.assert_cards([text], [slot(2, note="any wit")], said)
        self.assert_cards([], [text], said)
        self.assert_cards([text], [], said)
        self.assert_says(
            "decks", [deck(text)], [deck(slot(3, note="any wit"), slot(4, note="or guts"), note="x")],
            said,
        )

    def test_stats(self):
        section = "stat_configs"
        self.assert_says(
            section, [stat_row(stamina="1100", wit="900")], [stat_row(stamina="1200", wit="1000")],
            "Changed the Front stats: Stamina 1100 to 1200, Wit 900 to 1000.",
        )
        self.assert_says(section, [stat_row("everyone", stamina="1100")], [stat_row("everyone", stamina="1200")],
                         "Changed the recommended stats: Stamina 1100 to 1200.")
        self.assert_says(
            section, [stat_row("everyone", "Trackblazer", stamina="1100")],
            [stat_row("everyone", "Trackblazer", stamina="1200")],
            'Changed the "Trackblazer" stats: Stamina 1100 to 1200.',
        )
        self.assert_says(section, [stat_row(label="Minimum", guts="400")], [stat_row(label="Minimum", wit="900")],
                         'Changed the Front "Minimum" stats: Guts 400 to none, Wit to 900.')
        self.assert_says(
            section, [stat_row()], [stat_row(footnote="* with a gold")],
            "Updated the note on the Front stats.",
        )
        self.assert_says(section, [stat_row("everyone")], [stat_row("everyone", footnote="x")],
                         "Updated the note on the recommended stats.")

    def test_stat_rows_added_and_removed(self):
        for row, added, removed in (
            (stat_row(), "Added recommended stats for Front.", "Removed the recommended stats for Front."),
            (stat_row("everyone"), "Added recommended stats.", "Removed the recommended stats."),
            (stat_row(label="Minimum"), 'Added the "Minimum" stats for Front.',
             'Removed the "Minimum" stats for Front.'),
        ):
            with self.subTest(added):
                self.assert_says("stat_configs", [], [row], added)
                self.assert_says("stat_configs", [row], [], removed)

    def test_team_comps(self):
        comp = {"text": "2 Front + 1 Pace", "note": ""}
        self.assert_says("team_comps", [], [comp], "Added the team comp 2 Front + 1 Pace.")
        self.assert_says("team_comps", [comp], [], "Removed the team comp 2 Front + 1 Pace.")
        self.assert_says("team_comps", [comp], [{**comp, "note": "61%"}],
                         "Updated the note on the team comp 2 Front + 1 Pace.")

    def test_an_editors_own_full_stop_is_not_doubled(self):
        self.assert_says("team_comps", [], [{"text": "Triple Front!", "note": ""}], "Added the team comp Triple Front!")

    def test_style_ranking(self):
        for before, after, expected in (
            ("Front > Pace", "Pace > Front >> End > Late", "Changed the style ranking to Pace > Front >> End > Late."),
            ("", "Pace > Front", "Set the style ranking to Pace > Front."),
            ("Pace > Front", "", "Removed the style ranking."),
        ):
            with self.subTest(expected):
                self.assertEqual(self.said({"style_ranking": before}, {"style_ranking": after}), [expected])

    def test_scenario(self):
        ura, track = make_scenario(name="URA Finale").pk, make_scenario(name="Trackblazer").pk
        for before, after, expected in (
            (ura, track, "Changed the scenario from URA Finale to Trackblazer."),
            (None, track, "Set the scenario to Trackblazer."),
            (ura, None, "Removed the scenario URA Finale."),
        ):
            with self.subTest(expected):
                self.assertEqual(self.said({"scenario": before}, {"scenario": after}), [expected])

    def test_text_boxes(self):
        box = lambda style, body: {"style_notes": [{"style": style, "body": body}]}
        for before, after, expected in (
            ({}, {"meta_analysis": "Go early."}, "Updated the meta analysis."),
            ({"short_description": "Mile."}, {}, "Updated the short description."),
            (box("front", "Go erly."), box("front", "Go early."), "Updated the Front advice."),
            ({}, box("front", "Go early."), "Updated the Front advice."),
            (box("everyone", "One."), box("everyone", "Two."), "Updated the general advice."),
        ):
            with self.subTest(expected):
                self.assertEqual(self.said(before, after), [expected])


class SwapInsTests(ChangesTestCase):
    """An Honorable Mentions deck: a flat row of cards the site draws alike,
    whatever slot and order they were typed in."""

    def assert_mentions(self, before, after, *expected):
        self.assert_cards(before, after, *expected, label="Honorable Mentions", is_highlighted=True)

    def setUp(self):
        super().setUp()
        self.rows = [
            slot(1, self.creek, note="More stamina"), slot(1, self.kitasan, order=1, note="More speed"),
            slot(1, order=2, note="any wit card"), slot(2, self.fine, note="Wit"),
        ]

    def test_a_card_and_its_reason_swapped_together_is_one_line(self):
        for index, order in ((0, 0), (1, 1)):
            after = list(self.rows)
            gone = "Super Creek (Stamina)" if index == 0 else "Kitasan Black (Speed)"
            after[index] = slot(1, self.cafe, order=order, note="Another reason")
            self.assert_mentions(
                self.rows, after, f"Changed {gone} to Manhattan Cafe (Stamina) on the Front Honorable Mentions.",
            )

    def test_no_card_is_an_alternative(self):
        self.assert_mentions(
            self.rows, [*self.rows, slot(2, self.cafe, order=1)],
            "Added Manhattan Cafe (Stamina) to the Front Honorable Mentions.",
        )
        self.assert_mentions(
            self.rows, [self.rows[0], *self.rows[2:]],
            "Removed Kitasan Black (Speed) from the Front Honorable Mentions.",
        )

    def test_one_removed_and_another_added_elsewhere_are_two_lines(self):
        self.assert_mentions(
            self.rows, [*self.rows[1:], slot(3, self.cafe)],
            "Removed Super Creek (Stamina) from the Front Honorable Mentions.",
            "Added Manhattan Cafe (Stamina) to the Front Honorable Mentions.",
        )

    def test_any_new_order_is_silent(self):
        cards = [self.creek, None, self.fine, self.kitasan]
        notes = ["More stamina", "any wit card", "Wit", "More speed"]
        self.assert_mentions(self.rows, [slot(n + 1, c, note=t) for n, (c, t) in enumerate(zip(cards, notes))])

    def test_text_only_rows(self):
        said = "Updated the notes on the Front Honorable Mentions."
        edited = list(self.rows)
        edited[2] = slot(1, order=2, note="any guts card")
        self.assert_mentions(self.rows, edited, said)
        # A card in the text's place is a card added, and says only that.
        edited[2] = slot(1, self.cafe, order=2)
        self.assert_mentions(self.rows, edited, "Added Manhattan Cafe (Stamina) to the Front Honorable Mentions.")


class SilentTests(ChangesTestCase):
    """What never makes a line."""

    def test_an_unchanged_guide_and_a_real_document(self):
        guide = guide_queryset().get(pk=build_guide().guide.pk)
        before = pvp_guide_document.serialize(guide)
        self.assertEqual(diff(before, before), [])
        # The fields nobody named, all changed at once.
        after = copy.deepcopy(before)
        after.update(visibility="public", tools_public=True, under_construction=True, version=9,
                     admin_comments="Ask about the pace deck", updated_at="2027-01-01", event=99, a_later_field="x")
        self.assertEqual(diff(before, after), [])
        self.assertNotIn("private", json.dumps(compared(before)))

    def test_editors_comments_never_appear(self):
        before, after = document(admin_comments="secret one"), document(admin_comments="secret two", meta_analysis="Hi")
        changes = diff(before, after)
        self.assertEqual([change["key"] for change in changes], ["text:meta_analysis"])
        self.assertNotIn("secret", json.dumps([compared(before), compared(after), changes]))

    def test_order(self):
        other = make_skill("Lead the Pack", 200021)
        comps = [{"text": "A", "note": "1"}, {"text": "A", "note": "2"}, {"text": "B", "note": ""}]
        for section, rows in (
            ("uma_recommendations", [uma_row(self.shakur), uma_row(self.oguri)]),
            ("skill_recommendations", [skill_row(self.groundwork), skill_row(other)]),
            ("stat_configs", [stat_row(speed="1"), stat_row(speed="2"), stat_row(label="Minimum")]),
            ("team_comps", comps),
            ("decks", [deck(), deck(pk=6, label="Whale")]),
        ):
            with self.subTest(section):
                self.assert_says(section, rows, rows[::-1])

    def test_order_inside_a_deck(self):
        before = [slot(1, self.creek, note="a"), slot(1, self.fine, order=1, note="b"),
                  slot(1, order=2, note="or guts"), slot(2, self.kitasan, note="c")]
        # The two slots swapped, and the alternatives the other way round.
        after = [slot(2, self.creek, note="a"), slot(2, order=1, note="or guts"), slot(2, self.fine, order=2, note="b"),
                 slot(1, self.kitasan, note="c")]
        self.assert_cards(before, after)

    def test_one_card_held_twice_can_be_dragged(self):
        before = [slot(1, self.creek), slot(1, self.fine, order=1, note="a"), slot(2, self.kitasan),
                  slot(2, self.fine, order=1, note="b")]
        after = [slot(2, self.creek), slot(2, self.fine, order=1, note="a"), slot(1, self.kitasan),
                 slot(1, self.fine, order=1, note="b")]
        self.assert_cards(before, after)

    def test_limit_breaks_the_borrow_mark_and_the_swap_ins_mark(self):
        rows = [slot(1, self.creek), slot(1, self.fine, order=1)]
        changed = [{**row, "limit_break": 3, "is_borrow": True} for row in rows]
        self.assert_says("decks", [deck(*rows)], [deck(*changed, is_highlighted=True)])
        self.assert_says("decks", [deck(*rows, is_highlighted=True)], [deck(*rows)])

    def test_spacing_alone(self):
        before = document(
            meta_analysis="Go early.\nThen hold.", style_ranking="Front > Pace", decks=[deck(label="Whale deck")],
            uma_recommendations=[uma_row(self.shakur, role="Ace", note="Go  now")],
            stat_configs=[stat_row(speed="1100 +")],
            team_comps=[{"text": "2 Front+1 Pace", "note": ""}],
        )
        after = document(
            meta_analysis="Go early.\n\nThen  hold. ", style_ranking="Front>Pace", decks=[deck(label="Whale  deck")],
            uma_recommendations=[uma_row(self.shakur, role=" Ace", note="Go now ")],
            stat_configs=[stat_row(speed="1100+")],
            team_comps=[{"text": "2 Front + 1 Pace", "note": " "}],
        )
        self.assertEqual(diff(before, after), [])

    def test_an_older_document_reads_with_its_missing_fields_as_defaults(self):
        rows = deck(slot(1, self.creek))
        old = {key: value for key, value in rows.items() if key not in ("is_highlighted", "note")}
        old["slots"] = [{"slot": 1, "support_card": self.creek.pk}]
        self.assertEqual(diff({"decks": [old]}, document(decks=[rows])), [])

    def test_compared_twice_is_compared_once(self):
        once = compared(pvp_guide_document.serialize(guide_queryset().get(pk=build_guide().guide.pk)))
        self.assertEqual(compared(once), once)


class NoteTests(ChangesTestCase):
    """A note says only that it changed, and only on a row that stayed."""

    def test_a_note_is_never_quoted(self):
        before = document(
            uma_recommendations=[uma_row(self.shakur)], skill_recommendations=[skill_row(self.groundwork)],
            decks=[deck(slot(1, self.creek), slot(2, note="hush one"))], stat_configs=[stat_row()],
            team_comps=[{"text": "2 Front", "note": ""}],
        )
        after = document(
            uma_recommendations=[uma_row(self.shakur, note="hush")],
            skill_recommendations=[skill_row(self.groundwork, note="hush")],
            decks=[deck(slot(1, self.creek, note="hush"), slot(2, note="hush two"), note="hush")],
            stat_configs=[stat_row(footnote="hush")], team_comps=[{"text": "2 Front", "note": "hush"}],
        )
        changes = diff(before, after)
        self.assertEqual({change["kind"] for change in changes}, {"note"})
        self.assertEqual(len(changes), 6)
        self.assertNotIn("hush", json.dumps(changes))
        with patch.object(pvp_guide_changes, "NOTE_LINES", False):
            self.assertEqual(lines(changes, preview=True), [])

    def test_a_new_removed_or_swapped_row_adds_no_note_line(self):
        noted = {"note": "Why"}
        self.assert_says("uma_recommendations", [], [uma_row(self.shakur, **noted)],
                         "Added ((Air Shakur)) to Late with 3 stars.")
        self.assert_says("skill_recommendations", [skill_row(self.groundwork, **noted)], [],
                         "Removed [[Groundwork]] from Front.")
        self.assert_cards(
            [slot(1, self.creek, note="old"), slot(1, order=1, note="or any speed")],
            [slot(1, self.cafe, note="new"), slot(1, order=1, note="or any wit")],
            "Changed Super Creek (Stamina) to Manhattan Cafe (Stamina) on the Front Standard.",
        )
        self.assert_cards([slot(1, note="any speed")], [slot(1, self.creek, note="this")],
                          "Added Super Creek (Stamina) to the Front Standard.")
        self.assert_cards([slot(1, self.creek), slot(1, order=1, note="or any speed")], [],
                          "Removed Super Creek (Stamina) from the Front Standard.")

    def test_the_switch_drops_notes_and_nothing_else(self):
        before = document(uma_recommendations=[uma_row(self.shakur)], meta_analysis="One")
        after = document(uma_recommendations=[uma_row(self.shakur, stars=4, note="x")], meta_analysis="Two")
        raised, noted, text = (
            "Raised ((Air Shakur)) from 3 to 4 stars on Late.", "Updated the note for ((Air Shakur)) on Late.",
            "Updated the meta analysis.",
        )
        changes = diff(before, after)
        self.assertEqual(lines(changes, preview=True), [raised, noted, text])
        with patch.object(pvp_guide_changes, "NOTE_LINES", False):
            self.assertEqual(lines(changes, preview=True), [raised, text])


class EntryTests(ChangesTestCase):
    """A whole entry: its order, its keys, the roll-up and an editor's touch."""

    def keys(self, section, before, after):
        return [change["key"] for change in diff(document(**{section: before}), document(**{section: after}))]

    def test_order_by_section_then_by_style(self):
        scenario = make_scenario(name="Trackblazer").pk
        after = document(
            uma_recommendations=[uma_row(self.shakur), uma_row(self.oguri, style="runaway")],
            skill_recommendations=[
                skill_row(self.groundwork, style="end"), skill_row(self.groundwork, style="everyone"),
            ],
            decks=[deck()], stat_configs=[stat_row()], style_ranking="Front", scenario=scenario,
            team_comps=[{"text": "Triple Pace", "note": ""}], meta_analysis="x", short_description="x",
            style_notes=[{"style": "late", "body": "x"}, {"style": "front", "body": "x"}],
        )
        self.assertEqual(lines(diff(document(), after), preview=True), [
            "Added ((Oguri Cap (Christmas))) to Runaway with 3 stars.",
            "Added ((Air Shakur)) to Late with 3 stars.",
            "Added [[Groundwork]] to General skills.",
            "Added [[Groundwork]] to End.",
            "Added Standard to the Front decks.",
            "Added recommended stats for Front.",
            "Set the style ranking to Front.",
            "Added the team comp Triple Pace.",
            "Set the scenario to Trackblazer.",
            "Updated the meta analysis.",
            "Updated the short description.",
            "Updated the Front advice.",
            "Updated the Late advice.",
        ])

    def test_a_key_stays_while_its_thing_changes_further(self):
        umas, skills = "uma_recommendations", "skill_recommendations"
        uma_key = [f"uma:late:{self.shakur.pk}"]
        for after in ([uma_row(self.shakur, stars=4)], [uma_row(self.shakur, stars=1)], []):
            self.assertEqual(self.keys(umas, [uma_row(self.shakur)], after), uma_key)
        self.assertEqual(
            self.keys(umas, [], [uma_row(self.shakur)]),
            self.keys(umas, [], [uma_row(self.shakur, stars=5)]),
        )

        skill_key = [f"skill:front:speed:{self.groundwork.pk}"]
        for after in ([skill_row(self.groundwork, tier=1)], [skill_row(self.groundwork, category="recovery")],
                      [skill_row(self.groundwork, category="green", tier=3)], []):
            self.assertEqual(self.keys(skills, [skill_row(self.groundwork)], after), skill_key)
        self.assertEqual(self.keys(skills, [], [skill_row(self.groundwork)]),
                         self.keys(skills, [], [skill_row(self.groundwork, category="green", tier=1)]))

    def test_a_cards_key_is_the_card_that_was_there(self):
        before = [deck(slot(1, self.creek))]
        key = [f"card:5:{self.creek.pk}"]
        for after in (
            [], [slot(1, self.cafe)], [slot(1, self.fine)], [slot(4, self.cafe)],
            [slot(1, self.cafe), slot(1, self.creek, order=1)],
        ):
            self.assertEqual(self.keys("decks", before, [deck(*after)]), key)

    def test_keys_are_unique_when_rows_share_an_identity(self):
        keys = self.keys("stat_configs", [], [stat_row(), stat_row(), stat_row(speed="1")])
        self.assertEqual(keys, ["stats:front:", "stats:front::2", "stats:front::3"])

    def test_a_deck_brought_back_with_a_new_id_is_the_same_deck(self):
        before = [deck(slot(1, self.creek)), deck(pk=6, label="Whale")]
        after = [deck(slot(1, self.creek), pk=70), deck(pk=71, label="Whale")]
        self.assert_says("decks", before, after)
        after[0]["slots"] = []
        self.assert_says("decks", before, after, "Removed Super Creek (Stamina) from the Front Standard.")
        self.assertEqual(self.keys("decks", before, after), [f"card:5:{self.creek.pk}"])

    def many_skills(self, count, **fields):
        first = Skill.objects.order_by("-game_id").first().game_id + 10
        return [make_skill(f"Skill {first + n}", first + n, **fields) for n in range(count)]

    def test_more_than_six_of_a_kind_on_one_style_become_one(self):
        skills = self.many_skills(7)
        section = "skill_recommendations"
        self.assertEqual(len(self.said({}, {section: [skill_row(skill) for skill in skills[:6]]})), 6)
        self.assert_says(section, [], [skill_row(skill) for skill in skills], "Changed 7 skills on Front.")
        self.assert_says(section, [], [skill_row(skill, style="everyone") for skill in skills],
                         "Changed 7 General skills.")
        # By style: four on each of two is eight lines.
        spread = [skill_row(skill, style=style) for skill in skills[:4] for style in ("front", "pace")]
        self.assertEqual(len(self.said({}, {section: spread})), 8)

    def test_the_roll_up_of_every_kind(self):
        umas = [Uma.objects.create(name=f"Uma {n}") for n in range(7)]
        cards = [self.card(f"Card {n}", "speed") for n in range(8)]
        skills = self.many_skills(8)
        self.assert_says("uma_recommendations", [], [uma_row(uma) for uma in umas], "Changed 7 umas on Late.")
        self.assert_says(
            "decks", [deck(), deck(pk=6, label="Whale")],
            [deck(*(slot(n + 1, card) for n, card in enumerate(cards[:4]))),
             deck(*(slot(n + 1, card) for n, card in enumerate(cards[4:])), pk=6, label="Whale")],
            "Changed 8 cards on the Front decks.",
        )
        self.assert_says(
            "decks", [], [deck(pk=n, label=f"Deck {n}") for n in range(1, 8)],
            "Changed 7 of the Front decks.",
        )
        self.assert_says(
            "stat_configs", [], [stat_row(label=str(n)) for n in range(7)],
            "Changed 7 rows of Front stats.",
        )
        self.assert_says("team_comps", [], [{"text": str(n), "note": ""} for n in range(7)], "Changed 7 team comps.")
        # Notes are one kind wherever they are: eight on skills and one on an uma.
        self.assertEqual(
            self.said(
                {"skill_recommendations": [skill_row(skill) for skill in skills],
                 "uma_recommendations": [uma_row(self.shakur, style="front")]},
                {"skill_recommendations": [skill_row(skill, note="x") for skill in skills],
                 "uma_recommendations": [uma_row(self.shakur, style="front", note="x")]},
            ),
            ["Updated 9 notes on Front."],
        )

    def test_a_rolled_up_uma_counts_once(self):
        umas = [Uma.objects.create(name=f"Uma {n}") for n in range(4)]
        self.assert_says("uma_recommendations", [uma_row(uma) for uma in umas],
                         [uma_row(uma, stars=5, role="Ace") for uma in umas], "Changed 4 umas on Late.")

    def test_an_editors_rewording_and_deletion(self):
        before = {"uma_recommendations": [uma_row(self.shakur)], "meta_analysis": "a"}
        after = {"uma_recommendations": [uma_row(self.shakur, stars=5)], "meta_analysis": "b"}
        key = f"uma:late:{self.shakur.pk}"
        automatic = "Raised ((Air Shakur)) from 3 to 5 stars on Late."
        self.assertEqual(self.said(before, after, edits={key: {"text": "She is the ace now."}}),
                         ["She is the ace now.", "Updated the meta analysis."])
        self.assertEqual(self.said(before, after, edits={key: {"text": ""}})[0], automatic)
        self.assertEqual(self.said(before, after, edits={key: {"hidden": True}}), ["Updated the meta analysis."])
        everything = every_line(diff(document(**before), document(**after)), {key: {"hidden": True}}, preview=True)
        self.assertEqual(everything[0], {
            "key": key, "text": automatic, "automatic": automatic, "hidden": True, "members": [key],
        })

    def test_a_touched_line_stays_out_of_the_roll_up(self):
        skills = self.many_skills(9)
        after = {"skill_recommendations": [skill_row(skill) for skill in skills]}
        edits = {f"skill:front:new:{skills[0].pk}": {"hidden": True},
                 f"skill:front:new:{skills[1].pk}": {"text": "Mine."}}
        self.assertEqual(self.said({}, after, edits=edits), ["Mine.", "Changed 7 skills on Front."])
        # Put back, both of them: counted again.
        undone = {key: {"text": "", "hidden": False} for key in edits}
        self.assertEqual(self.said({}, after, edits=undone), ["Changed 9 skills on Front."])
        edits = {"many:skill:front": {"text": "Redid the skills."}}
        self.assertEqual(self.said({}, after, edits=edits), ["Redid the skills."])


class NameTests(ChangesTestCase):
    """What a line calls things, and what it does when they are gone."""

    def swapped(self, one, other):
        return self.said({"decks": [deck(slot(1, one))]}, {"decks": [deck(slot(1, other))]})[0]

    def test_a_card_says_its_rarity_unless_it_is_an_ssr(self):
        self.assertEqual(
            self.swapped(self.card("Super Creek", "stamina", rarity=2), self.card("Eishin Flash", "", rarity=1)),
            "Changed Super Creek (Stamina SR) to Eishin Flash (R) on the Front Standard.",
        )

    def test_a_stand_in_card_is_its_name(self):
        stand_in = self.card("SSR Speed", "speed", is_placeholder=True)
        self.assertEqual(self.swapped(self.creek, stand_in),
                         "Changed Super Creek (Stamina) to SSR Speed on the Front Standard.")

    def test_two_cards_that_share_a_name_read_differently(self):
        one = self.card("Tokai Teio", "speed", title="[Dream Big!]")
        other = self.card("Tokai Teio", "speed", translated_title="[A fan title]")
        third = self.card("Tokai Teio", "speed")
        self.assertEqual(self.swapped(one, other),
                         "Changed Tokai Teio (Speed) [Dream Big!] to Tokai Teio (Speed) on the Front Standard.")
        # Neither has Global's title, and UmaTL's is never borrowed.
        self.assertEqual(self.swapped(other, third),
                         "Changed Tokai Teio (Speed) to another Tokai Teio (Speed) on the Front Standard.")
        # Alone in an entry it needs no title.
        self.assertEqual(self.swapped(one, self.creek),
                         "Changed Tokai Teio (Speed) to Super Creek (Stamina) on the Front Standard.")

    def test_a_skills_mention_finds_the_same_skill_again(self):
        unique = make_skill("Shooting Star", 100011, rarity=5)
        inherited = make_skill("Shooting Star", 900011)
        for skill in (self.groundwork, unique, inherited):
            sentence = self.said({}, {"skill_recommendations": [skill_row(skill)]})[0]
            name = sentence.split("[[")[1].split("]]")[0]
            self.assertEqual(Skill.objects.resolve_names([name])[name.lower()], skill)

    def test_a_skill_only_out_in_japan(self):
        japan = make_skill("", 200031, availability="jp", translated_name="Fan Name")
        section = "skill_recommendations"
        before = {section: [skill_row(japan)]}
        after = {section: [skill_row(japan, tier=1, note="x"), skill_row(self.groundwork)]}
        added = "Added [[Groundwork]] to Front."
        self.assertEqual(self.said(before, after), [
            "Put [[Fan Name]] in Tier 1 on Front.", added, "Updated the note for [[Fan Name]] on Front.",
        ])
        self.assertEqual(self.said(before, after, preview=False), [added])
        # An editor's own words about it are hidden too.
        edits = {f"skill:front:speed:{japan.pk}": {"text": "Fan Name is great."}}
        self.assertEqual(self.said(before, after, preview=False, edits=edits), [added])
        # On global now: the line appears, under its global name.
        Skill.objects.filter(pk=japan.pk).update(availability="global", name="Real Name")
        self.assertEqual(self.said(before, after, preview=False)[0], "Put [[Real Name]] in Tier 1 on Front.")

    def test_a_roll_up_does_not_count_a_hidden_skill(self):
        skills = [make_skill(f"Skill {n}", 300000 + n, availability="jp" if n < 2 else "global") for n in range(9)]
        after = {"skill_recommendations": [skill_row(skill) for skill in skills]}
        self.assertEqual(self.said({}, after), ["Changed 9 skills on Front."])
        self.assertEqual(self.said({}, after, preview=False), ["Changed 7 skills on Front."])

    def test_what_left_the_catalogue_makes_no_line(self):
        scenario = make_scenario(name="URA Finale")
        before = document(
            uma_recommendations=[uma_row(self.shakur)], skill_recommendations=[skill_row(self.groundwork)],
            decks=[deck(slot(1, self.creek), slot(2, self.fine))], scenario=scenario.pk,
        )
        after = document(decks=[deck(slot(2, self.fine))])
        self.assertEqual(len(diff(*known(before, after))), 4)
        for row in (self.shakur, self.groundwork, self.creek, scenario):
            row.delete()
        with self.assertNumQueries(4):
            pair = known(before, after)
        self.assertEqual(diff(*pair), [])

    def test_a_line_outlives_what_it_is_about(self):
        japan = make_skill("", 200031, availability="jp", translated_name="Fan Name")
        after = document(
            uma_recommendations=[uma_row(self.shakur)],
            skill_recommendations=[skill_row(self.groundwork), skill_row(japan)],
            decks=[deck(slot(1, self.cafe))],
        )
        changes = diff(document(decks=[deck(slot(1, self.creek))]), after)
        stored = json.loads(json.dumps(with_names(changes)))
        self.assertNotIn("Fan Name", json.dumps(stored))
        for row in (self.shakur, self.groundwork, japan, self.creek):
            row.delete()
        # Plain words: there is nothing left for a chip to open. The skill
        # nobody can check any more has no line.
        self.assertEqual(lines(stored, preview=True), [
            "Added Air Shakur to Late with 3 stars.",
            "Added Groundwork to Front.",
            "Changed Super Creek (Stamina) to Manhattan Cafe (Stamina) on the Front Standard.",
        ])
        self.assertEqual(with_names(stored), stored)
        # Never saved: no line rather than a line about nothing.
        self.assertEqual(lines(changes, preview=True), [])

    def test_queries(self):
        after = document(
            uma_recommendations=[uma_row(self.shakur), uma_row(self.oguri)],
            skill_recommendations=[skill_row(self.groundwork)], scenario=make_scenario().pk,
        )
        before = document(decks=[deck(slot(1, self.creek), slot(2, self.fine))])
        after["decks"] = [deck(slot(1, self.cafe), slot(2, self.kitasan))]
        with self.assertNumQueries(0):
            changes = diff(before, after)
        with self.assertNumQueries(4):
            lines(changes, preview=False)
        names = Names(changes)
        with self.assertNumQueries(0):
            lines(changes, preview=False, names=names)
