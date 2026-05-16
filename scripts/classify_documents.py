import argparse
import json
import re
from pathlib import Path

import fitz


TYPE_PRIORITY = [
    "rating_report",
    "rating_notice",
    "prospectus",
    "bond_annual_report",
    "financial_report",
    "other_notice",
    "unknown",
]

RATING_AGENCIES = [
    "联合资信",
    "中诚信",
    "新世纪",
    "上海新世纪",
    "东方金诚",
    "大公国际",
    "中证鹏元",
    "远东资信",
]


def pdf_page_count(path: Path) -> int | None:
    try:
        doc = fitz.open(path)
        count = doc.page_count
        doc.close()
        return count
    except Exception:
        return None


def extract_years(name: str) -> list[int]:
    return sorted({int(year) for year in re.findall(r"(20\d{2})", name)})


def classify_file(path: Path, current_year: int) -> dict:
    name = path.name
    page_count = pdf_page_count(path)
    years = extract_years(name)

    doc_type = "unknown"
    use_policy = "人工复核"
    notes = []

    is_notice = "公告" in name or "关注" in name or "终止" in name or "变动" in name

    if "募集说明书" in name:
        doc_type = "prospectus"
        use_policy = "发行底稿，按募集说明书精简流程处理后送 MinerU"
    elif "公司债券年度报告" in name or "债券年度报告" in name:
        doc_type = "bond_annual_report"
        use_policy = "债券存续期更新层，只抽有息债务、受限资产、往来拆借、对外担保重大事项后送 MinerU"
    elif "年度报告" in name or "年年度报告" in name:
        doc_type = "financial_report"
        use_policy = "审计口径财报，定位附注重点页后送 MinerU"
    elif ("评级" in name or "信用" in name or any(agency in name for agency in RATING_AGENCIES)) and is_notice:
        doc_type = "rating_notice"
        use_policy = "评级事件层，全量送 MinerU，但只用于评级状态、关注事项、终止评级、级别或展望变化"
    elif "评级报告" in name or "信用评级报告" in name or "跟踪评级报告" in name:
        doc_type = "rating_report"
        use_policy = "完整评级底稿，全量送 MinerU；使用时注意报告日期和财务数据截止日"
    elif is_notice:
        doc_type = "other_notice"
        use_policy = "普通公告/事件层，全量送 MinerU，但不作为评级或财务底稿"

    if doc_type == "rating_report":
        if years and max(years) <= current_year - 2:
            notes.append("评级报告可能滞后，业务/财务/债务信息需以后续募集、债券年报和财报校验")
        elif years and max(years) < current_year:
            notes.append("评级报告非当年，适合作为信用框架底稿，最新债务和资产受限以更新资料为准")
    if doc_type == "rating_notice":
        notes.append("不要当作完整评级报告使用")
    if doc_type == "unknown":
        notes.append("未命中规则，建议人工确认")
    if page_count is not None and page_count <= 3 and doc_type == "rating_report":
        notes.append("页数很少，可能实际是评级公告，请复核")

    return {
        "file": str(path),
        "name": name,
        "document_type": doc_type,
        "page_count": page_count,
        "years_in_name": years,
        "use_policy": use_policy,
        "notes": notes,
    }


def group_files(input_dir: Path) -> dict[str, list[Path]]:
    groups: dict[str, list[Path]] = {}
    for path in sorted(input_dir.rglob("*")):
        if not path.is_file():
            continue
        if path.name.startswith("_"):
            continue
        if path.suffix.lower() not in {".pdf"} and not path.name.lower().endswith(".pdf.pdf"):
            continue
        company = path.parent.name if path.parent != input_dir else "_ungrouped"
        groups.setdefault(company, []).append(path)
    return groups


def write_markdown(result: dict, md_path: Path) -> None:
    lines = ["# 文档分类清单", ""]
    for company, payload in result["companies"].items():
        lines.extend([f"## {company}", ""])
        docs = sorted(
            payload["documents"],
            key=lambda item: (TYPE_PRIORITY.index(item["document_type"]), item["name"])
            if item["document_type"] in TYPE_PRIORITY
            else (len(TYPE_PRIORITY), item["name"]),
        )
        for item in docs:
            notes = "；".join(item["notes"]) if item["notes"] else "-"
            lines.extend(
                [
                    f"- `{item['document_type']}` | {item['page_count']} 页 | {item['name']}",
                    f"  - 用法：{item['use_policy']}",
                    f"  - 备注：{notes}",
                ]
            )
        lines.append("")
    md_path.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Classify credit research source documents by filename and page count.")
    parser.add_argument("input_dir", type=Path)
    parser.add_argument("--out-dir", type=Path, default=Path("outputs/document_classification"))
    parser.add_argument("--current-year", type=int, default=2026)
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    companies = {}
    for company, files in group_files(args.input_dir).items():
        companies[company] = {
            "documents": [classify_file(path, args.current_year) for path in files],
        }

    result = {
        "input_dir": str(args.input_dir),
        "current_year": args.current_year,
        "companies": companies,
    }
    json_path = args.out_dir / "document_manifest.json"
    md_path = args.out_dir / "document_manifest.md"
    json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    write_markdown(result, md_path)

    print(f"Wrote {json_path}")
    print(f"Wrote {md_path}")
    for company, payload in companies.items():
        counts = {}
        for item in payload["documents"]:
            counts[item["document_type"]] = counts.get(item["document_type"], 0) + 1
        summary = ", ".join(f"{key}={value}" for key, value in sorted(counts.items()))
        print(f"{company}: {summary}")


if __name__ == "__main__":
    main()
