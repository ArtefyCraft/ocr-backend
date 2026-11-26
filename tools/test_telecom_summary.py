import unittest
from unittest.mock import patch

from tools.extract_telecom_router import route_telecom


SUMMARY = """Operators Tele2
Rēķina Nr. 38042171
Izrakstīšanas datums 03.11.2026
Periods no 01.10.2026
Periods līdz 31.10.2026
Iepriekšējais atlikums 8,15
Kārtējā perioda pakalpojumi 50,00
Kārtējā rēķina kopsumma 60,50
PVN likme Bāze PVN
21% 50,00 10,50
Summa apmaksai 68,65"""


class TestLabeledTelecomSummary(unittest.TestCase):
    def test_booking_excludes_the_previous_balance(self):
        with patch("tools.extract_telecom_router._peek_text", return_value=SUMMARY):
            result = route_telecom("bill.pdf")

        self.assertEqual(result["extraction_status"], "OK")
        self.assertEqual(result["total_net"], 50.00)
        self.assertEqual(result["total_vat"], 10.50)
        self.assertEqual(result["current_period_amount"], 60.50)
        self.assertEqual(result["booking_amount"], 60.50)
        self.assertEqual(result["previous_balance_or_overdue"], 8.15)
        self.assertEqual(result["total_payable"], 68.65)

    def test_unreconciled_summary_keeps_booking_blank(self):
        variants = {
            "prior balance disagrees": SUMMARY.replace("8,15", "18,15"),
            "tax disagrees": SUMMARY.replace("10,50", "35,50"),
            "conflicting balance": SUMMARY + "\nIepriekšējais atlikums nesalasāms",
            "additional tax row": SUMMARY.replace("10,50", "10,50\n12% 1,00 0,12"),
            "missing current amount": SUMMARY.replace("Kārtējā rēķina kopsumma 60,50\n", ""),
        }
        for reason, text in variants.items():
            with self.subTest(reason=reason):
                with patch("tools.extract_telecom_router._peek_text", return_value=text):
                    result = route_telecom("bill.pdf")

                self.assertEqual(result["extraction_status"], "FAILED")
                self.assertIsNone(result["current_period_amount"])
                self.assertIsNone(result["booking_amount"])
