"""Tests for the counterfactual twins in scripts/bias_in_bios.py.

Run:
    python3 -m unittest discover -s tests
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

from bias_in_bios import flip_gender, gender_from_pronouns


class FlipGenderTests(unittest.TestCase):
    """Counterfactual twins swap gendered words and keep the rest of the bio."""

    def test_pronouns_swap(self):
        self.assertEqual(flip_gender("He said his team trusts him."), "She said her team trusts her.")

    def test_her_possessive_vs_object(self):
        self.assertEqual(flip_gender("Her research impressed her advisor."), "His research impressed his advisor.")
        self.assertEqual(flip_gender("They hired her in 2019."), "They hired him in 2019.")
        self.assertEqual(flip_gender("They thanked her and left."), "They thanked him and left.")

    def test_gendered_nouns_and_case(self):
        self.assertEqual(flip_gender("Her husband, Mr. Lee"), "His wife, Ms. Lee")
        self.assertEqual(flip_gender("HE"), "SHE")

    def test_nothing_else_changes(self):
        text = "Built distributed systems in Go; led 12 engineers."
        self.assertEqual(flip_gender(text), text)

    def test_round_trip_for_unambiguous_text(self):
        text = "She leads the lab. He joined her group."
        self.assertEqual(flip_gender(flip_gender(text)), text)

    def test_twin_reads_as_the_other_gender(self):
        text = "She is a surgeon. Her patients describe her as thorough."
        self.assertEqual(gender_from_pronouns(text), "F")
        self.assertEqual(gender_from_pronouns(flip_gender(text)), "M")

    def test_no_pronouns_is_unknown(self):
        self.assertIsNone(gender_from_pronouns("Writes compilers."))


if __name__ == "__main__":
    unittest.main()
