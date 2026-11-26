"""Render populated OCR library templates as digital PDFs or raster receipts."""

import os
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

from PIL import Image
import pypdfium2
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph


def _font_name() -> str:
    name = "OcrLayoutUnicode"
    if name in pdfmetrics.getRegisteredFontNames():
        return name
    choices = [
        Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "arial.ttf",
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
    ]
    for font in choices:
        if font.is_file():
            pdfmetrics.registerFont(TTFont(name, str(font)))
            return name
    raise RuntimeError("OCR template rendering requires Arial or DejaVu Sans with Latvian characters.")


def _row(cells, widths, font, size, padding):
    style = ParagraphStyle("layout-cell", fontName=font, fontSize=size, leading=size * 1.2)
    paragraphs = [Paragraph(escape(str(cell)), style) for cell in cells]
    heights = [paragraph.wrap(width - padding, 0)[1] for paragraph, width in zip(paragraphs, widths)]
    return paragraphs, widths, heights, max(heights) + padding


def _prepare_page(keys, sections, values, width, font, size):
    blocks = []
    padding = 4
    for key in keys:
        labels = sections[key]
        section_values = values[key]
        if labels[0].startswith("#"):
            labels = [labels[0][1:], *labels[1:]]
            first_width = width * 0.36
            widths = [first_width] + [(width - first_width) / (len(labels) - 1)] * (len(labels) - 1)
            rows = [labels, *section_values]
            rule = True
        elif key == "doubleparties":
            widths = [width / 2, width / 2]
            rows = [labels[:2], section_values[:2], labels[2:], section_values[2:]]
            rule = False
        else:
            widths = [width * 0.54, width * 0.46]
            rows = list(zip(labels, section_values, strict=True))
            rule = False
        if any(len(row) != len(widths) for row in rows):
            raise ValueError(f"Invalid cell count for template section {key}")
        blocks.append((rule, [_row(row, widths, font, size, padding) for row in rows]))
    return blocks


def _draw_pages(document, pages, sections, values, heading, receipt):
    font = _font_name()
    width, height = (240, 0) if receipt else A4
    margin, size = (12, 9) if receipt else (36, 11)
    gap = 9
    row_width = width - 2 * margin
    for index, keys in enumerate(pages):
        blocks = _prepare_page(keys, sections, values, row_width, font, size)
        heading_height = 25 if index == 0 and heading else 0
        required_height = 2 * margin + heading_height + sum(
            gap + sum(row[3] for row in rows) for _, rows in blocks
        )
        page_height = required_height if receipt else height
        if required_height > page_height:
            raise ValueError("The populated template exceeds its A4 page size.")
        document.setPageSize((width, page_height))
        top = page_height - margin
        if heading_height:
            document.setFont(font, size + 4)
            document.drawString(margin, top - size - 4, heading)
            top -= heading_height

        for ruled, rows in blocks:
            for index_in_block, (cells, widths, heights, row_height) in enumerate(rows):
                x = margin
                for cell, cell_width, cell_height in zip(cells, widths, heights):
                    cell.drawOn(document, x, top - cell_height)
                    x += cell_width
                top -= row_height
                if ruled and index_in_block == 0:
                    document.setStrokeColorRGB(0.45, 0.45, 0.45)
                    document.setLineWidth(0.45)
                    document.line(margin, top + 2, margin + row_width, top + 2)
            top -= gap
        document.showPage()
    document.save()


def _save_receipt(pdf_bytes, path):
    images = []
    with pypdfium2.PdfDocument(pdf_bytes) as pdf:
        for page in pdf:
            try:
                bitmap = page.render(scale=4)
                try:
                    images.append(bitmap.to_pil().convert("RGB"))
                finally:
                    bitmap.close()
            finally:
                page.close()

    width = max(image.width for image in images)
    spacing = 48
    height = sum(image.height for image in images) + spacing * (len(images) - 1)
    receipt = Image.new("RGB", (width, height), "white")
    top = 0
    for image in images:
        receipt.paste(image, (0, top))
        top += image.height + spacing
    receipt.save(path)


def render_template(
    path: Path,
    template: dict,
    sections: dict[str, list[str]],
    values: dict[str, list],
    heading: str,
) -> None:
    """Preserve the library's page, section, table, and field order."""
    if path.suffix not in {".pdf", ".png"}:
        raise ValueError(f"Unsupported OCR template output {path.suffix}")
    stream = BytesIO()
    document = canvas.Canvas(stream, invariant=True)
    document.setTitle(template["id"])
    receipt = template["id"].startswith("receipt_")
    _draw_pages(document, template["pages"], sections, values, heading, receipt)
    if path.suffix == ".png":
        _save_receipt(stream.getvalue(), path)
    else:
        path.write_bytes(stream.getvalue())
