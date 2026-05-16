import argparse
import json
import re
from pathlib import Path

import fitz


TOPICS = {
    "应收账款": {
        "anchors": ["应收账款"],
        "signals": ["应收账款账龄", "应收账款前五名", "按种类分析", "坏账准备", "账龄分析"],
        "min_score": 20,
    },
    "其他应收款": {
        "anchors": ["其他应收款"],
        "signals": ["其他应收款账龄", "其他应收款前五名", "政府相关其他应收款", "坏账准备", "账龄分析"],
        "min_score": 20,
    },
    "预付款项": {
        "anchors": ["预付款项"],
        "signals": ["预付款项按账龄", "预付款项前五名", "账龄分类", "前五名明细"],
        "min_score": 20,
    },
    "有息债务": {
        "anchors": ["有息债务", "有息负债"],
        "signals": ["期限结构", "债务结构", "有息负债结构", "银行贷款", "银行借款", "债券融资", "其他融资", "间接融资", "金融机构借款", "融资租赁"],
        "min_score": 12,
    },
    "担保": {
        "anchors": ["对外担保", "关联担保"],
        "signals": ["担保情况", "担保余额", "被担保企业", "担保方式", "担保期限", "是否逾期", "担保方"],
        "min_score": 12,
    },
    "受限资产": {
        "anchors": ["受限资产", "受限的资产", "资产抵/质押", "抵/质押"],
        "signals": ["受限资产名称", "受限原因", "抵押/质权人", "受限期限", "期末账面价值", "保证金", "冻结资金", "借款抵押", "售后回租"],
        "min_score": 12,
    },
    "关联交易": {
        "anchors": ["关联交易", "关联方"],
        "signals": ["关联交易管理制度", "关联担保", "关联方应收应付款项", "应收关联方款项", "应付关联方款项", "关联销售", "关联采购", "关联租赁"],
        "min_score": 14,
    },
    "经营业务": {
        "anchors": ["主营业务", "业务板块", "营业收入结构", "各业务板块经营情况", "医药板块", "资金管理板块", "贸易业务"],
        "signals": ["营业收入", "营业成本", "毛利率", "采购", "销售", "客户集中度", "供应商", "产能", "产量", "销量", "经营情况"],
        "min_score": 12,
    },
}


NOISE_HINTS = [
    "核心风险提示",
    "风险提示",
    "重要提示",
    "附录",
    "主要财务指标计算公式",
]

PERIOD_RE = re.compile(r"截至\s*(20\d{2})\s*年\s*(\d{1,2})\s*月")
DEBT_CONTINUATION_STOP_TERMS = [
    "对外担保",
    "被担保单位",
    "在保余额",
    "信用担保",
    "受限资产",
    "第九章",
]
DEBT_ROW_TERMS = ["保证借款", "抵押借款", "质押借款", "信用借款", "债务余额", "贷款机构", "金融租赁", "融资租赁"]


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def score_page(text: str, anchors: list[str], signals: list[str]) -> tuple[int, list[str]]:
    found = []
    score = 0

    anchor_count = 0
    for keyword in anchors:
        count = text.count(keyword)
        if count:
            found.append(keyword)
            anchor_count += count
            score += count * 3

    if anchor_count == 0:
        return 0, []

    for keyword in signals:
        count = text.count(keyword)
        if count:
            found.append(keyword)
            score += count * 2

    # Tables around these words are usually the pages worth sending to MinerU.
    table_bonus_terms = ["表：", "图表：", "单位：万元", "单位：亿元", "前五名", "账龄", "明细表"]
    score += sum(2 for term in table_bonus_terms if term in text)

    # Mentions in risk sections are useful context, but usually not extraction targets.
    if any(hint in text[:300] for hint in NOISE_HINTS):
        score -= 4

    return score, found


def merge_pages(pages: list[int], gap: int = 1) -> list[dict[str, int]]:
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


def looks_like_continuation(text: str) -> bool:
    head = text[:450]
    return "单位名称" in head and ("占比" in head or "款项性质" in head or "期末余额" in head)


def should_skip_topic_page(topic: str, page_no: int, text: str) -> bool:
    if topic == "经营业务":
        if not (60 <= page_no <= 110 or 180 <= page_no <= 190):
            return True
        if page_no < 60:
            return True
        if "风险" in text[:1000]:
            return True
    if topic == "关联交易":
        if page_no < 150 and "关联交易" not in text:
            return True
        if page_no > 190 and "关联交易" not in text:
            return True
    return False


def add_topic_hit(
    pages: list[dict],
    page_items: dict[int, dict],
    page_no: int,
    topic: str,
    score: int,
    keywords: list[str],
    preview: str,
) -> None:
    item = page_items.get(page_no)
    if item is None:
        item = {
            "page": page_no,
            "score": score,
            "topics": {},
            "preview": preview,
        }
        pages.append(item)
        page_items[page_no] = item
    item["score"] = max(item["score"], score)
    item["topics"].setdefault(
        topic,
        {
            "score": score,
            "keywords": keywords,
        },
    )


def remove_topic_hit(pages: list[dict], page_no: int, topic: str) -> None:
    for item in list(pages):
        if item["page"] != page_no:
            continue
        item["topics"].pop(topic, None)
        if not item["topics"]:
            pages.remove(item)
        break


def report_period_key(text: str) -> tuple[int, int]:
    matches = PERIOD_RE.findall(text)
    if not matches:
        return (0, 0)
    return max((int(year), int(month)) for year, month in matches)


def expand_section_pages(pages: list[dict], page_items: dict[int, dict], page_texts: dict[int, str]) -> None:
    # Debt tables often continue for many pages without repeating "有息债务".
    debt_anchor_pages = [
        item["page"]
        for item in pages
        if "有息债务" in item["topics"] and item["topics"]["有息债务"].get("keywords") != ["续表页"]
    ]
    debt_periods = {page_no: report_period_key(page_texts[page_no]) for page_no in debt_anchor_pages}
    dated_debt_pages = [page_no for page_no, period in debt_periods.items() if period != (0, 0)]
    if dated_debt_pages:
        latest_period = max(debt_periods[page_no] for page_no in dated_debt_pages)
        latest_debt_pages = [page_no for page_no in dated_debt_pages if debt_periods[page_no] == latest_period]
        for page_no in debt_anchor_pages:
            if debt_periods.get(page_no) != (0, 0) and debt_periods[page_no] != latest_period:
                remove_topic_hit(pages, page_no, "有息债务")
                page_items.get(page_no, {}).get("topics", {}).pop("有息债务", None)
        debt_anchor_pages = latest_debt_pages

    for start_page in sorted(page for page in debt_anchor_pages if page >= 190):
        for page_no in range(start_page, max(page_texts) + 1):
            text = page_texts[page_no]
            if page_no > start_page and any(term in text[:1200] for term in DEBT_CONTINUATION_STOP_TERMS):
                if any(term in text[:1200] for term in DEBT_ROW_TERMS):
                    add_topic_hit(pages, page_items, page_no, "有息债务", 15, ["续表页"], text[:220])
                break
            add_topic_hit(pages, page_items, page_no, "有息债务", 15, ["续表页"], text[:220])

    # The operating section is narrative and table-heavy; keep the contiguous core business pages.
    business_pages = sorted(
        item["page"]
        for item in pages
        if "经营业务" in item["topics"] and 60 <= item["page"] <= 110
    )
    if business_pages:
        start, end = business_pages[0], business_pages[-1]
        for page_no in range(start, end + 1):
            text = page_texts[page_no]
            add_topic_hit(pages, page_items, page_no, "经营业务", 13, ["经营业务连续页"], text[:220])

    # Receivables, prepayments, guarantees and restricted assets frequently spill over by one page.
    for item in list(pages):
        page_no = item["page"]
        next_page = page_no + 1
        if next_page > max(page_texts):
            continue
        text = page_texts[next_page]
        for topic in item["topics"]:
            if item["topics"][topic].get("keywords") == ["续表页"]:
                continue
            if topic in {"应收账款", "其他应收款", "预付款项"}:
                if "前五名" in page_texts[page_no] and looks_like_continuation(text):
                    add_topic_hit(pages, page_items, next_page, topic, item["score"] - 1, ["续表页"], text[:220])
            if topic == "受限资产":
                if looks_like_continuation(text) or any(term in text[:800] for term in ["期末账面价值", "受限资产名称", "受限原因", "抵押/质权人"]):
                    add_topic_hit(pages, page_items, next_page, topic, item["score"] - 1, ["续表页"], text[:220])


def locate(pdf_path: Path, min_score: int) -> dict:
    doc = fitz.open(pdf_path)
    pages = []
    page_texts = {}

    for page_no, page in enumerate(doc, start=1):
        text = normalize_text(page.get_text("text"))
        page_texts[page_no] = text
        topic_hits = {}
        best_score = 0

        for topic, spec in TOPICS.items():
            if should_skip_topic_page(topic, page_no, text):
                continue
            score, found = score_page(text, spec["anchors"], spec["signals"])
            topic_min_score = spec.get("min_score", min_score)
            if score >= topic_min_score and found:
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
    expand_section_pages(pages, page_items, page_texts)

    topic_pages = {}
    for topic in TOPICS:
        matched = [
            item["page"]
            for item in pages
            if topic in item["topics"]
        ]
        matched = sorted(set(matched))
        topic_pages[topic] = {
            "pages": matched,
            "ranges": merge_pages(matched),
        }

    return {
        "source": str(pdf_path),
        "page_count": doc.page_count,
        "min_score": min_score,
        "topic_pages": topic_pages,
        "hits": pages,
    }


def write_markdown(result: dict, md_path: Path) -> None:
    lines = [
        f"# 募集说明书页码定位结果",
        "",
        f"- 文件：`{Path(result['source']).name}`",
        f"- 总页数：{result['page_count']}",
        f"- 最低分数阈值：{result['min_score']}",
        "",
        "## 建议送 MinerU 的页码范围",
        "",
    ]

    for topic, payload in result["topic_pages"].items():
        ranges = payload["ranges"]
        if ranges:
            ranges_text = "、".join(
                str(r["start"]) if r["start"] == r["end"] else f"{r['start']}-{r['end']}"
                for r in ranges
            )
        else:
            ranges_text = "未定位到"
        pages_text = "、".join(str(p) for p in payload["pages"]) or "无"
        lines.extend(
            [
                f"### {topic}",
                "",
                f"- 建议页码：{ranges_text}",
                f"- 命中页：{pages_text}",
                "",
            ]
        )

    lines.extend(["## 命中明细", ""])
    for item in sorted(result["hits"], key=lambda x: (x["page"], -x["score"])):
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
    parser = argparse.ArgumentParser(description="Locate credit-research table pages in a PDF.")
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--out-dir", type=Path, default=Path("outputs"))
    parser.add_argument("--min-score", type=int, default=20, help="Fallback threshold for topics without their own threshold.")
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    result = locate(args.pdf, args.min_score)

    stem = args.pdf.stem
    json_path = args.out_dir / f"{stem}.page_locator.json"
    md_path = args.out_dir / f"{stem}.page_locator.md"

    json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    write_markdown(result, md_path)

    print(f"Wrote {json_path}")
    print(f"Wrote {md_path}")


if __name__ == "__main__":
    main()
