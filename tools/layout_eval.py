"""Measure local OCR text, routing, and field extraction on fresh fixtures."""

import argparse
import json
import re
import tempfile
import unicodedata
from pathlib import Path

from tools.extract_digital_invoice_pdf import extract_text
from tools.extract_receipt_image import _extract_text as read_receipt_image
from tools.extract_scanned_invoice_pdf import _extract_via_ocr
from tools.layout_eval_fixtures import generate_cases
from tools.ocr_bridge_master_router import process_master_bridge


def normalize_text(value):
    return " ".join(unicodedata.normalize("NFC", value).casefold().split())


def token_found(text, token):
    pattern = re.escape(normalize_text(token))
    return re.search(rf"(?<!\w){pattern}(?!\w)", text) is not None


def field_matches(actual, expected):
    if type(expected) in (int, float):
        return type(actual) in (int, float) and round(actual, 2) == round(expected, 2)
    if isinstance(expected, str):
        return isinstance(actual, str) and normalize_text(actual) == normalize_text(expected)
    return actual == expected


def evaluate(case):
    path = case["path"]
    expected_family = case["family"]
    payload = {"source_file": str(path), "file_name": path.name}
    if expected_family == "receipt_pdf":
        payload["metadata"] = {"receipt_pdf_routing": True}
    result = process_master_bridge(payload)
    family = result["document_family"]
    status = result["status"]
    expected_status = case.get("expected_status", "OK")
    extracted = result["extracted_data"]

    if path.suffix == ".pdf" and expected_family == "scanned_invoice_pdf":
        text, reader = _extract_via_ocr(str(path))
    elif path.suffix == ".pdf":
        text, reader = extract_text(str(path)), "pdf_text_layer"
    else:
        text, reader = read_receipt_image(str(path))

    normalized = normalize_text(text)
    missing = [token for token in case["text_tokens"].values() if not token_found(normalized, token)]
    handoff = family == "receipt_pdf" and expected_family == "receipt_pdf"
    fields = {
        field: {
            "expected": expected,
            "actual": extracted.get(field),
            "matches": None if handoff else field_matches(extracted.get(field), expected),
        }
        for field, expected in case["fields"].items()
    }
    mismatches = any(check["matches"] is False for check in fields.values())

    if status == "OK" and family != expected_family:
        outcome = "wrong route accepted"
    elif family != expected_family:
        outcome = "routing mismatch"
    elif status == "OK" and mismatches:
        outcome = "incorrect fields accepted"
    elif missing:
        outcome = "missing OCR text"
    elif handoff:
        outcome = "live extraction pending" if result.get("pdf_preview_jpeg_base64") else "preview missing"
    elif mismatches:
        outcome = "field extraction mismatch"
    elif status != expected_status:
        outcome = "unexpected backend status"
    else:
        outcome = "pass"

    return {
        "name": case["name"],
        "file": path.name,
        "document_type": case["document_type"],
        "sample_set": case.get("sample_set", "Baseline"),
        "expected_family": expected_family,
        "backend_family": family,
        "expected_status": "handoff" if expected_family == "receipt_pdf" else expected_status,
        "backend_status": status,
        "row_status": result.get("statuss"),
        "row_notes": result.get("problemas", []),
        "reader": reader,
        "missing_text_tokens": missing,
        "fields": fields,
        "backend_message": (result.get("review_reason") or result.get("error_message")
                            or extracted.get("review_reason") or extracted.get("error_message")),
        "outcome": outcome,
    }


def display_value(value):
    return "blank" if value is None else str(value)


def write_report(output, records, template_run=False):
    passed = sum(record["outcome"] == "pass" for record in records)
    pending = sum(record["outcome"] == "live extraction pending" for record in records)
    failed = len(records) - passed - pending
    report = {"passed": passed, "failed": failed, "pending": pending, "cases": records}
    (output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    lines = [
        "# OCR template evaluation" if template_run else "# OCR layout evaluation",
        "",
        f"**{passed} field checks passed · {failed} need work · {pending} need a live workflow check**",
        "",
        "The documents are generated locally with known answers. The run calls the local Python OCR bridge. "
        "Platform n8n extraction and Google Sheets writes need live verification.",
        "",
        "| Document | Family | Set | Backend route | Text tokens missed | Field check | Local row status |",
        "|---|---|---|---|---:|---|---|",
    ]
    for record in records:
        outcome = record["outcome"]
        if outcome == "pass" and record["expected_status"] == "FAILED":
            outcome = "pass · rejected invalid totals"
        lines.append(
            f"| [{record['name']}](documents/{record['file']}) | {record['document_type'].replace('_', ' ')} | "
            f"{record['sample_set']} | "
            f"`{record['backend_family']}` | {len(record['missing_text_tokens'])} | "
            f"{outcome} | {record['row_status'] or '—'} |"
        )

    for record in records:
        if record["outcome"] == "pass":
            if record["row_status"] == "JĀPĀRBAUDA" and record["row_notes"]:
                notes = ". ".join(record["row_notes"])
                lines.extend(["", f"- **{record['name']}** still needs local row review. {notes}."])
            continue
        lines.extend(["", f"### {record['name']}", ""])
        if record["outcome"] == "live extraction pending":
            lines.append("The backend returned a receipt preview. Verify field extraction in the n8n receipt workflow.")
            continue
        if record["backend_family"] != record["expected_family"]:
            lines.append(f"- Expected route `{record['expected_family']}`.")
        if record["missing_text_tokens"]:
            missing = ", ".join(f"`{token}`" for token in record["missing_text_tokens"])
            lines.append(f"- Expected text missing from OCR ({record['reader']}) — {missing}.")
        backend_message = record["backend_message"] or ""
        lines.append(f"- Backend returned `{record['backend_status']}`. {backend_message}".rstrip())
        if record["outcome"] == "unexpected backend status":
            lines.append(f"- Expected status `{record['expected_status']}`.")
        for field, check in record["fields"].items():
            if check["matches"] is False:
                expected, actual = display_value(check["expected"]), display_value(check["actual"])
                lines.append(f"- `{field}` should be `{expected}`. The backend returned `{actual}`.")

    (output / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{passed} passed, {failed} need work, {pending} pending. Report: {output / 'report.md'}")
    return int(bool(failed))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=Path(tempfile.gettempdir()) / "ocr-layout-eval")
    parser.add_argument("--templates-dir", type=Path, help="Run the template library suite from this folder")
    args = parser.parse_args()
    output = args.output_dir.resolve()
    documents = output / "documents"
    documents.mkdir(parents=True, exist_ok=True)
    if args.templates_dir:
        from tools.layout_template_cases import generate_template_cases

        cases = generate_template_cases(args.templates_dir, documents)
    else:
        cases = generate_cases(documents)
    return write_report(output, [evaluate(case) for case in cases], template_run=bool(args.templates_dir))


if __name__ == "__main__":
    raise SystemExit(main())
