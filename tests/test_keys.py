"""Key combo parsing and character-to-keysym mapping."""
import unittest

from Xlib import XK

from bcu.keys import char_keysym, parse_combo


class ParseComboTest(unittest.TestCase):
    def test_single_letter(self):
        self.assertEqual(parse_combo("g"), [XK.XK_g])

    def test_modifier_aliases_and_order(self):
        self.assertEqual(
            parse_combo("ctrl+shift+a"),
            [XK.XK_Control_L, XK.XK_Shift_L, XK.XK_a],
        )

    def test_named_keys_are_case_insensitive(self):
        self.assertEqual(parse_combo("f3"), [XK.XK_F3])
        self.assertEqual(parse_combo("Enter"), [XK.XK_Return])
        self.assertEqual(parse_combo("esc"), [XK.XK_Escape])
        self.assertEqual(parse_combo("BackSpace"), [XK.XK_BackSpace])

    def test_raw_x11_names_and_numpad(self):
        self.assertEqual(parse_combo("KP_1"), [XK.XK_KP_1])
        self.assertEqual(parse_combo("Prior"), [XK.XK_Prior])

    def test_punctuation_characters(self):
        self.assertEqual(parse_combo("/"), [XK.XK_slash])
        self.assertEqual(parse_combo("ctrl+="), [XK.XK_Control_L, XK.XK_equal])

    def test_plus_key_itself(self):
        self.assertEqual(parse_combo("ctrl++"), [XK.XK_Control_L, XK.XK_plus])

    def test_spaces_around_parts_are_ignored(self):
        self.assertEqual(parse_combo(" alt + d "), [XK.XK_Alt_L, XK.XK_d])

    def test_unknown_key_raises(self):
        with self.assertRaisesRegex(ValueError, "NoSuchKey"):
            parse_combo("NoSuchKey")

    def test_empty_combo_raises(self):
        with self.assertRaises(ValueError):
            parse_combo("  ")


class CharKeysymTest(unittest.TestCase):
    def test_ascii(self):
        self.assertEqual(char_keysym("a"), XK.XK_a)
        self.assertEqual(char_keysym("A"), XK.XK_A)
        self.assertEqual(char_keysym(" "), XK.XK_space)

    def test_control_characters(self):
        self.assertEqual(char_keysym("\n"), XK.XK_Return)
        self.assertEqual(char_keysym("\t"), XK.XK_Tab)

    def test_latin1_and_unicode(self):
        self.assertEqual(char_keysym("é"), 0xE9)
        self.assertEqual(char_keysym("Ж"), 0x01000000 + ord("Ж"))

    def test_rejects_other_control_characters(self):
        with self.assertRaises(ValueError):
            char_keysym("\x07")
