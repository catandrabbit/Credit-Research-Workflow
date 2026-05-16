import argparse
import json
import re
from pathlib import Path

import fitz


TOPICS = {
    "货币资金": {"anchors": ["货币资金"], "signals": ["其他货币资金", "现金和现金等价物", "受限"]},
    "应收账款": {"anchors": ["应收账款"], "signals": ["按账龄披露", "坏账准备", "前五名"]},
    "预付款项": {"anchors": ["预付款项"], "signals": ["预付款项按账龄", "前五名"]},
    "其他应收款": {"anchors": ["其他应收款", "其他应收款项"], "signals": ["按账龄披露其他应收款项", "前五名", "政府补助"]},
    "存货": {"anchors": ["存货"], "signals": ["存货分类", "存货跌价准备"]},
    "长期应收款": {"anchors": ["长期应收款", "一年内到期的非流动资产"], "signals": ["债权投资"]},
    "有息债务": {"anchors": ["短期借款", "一年内到期的非流动负债", "其他流动负债", "长期借款", "应付债券", "租赁负债", "长期应付款"], "signals": ["融资租赁", "质押借款", "抵押借款", "保证借款"]},
    "受限资产": {"anchors": ["所有权或使用权受到限制", "受限资产"], "signals": ["期末账面价值", "抵押", "质押", "冻结"]},
    "担保及或有事项": {"anchors": ["或有事项", "关联担保"], "signals": ["担保", "未决诉讼"]},
    "关联交易": {"anchors": ["关联方关系及其交易", "关联交易"], "signals": ["关联方应收应付款项", "关联担保"]},
    "营业收入": {"anchors": ["营业收入"], "signals": ["营业成本", "主营业务", "收入确认"]},
}

CONSOLIDATED_TOPIC_WINDOWS = {
    "货币资金": (99, 152),
    "应收账款": (99, 104),
    "预付款项": (105, 105),
    "其他应收款": (105, 108),
    "存货": (109, 111),
    "长期应收款": (110, 111),
    "有息债务": (132, 152),
    "受限资产": (152, 152),
    "担保及或有事项": (152, 154),
    "关联交易": (155, 158),
    "营业收入": (145, 146),
}


HEADER_RE = re.compile(r"[（(][一二三四五六七八九十百]+[）)]")


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def merge_pages(pages: list[int], gap: int = 1) -> list[dict[str, int]]:
    pages = sorted(set(pages))
    if not pages:
        return []
    ranges = []
    start = prev = pages[0]
    for page in pages[1:]:
        if page <= prev + gap:
            prev = page
            continue
        ranges.append({"start": start, "end": prev})
        start = prev = page
    ranges.append({"start": start, "end": prev})
    return ranges


def score_page(text: str, anchors: list[str], signals: list[str]) -> tuple[int, list[str]]:
    found = []
    score = 0
    anchor_count = 0
    for keyword in anchors:
        count = text.count(keyword)
        if count:
            found.append(keyword)
            score += count * 5
            anchor_count += count
    if anchor_count == 0:
        return 0, []
    for keyword in signals:
        count = text.count(keyword)
        if count:
            found.append(keyword)
            score += count * 3
    table_terms = ["期末余额", "期初余额", "本期发生额", "上期发生额", "坏账准备", "合  计", "小  计"]
    score += sum(2 for term in table_terms if term in text)
    if HEADER_RE.search(text[:500]):
        score += 3
    return score, found


def in_topic_window(topic: str, page_no: int) -> bool:
    start, end = CONSOLIDATED_TOPIC_WINDOWS.get(topic, (1, 10**9))
    return start <= page_no <= end


def looks_like_note_continuation(text: str) -> bool:
    head = text[:500]
    return any(
        term in head
        for term in ["（续）", "续表", "期末余额", "期初余额", "本期发生额", "上期发生额", "合  计", "小  计"]
    )


def locate(pdf_path: Path, min_score: int) -> dict:
    doc = fitz.open(pdf_path)
    pages = []
    page_texts = {}
    textless_pages = []

    for page_no, page in enumerate(doc, start=1):
        text = normalize_text(page.get_text("text"))
        page_texts[page_no] = text
        if len(text) < 30:
            textless_pages.append(page_no)

        topic_hits = {}
        best_score = 0
        for topic, spec in TOPICS.items():
            if not in_topic_window(topic, page_no):
                continue
            score, found = score_page(text, spec["anchors"], spec["signals"])
            threshold = 10 if topic in {"有息债务", "关联交易"} else min_score
            if score >= threshold and found:
                topic_hits[topic] = {
                    "score": score,
                    "keywords": found,
                }
                best_score = max(best_score, score)

        if topic_hits:
            pages.append(
                {
                    "page": page_no,
                    "score": best_score,
                    "topics": topic_hits,
                    "preview": text[:220],
                }
            )

    page_items = {item["page"]: item for item in pages}
    for item in list(pages):
        for step in (1, 2):
            next_page = item["page"] + step
            if next_page > doc.page_count:
                continue
            text = page_texts[next_page]
            if not looks_like_note_continuation(text):
                continue
            for topic, detail in item["topics"].items():
                if not in_topic_window(topic, next_page):
                    continue
                if detail.get("keywords") == ["续页"]:
                    continue
                next_item = page_items.get(next_page)
                if next_item is None:
                    next_item = {
                        "page": next_page,
                        "score": item["score"] - step,
                        "topics": {},
                        "preview": text[:220],
                    }
                    pages.append(next_item)
                    page_items[next_page] = next_item
                next_item["topics"].setdefault(topic, {"score": item["score"] - step, "keywords": ["续页"]})

    topic_pages = {}
    for topic in TOPICS:
        matched = sorted({item["page"] for item in pages if topic in item["topics"]})
        topic_pages[topic] = {
            "pages": matched,
            "ranges": merge_pages(matched),
        }

    return {
        "source": str(pdf_path),
        "page_count": doc.page_count,
        "min_score": min_score,
        "textless_pages": textless_pages,
        "textless_page_count": len(textless_pages),
        "topic_pages": topic_pages,
        "hits": sorted(pages, key=lambda item: item["page"]),
    }


def write_markdown(result: dict, md_path: Path) -> None:
    lines = [
        "# 财报附注页码定位结果",
        "",
        f"- 文件：`{Path(result['source']).name}`",
        f"- 总页数：{result['page_count']}",
        f"- 无文本/疑似图片页：{result['textless_page_count']} 页",
        "",
        "## 建议送 MinerU 的页码范围",
        "",
    ]
    for topic, payload in result["topic_pages"].items():
        ranges = payload["ranges"]
        ranges_text = "、".join(
            str(item["start"]) if item["start"] == item["end"] else f"{item['start']}-{item['end']}"
            for item in ranges
        ) or "未定位到"
        pages_text = "、".join(str(page) for page in payload["pages"]) or "无"
        lines.extend([f"### {topic}", "", f"- 建议页码：{ranges_text}", f"- 命中页：{pages_text}", ""])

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
    parser = argparse.ArgumentParser(description="Locate important financial note pages in an annual report.")
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--out-dir", type=Path, default=Path("outputs"))
    parser.add_argument("--min-score", type=int, default=12)
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    result = locate(args.pdf, args.min_score)

    stem = args.pdf.stem
    json_path = args.out_dir / f"{stem}.financial_notes_locator.json"
    md_path = args.out_dir / f"{stem}.financial_notes_locator.md"

    json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    write_markdown(result, md_path)
    print(f"Wrote {json_path}")
    print(f"Wrote {md_path}")


if __name__ == "__main__":
    main()
