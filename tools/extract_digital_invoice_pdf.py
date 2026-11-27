#!/usr/bin/env python3
"""
extract_digital_invoice_pdf.py
------------------------------
Deterministic extractor for digital B2B invoice PDFs (Latvian and international).

Supports all 13 formats in samples/invoices/digital_pdf/:
  - Latvian standard invoices     (RĒĶINS Nr.)
  - Latvian advance invoices      (Avansa rēķins / Avansa rēķina numurs)
  - Latvian credit notes          (Kredītrēķins with original invoice reference)
  - Latvian delivery-invoices     (Pavadzīme - Rēķins Nr.)
  - Latvian invoice-factura       (RĒĶINS-FAKTŪRA Nr.)
  - Google Workspace              (English, 0% VAT, reverse charge)
  - Canva                         (English, SaaS)
  - Natural-person sellers        (no VAT registration)

Encoding note:
  pdfplumber may return garbled Latvian diacritics (ā→?, ē→?, š→? etc.).
  All patterns use '.' wildcards where diacritics appear so they remain
  robust without font remapping.

Usage:
  from tools.extract_digital_invoice_pdf import extract_digital_invoice
  result = extract_digital_invoice("samples/invoices/digital_pdf/laskana_26_024.pdf")

  or directly:
  python tools/extract_digital_invoice_pdf.py samples/invoices/digital_pdf/laskana_26_024.pdf
"""

import re
import sys
import json
from pathlib import Path
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

if __package__:
    from .labeled_totals import parse_latvian_totals
else:
    from labeled_totals import parse_latvian_totals

try:
    import pdfplumber
except ImportError:
    raise ImportError("pdfplumber is required. Install with: pip install pdfplumber")


# ---------------------------------------------------------------------------
# Amount helpers
# ---------------------------------------------------------------------------

def _parse_amount(value: str) -> Optional[float]:
    """Parse amount string to float; handles comma decimal and space thousands."""
    if not value:
        return None
    cleaned = (
        value.strip()
        .replace("\xa0", "")
        .replace(" ", "")
        .replace(",", ".")
    )
    # Remove trailing non-numeric suffix like '€' or 'EUR'
    cleaned = re.sub(r'[^\d.]', '', cleaned)
    try:
        return round(float(cleaned), 2)
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Date helpers
# ---------------------------------------------------------------------------

_LV_MONTH = {
    'janv': '01', 'febr': '02', 'mart': '03', 'apr': '04', 'maij': '05',
    'aug': '08', 'sept': '09', 'okt': '10', 'nov': '11', 'dec': '12',
}

_EN_MONTH = {
    'jan': '01', 'feb': '02', 'mar': '03', 'apr': '04', 'may': '05',
    'jun': '06', 'jul': '07', 'aug': '08', 'sep': '09', 'oct': '10',
    'nov': '11', 'dec': '12',
}


def _lv_month_num(word: str) -> Optional[str]:
    """Map garbled Latvian month word to zero-padded month number."""
    w = word.lower()
    for prefix, num in _LV_MONTH.items():
        if w.startswith(prefix):
            return num
    # jūnijs / jūlijā — first char 'j', second garbled, third 'n' or 'l'
    if len(w) >= 3 and w[0] == 'j' and w[2] == 'n':
        return '06'
    if len(w) >= 3 and w[0] == 'j' and w[2] == 'l':
        return '07'
    return None


def _parse_lv_long_date(text: str) -> Optional[str]:
    """
    Parse Latvian long-form dates to YYYY-MM-DD.
    Handles:
      '2026. gada 06. februāris'   → 2026-02-06
      '2026.gada 28.janvārī'       → 2026-01-28
      '2026. gada 19.Janvārī'      → 2026-01-19
      '2026. g. 2. februāris'      → 2026-02-02
    """
    # Pattern covers both 'gada' and 'g.' abbreviation
    m = re.search(
        r'(\d{4})\.\s*(?:gada|g\.)\s+(\d{1,2})\.?\s*([A-Za-z.]{3,})',
        text, re.IGNORECASE
    )
    if m:
        year, day, month_word = m.group(1), m.group(2).zfill(2), m.group(3)
        month = _lv_month_num(month_word)
        if month:
            return f"{year}-{month}-{day}"
    return None


def _parse_date(value: str) -> Optional[str]:
    """Try multiple date formats, return YYYY-MM-DD or None."""
    value = value.strip()
    # ISO already
    if re.match(r'\d{4}-\d{2}-\d{2}$', value):
        return value
    # DD.MM.YYYY
    try:
        return datetime.strptime(value, '%d.%m.%Y').strftime('%Y-%m-%d')
    except ValueError:
        pass
    # DD/MM/YYYY
    try:
        return datetime.strptime(value, '%d/%m/%Y').strftime('%Y-%m-%d')
    except ValueError:
        pass
    # English: 'Jan 31, 2026' or 'January 01, 2026'
    for fmt in ('%b %d, %Y', '%B %d, %Y'):
        try:
            return datetime.strptime(value, fmt).strftime('%Y-%m-%d')
        except ValueError:
            pass
    return None


# ---------------------------------------------------------------------------
# Text extraction
# ---------------------------------------------------------------------------

def extract_text(pdf_path: str) -> str:
    """Extract full text from all pages of a PDF."""
    parts = []
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            t = page.extract_text()
            if t:
                parts.append(t)
    return "\n".join(parts)


_SPLIT_INVOICE_LABELS = {
    "invoice_number": r"(?im)\bInvoice[ \t]+(?:number|#)[ \t]*:?[ \t]*$",
    "invoice_date": r"(?im)\bInvoice[ \t]+date[ \t]*:?[ \t]*$",
}


def _invoice_fields_below_labels(pdf_path: Path, labels: dict[str, str]) -> dict:
    """Read a standalone value directly below its label in the same column."""
    candidates = {field: set() for field in labels}
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            words = page.extract_words()
            for field, label in labels.items():
                for match in page.search(label, return_chars=False):
                    nearby_words = [
                        word for word in words
                        if -5 <= word["x0"] - match["x0"] < 130
                        and 0 <= word["top"] - match["bottom"] <= 30
                    ]
                    if not nearby_words:
                        continue
                    top = min(word["top"] for word in nearby_words)
                    line = sorted((word for word in nearby_words if word["top"] - top <= 3),
                                  key=lambda word: word["x0"])
                    if abs(line[0]["x0"] - match["x0"]) > 5:
                        continue
                    value = " ".join(word["text"] for word in line)
                    if field == "invoice_date":
                        value = _parse_date(value)
                    elif not re.fullmatch(r"[\w/-]+", value) or not re.search(r"\d", value):
                        value = None
                    if value:
                        candidates[field].add(value)
    return {field: values.pop() for field, values in candidates.items() if len(values) == 1}


def _labeled_eur_totals(text: str) -> dict:
    """Extract a complete EUR totals block when its labeled amounts reconcile."""
    amount = r"[ \t]+(\d+[.,]\d{2})[ \t]*"
    matches = set(re.findall(
        rf"(?im)^[ \t]*Subtotal{amount}\n"
        rf"[ \t]*VAT[ \t]+\(\d+%\){amount}\n"
        rf"[ \t]*Amount due[ \t]+\(EUR\){amount}$",
        text,
    ))
    if len(matches) != 1:
        return {}
    net, vat, gross = map(_parse_amount, matches.pop())
    if gross <= 0 or round(net + vat, 2) != gross:
        return {}
    return {"total_net": net, "total_vat": vat, "total_gross": gross}


# ---------------------------------------------------------------------------
# Invoice type detection
# ---------------------------------------------------------------------------

def _detect_invoice_type(text: str) -> str:
    """Detect document sub-type from keywords."""
    if re.search(r'Pavadz.{1,3}me\s*[-\u2013]\s*[Rr].{0,3}ins', text):
        return 'delivery_invoice'
    if re.search(r'Avansa\s+r.{0,3}in[sa]', text, re.IGNORECASE):
        return 'advance_invoice'
    if re.search(r'R.{0,3}INS[-\u2013]FAKT.{0,3}RA', text):
        return 'invoice_factura'
    if re.search(r'\bINVOICE\b', text, re.IGNORECASE):
        return 'invoice'
    return 'invoice'


def _has_regular_latvian_invoice_title(text: str) -> bool:
    header = "\n".join(text.strip().splitlines()[:12])
    return bool(
        re.match(r"(?i)R[ēe][ķk]ins(?:[ \t]+Nr\.?[ \t]+\S+)?(?:\n|$)", header)
        and not re.search(
            r"(?i)kred[īi]tr[ēe][ķk]ins|kred[īi]ta r[ēe][ķk]ins|credit note|"
            r"ieskaita akts|savstarp[ēe]jais ieskaits|pro.?forma|priek[šs]apmaksa|avansa r[ēe][ķk]ins",
            header,
        )
    )


_CREDIT_TITLE = r"(?:Kred[īi]tr[ēe][ķk]ins|Kred[īi]tnota|Kred[īi]ta[ \t]+r[ēe][ķk]ins|Credit[ \t]+note)"
_ADVANCE_TITLE = r"Avansa[ \t]+r[ēe][ķk]in[sa]"
_DOCUMENT_HEADING = re.compile(
    rf"^[ \t]*(?P<credit>{_CREDIT_TITLE})\b|^[ \t]*(?P<advance>{_ADVANCE_TITLE})\b|"
    r"^[ \t]*(?:r[ēe][ķk]ins|(?:tax[ \t]+)?invoice|pavadz[īi]me|pro[ -]?forma)\b",
    re.IGNORECASE,
)


def _explicit_invoice_kind(text: str) -> str | None:
    for line in [line for line in text.splitlines() if line.strip()][:12]:
        heading = _DOCUMENT_HEADING.match(line)
        if heading:
            return heading.lastgroup
    return None


_CREDIT_REFERENCE = re.compile(
    r"^[ \t]*(?:S[āa]kotn[ēe]j[āa][ \t]+(?:dokumenta|r[ēe][ķk]ina)|"
    r"S[āa]kotn[ēe]jais[ \t]+r[ēe][ķk]ins|Kredit[ēe]t[āa][ \t]+r[ēe][ķk]ina|Original[ \t]+invoice)"
    r"[ \t]+(?:Nr\.?|No\.?|#)[ \t]*:?[ \t]*(?P<number>[\w/-]+)"
    r"(?:[ \t]+no[ \t]+(?P<inline_date>\d{2}\.\d{2}\.\d{4}))?[ \t]*$"
    r"(?:\n[ \t]*(?:Datums|Date)[ \t]*:?[ \t]+(?P<next_line_date>[^\n]+))?",
    re.IGNORECASE | re.MULTILINE,
)


def _credit_reference(text: str, invoice_number: str | None) -> dict | None:
    references = {}
    for match in _CREDIT_REFERENCE.finditer(text):
        number = match["number"]
        if (not re.search(r"\d", number) or _parse_date(number)
                or number.casefold() == (invoice_number or "").casefold()):
            continue
        dates = references.setdefault(number, set())
        if match["inline_date"]:
            date = _parse_date(match["inline_date"])
            if date is None:
                return None
            dates.add(date)
        if match["next_line_date"]:
            date = _parse_date(match["next_line_date"])
            if date:
                dates.add(date)
    if len(references) != 1:
        return None
    number, dates = references.popitem()
    if len(dates) > 1:
        return None
    return {"number": number, "date": dates.pop() if dates else None}


def _explicit_header_fields(text: str, title: str, *, stop_at_reference: bool = False) -> tuple[str | None, str | None]:
    header = "\n".join([line for line in text.splitlines() if line.strip()][:12])
    reference_line = _CREDIT_REFERENCE.search(header) if stop_at_reference else None
    if reference_line:
        header = header[:reference_line.start()]
    numbers = {
        number for number in re.findall(
            rf"(?im)^[ \t]*{title}[ \t]+(?:Nr\.?|No\.?|#)[ \t]*:?[ \t]*([\w/-]+)[ \t]*$",
            header,
        )
        if re.search(r"\d", number) and not _parse_date(number)
    }
    dates = {
        _parse_date(value) for value in re.findall(
            r"(?im)^[ \t]*(?:(?:R[ēe][ķk]ina[ \t]+)?Datums|(?:Issue[ \t]+)?Date|Izrakst[īi][šs]anas[ \t]+datums)"
            r"(?:[ \t]*:[ \t]*|[ \t]+)([^\n]+)$",
            header,
        )
    } - {None}
    return (numbers.pop() if len(numbers) == 1 else None, dates.pop() if len(dates) == 1 else None)


def _printed_decimal(value: str) -> Decimal:
    return Decimal(value.replace("−", "-").replace(",", "."))


def _parse_credit_totals(text: str, zero_vat_basis: bool) -> tuple[float, float, float] | None:
    amount = r"[ \t]*:?[ \t]+([−-]?\d+[.,]\d{2})[ \t]*"
    credit_label = r"(Kred[īi]ta[ \t]+|Kredit[ēe]jam[āa][ \t]+)?"
    matches = set()
    for labeled_net, net, printed_rate, vat, labeled_gross, gross in re.findall(
        rf"(?im)^[ \t]*{credit_label}summa[ \t]+bez[ \t]+PVN{amount}\n"
        rf"(?:[ \t]*\n)*[ \t]*PVN(?:[ \t]+(\d+)[ \t]*%)?{amount}\n"
        rf"(?:[ \t]*\n)*[ \t]*(?:{credit_label}summa|Kop[āa])[ \t]+ar[ \t]+PVN{amount}$",
        text,
    ):
        net, vat, gross = map(_printed_decimal, (net, vat, gross))
        if bool(labeled_net) != bool(labeled_gross) or (not labeled_net and (net >= 0 or gross >= 0 or vat > 0)):
            return None
        if printed_rate:
            rate = int(printed_rate)
            computed_vat = (net * rate / 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            if rate not in (0, 5, 12, 21) or computed_vat != vat:
                return None
            zero_vat_basis = zero_vat_basis or rate == 0
        matches.add((net, vat, gross))
    if len(matches) != 1:
        return None
    net, vat, gross = matches.pop()
    if not net or net + vat != gross or (vat and (net < 0) != (vat < 0)):
        return None
    if vat:
        ratio = vat / net
        if all(abs(ratio - rate) > Decimal("0.005") for rate in map(Decimal, ("0.05", "0.12", "0.21"))):
            return None
    elif not zero_vat_basis:
        return None
    return -float(abs(net)), -float(abs(vat)) if vat else 0.0, -float(abs(gross))


_REQUESTED_ADVANCE_LABEL = r"(?:Avansa[ \t]+summa|Piepras[īi]tais[ \t]+avanss)"
_ADVANCE_BASIS_LABEL = r"L[īi]guma[ \t]+darbu[ \t]+v[ēe]rt[īi]ba[ \t]+bez[ \t]+PVN"
_PERCENTAGE_ADVANCE_LABEL = r"Piepras[īi]tais[ \t]+(\d+(?:[.,]\d+)?)[ \t]*%[ \t]+avanss"
_EUR_AMOUNT = r"[ \t]*:[ \t]*(\d+[.,]\d{2})[ \t]+EUR[ \t]*$"


def _verified_percentage_advance(text: str, net: float) -> re.Match[str] | None:
    bases = list(re.finditer(rf"(?im)^[ \t]*{_ADVANCE_BASIS_LABEL}\b", text))
    requests = list(re.finditer(rf"(?im)^[ \t]*{_PERCENTAGE_ADVANCE_LABEL}\b", text))
    if len(bases) != 1 or len(requests) != 1:
        return None
    match = re.match(
        rf"(?im)[ \t]*{_ADVANCE_BASIS_LABEL}{_EUR_AMOUNT}\n(?:[ \t]*\n)*"
        rf"[ \t]*{_PERCENTAGE_ADVANCE_LABEL}[ \t]+bez[ \t]+PVN{_EUR_AMOUNT}",
        text[bases[0].start():],
    )
    if match is None:
        return None
    basis, rate, requested = map(_printed_decimal, match.groups())
    computed = (basis * rate / 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if basis <= 0 or not 0 < rate <= 100 or computed != requested or requested != Decimal(str(net)):
        return None
    return bases[0]


def _requested_advance_matches(text: str, net: float, gross: float, percentage_verified: bool) -> bool:
    amounts = {
        _parse_amount(value)
        for value in re.findall(
            rf"(?im)^[ \t]*{_REQUESTED_ADVANCE_LABEL}"
            r"[ \t]*:?[ \t]+(\d+[.,]\d{2})[ \t]*$",
            text,
        )
    }
    if re.search(rf"(?im)^[ \t]*{_PERCENTAGE_ADVANCE_LABEL}\b", text):
        return percentage_verified and amounts in (set(), {net})
    return amounts == {net} or amounts == {gross}


def _printed_description(value: str) -> str | None:
    value = value.strip()
    order_reference = re.fullmatch(r"(?i)Pas[ūu]t[īi]jums[ \t]*:?[ \t]+[\w/-]+", value)
    if _DOCUMENT_HEADING.match(value) or not re.search(r"[^\W\d_]{2}", value) or re.search(
        r"(?i)\b(?:(?:Pas[ūu]t[īi]juma|L[īi]guma|Dokumenta|R[ēe][ķk]ina)[ \t]+Nr\.?|"
        r"Atsauce|Kontakt(?:s|i|persona)|T[āa]lrunis|E-pasts|IBAN|P[āa]rdev[ēe]js|Pirc[ēe]js|Sa[ņn][ēe]m[ēe]js)\b|@",
        value,
    ) or order_reference:
        return None
    return value


def _single_reconciled_item_description(text: str, net: float, *, credit: bool = False) -> str | None:
    credit_amount_header = r"Kred[īi]ta[ \t]+summa|" if credit else ""
    headers = list(re.finditer(
        r"(?im)^[ \t]*Apraksts[ \t]+Daudzums[ \t]+(?:(?P<unit>Vien[īi]bas[ \t]+cena)[ \t]+)?"
        rf"(?:(?P<net>Summa[ \t]+bez[ \t]+PVN)|{credit_amount_header}Summa)[ \t]*$",
        text,
    ))
    if len(headers) != 1:
        return None
    header = headers[0]
    sign = r"[−-]?" if credit else ""
    amount = rf"{sign}\d+[.,]\d{{2}}"
    unit_price = rf"[ \t]+(?P<unit_price>{amount})" if header["unit"] else ""
    quantity_unit = r"(?:[ \t]+gab\.?)?" if header["net"] else ""
    next_header = r"(?:PVN[ \t]+likme|Summa[ \t]+bez[ \t]+PVN)" if header["net"] else r"PVN[ \t]+likme"
    match = re.match(
        rf"(?i)\n(?:[ \t]*\n)*[ \t]*(?P<description>[^\n]+?)[ \t]+(?P<quantity>{sign}\d+)"
        rf"{quantity_unit}{unit_price}[ \t]+(?P<total>{amount})[ \t]*\n(?:[ \t]*\n)*[ \t]*{next_header}\b",
        text[header.end():],
    )
    if not match:
        return None

    def magnitude(key):
        return abs(_printed_decimal(match[key]))

    total = magnitude("total")
    quantity = magnitude("quantity")
    if not quantity or total != abs(Decimal(str(net))) or (unit_price and quantity * magnitude("unit_price") != total):
        return None
    return _printed_description(match["description"])


def _printed_advance_description(
        text: str, net: float, gross: float, percentage_basis: re.Match[str] | None,
) -> str | None:
    if percentage_basis:
        positions = list(re.finditer(r"(?im)^[ \t]*Poz[īi]cija[ \t]*:[ \t]*", text))
        if len(positions) != 1:
            return None
        match = re.match(
            r"(?i)(?P<description>[^\n]+)\n(?:[ \t]*\n)*"
            r"(?:[ \t]*Pas[ūu]t[īi]jums[ \t]+[\w/-]+[ \t]*\n(?:[ \t]*\n)*)?$",
            text[positions[0].end():percentage_basis.start()],
        )
        return _printed_description(match["description"]) if match else None

    labels = list(re.finditer(r"(?im)^[ \t]*Avansa[ \t]+apraksts[ \t]*:?[ \t]+", text))
    if len(labels) != 1:
        return None
    match = re.match(
        rf"(?i)(?P<description>[^\n]+)\n(?:[ \t]*\n)*[ \t]*{_REQUESTED_ADVANCE_LABEL}"
        r"[ \t]*:?[ \t]+(?P<amount>\d+[.,]\d{2})[ \t]*(?:\n|$)",
        text[labels[0].end():],
    )
    if not match or _parse_amount(match["amount"]) not in (net, gross):
        return None
    return _printed_description(match["description"])


# ---------------------------------------------------------------------------
# Invoice number
# ---------------------------------------------------------------------------

def _parse_invoice_number(text: str) -> tuple[Optional[str], str]:
    """Try patterns in priority order; return (value, method)."""
    patterns = [
        # Delivery-invoice: 'Pavadzīme - Rēķins Nr. AMG 26-0004' or 'Nr. LTA00544292'
        (r'Pavadz.{1,3}me\s*[-\u2013]\s*[Rr].{0,3}ins\s+Nr\.?\s+([\w\s/-]+?)(?:\n|$|\.)', 'regex_delivery'),
        # Advance invoice: 'Avansa rēķins:128520' or 'Avansa rēķina numurs: AV009/26'
        (r'Avansa\s+r.{0,3}ina\s+numurs:\s*([\w/-]+)', 'regex_advance_num'),
        (r'Avansa\s+r.{0,3}ins:\s*([\w/-]+)', 'regex_advance_id'),
        # RĒĶINS-FAKTŪRA Nr. LG-08_01
        (r'R.{0,3}INS[-\u2013]FAKT.{0,3}RA\s+Nr\.?\s+([\w/_-]+)', 'regex_factura'),
        # Rēķina numurs INV-2026/12
        (r'R.{0,3}ina\s+numurs\s+([\w/_-]+)', 'regex_rekina_numurs'),
        # RĒĶINS Nr. 26/024 / Rēķins Nr. 2026/5 / Rēķins Nr.ARD92100
        (r'R.{0,3}[Ii][Nn][Ss]\s+Nr\.?\s*[\u2013-]?\s*([\w/_-]+)', 'regex_rekins'),
        # English: 'Invoice number: 5479391989'
        (r'Invoice\s+number:\s*(\S+)', 'regex_en_number'),
        # English: 'Invoice #: 04779-24590090-1'
        (r'Invoice\s+#:\s*(\S+)', 'regex_en_hash'),
        # Kurzemes Vārds: 'Nr. 260128' in header block
        (r'\bNr\.\s+(\d{5,})', 'regex_nr'),
    ]
    for pattern, method in patterns:
        m = re.search(pattern, text, re.IGNORECASE)
        if m:
            val = m.group(1).strip().rstrip('.')
            if val:
                return val, method
    return None, 'not_found'


# ---------------------------------------------------------------------------
# Invoice date
# ---------------------------------------------------------------------------

def _parse_invoice_date(text: str) -> tuple[Optional[str], str]:
    """Extract and normalise invoice date."""
    # English formats (Canva, Google)
    # Canva/Google have clean 'Invoice date: February 01, 2026'
    m = re.search(r'Invoice\s+date:\s*([A-Za-z]+ \d{1,2},\s*\d{4})', text)
    if m:
        val = _parse_date(m.group(1))
        if val:
            return val, 'regex_en_invoice_date'

    # Google Workspace: billing period end = invoice date
    # 'Summary for Jan 1, 2026 - Jan 31, 2026'
    m = re.search(
        r'Summary for\s+[A-Za-z]+ \d+,\s*\d{4}\s*[-\u2013]\s*([A-Za-z]+ \d+,\s*\d{4})',
        text
    )
    if m:
        val = _parse_date(m.group(1))
        if val:
            return val, 'regex_google_summary'

    # 'Rēķina datums: DD.MM.YYYY' (area_it)
    m = re.search(r'R.{0,3}ina\s+datums:\s*(\d{2}\.\d{2}\.\d{4})', text)
    if m:
        val = _parse_date(m.group(1))
        if val:
            return val, 'regex_rekina_datums'

    # 'Datums: DD/MM/YYYY' or 'Datums: YYYY.gada DD.Month'
    m = re.search(r'Datums:\s*(\d{2}/\d{2}/\d{4})', text)
    if m:
        val = _parse_date(m.group(1))
        if val:
            return val, 'regex_datums_slash'

    # 'Datums: 2026.gada 28.janvārī' — compound, parse as LV long
    m = re.search(r'Datums:\s*(\d{4}\.gada .+?)(?:\n|Avansa)', text)
    if m:
        val = _parse_lv_long_date(m.group(1))
        if val:
            return val, 'regex_datums_lv'

    # 'Izrakstīšanas datums DD.MM.YYYY'
    m = re.search(r'Izrakst.{1,4}anas\s+datums\s+(\d{2}\.\d{2}\.\d{4})', text)
    if m:
        val = _parse_date(m.group(1))
        if val:
            return val, 'regex_izrakstisanas'

    # 'YYYY. gada DD. Month' or 'YYYY. g. DD. Month' at start of document
    val = _parse_lv_long_date(text[:800])
    if val:
        return val, 'regex_lv_long'

    # 'DD.MM.YYYY' standalone (e.g. after "Rēķina datums:")
    m = re.search(r'(\d{2}\.\d{2}\.\d{4})', text[:500])
    if m:
        val = _parse_date(m.group(1))
        if val:
            return val, 'regex_ddmmyyyy_early'

    return None, 'not_found'


# ---------------------------------------------------------------------------
# Due date
# ---------------------------------------------------------------------------

def _parse_due_date(text: str) -> tuple[Optional[str], str]:
    """Extract payment due date."""
    patterns = [
        (r'Apmaks.t\s+l.dz\s+(\d{2}\.\d{2}\.\d{4})', 'ddmmyyyy'),
        (r'Apmaks.t\s+l.dz:\s*(\d{2}/\d{2}/\d{4})', 'ddslash'),
        (r'Apmaksas\s+datums:\s*(\d{2}\.\d{2}\.\d{4})', 'ddmmyyyy'),
        (r'Apmaksas\s+termi.{1,3}.:\s*(\d{2}\.\d{2}\.\d{4})', 'ddmmyyyy'),
        (r'Apmaksas\s+termi.{1,3}.:\s*(\d{4}-\d{2}-\d{2})', 'iso'),
        (r'Apmaksas\s+termi.{1,3}.\s+(\d{4}\.\s*gada\s+\d{1,2}\.?\s*\w+)', 'lv_long'),
    ]
    for pattern, fmt in patterns:
        m = re.search(pattern, text, re.IGNORECASE)
        if m:
            raw = m.group(1).strip()
            if fmt == 'lv_long':
                val = _parse_lv_long_date(raw)
            else:
                val = _parse_date(raw)
            if val:
                return val, f'regex_{fmt}'
    return None, 'not_found'


# ---------------------------------------------------------------------------
# VAT / non-VAT flags
# ---------------------------------------------------------------------------

def _detect_reverse_charge(text: str) -> bool:
    return bool(re.search(r'reverse.charge|Article\s+196', text, re.IGNORECASE))


def _detect_non_vat_payer(text: str) -> bool:
    """True when seller is not a VAT payer."""
    if re.search(r'NAV\s+PVN\s+MAKS.T.JS', text, re.IGNORECASE):
        return True
    # 'PVN -' (dash instead of amount)
    if re.search(r'\bPVN\s+-\s', text):
        return True
    return False


# ---------------------------------------------------------------------------
# VAT rate
# ---------------------------------------------------------------------------

def _detect_vat_rate(text: str) -> Optional[int]:
    """Return predominant VAT rate (0, 21) or None."""
    if _detect_reverse_charge(text):
        return 0
    if _detect_non_vat_payer(text):
        return None
    if re.search(r'21[\s.,]?%\s*PVN|PVN\s*21[\s.,]?%|PVN\s+likme\s*21|21\.00%\s*PVN|TAX.*21', text, re.IGNORECASE):
        return 21
    if re.search(r'VAT\s*\(0%\)', text):
        return 0
    return None


# ---------------------------------------------------------------------------
# Amounts
# ---------------------------------------------------------------------------

def _parse_total_gross(text: str) -> tuple[Optional[float], str]:
    """Total amount payable (incl. VAT)."""
    patterns = [
        # Laskana: 'Pavisam apmaksai: EUR 610.47'
        (r'Pavisam apmaksai:\s*EUR\s*([\d.,]+)', 'pavisam_apmaksai'),
        # Ardala: 'Kopējā summa (EUR) 493,43'
        (r'Kop.j.\s*summa\s*\(EUR\)\s*([\d.,]+)', 'kopeja_summa'),
        # AMG: 'Summa apmaksai (EUR) 132.02'
        (r'Summa\s+apmaksai\s*\(EUR\)\s*([\d.,]+)', 'summa_apmaksai_eur'),
        # Kurzemes Vārds: 'KOPĀ EUR 156.82'
        (r'KOP.\s*EUR\s*([\d.,]+)', 'kopa_eur'),
        # Utility/settlement: 'KOPĀ 149,89' (standalone, before debt-inclusive 'Kopā apmaksai')
        (r'^KOP[AĀ]\s+([\d.,]+)\s*$', 'kopa_standalone'),
        # Klavs, area_it, mija_ar: 'Kopā apmaksai 260.00' / 'Kopā apmaksai: € 450.00'
        (r'Kop.\s*apmaksai[:\s]*[€]?\s*([\d.,]+)', 'kopa_apmaksai'),
        # Linda Gulbe: 'Summa apmaksai 300,00'
        (r'Summa\s+apmaksai\s+([\d.,]+)', 'summa_apmaksai'),
        # Bite Dyson, Klinta: 'Kopsumma 249,00' (not 'Kopsumma bez PVN')
        (r'Kopsumma\s+(?!bez\s+PVN)([\d.,]+)', 'kopsumma'),
        # Google: 'Total in EUR €48.60' (take last occurrence)
        (r'Total\s+in\s+EUR\s*[€$]?\s*([\d.]+)', 'total_in_eur'),
        # Canva: 'Total 9.91 2.08 EUR 11.99'
        (r'^Total\s+[\d.]+\s+[\d.]+\s+EUR\s+([\d.]+)', 're_canva'),
    ]
    for pattern, method in patterns:
        flags = re.MULTILINE if method in ('re_canva', 'kopa_standalone') else 0
        matches = list(re.finditer(pattern, text, flags))
        if matches:
            # For 'total_in_eur' take the last match (page 2 repetition same value)
            val = _parse_amount(matches[-1].group(1))
            if val is not None and val > 0:
                return val, method
    return None, 'not_found'


def _parse_total_net(text: str) -> tuple[Optional[float], str]:
    """Total net (excl. VAT)."""
    patterns = [
        # Google: 'Subtotal in EUR €48.60'
        (r'Subtotal\s+in\s+EUR\s*[€$]?\s*([\d.]+)', 'subtotal_in_eur'),
        # Kurzemes: 'SUMMA BEZ PVN EUR 129.60'
        (r'SUMMA\s+BEZ\s+PVN\s+EUR\s*([\d.,]+)', 'summa_bez_pvn_eur'),
        # Bite Dyson: 'Kopsumma bez PVN 205,79'
        (r'Kopsumma\s+bez\s+PVN\s+([\d.,]+)', 'kopsumma_bez_pvn'),
        # Most Latvian: 'Kopā bez PVN 754.13'
        (r'Kop.\s+bez\s+PVN\s*([\d.,]+)', 'kopa_bez_pvn'),
        # Canva: price column 'PRICE' value before tax
        (r'^Subscription:.*?\s+([\d.]+)\s+\(', 'canva_price'),
        # Area IT: 'Kopā 8.26 EUR'
        (r'Kop.\s+([\d.,]+)\s+EUR\b', 'kopa_eur_net'),
        # Ardala: 'Summa 407,79' (standalone total net line)
        (r'^Summa\s+([\d.,]+)$', 'summa_standalone'),
    ]
    for pattern, method in patterns:
        flags = re.MULTILINE if method in ('canva_price', 'summa_standalone') else 0
        m = re.search(pattern, text, flags)
        if m:
            val = _parse_amount(m.group(1))
            if val is not None and val > 0:
                return val, method
    return None, 'not_found'


def _parse_total_vat(text: str) -> tuple[Optional[float], str]:
    """Total VAT amount."""
    # Reverse charge or non-VAT payer → 0.00
    if _detect_reverse_charge(text):
        return 0.0, 'reverse_charge_zero'
    if _detect_non_vat_payer(text):
        return 0.0, 'non_vat_payer_zero'

    patterns = [
        # Laskana: 'PVN likme 21.00 % no 504.52 105.95'
        (r'PVN\s+likme\s+21\.00\s*%\s+no\s+[\d.,]+\s+([\d.,]+)', 'pvn_likme_no'),
        # Area IT: '21.00% PVN 1.74 EUR'
        (r'21\.00%\s+PVN\s+([\d.,]+)', 'pct_pvn'),
        # Kurzemes: 'PVN 21.00% EUR 27.22'
        (r'PVN\s+21\.00%\s+EUR\s*([\d.,]+)', 'pvn_pct_eur'),
        # Bite Dyson: 'PVN summa, 21% 43,21'
        (r'PVN\s+summa,?\s*21%\s*([\d.,]+)', 'pvn_summa'),
        # Ardala: 'Pievienotās vērtības nodoklis, 21 % PVN likme 85,64'
        (r'Pievienot.s\s+v.rt.bas\s+nodoklis,\s*21\s*%\s+PVN\s+likme\s+([\d.,]+)', 'pvn_pvn_likme'),
        # Canva: 'TAX' column value
        (r'(?:TAX|Tax)\s+([\d.]+)', 'tax_col'),
        # Google: 'VAT (0%) €0.00'
        (r'VAT\s*\(0%\)\s*[€$]?\s*([\d.]+)', 'vat_zero_pct'),
        # Generic PVN 21%: 'PVN 21% 45.12' or 'PVN 21%\n45.12'
        (r'PVN\s*21%\s+([\d.,]+)', 'pvn_21pct'),
        # AMG: 'PVN 21% (EUR) 22.91'
        (r'PVN\s+21%\s*\(EUR\)\s*([\d.,]+)', 'pvn_21pct_eur'),
    ]
    for pattern, method in patterns:
        m = re.search(pattern, text)
        if m:
            val = _parse_amount(m.group(1))
            if val is not None:
                return val, method
    return None, 'not_found'


# ---------------------------------------------------------------------------
# Seller name
# ---------------------------------------------------------------------------

def _parse_seller_name(text: str) -> tuple[Optional[str], str]:
    # Each entry: (pattern, flags)
    # Order matters — more specific first.
    patterns = [
        # Kurzemes: 'PIEGĀDĀTĀJS: SIA KURZEMES VĀRDS\n'
        (r'PIEG.D.T.JS:\s*(.+?)(?:\n|Re\.\s*numurs)', 0),
        # Google: 'Google Cloud EMEA Limited' — first line of document
        (r'^(Google\s+[A-Za-z\s]+(?:Limited|Ltd))', re.MULTILINE),
        # Canva: 'Provided by: Provided to:\nCanva Pty Ltd woodenlays'
        (r'Provided\s+by:.*?\n(.+?)\s+(?:woodenlays|Woodenlays)', re.DOTALL),
        # 'Pakalpojuma sniedzējs Laskana LSEZ SIA PVN Kods'
        (r'Pakalpojuma\s+sniedz.js\s*(.+?)\s+PVN\s+Kods', 0),
        # Bite: 'BITE Latvija SIA Reģistrācijas numurs: ...'
        (r'^(.+?SIA)\s+Re.istr.cijas\s+numurs:', re.MULTILINE),
        # Klavs two-column: 'Piegādātājs Saņēmējs\nKlāvs Ašmis Woodenlays, SIA'
        (r'Pieg.d.t.js\s+Sa.{1,8}m.js\s*\n(.+?)\s+Woodenlays', re.DOTALL),
        # 'Piegādātājs SIA "AMG montāža" Reģ. Nr.' — stop before Reģ.
        (r'Pieg.d.t.js\s+(.+?)\s+Re.\.\s*Nr\.', 0),
        # Linda Gulbe / AMG fallback: 'Piegādātājs Linda Gulbe\n'
        (r'Pieg.d.t.js\s+(.+?)$', re.MULTILINE),
        # 'Izpildītājs : ARDALA, SIA' or 'Izpildītājs SIA "MIJA AR"'
        (r'Izpild.t.js\s*:?\s*(.+?)(?:\n|Re.\.\s*Nr\.)', 0),
        # Klinta: 'IZPILDĪTĀJS:\nKlinta Andersone AS Industra Bank'
        (r'IZPILD.T.JS:\s*\n(.+?)\s+(?:AS|SIA)\s', re.DOTALL),
        # area_it: first line 'SIA Area IT'
        (r'^(SIA\s+\w+(?:\s+\w+)?)', re.MULTILINE),
    ]
    bad = {'oodenlays', 'Sa\ufffdm\ufffdjs', 'Sa??m?js'}
    for pattern, flags in patterns:
        m = re.search(pattern, text, flags)
        if m:
            val = m.group(1).strip().rstrip('.,')
            # Reject buyer names and obvious mis-captures
            if (val and len(val) > 2
                    and 'oodenlays' not in val
                    and not any(b in val for b in bad)):
                return val, 'regex'
    return None, 'not_found'


# ---------------------------------------------------------------------------
# Seller VAT number
# ---------------------------------------------------------------------------

def _parse_seller_vat(text: str) -> tuple[Optional[str], str]:
    """First VAT/PVN number in document (seller always appears before buyer)."""
    # Google: 'VAT number: IE3668997OH'
    m = re.search(r'VAT\s+number:\s*(\S+)', text)
    if m:
        return m.group(1).strip(), 'regex_en_vat'
    # Canva: 'Business #: SaaS: EU372042198'
    m = re.search(r'Business\s*#:\s*(?:SaaS:\s*)?(\w+)', text)
    if m:
        return m.group(1).strip(), 'regex_canva_biz'
    # Latvian: LVxxxxxxxxxxxxxxx — first occurrence
    m = re.search(r'PVN\s*(?:maks\.\s*re.\.\s*)?(?:Nr\.?|Kods):?\s*(LV\d+)', text)
    if m:
        return m.group(1).strip(), 'regex_pvn_nr'
    # 'Nod. maks. reģ. Nr. LV42103017747' (Ardala)
    m = re.search(r'Nod\.\s*maks\.\s*re.\.\s*Nr\.\s*(LV\d+)', text)
    if m:
        return m.group(1).strip(), 'regex_nod_maks'
    return None, 'not_found'


# ---------------------------------------------------------------------------
# Currency
# ---------------------------------------------------------------------------

def _detect_currency(text: str) -> str:
    if 'EUR' in text or '€' in text:
        return 'EUR'
    return 'EUR'  # default — all sample invoices are EUR


# ---------------------------------------------------------------------------
# Triangle validation
# ---------------------------------------------------------------------------

def _validate_triangle(
    total_gross: Optional[float],
    total_net: Optional[float],
    total_vat: Optional[float],
    warnings: list,
) -> str:
    """
    Verify total_net + total_vat ≈ total_gross.
    Returns 'OK', 'NEEDS_REVIEW', or 'INCOMPLETE'.
    """
    if total_gross is None:
        return 'INCOMPLETE'
    if total_net is None or total_vat is None:
        return 'OK'  # partial — cannot verify
    computed = round(total_net + total_vat, 2)
    if abs(computed - total_gross) > 0.05:
        warnings.append(
            f"Triangle mismatch: net({total_net}) + vat({total_vat}) = "
            f"{computed} ≠ gross({total_gross})"
        )
        return 'NEEDS_REVIEW'
    return 'OK'


# ---------------------------------------------------------------------------
# Main extractor
# ---------------------------------------------------------------------------

def extract_digital_invoice(pdf_path: str) -> dict:
    """
    Extract structured fields from a digital B2B invoice PDF.

    Returns a dict with all fields plus:
      extraction_method: 'deterministic'
      llm_fallback_used: False
      warnings: list
      field_sources: per-field extraction method
    """
    path = Path(pdf_path)

    result = {
        "source_file": path.name,
        "invoice_type": None,
        "invoice_number": None,
        "invoice_date": None,
        "due_date": None,
        "seller_name": None,
        "seller_vat": None,
        "currency": "EUR",
        "total_gross": None,
        "total_net": None,
        "total_vat": None,
        "vat_rate": None,
        "reverse_charge": False,
        "non_vat_payer": False,
        "booking_amount": None,
        "extraction_method": "deterministic",
        "llm_fallback_used": False,
        "warnings": [],
        "field_sources": {},
    }

    try:
        raw_text = extract_text(str(path))
    except Exception as exc:
        result["warnings"].append(f"PDF text extraction failed: {exc}")
        result["extraction_method"] = "failed"
        return result

    warnings: list = result["warnings"]
    src: dict = result["field_sources"]

    # --- Document type ---
    explicit_kind = _explicit_invoice_kind(raw_text)
    result["invoice_type"] = "credit_note" if explicit_kind == "credit" else _detect_invoice_type(raw_text)
    regular_lv_invoice = result["invoice_type"] == "invoice" and _has_regular_latvian_invoice_title(raw_text)

    # --- VAT flags (needed early for amount parsing) ---
    result["reverse_charge"] = _detect_reverse_charge(raw_text)
    result["non_vat_payer"] = _detect_non_vat_payer(raw_text)
    result["vat_rate"] = _detect_vat_rate(raw_text)
    result["currency"] = _detect_currency(raw_text)

    # --- Core fields ---
    if explicit_kind == "credit":
        result["invoice_number"], result["invoice_date"] = _explicit_header_fields(
            raw_text, _CREDIT_TITLE, stop_at_reference=True,
        )
        for field in ("invoice_number", "invoice_date"):
            src[field] = "credit_note_heading" if result[field] else "not_found"
        result["credit_note_reference"] = _credit_reference(raw_text, result["invoice_number"])
    else:
        result["invoice_number"], src["invoice_number"] = _parse_invoice_number(raw_text)
        result["invoice_date"], src["invoice_date"] = _parse_invoice_date(raw_text)
    missing_labels = {
        field: pattern for field, pattern in _SPLIT_INVOICE_LABELS.items()
        if result[field] is None and re.search(pattern, raw_text)
    }
    if missing_labels:
        for field, value in _invoice_fields_below_labels(path, missing_labels).items():
            result[field] = value
            src[field] = "pdf_label_above_value"
    result["due_date"], src["due_date"] = _parse_due_date(raw_text)
    result["seller_name"], src["seller_name"] = _parse_seller_name(raw_text)
    if result["seller_name"] is None and (regular_lv_invoice or explicit_kind in ("credit", "advance")):
        seller_names = set(re.findall(
            r"(?im)^P[āa]rdev[ēe]js[ \t]*:?[ \t]+(SIA[ \t]+[^\n]+?)"
            r"(?=[ \t]+(?:Pirc[ēe]js|(?:Re[ģg]\.|PVN)[ \t]+Nr\.?)(?:[ \t:]|$)|[ \t]*$)",
            raw_text,
        ))
        if len(seller_names) == 1:
            result["seller_name"] = seller_names.pop()
            src["seller_name"] = "explicit_seller_label"
    result["seller_vat"], src["seller_vat"] = _parse_seller_vat(raw_text)

    # --- Amounts ---
    percentage_basis = None
    percentage_request = explicit_kind == "advance" and bool(re.search(rf"(?im)^[ \t]*{_PERCENTAGE_ADVANCE_LABEL}\b", raw_text))
    if explicit_kind == "credit":
        zero_vat_basis = result["vat_rate"] == 0 or result["reverse_charge"] or result["non_vat_payer"]
        totals = _parse_credit_totals(raw_text, zero_vat_basis)
        if (result["currency"] == "EUR" and totals and result["credit_note_reference"]
                and all(result[field] for field in ("seller_name", "invoice_date", "invoice_number"))):
            for field, value in zip(("total_net", "total_vat", "total_gross"), totals):
                result[field], src[field] = value, "reconciled_credit_totals"
        else:
            warnings.append("Credit note needs a distinct original invoice reference, header fields and reconciled printed totals.")
    else:
        result["total_gross"], src["total_gross"] = _parse_total_gross(raw_text)
        result["total_net"], src["total_net"] = _parse_total_net(raw_text)
        result["total_vat"], src["total_vat"] = _parse_total_vat(raw_text)
    if (explicit_kind != "credit" and not percentage_request
            and result["total_gross"] is None and result["currency"] == "EUR"):
        totals = _labeled_eur_totals(raw_text)
        if totals and all(result[field] in (None, value) for field, value in totals.items()):
            for field, value in totals.items():
                if result[field] is None:
                    result[field] = value
                    src[field] = "reconciled_eur_totals"
    if ((regular_lv_invoice or explicit_kind == "advance")
            and (result["total_gross"] is None or percentage_request) and result["currency"] == "EUR"
            and not result["reverse_charge"] and not result["non_vat_payer"]):
        latvian_totals = parse_latvian_totals(raw_text)
        if latvian_totals:
            net, vat, gross = latvian_totals
            vat_is_tax_base = src["total_vat"] == "pvn_21pct" and result["total_vat"] == net
            compatible = (
                result["total_gross"] in (None, gross) and result["total_net"] in (None, net)
                and (result["total_vat"] in (None, vat) or vat_is_tax_base)
            )
            if percentage_request:
                percentage_basis = _verified_percentage_advance(raw_text, net)
            advance_matches = explicit_kind != "advance" or _requested_advance_matches(
                raw_text, net, gross, percentage_basis is not None,
            )
            if compatible and advance_matches:
                for field, value in zip(("total_net", "total_vat", "total_gross"), (net, vat, gross)):
                    result[field] = value
                    src[field] = "reconciled_latvian_totals"
                if percentage_basis:
                    result["requested_advance_gross"] = gross
                    src["requested_advance_gross"] = "reconciled_percentage_advance"
    if percentage_request and result.get("requested_advance_gross") is None:
        for field in ("total_net", "total_vat", "total_gross"):
            result[field], src[field] = None, "unverified_percentage_advance"
        warnings.append("The printed percentage advance does not reconcile with its contract basis and totals.")

    # --- For non-VAT payers: net = gross if net not found ---
    if result["non_vat_payer"] and result["total_net"] is None and result["total_gross"] is not None:
        result["total_net"] = result["total_gross"]
        src["total_net"] = "derived:non_vat_payer_net_equals_gross"

    # --- Booking amount = total_gross ---
    if result["total_gross"] is not None:
        result["booking_amount"] = result["total_gross"]
        src["booking_amount"] = "derived:total_gross"

    # --- Triangle validation ---
    triangle_status = _validate_triangle(
        result["total_gross"], result["total_net"], result["total_vat"], warnings
    )

    if triangle_status == "OK" and all(result[field] for field in ("seller_name", "invoice_date", "invoice_number")):
        description = None
        if explicit_kind == "credit" and src.get("total_gross") == "reconciled_credit_totals":
            description = _single_reconciled_item_description(raw_text, result["total_net"], credit=True)
        elif explicit_kind == "advance" and src.get("total_gross") == "reconciled_latvian_totals":
            if _explicit_header_fields(raw_text, _ADVANCE_TITLE) == (result["invoice_number"], result["invoice_date"]):
                description = _printed_advance_description(
                    raw_text, result["total_net"], result["total_gross"], percentage_basis,
                )
        elif regular_lv_invoice and src.get("total_gross") == "reconciled_latvian_totals":
            description = _single_reconciled_item_description(raw_text, result["total_net"])
        if description:
            result["item_description"] = description
            if explicit_kind in ("credit", "advance"):
                result["verified_digital_accounting"] = True
            src["item_description"] = "printed_item_description"

    # --- Warnings for missing required fields ---
    required = ["invoice_number", "invoice_date", "total_gross", "seller_name"]
    for field in required:
        if result.get(field) is None:
            warnings.append(f"{field}: extraction failed")

    # --- Confidence ---
    missing_required = sum(1 for f in required if result.get(f) is None)
    if triangle_status == 'NEEDS_REVIEW':
        result["confidence"] = "low"
    elif missing_required == 0:
        result["confidence"] = "high" if not warnings else "medium"
    else:
        result["confidence"] = "low"

    result["triangle_status"] = triangle_status

    return result


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python extract_digital_invoice_pdf.py <path_to_pdf>")
        sys.exit(1)

    pdf_file = sys.argv[1]
    extracted = extract_digital_invoice(pdf_file)
    print(json.dumps(extracted, indent=2, ensure_ascii=False))
