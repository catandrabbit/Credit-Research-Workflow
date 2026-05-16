import argparse
import json
import os
import re
from pathlib import Path

import fitz
from rapidocr import RapidOCR
import onnxruntime as ort


TOPICS = {
    "货币资金": {
        "anchors": ["货币资金"],
        "signals": ["银行存款", "其他货币资金", "受限制的货币资金"],
    },
    "应收账款": {
        "anchors": ["应收账款"],
        "signals": ["按账龄披露", "坏账准备", "前五名", "单项计提"],
    },
    "预付款项": {
        "anchors": ["预付款项", "预付账款"],
        "signals": ["账龄", "前五名", "坏账准备"],
    },
    "其他应收款": {
        "anchors": ["其他应收款", "其他应收款项"],
        "signals": ["账龄", "坏账准备", "前五名", "款项性质"],
    },
    "存货": {
        "anchors": ["存货"],
        "signals": ["存货分类", "跌价准备", "账面余额", "账面价值"],
    },
    "长期应收款": {
        "anchors": ["长期应收款", "一年内到期的非流动资产"],
        "signals": ["坏账准备", "融资租赁", "分期收款"],
    },
    "有息债务": {
        "anchors": ["短期借款", "长期借款", "应付债券", "一年内到期的非流动负债", "长期应付款"],
        "signals": ["质押借款", "抵押借款", "保证借款", "信用借款", "融资租赁"],
    },
    "受限资产": {
        "anchors": ["所有权或使用权受到限制", "受限资产", "受限制"],
        "signals": ["抵押", "质押", "冻结", "保证金"],
    },
    "担保及或有事项": {
        "anchors": ["或有事项", "担保事项", "对外担保", "未决诉讼"],
        "signals": ["担保", "诉讼", "仲裁"],
    },
    "关联交易": {
        "anchors": ["关联方", "关联交易", "关联方关系及其交易"],
        "signals": ["关联担保", "关联方应收应付款项", "购销商品", "提供劳务"],
    },
    "营业收入": {
        "anchors": ["营业收入", "营业成本"],
        "signals": ["主营业务", "其他业务", "收入", "成本"],
    },
}

TOPIC_WINDOWS = {
    "货币资金": (66, 67),
    "应收账款": (68, 72),
    "预付款项": (73, 73),
    "其他应收款": (74, 75),
    "存货": (76, 77),
    "长期应收款": (77, 78),
    "有息债务": (89, 96),
    "受限资产": (106, 107),
    "担保及或有事项": (124, 126),
    "关联交易": (115, 124),
    "营业收入": (99, 99),
}

HEADING_TERMS = [
    "货币资金",
    "应收账款",
    "预付款项",
    "预付账款",
    "其他应收款",
    "存货",
    "长期应收款",
    "短期借款",
    "长期借款",
    "应付债券",
    "一年内到期的非流动负债",
    "长期应付款",
    "所有权或使用权受到限制",
    "受限资产",
    "或有事项",
    "关联方",
    "关联交易",
    "营业收入",
    "营业成本",
]

CONTINUATION_TERMS = ["续", "期末余额", "期初余额", "本期发生额", "上期发生额", "合计", "账面价值", "坏账准备"]

EXCLUDE_SECTION_TERMS = [
    "资产负债表",
    "利润表",
    "现金流量表",
    "所有者权益变动表",
    "报告期内重要事项",
    "第三章",
    "第四章 财务报告",
    "详见附件",
    "重要会计政策",
    "会计政策及会计估计",
    "会计估计所采用的关键假设",
]

NOTE_TITLE_PREFIX_RE = re.compile(r"(^|[\s　])([一二三四五六七八九十百]+[、.．]|[（(][一二三四五六七八九十百0-9]+[）)]|\d{1,3}[、.．])")

TOPIC_TITLE_HINTS = {
    "货币资金": ["货币资金"],
    "应收账款": ["应收账款"],
    "预付款项": ["预付款项", "预付账款"],
    "其他应收款": ["其他应收款"],
    "存货": ["存货"],
    "长期应收款": ["长期应收款"],
    "有息债务": ["短期借款", "长期借款", "应付债券", "一年内到期的非流动负债", "长期应付款"],
    "受限资产": ["所有权和使用权受到限制", "所有权或使用权受到限制", "受限资产", "受限制的资产"],
    "担保及或有事项": ["或有事项", "担保事项", "对外担保", "未决诉讼"],
    "关联交易": ["关联方", "关联交易", "关联方关系及其交易"],
    "营业收入": ["营业收入", "营业收入、营业成本", "营业收入和营业成本"],
}


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def is_excluded_financial_section(text: str) -> bool:
    head = normalize_text(text[:500])
    if "附注" in head and not any(term in head for term in ["资产负债表", "利润表", "现金流量表"]):
        return False
    return any(term in head for term in EXCLUDE_SECTION_TERMS)


def looks_like_note_topic_heading(topic: str, text: str) -> bool:
    head = normalize_text(text[:260])
    if is_excluded_financial_section(head):
        return False
    hints = TOPIC_TITLE_HINTS.get(topic, [])
    if not any(hint in head for hint in hints):
        return False
    return bool(NOTE_TITLE_PREFIX_RE.search(head))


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


def ranges_to_text(ranges: list[dict[str, int]]) -> str:
    return "、".join(
        str(item["start"]) if item["start"] == item["end"] else f"{item['start']}-{item['end']}"
        for item in ranges
    ) or "未定位到"


def ocr_page(
    doc: fitz.Document,
    page_no: int,
    ocr: RapidOCR,
    image_dir: Path,
    zoom: float,
    clip: fitz.Rect | None = None,
    suffix: str = "",
) -> str:
    image_dir.mkdir(parents=True, exist_ok=True)
    image_path = image_dir / f"page_{page_no:04d}{suffix}.png"
    if not image_path.exists():
        pix = doc[page_no - 1].get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False, clip=clip)
        pix.save(image_path)
    result = ocr(str(image_path))
    return normalize_text(" ".join(result.txts or ()))


def page_clip(page: fitz.Page, top_ratio: float) -> fitz.Rect:
    rect = page.rect
    return fitz.Rect(rect.x0, rect.y0, rect.x1, rect.y0 + rect.height * top_ratio)


def has_heading_signal(text: str) -> bool:
    return any(term in text for term in HEADING_TERMS)


def add_nvidia_dll_directories() -> None:
    nvidia_root = Path(ort.__file__).parent.parent / "nvidia"
    if not nvidia_root.exists() or not hasattr(os, "add_dll_directory"):
        return
    path_entries = []
    for bin_dir in nvidia_root.glob("*/*"):
        if bin_dir.name == "bin":
            os.add_dll_directory(str(bin_dir))
            path_entries.append(str(bin_dir))
    if path_entries:
        os.environ["PATH"] = os.pathsep.join(path_entries + [os.environ.get("PATH", "")])


def choose_ocr_device(device: str) -> str:
    if device != "auto":
        return device
    providers = ort.get_available_providers()
    if "CUDAExecutionProvider" in providers:
        return "cuda"
    if "DmlExecutionProvider" in providers:
        return "dml"
    return "cpu"


def create_ocr(device: str) -> tuple[RapidOCR, str]:
    device = choose_ocr_device(device)
    providers = ort.get_available_providers()
    params = {"Global.log_level": "warning"}
    if device == "cuda":
        if "CUDAExecutionProvider" not in providers:
            print("CUDAExecutionProvider is not available; falling back to CPU OCR.")
            device = "cpu"
        else:
            try:
                add_nvidia_dll_directories()
                if hasattr(ort, "preload_dlls"):
                    ort.preload_dlls(cuda=True, cudnn=True, msvc=True, directory="")
                params["EngineConfig.onnxruntime.use_cuda"] = True
            except Exception as exc:
                print(f"CUDA runtime is not ready ({exc}); falling back to CPU OCR.")
                device = "cpu"
                params = {"Global.log_level": "warning"}
    if device == "cuda":
        params["EngineConfig.onnxruntime.use_cuda"] = True
    elif device == "dml":
        if "DmlExecutionProvider" not in providers:
            print("DmlExecutionProvider is not available; falling back to CPU OCR.")
            device = "cpu"
        else:
            params["EngineConfig.onnxruntime.use_dml"] = True
    elif device != "cpu":
        raise SystemExit(f"Unsupported OCR device: {device}")
    print(f"OCR device: {device}")
    return RapidOCR(params=params), device


def build_page_texts(
    pdf_path: Path,
    cache_path: Path,
    image_dir: Path,
    start_page: int,
    end_page: int,
    zoom: float,
    fast_heading: bool = False,
    heading_top_ratio: float = 0.55,
    heading_fallback_wide: bool = False,
    ocr_device: str = "cpu",
) -> dict[int, str]:
    if cache_path.exists():
        data = json.loads(cache_path.read_text(encoding="utf-8"))
        return {int(page): text for page, text in data["pages"].items()}

    doc = fitz.open(pdf_path)
    ocr, resolved_ocr_device = create_ocr(ocr_device)
    pages = {}
    for page_no in range(start_page, min(end_page, doc.page_count) + 1):
        text = normalize_text(doc[page_no - 1].get_text("text"))
        if len(text) < 30:
            if fast_heading:
                page = doc[page_no - 1]
                text = ocr_page(
                    doc,
                    page_no,
                    ocr,
                    image_dir,
                    zoom,
                    clip=page_clip(page, heading_top_ratio),
                    suffix=f"_head{int(heading_top_ratio * 100)}",
                )
                if heading_fallback_wide and not has_heading_signal(text):
                    wider_text = ocr_page(doc, page_no, ocr, image_dir, zoom, clip=page_clip(page, 0.85), suffix="_head85")
                    text = normalize_text(f"{text} {wider_text}")
            else:
                text = ocr_page(doc, page_no, ocr, image_dir, zoom)
        pages[page_no] = text
        print(f"OCR/index page {page_no}/{doc.page_count} [{resolved_ocr_device}]: {len(text)} chars")
        if fast_heading and page_no % 10 == 0:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(
                json.dumps({"source": str(pdf_path), "pages": pages}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
    doc.close()

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(
        json.dumps({"source": str(pdf_path), "pages": pages}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return pages


def score_topic(text: str, anchors: list[str], signals: list[str]) -> tuple[int, list[str]]:
    found = []
    score = 0
    anchor_count = 0
    for keyword in anchors:
        count = text.count(keyword)
        if count:
            found.append(keyword)
            anchor_count += count
            score += count * 5
    if anchor_count == 0:
        return 0, []
    for keyword in signals:
        count = text.count(keyword)
        if count:
            found.append(keyword)
            score += count * 2
    for term in ["期末余额", "期初余额", "本期发生额", "上期发生额", "合计", "账面价值"]:
        if term in text:
            score += 1
    return score, found


def in_topic_window(topic: str, page_no: int, use_topic_windows: bool) -> bool:
    if not use_topic_windows:
        return True
    start, end = TOPIC_WINDOWS.get(topic, (1, 10**9))
    return start <= page_no <= end


def locate_topics(page_texts: dict[int, str], min_score: int, use_topic_windows: bool) -> dict:
    hits = []
    for page_no, text in page_texts.items():
        topic_hits = {}
        best_score = 0
        for topic, spec in TOPICS.items():
            if not in_topic_window(topic, page_no, use_topic_windows):
                continue
            score, found = score_topic(text, spec["anchors"], spec["signals"])
            if score >= min_score:
                topic_hits[topic] = {"score": score, "keywords": found}
                best_score = max(best_score, score)
        if topic_hits:
            hits.append(
                {
                    "page": page_no,
                    "score": best_score,
                    "topics": topic_hits,
                    "preview": text[:220],
                }
            )

    page_items = {item["page"]: item for item in hits}
    max_page = max(page_texts) if page_texts else 0
    for item in list(hits):
        for step in (1, 2):
            page_no = item["page"] + step
            if page_no > max_page:
                continue
            text = page_texts.get(page_no, "")
            if not any(term in text[:800] for term in CONTINUATION_TERMS):
                continue
            for topic, detail in item["topics"].items():
                if not in_topic_window(topic, page_no, use_topic_windows):
                    continue
                if detail.get("keywords") == ["续页"]:
                    continue
                next_item = page_items.get(page_no)
                if next_item is None:
                    next_item = {"page": page_no, "score": item["score"] - step, "topics": {}, "preview": text[:220]}
                    hits.append(next_item)
                    page_items[page_no] = next_item
                next_item["topics"].setdefault(topic, {"score": item["score"] - step, "keywords": ["续页"]})

    topic_pages = {}
    for topic in TOPICS:
        pages = sorted({item["page"] for item in hits if topic in item["topics"]})
        topic_pages[topic] = {"pages": pages, "ranges": merge_pages(pages)}
    return {"topic_pages": topic_pages, "hits": sorted(hits, key=lambda item: item["page"])}


NOTE_ITEM_SECTION_MARKERS = [
    "合并财务报表项目注释",
    "财务报表主要项目注释",
    "公司财务报表主要项目注释",
]


def find_note_item_start(page_texts: dict[int, str]) -> int | None:
    for page_no in sorted(page_texts):
        text = page_texts[page_no]
        if any(marker in text for marker in NOTE_ITEM_SECTION_MARKERS):
            return page_no
    return None


def locate_topics_from_heading_index(
    page_texts: dict[int, str],
    max_extend: int,
    min_score: int,
    strict_headings: bool = True,
) -> dict:
    """Locate modules from a cheap heading OCR index.

    Heading OCR is intentionally sparse. When a topic title is seen, we keep
    adding following pages until another topic starts or max_extend is reached.
    This favors recall while keeping OCR cost low.
    """
    topic_pages = {topic: set() for topic in TOPICS}
    hits = []
    active_topics: list[str] = []
    active_start = 0
    note_item_start = find_note_item_start(page_texts)

    for page_no in sorted(page_texts):
        if note_item_start and page_no < note_item_start:
            continue
        text = page_texts[page_no]
        if strict_headings and is_excluded_financial_section(text):
            active_topics = []
            continue
        matched = []
        for topic, spec in TOPICS.items():
            score, found = score_topic(text, spec["anchors"], spec["signals"])
            if found and score >= min_score:
                if strict_headings and not looks_like_note_topic_heading(topic, text):
                    continue
                matched.append((topic, score, found))

        if matched:
            active_topics = [topic for topic, _, _ in matched]
            active_start = page_no
            topic_hits = {}
            best_score = 0
            for topic, score, found in matched:
                topic_pages[topic].add(page_no)
                topic_hits[topic] = {"score": score, "keywords": found}
                best_score = max(best_score, score)
            hits.append({"page": page_no, "score": best_score, "topics": topic_hits, "preview": text[:220]})
            continue

        if active_topics and page_no - active_start <= max_extend:
            for topic in active_topics:
                topic_pages[topic].add(page_no)
            hits.append(
                {
                    "page": page_no,
                    "score": 1,
                    "topics": {topic: {"score": 1, "keywords": ["标题后续页"]} for topic in active_topics},
                    "preview": text[:220],
                }
            )
        elif active_topics and page_no - active_start > max_extend:
            active_topics = []

    return {
        "topic_pages": {
            topic: {"pages": sorted(pages), "ranges": merge_pages(sorted(pages))}
            for topic, pages in topic_pages.items()
        },
        "hits": sorted(hits, key=lambda item: item["page"]),
    }


def write_markdown(result: dict, md_path: Path) -> None:
    lines = [
        "# 扫描型财报附注页码定位结果",
        "",
        f"- 文件：`{Path(result['source']).name}`",
        f"- OCR/索引页码：{result['start_page']}-{result['end_page']}",
        "",
        "## 建议送 MinerU 的页码范围",
        "",
    ]
    for topic, payload in result["topic_pages"].items():
        pages_text = "、".join(str(page) for page in payload["pages"]) or "无"
        lines.extend([f"### {topic}", "", f"- 建议页码：{ranges_to_text(payload['ranges'])}", f"- 命中页：{pages_text}", ""])
    lines.extend(["## 命中明细", ""])
    for item in result["hits"]:
        topics = "；".join(f"{topic}: {','.join(detail['keywords'])}" for topic, detail in item["topics"].items())
        lines.extend([f"### 第 {item['page']} 页", "", f"- 分数：{item['score']}", f"- 命中：{topics}", f"- 预览：{item['preview']}", ""])
    md_path.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Locate financial note pages in scanned/image PDFs via RapidOCR.")
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--out-dir", type=Path, default=Path("outputs"))
    parser.add_argument("--start-page", type=int, default=19)
    parser.add_argument("--end-page", type=int, default=9999)
    parser.add_argument("--zoom", type=float, default=1.0)
    parser.add_argument("--min-score", type=int, default=7)
    parser.add_argument("--fast-heading", action="store_true", help="OCR only heading/top page regions first and infer module ranges.")
    parser.add_argument("--heading-top-ratio", type=float, default=0.55, help="Top page ratio to OCR in fast-heading mode.")
    parser.add_argument("--heading-fallback-wide", action="store_true", help="If no title signal is found, OCR a wider top 85%% region. Slower.")
    parser.add_argument("--heading-max-extend", type=int, default=5, help="Max pages to include after a detected heading in fast-heading mode.")
    parser.add_argument("--loose-heading-match", action="store_true", help="Allow keyword hits outside note-style headings. Higher recall, more noise.")
    parser.add_argument("--ocr-device", choices=["auto", "cpu", "cuda", "dml"], default="auto", help="OCR inference device. auto tries CUDA, then DirectML, then CPU.")
    parser.add_argument("--use-sample-windows", action="store_true", help="Use the hard-coded page windows from the current sample. Usually off for new reports.")
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    stem = args.pdf.stem
    cache_kind = "heading_ocr_page_index" if args.fast_heading else "ocr_page_index"
    cache_path = args.out_dir / f"{stem}.{cache_kind}.json"
    image_dir = args.out_dir / f"{stem}.ocr_images"

    doc = fitz.open(args.pdf)
    end_page = min(args.end_page, doc.page_count)
    doc.close()

    page_texts = build_page_texts(
        args.pdf,
        cache_path,
        image_dir,
        args.start_page,
        end_page,
        args.zoom,
        args.fast_heading,
        args.heading_top_ratio,
        args.heading_fallback_wide,
        args.ocr_device,
    )
    if args.fast_heading:
        located = locate_topics_from_heading_index(
            page_texts,
            args.heading_max_extend,
            args.min_score,
            strict_headings=not args.loose_heading_match,
        )
    else:
        located = locate_topics(page_texts, args.min_score, args.use_sample_windows)
    result = {
        "source": str(args.pdf),
        "start_page": args.start_page,
        "end_page": end_page,
        "min_score": args.min_score,
        "fast_heading": args.fast_heading,
        "heading_top_ratio": args.heading_top_ratio,
        "heading_fallback_wide": args.heading_fallback_wide,
        "loose_heading_match": args.loose_heading_match,
        "ocr_device": args.ocr_device,
        "heading_max_extend": args.heading_max_extend,
        "use_sample_windows": args.use_sample_windows,
        **located,
    }

    json_path = args.out_dir / f"{stem}.scanned_financial_notes_locator.json"
    md_path = args.out_dir / f"{stem}.scanned_financial_notes_locator.md"
    json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    write_markdown(result, md_path)
    print(f"Wrote {json_path}")
    print(f"Wrote {md_path}")


if __name__ == "__main__":
    main()
