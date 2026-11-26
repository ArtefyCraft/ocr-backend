"""Generate an OCR evaluation corpus with hand-specified answers."""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


TextLine = tuple[int, int, str]


def _write_digital_pdf(path: Path, lines: list[TextLine]) -> None:
    """Write one page of searchable text without an extra PDF dependency."""
    commands = ["BT /F1 13 Tf"]
    for x, y, text in lines:
        text = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        commands.append(f"1 0 0 1 {x} {792 - y} Tm ({text}) Tj")
    stream = ("\n".join([*commands, "ET"]) + "\n").encode("cp1252")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"endstream",
    ]
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, obj in enumerate(objects, start=1):
        offsets.append(len(pdf))
        pdf.extend(f"{number} 0 obj\n".encode("ascii") + obj + b"\nendobj\n")
    xref = len(pdf)
    pdf.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for offset in offsets:
        pdf.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    pdf.extend(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n".encode("ascii"))
    pdf.extend(f"startxref\n{xref}\n%%EOF\n".encode("ascii"))
    path.write_bytes(pdf)


def _render_printout(lines: list[TextLine], size: tuple[int, int]) -> Image.Image:
    for name in ("DejaVuSans.ttf", "arial.ttf"):
        try:
            font = ImageFont.truetype(name, 40)
            break
        except OSError:
            continue
    else:
        font = ImageFont.load_default(size=40)

    image = Image.new("RGB", (size[0] * 3, size[1] * 3), "white")
    draw = ImageDraw.Draw(image)
    for x, y, text in lines:
        draw.text((x * 3, y * 3), text, fill="black", font=font, anchor="ls")
    return image


def _invoice_lines(number: str) -> list[TextLine]:
    return [
        (52, 62, "SIA Alder Loom"),
        (52, 91, "Tax invoice"),
        (52, 120, f"Invoice number: {number}"),
        (52, 142, "Invoice date: September 24, 2026"),
        (52, 176, "Bill to: Cypress Workshop"),
        (52, 226, "Canvas material / 2 units at EUR 41.50"),
        (52, 280, "Subtotal in EUR 83.00"),
        (52, 301, "Tax 17.43"),
        (52, 322, "Total in EUR 100.43"),
    ]


def _invoice_answers(number: str) -> dict:
    return {
        "invoice_type": "invoice",
        "seller_name": "SIA Alder Loom",
        "invoice_number": number,
        "invoice_date": "2026-09-24",
        "total_net": 83.00,
        "total_vat": 17.43,
        "total_gross": 100.43,
    }


def generate_cases(directory: Path) -> list[dict]:
    """Generate separate files and return the expected values for each."""
    directory.mkdir(parents=True, exist_ok=True)
    cases = []

    control = directory / "standard-digital-invoice.pdf"
    _write_digital_pdf(control, _invoice_lines("AL-1042"))
    cases.append({
        "name": control.stem, "path": control,
        "document_type": "invoice", "family": "digital_invoice_pdf",
        "fields": _invoice_answers("AL-1042"),
        "text_tokens": {"id": "AL-1042", "date": "September 24, 2026", "gross": "100.43"},
    })

    unusual = directory / "two-column-digital-invoice.pdf"
    _write_digital_pdf(unusual, [
        (45, 63, "SIA Juniper Press"), (352, 63, "Tax invoice"),
        (45, 115, "Bill to"), (352, 115, "Invoice number"),
        (45, 137, "SIA Paper Lantern"), (352, 137, "JP-7164"),
        (352, 168, "Invoice date"), (352, 190, "September 28, 2026"),
        (45, 265, "Printed catalogues / 10 units"), (470, 265, "142.00"),
        (45, 338, "Subtotal"), (470, 338, "142.00"),
        (45, 360, "VAT (21%)"), (470, 360, "29.82"),
        (45, 382, "Amount due (EUR)"), (470, 382, "171.82"),
        (45, 430, "Previous invoice balance: EUR 9.50 (paid)"),
    ])
    cases.append({
        "name": unusual.stem, "path": unusual,
        "document_type": "invoice", "family": "digital_invoice_pdf",
        "fields": {
            "invoice_type": "invoice", "seller_name": "SIA Juniper Press",
            "invoice_number": "JP-7164", "invoice_date": "2026-09-28",
            "total_net": 142.00, "total_vat": 29.82, "total_gross": 171.82,
        },
        "text_tokens": {"id": "JP-7164", "date": "September 28, 2026", "gross": "171.82"},
    })

    delivery = directory / "delivery-note-invoice.pdf"
    _write_digital_pdf(delivery, [
        (52, 62, "Pavadzime - Rekins Nr. DL-4081"),
        (52, 91, "Delivery note and invoice"),
        (52, 125, "PIEGADATAJS: SIA Rowan Freight"),
        (52, 147, "Sanemejs: SIA Paper Lantern"),
        (52, 169, "Rekina datums: 07.10.2026"),
        (52, 231, "Pallet sleeves / 3 units at EUR 12.00"),
        (52, 285, "SUMMA BEZ PVN EUR 36,00"),
        (52, 306, "PVN 21.00% EUR 7,56"),
        (52, 327, "Summa apmaksai (EUR) 43,56"),
    ])
    cases.append({
        "name": delivery.stem, "path": delivery,
        "document_type": "delivery_invoice", "family": "digital_invoice_pdf",
        "fields": {
            "invoice_type": "delivery_invoice", "seller_name": "SIA Rowan Freight",
            "invoice_number": "DL-4081", "invoice_date": "2026-10-07",
            "total_net": 36.00, "total_vat": 7.56, "total_gross": 43.56,
        },
        "text_tokens": {"id": "DL-4081", "date": "07.10.2026", "gross": "43,56"},
    })

    for name, rotated in (("upright-scanned-invoice", False), ("rotated-scanned-invoice", True)):
        path = directory / f"{name}.pdf"
        # Keep the content identical so the results isolate the effect of orientation.
        image = _render_printout(_invoice_lines("AL-7356"), (612, 470))
        if rotated:
            image = image.transpose(Image.Transpose.ROTATE_90)
        image.save(path, resolution=216.0)
        cases.append({
            "name": name, "path": path,
            "document_type": "invoice", "family": "scanned_invoice_pdf",
            "fields": _invoice_answers("AL-7356"),
            "text_tokens": {"id": "AL-7356", "date": "September 24, 2026", "gross": "100.43"},
        })

    for filename, family, number in (
        ("counter-receipt.png", "receipt_image", "713804"),
        ("emailed-receipt.pdf", "receipt_pdf", "728451"),
    ):
        path = directory / filename
        receipt_lines = [
            (35, 42, "SIA Birch Relay"),
            (35, 64, "KASES ČEKS" if family == "receipt_image" else "Fiscal receipt"),
            (35, 92, f"Dokuments: {number}"),
            (35, 113, "Datums: 2026-10-08"),
            (35, 146, "Kraft paper  2 x 5,00"),
            (35, 167, "Wrapping ribbon  5,00"),
            (35, 193, "PVN-B 21% 3,15 15,00 18,15"),
            (35, 214, "Kopsumma EUR 18,15"),
            (35, 245, "Skaidra nauda 30,00"),
            (35, 266, "Atlikums 11,85"),
        ]
        if family == "receipt_image":
            _render_printout(receipt_lines, (300, 300)).save(path)
        else:
            _write_digital_pdf(path, receipt_lines)
        cases.append({
            "name": path.stem, "path": path,
            "document_type": "receipt", "family": family,
            "fields": {
                "seller_name": "SIA Birch Relay", "receipt_number": number,
                "receipt_date": "2026-10-08", "total_net": 15.00,
                "total_vat": 3.15, "total_gross": 18.15,
            },
            "text_tokens": {"id": number, "date": "2026-10-08", "gross": "18,15"},
        })

    split_header = directory / "split-header-invoice.pdf"
    split_lines = [
        (42, 57, "SIA Silver Foundry"), (385, 57, "Tax invoice"),
        (42, 102, "Billing contact"), (385, 105, "Invoice #"),
        (42, 125, "SIA River Mill"), (385, 125, "SF-8264"),
        (42, 158, "Order reference RM-572"), (385, 150, "Invoice date"),
        (385, 172, "October 6, 2026"),
        (42, 231, "Workshop clamps / 4 units at EUR 48.00"),
        (295, 306, "Subtotal"), (480, 306, "192.00"),
        (295, 328, "VAT (21%)"), (480, 328, "40.32"),
        (295, 354, "Amount due (EUR)"), (480, 354, "232.32"),
    ]
    _write_digital_pdf(split_header, split_lines)
    cases.append({
        "name": split_header.stem, "path": split_header, "sample_set": "Follow-up",
        "document_type": "invoice", "family": "digital_invoice_pdf",
        "fields": {
            "invoice_type": "invoice", "seller_name": "SIA Silver Foundry",
            "invoice_number": "SF-8264", "invoice_date": "2026-10-06",
            "total_net": 192.00, "total_vat": 40.32, "total_gross": 232.32,
        },
        "text_tokens": {"id": "SF-8264", "date": "October 6, 2026", "gross": "232.32"},
    })

    unbalanced = directory / "unbalanced-invoice.pdf"
    _write_digital_pdf(unbalanced, [
        (x, y, {"232.32": "238.32", "SF-8264": "SF-8265"}.get(text, text))
        for x, y, text in split_lines
    ])
    cases.append({
        "name": unbalanced.stem, "path": unbalanced, "sample_set": "Safety check",
        "document_type": "invoice", "family": "digital_invoice_pdf", "expected_status": "FAILED",
        "fields": {"invoice_number": "SF-8265", "total_gross": None, "booking_amount": None},
        "text_tokens": {"id": "SF-8265", "date": "October 6, 2026", "gross": "238.32"},
    })

    holdout_scan = directory / "holdout-clockwise-scanned-invoice.pdf"
    image = _render_printout([
        (55, 60, "Rēķins Nr. SM-4825"),
        (55, 102, "PIEGĀDĀTĀJS: SIA Maple Foundry"),
        (55, 130, "Saņēmējs: SIA River Mill"),
        (55, 170, "Rēķina datums: 06.11.2026"),
        (55, 238, "Metāla balsti / 8 gab. x 35,00 EUR"),
        (265, 320, "SUMMA BEZ PVN EUR 280,00"),
        (265, 344, "PVN 21.00% EUR 58,80"),
        (240, 381, "Pavisam apmaksai: EUR 338,80"),
    ], (510, 560))
    image.transpose(Image.Transpose.ROTATE_270).save(holdout_scan, resolution=216.0)
    cases.append({
        "name": holdout_scan.stem, "path": holdout_scan, "sample_set": "Holdout",
        "document_type": "invoice", "family": "scanned_invoice_pdf",
        "fields": {
            "invoice_type": "invoice", "seller_name": "SIA Maple Foundry",
            "invoice_number": "SM-4825", "invoice_date": "2026-11-06",
            "total_net": 280.00, "total_vat": 58.80, "total_gross": 338.80,
        },
        "text_tokens": {"id": "SM-4825", "date": "06.11.2026", "gross": "338,80"},
    })

    return cases
