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
Apraksts Daudzums Vienības cena Kredīta summa
Atgriezti materiāli 1 100,00 100,00
PVN likme Bāze PVN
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

_CREDIT_WITH_PRINTED_RATE = """Kredītrēķins Nr. KR-811
Izrakstīšanas datums: 25.11.2026
Pārdevējs: SIA Ozolu Darbi Pircējs: SIA Vēju Nams
Sākotnējais rēķins Nr. OR-237 no 21.11.2026
Apraksts Daudzums Summa bez PVN
Noliktavas stiprinājumi 2 gab. -40,00
Summa bez PVN -40,00
PVN 21% -8,40
Kopā ar PVN -48,40
"""

_PERCENTAGE_ADVANCE = """Avansa rēķins Nr. AV-909
Rēķina datums: 25.11.2026
Pārdevējs: SIA Ozolu Darbi Pircējs: SIA Vēju Nams
Pozīcija: Piegādes sagatavošana
Pasūtījums OR-239
Līguma darbu vērtība bez PVN: 600,00 EUR
Pieprasītais 20% avanss bez PVN: 120,00 EUR
Summa bez PVN 120,00
PVN 25,20
Kopā ar PVN 145,20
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

    def test_ordinary_invoice_reads_only_one_positive_item_reconciling_to_printed_net(self):
        invoice = """Rēķins Nr. INV-341
Izrakstīšanas datums: 25.11.2026
Pārdevējs SIA Pļavas Darbnīca
Pircējs SIA Dzintara Tirgus
Apraksts Daudzums Summa
Montāžas darbi 1 100,00
PVN likme Bāze PVN
21% 100,00 21,00
Summa bez PVN 100,00
PVN 21,00
KOPĀ ar PVN 121,00
"""
        result = self.parse(invoice)
        self.assertEqual(result["item_description"], "Montāžas darbi")
        self.assertEqual(result["booking_amount"], 121.0)
        self.assertNotIn("verified_digital_accounting", result)
        for line in (
            "Montāžas darbi 1 121,00",
            "Montāžas darbi 1 -100,00",
            "Montāžas darbi 1 60,00\nMontāžas materiāli 1 40,00",
            "Pasūtījuma Nr. OR-215 1 100,00",
        ):
            with self.subTest(line=line):
                result = self.parse(invoice.replace("Montāžas darbi 1 100,00", line))
                self.assertEqual(result["booking_amount"], 121.0)
                self.assertNotIn("item_description", result)

    def test_advance_uses_requested_total_and_refuses_conflicting_basis(self):
        result = self.parse(_ADVANCE)
        self.assertEqual(result["invoice_type"], "advance_invoice")
        self.assertEqual(result["booking_amount"], 290.40)
        text = _ADVANCE.replace("Pieprasītais avanss 240,00", "Pieprasītais avanss 960,00")
        self.assertIsNone(self.parse(text)["booking_amount"])

    def test_credit_description_requires_one_matching_printed_item(self):
        result = self.parse(_CREDIT)
        self.assertEqual(result["item_description"], "Atgriezti materiāli")
        self.assertIs(result["verified_digital_accounting"], True)
        for line in (
            "Atgriezti materiāli 1 100,00 99,00",
            "Atgriezti materiāli 2 100,00 100,00",
            "Atgriezti materiāli 1 100,00 100,00\nCits materiāls 1 1,00 1,00",
            "Pasūtījuma Nr. OR-215 1 100,00 100,00",
        ):
            with self.subTest(line=line):
                result = self.parse(_CREDIT.replace("Atgriezti materiāli 1 100,00 100,00", line))
                self.assertNotIn("item_description", result)
                self.assertNotIn("verified_digital_accounting", result)

    def test_advance_description_uses_explicit_label_and_supported_amount(self):
        self.assertNotIn("item_description", self.parse(_ADVANCE))
        marker = "Pieprasītais avanss 240,00"
        explicit = _ADVANCE.replace(marker, "Avansa apraksts: Materiālu sagāde\n" + marker)
        result = self.parse(explicit)
        self.assertEqual(result["item_description"], "Materiālu sagāde")
        self.assertIs(result["verified_digital_accounting"], True)
        for text in (
            explicit.replace(marker, "Pieprasītais avanss 960,00"),
            explicit.replace("Materiālu sagāde", "Līguma Nr. LI-215"),
            explicit.replace("Materiālu sagāde", "Tālrunis 12345678"),
            explicit.replace("Materiālu sagāde", "Avansa rēķins"),
            explicit.replace("Datums 26.11.2026", "Apmaksas termiņš 26.11.2026"),
            explicit.replace(marker, "Pasūtījuma Nr. PA-215\n" + marker),
        ):
            with self.subTest(text=text):
                result = self.parse(text)
                self.assertNotIn("item_description", result)
                self.assertNotIn("verified_digital_accounting", result)

    def test_credit_inline_reference_and_printed_rate_are_independent(self):
        result = self.parse(_CREDIT_WITH_PRINTED_RATE)
        self.assertEqual(result["invoice_number"], "KR-811")
        self.assertEqual(result["invoice_date"], "2026-11-25")
        self.assertEqual(result["credit_note_reference"], {"number": "OR-237", "date": "2026-11-21"})
        self.assertEqual(result["booking_amount"], -48.4)
        self.assertEqual(result["item_description"], "Noliktavas stiprinājumi")
        for text in (
            _CREDIT_WITH_PRINTED_RATE.replace("no 21.11.2026", "no 31.11.2026"),
            _CREDIT_WITH_PRINTED_RATE.replace("no 21.11.2026", "no 21.11.2026\nDatums 20.11.2026"),
            _CREDIT_WITH_PRINTED_RATE.replace("OR-237", "KR-811"),
            _CREDIT_WITH_PRINTED_RATE.replace("PVN 21%", "PVN 12%"),
            _CREDIT_WITH_PRINTED_RATE.replace("PVN -40,00", "PVN 40,00")
                                    .replace("21% -8,40", "21% 8,40")
                                    .replace("PVN -48,40", "PVN 48,40"),
        ):
            with self.subTest(text=text):
                result = self.parse(text)
                self.assertIsNone(result["booking_amount"])
                self.assertNotIn("verified_digital_accounting", result)

    def test_explicit_percentage_requires_printed_basis_and_reconciled_totals(self):
        result = self.parse(_PERCENTAGE_ADVANCE)
        self.assertEqual(result["requested_advance_gross"], 145.2)
        self.assertEqual(result["booking_amount"], 145.2)
        self.assertEqual(result["item_description"], "Piegādes sagatavošana")
        self.assertIs(result["verified_digital_accounting"], True)
        self.assertNotIn("paid_amount", result)
        for text in (
            _PERCENTAGE_ADVANCE.replace("Līguma darbu vērtība bez PVN: 600,00 EUR\n", ""),
            _PERCENTAGE_ADVANCE.replace("600,00 EUR", "700,00 EUR"),
            _PERCENTAGE_ADVANCE.replace("20% avanss", "30% avanss"),
            _PERCENTAGE_ADVANCE.replace("Kopā ar PVN 145,20", "Kopā ar PVN 146,20"),
            _PERCENTAGE_ADVANCE + "\nTotal in EUR 600.00",
            _PERCENTAGE_ADVANCE + "\nAvansa summa 600,00",
        ):
            with self.subTest(text=text):
                result = self.parse(text)
                self.assertIsNone(result["booking_amount"])
                self.assertNotIn("requested_advance_gross", result)
                self.assertNotIn("verified_digital_accounting", result)

        for text in (
            _PERCENTAGE_ADVANCE.replace("Pozīcija: Piegādes sagatavošana\n", ""),
            _PERCENTAGE_ADVANCE.replace("Piegādes sagatavošana", "Pasūtījums OR-239"),
        ):
            with self.subTest(text=text):
                result = self.parse(text)
                self.assertEqual(result["requested_advance_gross"], 145.2)
                self.assertNotIn("item_description", result)
                self.assertNotIn("verified_digital_accounting", result)


if __name__ == "__main__":
    unittest.main()
