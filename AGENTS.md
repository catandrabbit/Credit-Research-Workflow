# Agent Usage Notes

This package prepares credit research PDFs for MinerU. It does not merge MinerU outputs or write final credit reports.

## Goal

Business document order:

1. Rating reports and rating notices: keep full PDF pages.
2. Prospectus: locally select useful pages, then send selected pages to MinerU.
3. Bond annual reports: locally select updated useful pages, then send selected pages to MinerU.
4. Financial reports: locate useful note pages; scanned reports may need OCR-assisted page selection.

The canonical local extraction entry point is:

```powershell
python scripts\prepare_mineru_inputs.py "..\test_input" --out-dir "..\outputs_prepared" --financial-mode auto
```

## Expected Input Layout

Input files should be grouped by company:

```text
test_input/
  Company A/
    rating report.pdf
    prospectus.pdf
    annual financial report.pdf
    bond annual report.pdf
  Company B/
    ...
```

File names may vary. The script uses lightweight document classification.

## Main Commands

Run all companies:

```powershell
python scripts\prepare_mineru_inputs.py "..\test_input" --out-dir "..\outputs_prepared" --financial-mode auto
```

Run one company by substring:

```powershell
python scripts\prepare_mineru_inputs.py "..\test_input" --out-dir "..\outputs_prepared" --company "曹妃甸" --financial-mode auto
```

Skip financial reports for a fast structural test:

```powershell
python scripts\prepare_mineru_inputs.py "..\test_input" --out-dir "..\outputs_prepared" --financial-mode none
```

Financial modes:

- `auto`: try text financial-note locator first; if too few pages are selected, use scanned/OCR locator.
- `text`: text financial-note locator only.
- `scanned`: scanned/OCR financial-note locator only.
- `none`: skip financial reports.

## Output Layout

The script writes:

```text
outputs_prepared/
  prepare_manifest.json
  prepare_manifest.md
  Company A/
    rating/mineru_inputs/
    prospectus/mineru_inputs/
    bond_annual/mineru_inputs/
    financial_text/mineru_inputs/
    financial_scanned/mineru_inputs/
```

Send PDFs under `mineru_inputs/` to MinerU. The manifest files are for review and troubleshooting.

## MinerU Handoff

Set the token as an environment variable. Do not hard-code real tokens in source files.

```powershell
$env:MINERU_TOKEN="your_token_here"
```

Parse one or more prepared PDFs:

```powershell
python scripts\mineru_api_client.py "..\outputs_prepared\Company A\prospectus\mineru_inputs\全部建议页.pdf" --out-dir "..\outputs_prepared\Company A\prospectus\mineru_results"
```

For scanned/image-heavy financial-report pages, add `--is-ocr`:

```powershell
python scripts\mineru_api_client.py "..\outputs_prepared\Company A\financial_scanned\mineru_inputs\全部建议页.pdf" --is-ocr --out-dir "..\outputs_prepared\Company A\financial_scanned\mineru_results"
```

Common MinerU result files:

```text
full.md
*_content_list.json
*_content_list_v2.json
*_model.json
layout.json
images/
```

## Implementation Notes

- `prepare_mineru_inputs.py` is the preferred orchestration script.
- `classify_documents.py` detects rating reports, rating notices, prospectuses, bond annual reports, and financial reports.
- `locate_credit_pages.py` selects useful prospectus pages. For debt sections with multiple reporting periods, it keeps the latest period.
- `locate_bond_annual_report.py` selects useful bond annual report pages. It intentionally excludes fundraising-use and credit-enhancement/debt-protection sections by default.
- `locate_financial_notes.py` handles text-based financial reports.
- `locate_scanned_financial_notes.py` handles scanned/image-based financial reports. It uses `--ocr-device auto` behavior: CUDA if available, CPU fallback otherwise.
- `export_mineru_inputs.py` exports selected pages into MinerU-ready PDFs.
- `curate_rating_prospectus.py` is legacy/manual and should not be the default workflow.

## Quick Test Checklist

1. Run one-company fast test without financial OCR:

```powershell
python scripts\prepare_mineru_inputs.py "..\test_input" --out-dir "..\test_outputs_pipeline_quick" --company "曹妃甸" --financial-mode none
```

2. Run one-company full test:

```powershell
python scripts\prepare_mineru_inputs.py "..\test_input" --out-dir "..\test_outputs_pipeline_full_one" --company "西藏鲲泰" --financial-mode auto
```

3. Run all companies without financial OCR:

```powershell
python scripts\prepare_mineru_inputs.py "..\test_input" --out-dir "..\test_outputs_pipeline_all_no_financial" --financial-mode none
```

4. Check each `prepare_manifest.md` for selected page counts and warnings.

5. Optionally submit one small prepared PDF to MinerU as a smoke test.

## Migration Notes

Install base dependencies:

```powershell
python -m pip install -r requirements.txt
```

Optional GPU OCR dependencies:

```powershell
python -m pip install -r requirements-gpu.txt
```

GPU is optional. If CUDA is unavailable or misconfigured, scanned financial-note location should fall back to CPU.

PowerShell may display Chinese paths as mojibake depending on console encoding. The files are still UTF-8; prefer checking manifests in an editor if console output looks garbled.
