"""The link-preview drawing kit (share_card.py): fonts per character, and text
that fits its room."""

from calculatorapi import share_card
from calculatorapi.tests.base import CalculatorTestCase


class ShareCardTextTests(CalculatorTestCase):

    def test_characters_outfit_lacks_go_to_the_fallback(self):
        runs = share_card._runs("3rd Anniversary ★3 Select")  # pylint: disable=protected-access
        self.assertEqual(
            runs, [("3rd Anniversary ", False), ("★", True), ("3 Select", False)]
        )
        self.assertEqual(share_card._runs("Daiwa Scarlet ♡")[-1], ("♡", True))  # pylint: disable=protected-access

    def test_both_font_files_load(self):
        """A missing or unreadable file would fail every picture; this fails first."""
        self.assertGreater(share_card.text_width("Uma ★ ♡", 40), 0)

    def test_fit_cuts_at_a_word_with_an_ellipsis(self):
        text = "Champions Meeting 21 Capricorn Cup"
        width = share_card.text_width("Champions Meeting 21", 30)
        fitted = share_card.fit(text, 30, width + 30)
        self.assertEqual(fitted, "Champions Meeting 21…")
        self.assertEqual(share_card.fit(text, 30, 5000), text)

    def test_wrap_keeps_to_its_lines(self):
        text = " ".join(["Narita Brian (Blaze)"] * 12)
        lines = share_card.wrap(text, 34, 600, 2)
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[-1].endswith("…"))
        for line in lines:
            self.assertLessEqual(share_card.text_width(line, 34), 600)

    def test_one_line_cut_short_says_so(self):
        """wrap() used to end a one-line text at a word with no ellipsis, so a
        Pull Plan Library post's names read as the whole plan (2026-12-23)."""
        text = "Narita Brian (Blaze), Symboli Rudolf (Festival), Tokai Teio"
        lines = share_card.wrap(text, 34, 600, 1)
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].endswith("…"))
        self.assertEqual(share_card.wrap("Tokai Teio", 34, 600, 1), ["Tokai Teio"])

    def test_a_word_too_wide_for_the_room_is_cut_on_its_own_line(self):
        lines = share_card.wrap("Matikanetannhauser", 44, 200, 2)
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].endswith("…"))
        self.assertLessEqual(share_card.text_width(lines[0], 44), 200)

    def test_the_tail_is_never_what_gets_cut(self):
        text = " ".join(["Narita Brian (Blaze)"] * 12)
        for max_lines in (1, 2):
            with self.subTest(max_lines=max_lines):
                lines = share_card.wrap(text, 34, 600, max_lines, tail=" and 8 more")
                self.assertEqual(len(lines), max_lines)
                self.assertTrue(lines[-1].endswith("… and 8 more"))
                for line in lines:
                    self.assertLessEqual(share_card.text_width(line, 34), 600)

    def test_a_smaller_size_comes_before_a_cut(self):
        text = "Nakayama 2000m · Medium · Turf · Right"
        room = share_card.text_width(text, 28)
        self.assertEqual(share_card.wrap_shrinking(text, range(32, 25, -1), room, 1), (28, [text]))
        size, lines = share_card.wrap_shrinking(text, range(32, 25, -1), 200, 1)
        self.assertEqual(size, 26)
        self.assertTrue(lines[0].endswith("…"))
