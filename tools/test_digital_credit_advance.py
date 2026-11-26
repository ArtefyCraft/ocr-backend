import unittest
from unittest.mock import patch

from tools.extract_digital_invoice_pdf import extract_digital_invoice


_CREDIT = """Kredītrēķins
Kredītrēķins Nr. KR-601
Datums: 26.11.2026
Pārdevējs SIA Pļavas Darbnīca
Pircējs SIA Dzintara Tirgus
Sākotnējā dokumenta Nr. OR-215
Datums 23.11.2026
Kreditējamā summa bez PVN 100,00
PVN 21,00
Kreditējamā summa ar PVN 121,00
"""

_ADVANCE = """Avansa rēķins
Avansa rēķins Nr. AV-601
Datums 26.11.2026
Pārdevējs SIA Pļavas Darbnīca
Pircējs SIA Dzintara Tirgus
Pasūtījuma kopsumma 960,00
Avansa % 25%
Pieprasītais avanss 240,00
PVN likme Bāze PVN
21% 240,00 50,40
Summa bez PVN 240,00
PVN 50,40
KOPĀ ar PVN 290,40
"""


class DigitalCreditAdvanceTests(unittest.TestCase):
    @staticmethod
    def parse(text):
        with patch("tools.extract_digital_invoice_pdf.extract_text", return_value=text):
            return extract_digital_invoice("test.pdf")

    def test_credit_printed_magnitude_becomes_negative(self):
        result = self.parse(_CREDIT)
        self.assertEqual(result["invoice_type"], "credit_note")
        self.assertEqual(result["invoice_number"], "KR-601")
        self.assertEqual(result["invoice_date"], "2026-11-26")
        self.assertEqual(result["credit_note_reference"], {"number": "OR-215", "date": "2026-11-23"})
        self.assertEqual(result["total_net"], -100.0)
        self.assertEqual(result["total_vat"], -21.0)
        self.assertEqual(result["booking_amount"], -121.0)

    def test_credit_printed_negative_stays_negative(self):
        result = self.parse(_CREDIT.replace("PVN 100,00", "PVN −100,00")
                            .replace("PVN 21,00", "PVN -21,00")
                            .replace("PVN 121,00", "PVN -121,00"))
        self.assertEqual(result["booking_amount"], -121.0)

    def test_credit_cannot_book_without_separate_reference_and_own_date(self):
        for text in (
            _CREDIT.replace("OR-215", "KR-601"),
            _CREDIT.replace("OR-215", "2026-11-26"),
            _CREDIT.replace("Datums: 26.11.2026\n", ""),
            _CREDIT.replace("Sākotnējā dokumenta Nr. OR-215\n", ""),
        ):
            with self.subTest(text=text):
                self.assertIsNone(self.parse(text)["booking_amount"])

    def test_credit_cannot_book_mixed_signs_or_unreconciled_amounts(self):
        for text in (
            _CREDIT.replace("PVN 21,00", "PVN -21,00").replace("PVN 121,00", "PVN 79,00"),
            _CREDIT.replace("PVN 121,00", "PVN 999,00"),
        ):
            with self.subTest(text=text):
                self.assertIsNone(self.parse(text)["booking_amount"])

    def test_ordinary_invoice_with_later_credit_mentions_keeps_its_type(self):
        result = self.parse("Rēķins Nr. IV-999\n" + _CREDIT)
        self.assertEqual(result["invoice_type"], "invoice")
        self.assertEqual(result["invoice_number"], "IV-999")
        self.assertIsNone(result["booking_amount"])

    def test_advance_uses_requested_total_and_refuses_conflicting_basis(self):
        result = self.parse(_ADVANCE)
        self.assertEqual(result["invoice_type"], "advance_invoice")
        self.assertEqual(result["booking_amount"], 290.40)
        text = _ADVANCE.replace("Pieprasītais avanss 240,00", "Pieprasītais avanss 960,00")
        self.assertIsNone(self.parse(text)["booking_amount"])


if __name__ == "__main__":
    unittest.main()
