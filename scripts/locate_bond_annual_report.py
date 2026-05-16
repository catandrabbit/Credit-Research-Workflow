import argparse
import json
import re
from pathlib import Path

import fitz


TOPICS = {
    "有息债务结构": {
        "anchors": ["发行人债务结构情况", "发行人合并口径有息债务结构情况"],
        "signals": ["有息债务及其变动情况", "有息债务类别", "金额占有息", "公司信用类债券", "银行贷款", "非银行金融机构贷款", "其他有息债务", "合计"],
    },
    "资产受限情况": {
        "anchors": ["受限资产", "资产受限", "受限情况", "权利受限", "资产权利受限"],
        "signals": ["抵押", "质押", "冻结", "担保", "账面价值", "受限金额", "货币资金", "子公司股权"],
    },
    "非经营性往来和资金拆借": {
        "anchors": ["非经营性往来占款", "资金拆借", "非经营性占款"],
        "signals": ["余额", "决策程序", "回款安排", "报告期内", "控股股东", "实际控制人"],
    },
    "对外担保和重大事项": {
        "anchors": ["对外担保情况", "重大诉讼情况", "重大仲裁情况"],
        "signals": ["对外担保的余额", "担保金额", "控股股东", "实际控制人", "重大未决诉讼", "证券特别代表人诉讼"],
    },
}

TOPIC_EXPAND_AFTER = {
    "有息债务结构": 0,
    "资产受限情况": 1,
    "非经营性往来和资金拆借": 0,
    "对外担保和重大事项": 0,
}

SKIP_EARLY_TERMS = ["目录", "重要提示", "重大风险提示", "释义"]


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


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


def ranges_to_text(ranges: list[dict[str, int]]) -> str:
    if not ranges:
        return "无"
    return "、".join(
        str(item["start"]) if item["start"] == item["end"] else f"{item['start']}-{item['end']}"
        for item in ranges
    )


def extract_page_texts(pdf_path: Path) -> tuple[dict[int, str], int]:
    doc = fitz.open(pdf_path)
    texts = {idx + 1: normalize_text(page.get_text("text")) for idx, page in enumerate(doc)}
    page_count = doc.page_count
    doc.close()
    return texts, page_count


def score_topic(text: str, anchors: list[str], signals: list[str]) -> tuple[int, list[str]]:
    found = []
    score = 0
    anchor_count = 0
    for keyword in anchors:
        count = text.count(keyword)
        if count:
            found.append(keyword)
            anchor_count += count
            score += count * 6
    if anchor_count == 0:
        return 0, []
    for keyword in signals:
        count = text.count(keyword)
        if count:
            found.append(keyword)
            score += count * 2
    if any(unit in text for unit in ["单位：亿元", "单位：万元", "单位：人民币"]):
        score += 2
    if "√适用" in text or "适用" in text:
        score += 1
    return score, found


def should_skip_page(page_no: int, text: str) -> bool:
    if page_no <= 6 and any(term in text[:300] for term in SKIP_EARLY_TERMS):
        return True
    return False


def find_bond_section_start(page_texts: dict[int, str]) -> int:
    for page_no in sorted(page_texts):
        if page_no <= 6:
            continue
        text = page_texts[page_no]
        head = text[:500]
        if "第二节" in head and "债券事项" in head:
            return page_no
    return 1


def locate_topics(page_texts: dict[int, str], min_score: int, expand_after: int) -> dict:
    topic_pages = {topic: set() for topic in TOPICS}
    hits = []
    max_page = max(page_texts) if page_texts else 0
    bond_section_start = find_bond_section_start(page_texts)

    for page_no, text in page_texts.items():
        if page_no < bond_section_start:
            continue
        if should_skip_page(page_no, text):
            continue
        topic_hits = {}
        best_score = 0
        for topic, spec in TOPICS.items():
            score, found = score_topic(text, spec["anchors"], spec["signals"])
            if score >= min_score:
                topic_hits[topic] = {"score": score, "keywords": found}
                best_score = max(best_score, score)
                topic_expand_after = TOPIC_EXPAND_AFTER.get(topic, expand_after)
                for extra_page in range(page_no, min(max_page, page_no + topic_expand_after) + 1):
                    topic_pages[topic].add(extra_page)
        if topic_hits:
            hits.append(
                {
                    "page": page_no,
                    "score": best_score,
                    "topics": topic_hits,
                    "preview": text[:260],
                }
            )

    return {
        "topic_pages": {
            topic: {"pages": sorted(pages), "ranges": merge_pages(sorted(pages))}
            for topic, pages in topic_pages.items()
        },
        "hits": sorted(hits, key=lambda item: item["page"]),
    }


def write_markdown(result: dict, md_path: Path) -> None:
    lines = [
        "# 债券年报重点页定位",
        "",
        f"- 来源文件：`{Path(result['source']).name}`",
        f"- 原始页数：{result['total_pages']}",
        f"- 建议页数：{len(result['selected_pages'])}",
        f"- 建议页码：{ranges_to_text(result['selected_ranges'])}",
        "",
        "## 按主题页码",
        "",
    ]
    for topic, payload in result["topic_pages"].items():
        pages_text = "、".join(str(page) for page in payload["pages"]) or "无"
        lines.extend(
            [
                f"### {topic}",
                "",
                f"- 建议页码：{ranges_to_text(payload['ranges'])}",
                f"- 命中页：{pages_text}",
                "",
            ]
        )
    lines.extend(["## 命中明细", ""])
    for item in result["hits"]:
        topics = "；".join(
            f"{topic}: {','.join(detail['keywords'])}"
            for topic, detail in item["topics"].items()
        )
        lines.extend(
            [
                f"### 第 {item['page']} 页",
                "",
                f"- 分数：{item['score']}",
                f"- 命中：{topics}",
                f"- 预览：{item['preview']}",
                "",
            ]
        )
    md_path.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Locate useful pages in bond annual reports.")
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--out-dir", type=Path, default=Path("outputs/bond_annual"))
    parser.add_argument("--min-score", type=int, default=8)
    parser.add_argument("--expand-after", type=int, default=1, help="Include N following pages after each hit.")
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    page_texts, total_pages = extract_page_texts(args.pdf)
    located = locate_topics(page_texts, args.min_score, args.expand_after)
    selected_pages = sorted(
        {
            page
            for payload in located["topic_pages"].values()
            for page in payload["pages"]
        }
    )

    result = {
        "source": str(args.pdf),
        "total_pages": total_pages,
        "min_score": args.min_score,
        "expand_after": args.expand_after,
        "selected_pages": selected_pages,
        "selected_ranges": merge_pages(selected_pages),
        "topic_pages": located["topic_pages"],
        "hits": located["hits"],
    }

    stem = args.pdf.stem
    json_path = args.out_dir / f"{stem}.bond_annual_locator.json"
    md_path = args.out_dir / f"{stem}.bond_annual_locator.md"
    json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    write_markdown(result, md_path)

    ratio = len(selected_pages) / total_pages if total_pages else 0
    print(f"Wrote {json_path}")
    print(f"Wrote {md_path}")
    print(f"Selected {len(selected_pages)}/{total_pages} pages ({ratio:.1%}): {ranges_to_text(result['selected_ranges'])}")


if __name__ == "__main__":
    main()
