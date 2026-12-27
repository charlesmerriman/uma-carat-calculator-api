"""
A planner note without its marks (note_marks.py). The grammar is the site's
(frontend utils/playerNote.ts and its playerNote.test.ts), so these are its
cases: what reads as a mark there goes here, what stays there stays here.
"""

from django.test import SimpleTestCase

from calculatorapi.note_marks import plain_note


class PlainNoteTests(SimpleTestCase):

    def test_marks_go_and_the_words_stay(self):
        for typed, plain in (
            ("**bold** and *italic*", "bold and italic"),
            ("***both***", "both"),
            ("==red==", "red"),
            ("**Take *one* copy**", "Take one copy"),
            ("==**now**==", "now"),
            ("[[Concentration]] for ((Oguri Cap))", "Concentration for Oguri Cap"),
            ("[[ Concentration ]]s", "Concentrations"),
            ("((Oguri Cap (Christmas)))", "Oguri Cap (Christmas)"),
            ("引く**絶対**に", "引く絶対に"),
            ("**one**\n*two*", "one\ntwo"),
        ):
            with self.subTest(typed=typed):
                self.assertEqual(plain_note(typed), plain)

    def test_an_old_note_is_left_alone(self):
        for note in (
            "", "3*SSR and 2*SR", "2*3*4", "a * b * c", "*", "====", "=====\nJan\n=====", "a == b == c",
            "**never closed", "*over\ntwo lines*", "(maybe) [later]", "((never closed)", "[[]]", "100~200, 300~400",
        ):
            with self.subTest(note=note):
                self.assertEqual(plain_note(note), note)
