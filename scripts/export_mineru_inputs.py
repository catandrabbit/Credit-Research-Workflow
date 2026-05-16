import argparse
import json
import re
from pathlib import Path

import fitz


def safe_name(name: str) -> str:
    return re.sub(r'[<>:"/\\|?*\s]+', "_", name).strip("_")


def page_ranges(pages: list[int]) -> list[dict[str, int]]:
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


def ranges_text(ranges: list[dict[str, int]]) -> str:
    return ",".join(
        str(item["start"]) if item["start"] == item["end"] else f"{item['start']}-{item['end']}"
        for item in ranges
    )


def write_subset_pdf(source_doc: fitz.Document, pages: list[int], out_path: Path) -> None:
    subset = fitz.open()
    for page_no in sorted(set(pages)):
        subset.insert_pdf(source_doc, from_page=page_no - 1, to_page=page_no - 1)
    subset.save(out_path)
    subset.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Export located PDF pages as MinerU-ready PDFs.")
    parser.add_argument("locator_json", type=Path)
    parser.add_argument("--out-dir", type=Path, default=Path("outputs/mineru_inputs"))
    parser.add_argument("--include-topic-pdfs", action="store_true", default=True)
    args = parser.parse_args()

    data = json.loads(args.locator_json.read_text(encoding="utf-8"))
    source_pdf = Path(data["source"])
    if not source_pdf.is_absolute():
        candidates = [
            Path.cwd() / source_pdf,
            args.locator_json.parent / source_pdf,
            args.locator_json.parent.parent / source_pdf,
        ]
        source_pdf = next((candidate for candidate in candidates if candidate.exists()), candidates[0])

    args.out_dir.mkdir(parents=True, exist_ok=True)
    source_doc = fitz.open(source_pdf)

    manifest = {
        "source": str(source_pdf),
        "outputs": [],
    }

    all_pages = sorted(
        {
            page
            for payload in data["topic_pages"].values()
            for page in payload["pages"]
        }
    )
    if not all_pages:
        source_doc.close()
        manifest["warning"] = "No selected pages found in locator output."
        manifest_path = args.out_dir / "manifest.json"
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Wrote {manifest_path}")
        print("No selected pages; skipped PDF export.")
        return

    all_pdf = args.out_dir / f"{safe_name(source_pdf.stem)}__all_selected_pages.pdf"
    write_subset_pdf(source_doc, all_pages, all_pdf)
    manifest["outputs"].append(
        {
            "topic": "全部建议页",
            "file": str(all_pdf),
            "page_count": len(all_pages),
            "source_pages": all_pages,
            "source_ranges": ranges_text(page_ranges(all_pages)),
        }
    )

    if args.include_topic_pdfs:
        for topic, payload in data["topic_pages"].items():
            pages = sorted(set(payload["pages"]))
            if not pages:
                continue
            out_pdf = args.out_dir / f"{safe_name(topic)}.pdf"
            write_subset_pdf(source_doc, pages, out_pdf)
            manifest["outputs"].append(
                {
                    "topic": topic,
                    "file": str(out_pdf),
                    "page_count": len(pages),
                    "source_pages": pages,
                    "source_ranges": ranges_text(page_ranges(pages)),
                }
            )

    source_doc.close()

    manifest_path = args.out_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"Wrote {manifest_path}")
    for item in manifest["outputs"]:
        print(f"{item['topic']}: {item['page_count']} pages -> {item['file']}")


if __name__ == "__main__":
    main()
