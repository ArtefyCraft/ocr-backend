"""Read an explicitly labeled and reconciled Latvian VAT totals block."""

import re
from decimal import Decimal


_AMOUNT = r"[ \t]*:?[ \t]+(\d+[.,]\d{2})[ \t]*"
_TOTALS = re.compile(
    rf"^[ \t]*Summa[ \t]+bez[ \t]+PVN{_AMOUNT}\n(?:[ \t]*\n)*"
    rf"[ \t]*PVN{_AMOUNT}\n(?:[ \t]*\n)*"
    rf"[ \t]*Kop[āa][ \t]+ar[ \t]+PVN{_AMOUNT}$",
    re.IGNORECASE | re.MULTILINE,
)


def parse_latvian_totals(text: str) -> tuple[float, float, float] | None:
    matches = {
        tuple(Decimal(amount.replace(",", ".")) for amount in group)
        for group in _TOTALS.findall(text)
    }
    if len(matches) != 1:
        return None
    net, vat, gross = matches.pop()
    if gross <= 0 or net + vat != gross:
        return None
    return float(net), float(vat), float(gross)
