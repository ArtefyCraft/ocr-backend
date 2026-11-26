"""Fill selected library layouts with synthetic data and independent answers."""

import json
from decimal import Decimal
from pathlib import Path

from tools.layout_template_render import render_template


def euros(amount):
    return f"{amount:.2f}".replace(".", ",")


def receipt(family, index):
    long = family == "receipt_long"
    number = str((480600 if long else 480200) + index)
    day = 10 + index + (2 if long else 0)
    date = f"{day}.11.2026"
    seller = "SIA Dzintara Plaukts" if index == 1 else "SIA Liepu Tirgus"
    net = 12 if long and index == 1 else 11 if long else 10 * index
    vat = Decimal(net) * Decimal("0.21")
    gross = net + vat
    values = {
        "merchant": [seller, "00000000000", "Liepu iela 8, Rīga"],
        "transaction": [number, f"{date} 14:27"],
        "total": [euros(net), euros(vat), euros(gross)],
        "tender": ["Karte", euros(gross)],
        "tax": [["21%", euros(net), euros(vat)]],
    }
    if long:
        products = ("Āboli", "Maize", "Burkāni", "Sula", "Milti", "Makaroni", "Tēja", "Ievārījums",
                    "Ziepju gabals", "Sūklis", "Garšvielas", "Linu salvetes")
        values["basket"] = [[name, "1", "1,21", "1,21"] for name in products]
        if index == 2:
            values["discounts"] = [[products[-1], "1,21", "-1,21", "0,00"]]
    else:
        values["items"] = [["Iepakojuma komplekts", str(index), euros(gross)]]
        if index == 2:
            values["terminal"] = ["TEST-02", "001836", euros(gross)]
    fields = {"receipt_number": number, "receipt_date": f"2026-11-{day}", "seller_name": seller,
              "total_gross": float(gross), "total_net": net, "total_vat": float(vat)}
    return "Kases čeks", "receipt_image", values, fields, [number, date, euros(gross)]


def invoice(family, index):
    day = 17 + index
    date = f"{day}.11.2026"
    seller = "SIA Ziemeļu Darbnīca" if index == 1 else "SIA Mēness Studija"
    number_prefix, heading, invoice_type = {
        "b2b_invoice": ("ZD", "Rēķins", "invoice"),
        "credit_note": ("KR", "Kredītrēķins", "credit_note"),
        "advance_invoice": ("AV", "Avansa rēķins", "advance_invoice"),
    }[family]
    number = f"{number_prefix}-604{index}"
    net = {"b2b_invoice": 100, "credit_note": 50, "advance_invoice": 120}[family] * index
    vat = Decimal(net) * Decimal("0.21")
    gross = net + vat
    values = {
        "total": [euros(net), euros(vat), euros(gross)],
        "tax": [["21%", euros(net), euros(vat)]],
        "items": [["Darbnīcas aprīkojums", "1", euros(net)]],
        "bank": [seller, "LV00 TEST 0000 0000 0000 0", number],
    }
    parties = [seller, "SIA Krasta Projekts", "LV00000000000", "LV00000000001"]
    if family == "b2b_invoice":
        values["doubleparties" if index == 2 else "parties"] = parties
        values["invoice"] = [number, date, "18.12.2026"]
    else:
        values["parties"] = parties

    if family == "credit_note":
        values["credithead"] = [number, date]
        values["original"] = [f"OR-772{index}", "04.10.2026"]
        if index == 1:
            values["credititems"] = [["Atgriezts aprīkojums", "1", euros(net), euros(-net)]]
            values["credittax"] = [["21%", euros(-net), euros(-vat)]]
            values["credit"] = [euros(-net), euros(-vat), euros(-gross)]
        else:
            values["magnitude"] = [euros(net), euros(vat), euros(gross)]
    if family == "advance_invoice":
        values["advancehead"] = [number, date, "02.12.2026"]
        values["references"] = [f"PA-28{index}", f"LI-82{index}"]
        if index == 1:
            values["deposit"] = ["Materiālu avanss bez PVN", euros(net)]
        else:
            values.update(basis=[euros(net * 4)], percent=["25%"], advance=[euros(net)])

    sign = -1 if family == "credit_note" else 1
    fields = {"invoice_type": invoice_type, "invoice_number": number, "invoice_date": f"2026-11-{day}",
              "seller_name": seller, "total_net": net * sign, "total_vat": float(vat * sign),
              "total_gross": float(gross * sign)}
    if family == "credit_note":
        fields["booking_amount"] = float(-gross)
    printed_total = -gross if family == "credit_note" and index == 1 else gross
    return heading, "digital_invoice_pdf", values, fields, [number, date, euros(printed_total)]


def telecom(index):
    provider = "Tele2" if index == 1 else "Bite Latvija"
    number = f"3804217{index}"
    date = "03.11.2026"
    net = 40 + 10 * index
    vat = Decimal(net) * Decimal("0.21")
    current = net + vat
    payable = current + (Decimal("8.15") if index == 1 else 0)
    values = {
        "telhead": [provider, number, date],
        "customer": ["SIA Krasta Projekts", "2754807"],
        "period": ["01.10.2026", "31.10.2026"],
        "current": [euros(net), euros(current)],
        "tax": [["21%", euros(net), euros(vat)]],
        "due": [euros(payable), "21.11.2026"],
    }
    if index == 1:
        values["balance"] = ["8,15"]
    fields = {"invoice_number": number, "invoice_date": "2026-11-03", "total_net": net, "total_vat": float(vat),
              "total_payable": float(payable), "booking_amount": float(current)}
    return "Sakaru pakalpojumu rēķins", "telecom_pdf", values, fields, [number, date, euros(payable)]


def generate_template_cases(library: Path, documents: Path):
    sections = {}
    for line in (library / "sections.tsv").read_text(encoding="utf-8-sig").splitlines():
        if line.strip():
            key, labels = line.split("\t")
            sections[key] = labels.split(",")

    for family in ("receipt_short", "receipt_long", "b2b_invoice", "telecom_bill", "credit_note", "advance_invoice"):
        templates = {item["id"]: item for item in json.loads((library / f"{family}.json").read_text(encoding="utf-8-sig"))}
        for index in (1, 2):
            template = templates[f"{family}-{index:02d}"]
            if family.startswith("receipt_"):
                heading, route, values, fields, tokens = receipt(family, index)
                path = documents / f"{template['id']}.png"
            else:
                heading, route, values, fields, tokens = telecom(index) if family == "telecom_bill" else invoice(family, index)
                path = documents / f"{template['id']}.pdf"
            needed = {key for page in template["pages"] for key in page}
            render_template(path, template, sections, {key: values[key] for key in needed}, heading)
            yield {"name": template["title"], "path": path, "document_type": family,
                   "sample_set": "Template" if index == 1 else "Holdout", "family": route,
                   "fields": fields, "text_tokens": dict(zip(("id", "date", "total"), tokens))}
