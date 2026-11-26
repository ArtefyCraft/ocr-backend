"""Conservative receipt recovery from explicit, reconciled OCR evidence."""

import re
import unicodedata
from datetime import date
from decimal import Decimal

if __package__:
    from .labeled_totals import parse_latvian_totals
else:
    from labeled_totals import parse_latvian_totals


_AMOUNT = r"(\d{1,8}[.,]\d{2})"
_RECEIPT_TITLE = re.compile(r"^(?:(?:fiscal|cash|sales) )?receipt\b|^(?:kases |fiskalais )?ceks\b")
_INVOICE_TITLE = re.compile(r"^(?:tax invoice|invoice|rekins|pavadzime|kreditrekins|avansa rek(?:ins|ina))\b")
_RECEIPT_NUMBER = re.compile(r"^(?:dokuments?|ceka\s+nr\.?)\s*[:#]?\s*(\d{4,})$")
_GROSS_LINE = (r"(?:kopsumm?a|kopa[ \t]+ar[ \t]+pvn|kopa(?!\s+(?:bez|ar)\b)|"
               r"(?:grand[ \t]+|receipt[ \t]+)?total|summa[ \t]+apmaksai)")
_PAYMENT_LINES = {
    "tender": r"skaidra nauda|skaidra naud[a-z]* sanemts|sanemts(?: skaidra nauda)?|cash (?:tendered|received|given)",
    "change": r"atlikums|izdots|izdota nauda|change(?: due| given)?",
    "paid": (r"samaksats|apmaksats|apmaksa\s*\(bankas kartes\)|apmaksa ar karti|kartes maksajums|"
             r"card payment|paid by card|amount paid"),
}
_VAT_ROW = re.compile(rf"^pvn-[a-z0-9]\s+(\d{{1,2}})\s*%\s+{_AMOUNT}\s+{_AMOUNT}\s+{_AMOUNT}$")
_ITEM_HEAD = re.compile(r"^(?:apraksts|prece|item|description)\b.*\b(?:summa|amount|total)\b")
_PRICE_ROW = re.compile(rf"(.+?)\s+{_AMOUNT}(?:\s+EUR)?", re.IGNORECASE)
_QUANTITY_PRICE = re.compile(r"(.+?)\s+(\d{1,4})\s*[x×]\s*$", re.IGNORECASE)
_QUANTITY_UNIT_PRICE = re.compile(rf"(.+?)\s+(\d{{1,4}})\s*[x×]\s*{_AMOUNT}$", re.IGNORECASE)
_INVALID_ITEMS = re.compile(
    r"^(?:pvn|vat|tax|summa|total|kop[a-z]*|atlaide|discount|karte|nauda|atlikums|change|samaksats|"
    r"apmaksa[a-z]*|skaidra|bezskaidra|card|cash|paid|payment|reg\b|adrese|paldies|"
    r"termin[a-z]*|autoriz[a-z]*|datums|ceka|dokuments)\b"
)
_COMPLEX_RECEIPT = re.compile(r"\b(?:refund|cashback|cash back|gift card|davanu karte|atmaksa|atgriesana|"
                              r"atlaide|atlaides|discount|USD|GBP|PLN)\b", re.IGNORECASE)


def _fold(line: str) -> str:
    return "".join(char for char in unicodedata.normalize("NFKD", line.casefold())
                   if not unicodedata.combining(char))


def _cents(amount: str) -> int:
    return int(Decimal(amount.replace(",", ".")) * 100)


def _amounts(lines: list[str], label: str) -> set[int] | None:
    prefix = re.compile(rf"^(?:{label})(?=\s|[:=]|$)")
    pattern = re.compile(rf"^\s*[:=]?\s*(?:(?:eur|€)\s*)?{_AMOUNT}(?:\s*(?:eur|€))?$")
    amounts = set()
    for line in lines:
        found = prefix.match(line)
        if not found:
            continue
        suffix = line[found.end():]
        match = pattern.fullmatch(suffix)
        if match:
            amounts.add(_cents(match[1]))
        elif re.search(r"\d", suffix):
            return None
    return amounts


def _printed_triplet(text: str, lines: list[str], gross: int) -> tuple[int, int, int] | None:
    labeled = parse_latvian_totals(text)
    labeled_cents = tuple(round(value * 100) for value in labeled) if labeled else None
    if not labeled and any(re.match(r"^summa\s+bez\s+pvn\b", line) for line in lines):
        return None
    vat_rows = [match for line in lines if (match := _VAT_ROW.fullmatch(line))]
    if len(vat_rows) != sum(bool(re.match(r"^pvn-[a-z0-9]\s+\d", line)) for line in lines):
        return None
    if vat_rows:
        if len(vat_rows) != 1:
            return None
        rate, first, second, total = vat_rows[0].groups()
        vat, net = sorted((_cents(first), _cents(second)))
        calculated = (net * int(rate) + 50) // 100
        if _cents(total) != gross or net + vat != gross or abs(calculated - vat) > 1:
            return None
        if labeled_cents and labeled_cents != (net, vat, gross):
            return None
        return net, vat, gross
    if labeled_cents and labeled_cents[2] == gross:
        return labeled_cents
    return None


def _payment_consistent(lines: list[str], gross: int) -> bool:
    tender, change, paid = (_amounts(lines, label) for label in _PAYMENT_LINES.values())
    if tender is None or change is None or paid is None:
        return False
    if len(tender) > 1 or len(change) > 1 or (paid and paid != {gross}):
        return False
    if change and not tender:
        return False
    if tender and next(iter(tender)) - next(iter(change), 0) != gross:
        return False
    return True


def _receipt_items(lines: list[str], folded: list[str], expected_date: date) -> list[tuple[str, int]]:
    date_tokens = (expected_date.isoformat(), expected_date.strftime("%d.%m.%Y"))
    date_rows = [i for i, line in enumerate(folded[:15]) if any(token in line for token in date_tokens)]
    if len(date_rows) != 1:
        return []
    items = []
    for original, line in zip(lines[date_rows[0] + 1:], folded[date_rows[0] + 1:]):
        if re.match(rf"^(?:pvn\b|vat\b|summa\s+bez\s+pvn\b|{_GROSS_LINE}\b)", line):
            break
        if _ITEM_HEAD.search(line):
            continue
        if _INVALID_ITEMS.search(line):
            return []
        match = _PRICE_ROW.fullmatch(original)
        if match:
            description, amount = match.groups()
            cents = _cents(amount)
            quantity_price = _QUANTITY_PRICE.fullmatch(description)
            quantity_unit_price = _QUANTITY_UNIT_PRICE.fullmatch(description)
            if quantity_price:
                description, quantity = quantity_price.groups()
                cents *= int(quantity)
            elif quantity_unit_price:
                description, quantity, unit_price = quantity_unit_price.groups()
                if int(quantity) * _cents(unit_price) != cents:
                    return []
            else:
                # A POS table can print quantity as a middle column and line total last.
                description = re.sub(r"\s+\d{1,4}$", "", description)
            if not 3 <= len(description.strip()) <= 70 or not any(c.isalpha() for c in description) or cents <= 0:
                return []
            items.append((description.strip(), cents))
        elif items and len(original.split()) <= 4 and all(ch.isalpha() or ch in " -/" for ch in original):
            description, cents = items[-1]
            items[-1] = (f"{description} {original}", cents)
        else:
            return []
        if len(items) > 4:
            return []
    return items


def verified_receipt_fallback(text: str, fields: dict) -> dict | None:
    """Return a receipt summary only when independent printed fields agree."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    folded = [_fold(line) for line in lines]
    if sum(bool(_RECEIPT_TITLE.match(line)) for line in folded) != 1 or any(
        _INVOICE_TITLE.match(line) or _COMPLEX_RECEIPT.search(line) for line in folded
    ):
        return None
    numbers = [match[1] for line in folded if (match := _RECEIPT_NUMBER.fullmatch(line))]
    if len(numbers) != 1 or numbers[0] != fields.get("receipt_number"):
        return None
    seller = fields.get("seller_name")
    if not seller or not re.match(r"^SIA\s+\S", seller, re.IGNORECASE):
        return None
    try:
        receipt_date = date.fromisoformat(fields.get("receipt_date") or "")
    except ValueError:
        return None

    dates = (receipt_date.isoformat(), receipt_date.strftime("%d.%m.%Y"))
    if any(token not in dates for line in folded for token in
           re.findall(r"\b(?:\d{4}-\d{2}-\d{2}|\d{2}\.\d{2}\.\d{4})\b", line)):
        return None
    if sum(bool(re.match(r"^(?:pardevejs\s*:?\s+)?sia\s+\S", line)) for line in folded) != 1:
        return None
    printed_gross = _amounts(folded, _GROSS_LINE)
    if not printed_gross or len(printed_gross) != 1:
        return None
    gross = printed_gross.pop()
    totals = _printed_triplet(text, folded, gross)
    if not totals or not _payment_consistent(folded, gross):
        return None
    net, vat, gross = totals
    if gross <= 0 or any(round((fields.get(name) or 0) * 100) != value for name, value in
                         (("total_net", net), ("total_vat", vat), ("total_gross", gross))):
        return None
    items = _receipt_items(lines, folded, receipt_date)
    printed_sum = sum(cents for _, cents in items)
    if not items or printed_sum not in (net, gross):
        return None
    rates = {int(rate) for line in folded for rate in re.findall(r"\b(\d{1,2})\s*%", line)}
    if len(rates) > 1:
        return None
    return {
        "seller_name": seller,
        "receipt_date": receipt_date.isoformat(),
        "receipt_number": numbers[0],
        "total_net": net / 100,
        "total_vat": vat / 100,
        "total_gross": gross / 100,
        "vat_rate": next(iter(rates), None),
        "item_description": ", ".join(description for description, _ in items),
        "ocr_text": text[:6000],
        "item_amount_basis": "gross" if printed_sum == gross else "net",
    }
