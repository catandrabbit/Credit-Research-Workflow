import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

from classify_documents import classify_file, group_files


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


def run_command(args: list[str]) -> None:
    subprocess.run([sys.executable, *args], check=True)


def safe_copy(src: Path, dst: Path) -> Path:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    return dst


def unique_name(prefix: str, index: int, suffix: str = ".pdf") -> str:
    return f"{prefix}_{index:02d}{suffix}"


def load_manifest(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def all_selected_page_count(manifest_path: Path) -> int:
    if not manifest_path.exists():
        return 0
    data = load_manifest(manifest_path)
    for item in data.get("outputs", []):
        if item.get("topic") == "全部建议页":
            return int(item.get("page_count", 0))
    return 0


def first_locator(out_dir: Path, pattern: str) -> Path:
    matches = sorted(out_dir.glob(pattern))
    if not matches:
        raise FileNotFoundError(f"No locator matched {pattern} in {out_dir}")
    return matches[0]


def export_locator(locator: Path, out_dir: Path) -> Path:
    run_command([
        str(SCRIPTS / "export_mineru_inputs.py"),
        str(locator),
        "--out-dir",
        str(out_dir),
    ])
    return out_dir / "manifest.json"


def process_prospectus(pdf: Path, out_dir: Path) -> dict:
    locate_dir = out_dir / "prospectus"
    mineru_dir = locate_dir / "mineru_inputs"
    locate_dir.mkdir(parents=True, exist_ok=True)
    run_command([
        str(SCRIPTS / "locate_credit_pages.py"),
        str(pdf),
        "--out-dir",
        str(locate_dir),
    ])
    locator = first_locator(locate_dir, "*.page_locator.json")
    manifest = export_locator(locator, mineru_dir)
    return {
        "type": "prospectus",
        "source": str(pdf),
        "locator": str(locator),
        "mineru_inputs": str(mineru_dir),
        "page_count": all_selected_page_count(manifest),
    }


def process_bond_annual(pdf: Path, out_dir: Path) -> dict:
    locate_dir = out_dir / "bond_annual"
    mineru_dir = locate_dir / "mineru_inputs"
    locate_dir.mkdir(parents=True, exist_ok=True)
    run_command([
        str(SCRIPTS / "locate_bond_annual_report.py"),
        str(pdf),
        "--out-dir",
        str(locate_dir),
    ])
    locator = first_locator(locate_dir, "*.bond_annual_locator.json")
    manifest = export_locator(locator, mineru_dir)
    return {
        "type": "bond_annual_report",
        "source": str(pdf),
        "locator": str(locator),
        "mineru_inputs": str(mineru_dir),
        "page_count": all_selected_page_count(manifest),
    }


def process_financial(pdf: Path, out_dir: Path, mode: str, min_text_pages: int) -> dict:
    result = {
        "type": "financial_report",
        "source": str(pdf),
        "mode": mode,
        "text": None,
        "scanned": None,
        "selected": None,
    }
    if mode == "none":
        result["selected"] = "skipped"
        return result

    if mode in {"auto", "text"}:
        text_dir = out_dir / "financial_text"
        text_mineru_dir = text_dir / "mineru_inputs"
        text_dir.mkdir(parents=True, exist_ok=True)
        run_command([
            str(SCRIPTS / "locate_financial_notes.py"),
            str(pdf),
            "--out-dir",
            str(text_dir),
        ])
        text_locator = first_locator(text_dir, "*.financial_notes_locator.json")
        text_manifest = export_locator(text_locator, text_mineru_dir)
        text_pages = all_selected_page_count(text_manifest)
        result["text"] = {
            "locator": str(text_locator),
            "mineru_inputs": str(text_mineru_dir),
            "page_count": text_pages,
        }
        if mode == "text" or text_pages >= min_text_pages:
            result["selected"] = "text"
            return result

    if mode in {"auto", "scanned"}:
        scan_dir = out_dir / "financial_scanned"
        scan_mineru_dir = scan_dir / "mineru_inputs"
        scan_dir.mkdir(parents=True, exist_ok=True)
        run_command([
            str(SCRIPTS / "locate_scanned_financial_notes.py"),
            str(pdf),
            "--out-dir",
            str(scan_dir),
            "--fast-heading",
            "--heading-fallback-wide",
            "--heading-max-extend",
            "1",
        ])
        scan_locator = first_locator(scan_dir, "*.scanned_financial_notes_locator.json")
        scan_manifest = export_locator(scan_locator, scan_mineru_dir)
        result["scanned"] = {
            "locator": str(scan_locator),
            "mineru_inputs": str(scan_mineru_dir),
            "page_count": all_selected_page_count(scan_manifest),
        }
        result["selected"] = "scanned"
    return result


def write_summary(result: dict, out_path: Path) -> None:
    lines = ["# MinerU 输入准备汇总", ""]
    for company, payload in result["companies"].items():
        lines.extend([f"## {company}", ""])
        for item in payload["outputs"]:
            page_count = item.get("page_count")
            if item["type"] == "financial_report":
                selected = item.get("selected")
                text_pages = (item.get("text") or {}).get("page_count")
                scanned_pages = (item.get("scanned") or {}).get("page_count")
                lines.append(
                    f"- financial_report | selected={selected} | text={text_pages} | scanned={scanned_pages} | `{Path(item['source']).name}`"
                )
            else:
                lines.append(f"- {item['type']} | {page_count}页 | `{Path(item['source']).name}`")
        if payload.get("warnings"):
            lines.append("")
            for warning in payload["warnings"]:
                lines.append(f"- WARNING: {warning}")
        lines.append("")
    out_path.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepare MinerU input PDFs for credit research source folders.")
    parser.add_argument("input_dir", type=Path, help="Directory containing one subfolder per issuer/company.")
    parser.add_argument("--out-dir", type=Path, default=Path("outputs/prepared_mineru_inputs"))
    parser.add_argument("--current-year", type=int, default=2026)
    parser.add_argument("--company", action="append", help="Only process companies whose folder name contains this text. Can repeat.")
    parser.add_argument("--financial-mode", choices=["auto", "text", "scanned", "none"], default="auto")
    parser.add_argument("--min-text-pages", type=int, default=5, help="In auto mode, use scanned OCR if text locator finds fewer pages.")
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    companies: dict[str, dict] = {}
    filters = args.company or []

    for company, files in group_files(args.input_dir).items():
        if filters and not any(token in company for token in filters):
            continue
        company_out = args.out_dir / company
        outputs = []
        warnings = []
        docs = [classify_file(path, args.current_year) for path in files]
        for doc in docs:
            path = Path(doc["file"])
            doc_type = doc["document_type"]
            if doc_type in {"rating_report", "rating_notice", "other_notice"}:
                rating_dir = company_out / "rating" / "mineru_inputs"
                prefix = {
                    "rating_report": "评级报告_全量",
                    "rating_notice": "评级公告_全量",
                    "other_notice": "其他公告_全量",
                }[doc_type]
                count = len(list(rating_dir.glob(f"{prefix}_*.pdf"))) + 1
                dst = safe_copy(path, rating_dir / unique_name(prefix, count))
                outputs.append({"type": doc_type, "source": str(path), "file": str(dst), "page_count": doc["page_count"]})
            elif doc_type == "prospectus":
                outputs.append(process_prospectus(path, company_out))
            elif doc_type == "bond_annual_report":
                outputs.append(process_bond_annual(path, company_out))
            elif doc_type == "financial_report":
                outputs.append(process_financial(path, company_out, args.financial_mode, args.min_text_pages))
            else:
                warnings.append(f"Skipped unknown document: {path.name}")
        companies[company] = {"documents": docs, "outputs": outputs, "warnings": warnings}

    result = {
        "input_dir": str(args.input_dir),
        "out_dir": str(args.out_dir),
        "financial_mode": args.financial_mode,
        "companies": companies,
    }
    json_path = args.out_dir / "prepare_manifest.json"
    md_path = args.out_dir / "prepare_manifest.md"
    json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    write_summary(result, md_path)
    print(f"Wrote {json_path}")
    print(f"Wrote {md_path}")


if __name__ == "__main__":
    main()
