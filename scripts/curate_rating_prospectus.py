import json
import re
from pathlib import Path

import fitz


OUT_DIR = Path("outputs/curated_rating_prospectus")
MINERU_DIR = OUT_DIR / "mineru_inputs"
TEXT_DIR = OUT_DIR / "text_md"


RATING_PDF = Path("漳州市九龙江集团有限公司2026年度第二期中期票据信用评级报告.pdf")
PROSPECTUS_PDF = Path("漳州市九龙江集团有限公司2026年度第二期中期票据募集说明书.pdf")


RATING_TEXT_PAGES = [
    *range(1, 33),
]

RATING_MINERU_PAGES = [
    *range(1, 33),
]

PROSPECTUS_TEXT_PAGES = [
    1,
    8, 9, 10,
    33,
    67,
    70, 71, 73, 75, 76, 79,
    84, 85, 86, 87, 88,
    91, 92, 93, 94,
    154, 155, 156, 157, 158, 159,
    182, 183, 184,
    193, 194,
]

PROSPECTUS_MINERU_PAGES = [
    41, 42,
    68, 69,
    72, 74, 77, 78,
    80, 81, 82, 83,
    89, 90,
    *range(123, 129),
    152, 153,
    *range(160, 173),
    194, 195,
    211, 212,
]


MODULES = {
    "评级报告": {
        "评级报告_全量": list(range(1, 33)),
    },
    "募集说明书": {
        "募集说明书_募集资金用途": [41, 42],
        "募集说明书_业务核心表格": [68, 69, 72, 74, 77, 78, 80, 81, 82, 83, 89, 90],
        "募集说明书_重点资产科目": list(range(123, 129)),
        "募集说明书_债务和永续工具": [152, 153, 160, 161, 162],
        "募集说明书_关联担保受限": list(range(162, 173)),
        "募集说明书_三季度更新": [194, 195, 211, 212],
    },
}


def normalize_text(text: str) -> str:
    text = (text or "").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def merge_pages(pages: list[int]) -> list[dict[str, int]]:
    pages = sorted(set(pages))
    if not pages:
        return []
    ranges = []
    start = prev = pages[0]
    for page in pages[1:]:
        if page == prev + 1:
            prev = page
            continue
        ranges.append({"start": start, "end": prev})
        start = prev = page
    ranges.append({"start": start, "end": prev})
    return ranges


def ranges_text(pages: list[int]) -> str:
    return "、".join(
        str(item["start"]) if item["start"] == item["end"] else f"{item['start']}-{item['end']}"
        for item in merge_pages(pages)
    )


def write_subset_pdf(source_pdf: Path, pages: list[int], out_path: Path) -> None:
    doc = fitz.open(source_pdf)
    subset = fitz.open()
    for page_no in sorted(set(pages)):
        subset.insert_pdf(doc, from_page=page_no - 1, to_page=page_no - 1)
    subset.save(out_path)
    subset.close()
    doc.close()


def write_markdown(source_pdf: Path, pages: list[int], out_path: Path, title: str) -> None:
    doc = fitz.open(source_pdf)
    lines = [
        f"# {title}",
        "",
        f"- 来源文件：`{source_pdf.name}`",
        f"- 来源页码：{ranges_text(pages)}",
        "",
    ]
    for page_no in sorted(set(pages)):
        text = normalize_text(doc[page_no - 1].get_text("text"))
        if not text:
            continue
        lines.extend(
            [
                f"## 来源页 {page_no}",
                "",
                text,
                "",
            ]
        )
    doc.close()
    out_path.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    MINERU_DIR.mkdir(parents=True, exist_ok=True)
    TEXT_DIR.mkdir(parents=True, exist_ok=True)

    outputs = []
    jobs = [
        {
            "name": "评级报告",
            "source": RATING_PDF,
            "text_pages": sorted(set(RATING_TEXT_PAGES)),
            "mineru_pages": sorted(set(RATING_MINERU_PAGES)),
            "text_file": TEXT_DIR / "评级报告_精简文本.md",
            "mineru_file": MINERU_DIR / "评级报告_复杂表格页.pdf",
        },
        {
            "name": "募集说明书",
            "source": PROSPECTUS_PDF,
            "text_pages": sorted(set(PROSPECTUS_TEXT_PAGES)),
            "mineru_pages": sorted(set(PROSPECTUS_MINERU_PAGES)),
            "text_file": TEXT_DIR / "募集说明书_精简文本.md",
            "mineru_file": MINERU_DIR / "募集说明书_复杂表格页.pdf",
        },
    ]

    for job in jobs:
        write_markdown(job["source"], job["text_pages"], job["text_file"], f"{job['name']}精简文本")
        write_subset_pdf(job["source"], job["mineru_pages"], job["mineru_file"])
        selected_pages = sorted(set(job["text_pages"]) | set(job["mineru_pages"]))
        selected_file = MINERU_DIR / f"{job['name']}_全部精简页.pdf"
        write_subset_pdf(job["source"], selected_pages, selected_file)

        module_outputs = []
        for module_name, module_pages in MODULES.get(job["name"], {}).items():
            module_pages = sorted(set(module_pages))
            module_file = MINERU_DIR / f"{module_name}.pdf"
            write_subset_pdf(job["source"], module_pages, module_file)
            module_outputs.append(
                {
                    "module": module_name,
                    "page_count": len(module_pages),
                    "pages": module_pages,
                    "ranges": ranges_text(module_pages),
                    "file": str(module_file),
                }
            )
        outputs.append(
            {
                "name": job["name"],
                "source": str(job["source"]),
                "original_page_count": fitz.open(job["source"]).page_count,
                "selected_page_count": len(selected_pages),
                "selected_pages": selected_pages,
                "selected_ranges": ranges_text(selected_pages),
                "text_page_count": len(job["text_pages"]),
                "text_pages": job["text_pages"],
                "text_ranges": ranges_text(job["text_pages"]),
                "text_file": str(job["text_file"]),
                "mineru_page_count": len(job["mineru_pages"]),
                "mineru_pages": job["mineru_pages"],
                "mineru_ranges": ranges_text(job["mineru_pages"]),
                "mineru_file": str(job["mineru_file"]),
                "all_selected_pdf": str(selected_file),
                "modules": module_outputs,
            }
        )

    manifest = {
        "strategy": "文本页直接抽取为 markdown；跨页表格、密集表格和版面复杂页切成 PDF 交给 MinerU；最终按 manifest 拼接。",
        "outputs": outputs,
    }
    (OUT_DIR / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    for item in outputs:
        print(
            f"{item['name']}: original={item['original_page_count']} selected={item['selected_page_count']} "
            f"text={item['text_page_count']} mineru={item['mineru_page_count']}"
        )
        print(f"  selected ranges: {item['selected_ranges']}")
        print(f"  mineru ranges: {item['mineru_ranges']}")


if __name__ == "__main__":
    main()
