import unittest

from tools.labeled_totals import parse_latvian_totals


class LabeledTotalsTests(unittest.TestCase):
    def test_gross_comes_from_the_reconciled_totals_block(self):
        text = "Summa bez PVN 12,00\n\nPVN 2,52\nKOPA ar PVN 14,52\nSaņemts 20,00\nIzdots 5,48"
        self.assertEqual(parse_latvian_totals(text), (12.0, 2.52, 14.52))

    def test_inconsistent_totals_do_not_produce_a_gross_amount(self):
        self.assertIsNone(parse_latvian_totals("Summa bez PVN 12,00\nPVN 2,52\nKOPĀ ar PVN 13,52"))

    def test_conflicting_blocks_do_not_produce_a_gross_amount(self):
        text = ("Summa bez PVN 12,00\nPVN 2,52\nKOPĀ ar PVN 14,52\n"
                "Summa bez PVN 1,00\nPVN 0,21\nKOPĀ ar PVN 1,21")
        self.assertIsNone(parse_latvian_totals(text))
