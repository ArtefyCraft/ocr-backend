"""Locate the Tesseract executable and language data for local OCR."""

import os
import shutil
from pathlib import Path


def configure_tesseract(pytesseract):
    windows_default = Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe")
    command = os.environ.get("TESSERACT_CMD") or shutil.which("tesseract")
    if command:
        pytesseract.pytesseract.tesseract_cmd = command
    elif os.name == "nt" and windows_default.is_file():
        pytesseract.pytesseract.tesseract_cmd = str(windows_default)

    bundled_data = Path(__file__).resolve().parents[1] / "tessdata"
    if bundled_data.is_dir():
        os.environ.setdefault("TESSDATA_PREFIX", str(bundled_data))
