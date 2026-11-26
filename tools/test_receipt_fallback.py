import unittest

from tools.receipt_fallback import verified_receipt_fallback


_TEXT = """SIA Birch Relay
Fiscal receipt
Dokuments: 728451
Datums: 2026-10-08
Kraft paper 2 x 5,00
Wrapping ribbon 5,00
PVN-B 21% 3,15 15,00 18,15
Kopsumma EUR 18,15
Skaidra nauda 30,00
Atlikums 11,85"""

_FIELDS = {
    "seller_name": "SIA Birch Relay",
    "receipt_number": "728451",
    "receipt_date": "2026-10-08",
    "total_net": 15.0,
    "total_vat": 3.15,
    "total_gross": 18.15,
}


class ReceiptFallbackTests(unittest.TestCase):
    def test_net_priced_items_produce_one_verified_summary(self):
        proof = verified_receipt_fallback(_TEXT, _FIELDS)
        self.assertIsNotNone(proof)
        self.assertEqual(proof["item_description"], "Kraft paper, Wrapping ribbon")
        self.assertEqual(proof["item_amount_basis"], "net")
        self.assertEqual(proof["total_gross"], 18.15)

    def test_conflicting_payment_printed_amounts_and_documents_stay_in_review(self):
        for text in (
            _TEXT.replace("Atlikums 11,85", "Atlikums 12,85"),
            _TEXT.replace("Kopsumma EUR 18,15", "Kopsumma EUR 30,00"),
            _TEXT.replace("Wrapping ribbon 5,00", "Wrapping ribbon 6,00"),
            _TEXT + "\nKopsumma EUR 30,00",
            _TEXT + "\n" + _TEXT,
            _TEXT.replace("Fiscal receipt", "Tax invoice"),
            _TEXT.replace("Fiscal receipt", "Fiscal receipt\nAtlaide 1,00"),
            _TEXT + "\nApmaksa (Bankas kartes) 99,00",
            _TEXT.replace("Skaidra nauda 30,00\nAtlikums 11,85", "Skaidra nauda EUR 50,00\nAtlikums EUR 1,00"),
            _TEXT + "\nKopā EUR 99,00",
            _TEXT + "\nSumma bez PVN 15,00\nPVN 4,15\nKopā ar PVN 18,15",
            _TEXT.replace("Kraft paper 2 x 5,00\nWrapping ribbon 5,00", "Apmaksa (Bankas kartes) 18,15"),
            _TEXT.replace("Kraft paper 2 x 5,00\nWrapping ribbon 5,00", "Hammer 2 x 3,00 15,00"),
            _TEXT + "\nPaldies par pirkumu!\nSIA Second Market\nDatums: 2026-10-09\nRice 10,00\nKopā EUR 10,00",
        ):
            with self.subTest(text=text):
                self.assertIsNone(verified_receipt_fallback(text, _FIELDS))
