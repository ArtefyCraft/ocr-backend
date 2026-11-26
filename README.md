# ArtefyCraft OCR Backend

FastAPI HTTP service for OCR document processing. Called from n8n workflows.

**Endpoints:**
- `GET  /` — service info
- `GET  /health` — health check
- `POST /process-master` — classify + extract single document
- Other family-specific endpoints (telecom, digital invoice, scanned invoice, receipt image)

**Tech:** Python 3.11 + FastAPI + Tesseract OCR (with Latvian lang pack) + Poppler + pdfplumber.

**Deploy:** Railway auto-detects Dockerfile. Set env vars: `MISTRAL_API_KEY`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`.

This service is consumed only by the ArtefyCraft multi-tenant n8n on Railway. Independent from the Woodenlays deployment.

## Local OCR layout evaluation

Install `requirements.txt` and make Tesseract available on `PATH` with the English (`eng`), Latvian (`lav`), and orientation (`osd`) language data. Set `TESSERACT_CMD` and `TESSDATA_PREFIX` if you use a separate Tesseract installation.

```sh
python -m tools.layout_eval --output-dir path/to/results
```

The command generates fresh synthetic PDFs and images and checks OCR text, backend routing, and extracted fields against known answers. Open `report.md` for the per-document results. `report.json` contains the field comparisons. A local mismatch returns exit code `1`. A receipt preview awaiting extraction in n8n is tracked as pending. The run uses the local Python bridge and keeps the documents on your machine.

For the layout library suite, install `reportlab` and provide the directory with the template JSON files and `sections.tsv`. The runner fills the first two layouts for each of six families. The second layout is held out from any fixes based on the first. Receipt examples are rasterized for genuine OCR. The renderer uses Arial or DejaVu Sans for Latvian labels. The report shows the normalized row status alongside the field check, so a match on the tested fields can still carry a review flag.

```sh
python -m pip install reportlab
python -m tools.layout_eval --templates-dir path/to/samples/layout-templates --output-dir path/to/template-results
```
