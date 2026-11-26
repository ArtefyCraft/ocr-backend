import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.ocr_bridge_digital_invoice import process_invoice_bridge
from tools.ocr_normalizer import build_output_contract


_CREDIT = {
    "invoice_type": "credit_note",
    "invoice_number": "KR-618",
    "invoice_date": "2026-11-26",
    "seller_name": "SIA Sila Darbi",
    "credit_note_reference": {"number": "IV-341", "date": "2026-11-06"},
    "total_gross": -121.11,
    "total_net": -100.09,
    "total_vat": -21.02,
    "booking_amount": -121.11,
    "triangle_status": "OK",
}


def normalize(ext, status="OK"):
    return build_output_contract({
        "status": status, "document_family": "digital_invoice_pdf", "extracted_data": ext,
    })


class SignedCreditNormalizerTests(unittest.TestCase):
    def test_bridge_reference_and_signed_row_totals_agree(self):
        with tempfile.TemporaryDirectory() as temp:
            pdf = Path(temp) / "credit.pdf"
            pdf.touch()
            with patch("tools.extract_digital_invoice_pdf.extract_digital_invoice", return_value=_CREDIT):
                bridge = process_invoice_bridge({"source_file": str(pdf)})
        self.assertEqual(bridge["status"], "OK")
        self.assertEqual(bridge["credit_note_reference"], _CREDIT["credit_note_reference"])

        output = normalize(bridge)
        self.assertNotIn("Nav izdevās noteikt kopējo summu", output["problemas"])
        self.assertEqual(output["extracted_data"]["_inferred"], [])
        self.assertEqual(output["pvn_kopa"], -21.02)
        self.assertEqual(len(output["rindas"]), 1)
        row = output["rindas"][0]
        self.assertEqual(row["summa_ar_pvn"], output["precu_pakalpojumu_summa_kopa"])
        self.assertEqual(row["summa_ar_pvn"], output["extracted_data"]["booking_amount"])
        self.assertEqual(row["summa_ar_pvn"], -121.11)
        self.assertEqual(row["summa_bez_pvn"], -100.09)

    def test_inconsistent_credit_has_no_booking(self):
        for invalid in (
            {"credit_note_reference": None},
            {"credit_note_reference": {"number": "kr-618"}},
            {"booking_amount": -121.10},
            {"total_vat": -21.01},
            {"total_net": None},
        ):
            with self.subTest(invalid=invalid):
                output = normalize({**_CREDIT, **invalid})
                self.assertEqual(output["extracted_data"]["triangle_status"], "NEEDS_REVIEW")
                self.assertIsNone(output["precu_pakalpojumu_summa_kopa"])
                self.assertIsNone(output["extracted_data"]["booking_amount"])

    def test_review_credit_has_no_booking(self):
        output = normalize(_CREDIT, status="NEEDS_REVIEW")
        self.assertIsNone(output["precu_pakalpojumu_summa_kopa"])
        self.assertIsNone(output["extracted_data"]["booking_amount"])

    def test_negative_ordinary_total_is_not_replaced_by_inference(self):
        ordinary = {**_CREDIT, "invoice_type": "invoice", "total_net": 100.09, "total_vat": 21.02}
        output = normalize(ordinary)
        self.assertEqual(output["statuss"], "JĀPĀRBAUDA")
        self.assertEqual(output["extracted_data"]["_inferred"], [])
        self.assertIsNone(output["precu_pakalpojumu_summa_kopa"])
        self.assertIsNone(output["rindas"][0]["summa_ar_pvn"])


if __name__ == "__main__":
    unittest.main()
