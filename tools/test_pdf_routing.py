import base64
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pypdfium2
from pdfminer.pdfdocument import PDFPasswordIncorrect

from tools.extract_master_router import _has_receipt_title, pdf_input_error
from tools.ocr_bridge_master_router import process_master_bridge


class TestPdfRouting(unittest.TestCase):
    def test_receipt_is_recognized_without_overriding_an_invoice_title(self):
        self.assertTrue(_has_receipt_title("Example Market\nFiscal receipt\nTotal 12 EUR"))
        self.assertTrue(_has_receipt_title("Example Market\nKases čeks Nr. 14"))
        self.assertTrue(_has_receipt_title("Example Market\nCash tendered 20\nChange due 8"))
        self.assertFalse(_has_receipt_title("Tax invoice\nFiscal receipt\nTotal 12 EUR"))

    def test_password_error_is_distinct(self):
        error = pdf_input_error(PDFPasswordIncorrect())
        self.assertIsNotNone(error)
        self.assertEqual(error.code, "pdf_password_required")

    def test_actual_corrupt_pdf_does_not_route_to_scanned_invoice(self):
        with tempfile.TemporaryDirectory() as temp:
            pdf = Path(temp) / "corrupt.pdf"
            pdf.write_bytes(b"%PDF-1.7\nno catalog")
            output = process_master_bridge({"source_file": str(pdf)})
        self.assertEqual(output["status"], "FAILED")
        self.assertEqual(output["router_decision"], "pdf_invalid")

    def test_scan_preview_is_a_jpeg_and_uses_the_preview_request(self):
        with tempfile.TemporaryDirectory() as temp:
            pdf = Path(temp) / "scan.pdf"
            with pypdfium2.PdfDocument.new() as document:
                page = document.new_page(400, 600)
                page.close()
                document.save(str(pdf))
            payload = {"source_file": str(pdf)}
            preview = process_master_bridge({
                **payload, "metadata": {"receipt_pdf_routing": True},
            })
            self.assertEqual(preview["document_family"], "scanned_invoice_pdf")
            self.assertEqual(preview["page_count"], 1)
            self.assertTrue(base64.b64decode(preview["pdf_preview_jpeg_base64"]).startswith(b"\xff\xd8\xff"))
            with patch("tools.ocr_bridge_master_router._dispatch", return_value={"status": "OK"}):
                self.assertNotIn("pdf_preview_jpeg_base64", process_master_bridge(payload))
