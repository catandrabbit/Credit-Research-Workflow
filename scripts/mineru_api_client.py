import argparse
import json
import os
import time
import zipfile
from pathlib import Path
from urllib.parse import urlparse

import requests


API_BASE = "https://mineru.net/api/v4"


def get_token() -> str:
    token = os.environ.get("MINERU_TOKEN", "").strip()
    if not token:
        raise SystemExit("Please set MINERU_TOKEN in the environment.")
    return token


def headers(token: str) -> dict[str, str]:
    return {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {token}",
    }


def check_response(res: requests.Response) -> dict:
    try:
        payload = res.json()
    except Exception as exc:
        raise RuntimeError(f"Non-JSON response: HTTP {res.status_code} {res.text[:500]}") from exc
    if res.status_code != 200 or payload.get("code") != 0:
        raise RuntimeError(f"MinerU API error: HTTP {res.status_code} {json.dumps(payload, ensure_ascii=False)}")
    return payload


def apply_upload_urls(
    files: list[Path],
    token: str,
    model_version: str,
    is_ocr: bool,
    enable_table: bool,
    enable_formula: bool,
    language: str,
) -> tuple[str, list[str]]:
    url = f"{API_BASE}/file-urls/batch"
    request_files = []
    for path in files:
        request_files.append(
            {
                "name": path.name,
                "data_id": path.stem,
                "is_ocr": is_ocr,
            }
        )
    payload = {
        "files": request_files,
        "model_version": model_version,
        "enable_table": enable_table,
        "enable_formula": enable_formula,
        "language": language,
    }
    res = requests.post(url, headers=headers(token), json=payload, timeout=60)
    data = check_response(res)["data"]
    return data["batch_id"], data["file_urls"]


def upload_files(files: list[Path], upload_urls: list[str]) -> None:
    if len(files) != len(upload_urls):
        raise RuntimeError(f"Upload URL count mismatch: {len(files)} files, {len(upload_urls)} urls")
    for path, upload_url in zip(files, upload_urls):
        with path.open("rb") as f:
            res = requests.put(upload_url, data=f, timeout=300)
        if res.status_code != 200:
            raise RuntimeError(f"Upload failed for {path}: HTTP {res.status_code} {res.text[:300]}")
        print(f"uploaded: {path.name}")


def query_batch(batch_id: str, token: str) -> dict:
    url = f"{API_BASE}/extract-results/batch/{batch_id}"
    res = requests.get(url, headers=headers(token), timeout=60)
    return check_response(res)["data"]


def wait_batch(batch_id: str, token: str, interval: int, timeout: int) -> dict:
    start = time.time()
    while True:
        data = query_batch(batch_id, token)
        results = data.get("extract_result", [])
        states = [item.get("state") for item in results]
        print(f"batch={batch_id} states={states}")
        if results and all(state in {"done", "failed"} for state in states):
            return data
        if time.time() - start > timeout:
            raise TimeoutError(f"Timed out waiting for batch {batch_id}")
        time.sleep(interval)


def safe_name(name: str) -> str:
    keep = []
    for char in name:
        if char in '<>:"/\\|?*':
            keep.append("_")
        else:
            keep.append(char)
    return "".join(keep).strip() or "mineru_result"


def download_zip(url: str, out_dir: Path, name_hint: str) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    parsed = urlparse(url)
    suffix = Path(parsed.path).suffix or ".zip"
    zip_path = out_dir / f"{safe_name(name_hint)}{suffix}"
    with requests.get(url, stream=True, timeout=300) as res:
        res.raise_for_status()
        with zip_path.open("wb") as f:
            for chunk in res.iter_content(chunk_size=1024 * 1024):
                if chunk:
                    f.write(chunk)
    return zip_path


def unzip_result(zip_path: Path, out_dir: Path) -> Path:
    target = out_dir / zip_path.stem
    target.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as zf:
        zf.extractall(target)
    return target


def collect_result_files(result_dir: Path) -> dict:
    files = list(result_dir.rglob("*"))
    markdown = [str(path) for path in files if path.name == "full.md" or path.suffix.lower() == ".md"]
    json_files = [str(path) for path in files if path.suffix.lower() == ".json"]
    return {
        "markdown": markdown,
        "json": json_files,
    }


def run(args: argparse.Namespace) -> None:
    token = get_token()
    files = [Path(item) for item in args.files]
    for path in files:
        if not path.exists():
            raise SystemExit(f"File not found: {path}")
    if len(files) > 50:
        raise SystemExit("MinerU batch upload supports at most 50 files per request.")

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    batch_id, upload_urls = apply_upload_urls(
        files=files,
        token=token,
        model_version=args.model_version,
        is_ocr=args.is_ocr,
        enable_table=not args.disable_table,
        enable_formula=not args.disable_formula,
        language=args.language,
    )
    print(f"batch_id={batch_id}")
    upload_files(files, upload_urls)

    data = wait_batch(batch_id, token, args.interval, args.timeout)
    manifest = {
        "batch_id": batch_id,
        "submitted_files": [str(path) for path in files],
        "batch_result": data,
        "downloads": [],
    }

    for item in data.get("extract_result", []):
        file_name = item.get("file_name") or item.get("data_id") or "result"
        if item.get("state") != "done":
            print(f"not done: {file_name} state={item.get('state')} err={item.get('err_msg')}")
            continue
        zip_url = item.get("full_zip_url")
        if not zip_url:
            print(f"no zip url: {file_name}")
            continue
        zip_path = download_zip(zip_url, out_dir / "zips", Path(file_name).stem)
        extracted_dir = unzip_result(zip_path, out_dir / "extracted")
        collected = collect_result_files(extracted_dir)
        manifest["downloads"].append(
            {
                "file_name": file_name,
                "zip_path": str(zip_path),
                "extracted_dir": str(extracted_dir),
                **collected,
            }
        )
        print(f"downloaded: {file_name} -> {extracted_dir}")

    manifest_path = out_dir / "mineru_api_manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"wrote {manifest_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Submit local PDFs to MinerU API and download markdown/json zip results.")
    parser.add_argument("files", nargs="+", help="Local files to parse.")
    parser.add_argument("--out-dir", default="outputs/mineru_api_results")
    parser.add_argument("--model-version", default="vlm", choices=["pipeline", "vlm", "MinerU-HTML"])
    parser.add_argument("--is-ocr", action="store_true", help="Enable OCR for scanned/image PDFs.")
    parser.add_argument("--disable-table", action="store_true")
    parser.add_argument("--disable-formula", action="store_true")
    parser.add_argument("--language", default="ch")
    parser.add_argument("--interval", type=int, default=20)
    parser.add_argument("--timeout", type=int, default=1800)
    args = parser.parse_args()
    run(args)


if __name__ == "__main__":
    main()
