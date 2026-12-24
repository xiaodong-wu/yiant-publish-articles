"""Identifiers of the only workbook, tab and production host handled by this skill."""

import hashlib
import json
from pathlib import Path


SPREADSHEET_ID = "1RELa30ZWg4jlcGVsNCZakfh3fwugM5hWrBEnCszvgR4"
SHEET_ID = 0
SITE_HOST = "www.yianttech.com"
HEADERS = ("核心关键字", "目标国家", "目标客户", "相关产品链接",
           "发布密钥", "发布状态", "发布时间", "新发布文章链接")


def upload_record(args, alt_texts):
    """Bind a successful validation to the exact ordered upload files, including captions."""
    refs = json.loads(args.image_reference_file.read_text(encoding="utf-8"))
    images = [args.image_reference_file.parent / item["output_file"]
              for item in [refs["thumbnail"], *refs["body"]]]
    files = [args.title_file, args.seo_title_file, args.remark_file, args.seo_desc_file,
             args.content_file, *images]
    return {
        "site_host": args.site_host, "seed": args.title_mode_seed,
        "target_country": args.target_country, "target_customer": args.target_customer,
        "files": [{"path": str(p.resolve()), "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
                  for p in files],
        "alt_texts": alt_texts,
    }


def discovery_summary(path):
    """Keep large catalogues local. Only these three fields need to cross the tool boundary."""
    data = json.loads(path.read_text(encoding="utf-8"))
    return {k: data[k] for k in ("run_id", "site_host", "seed_urls")}


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--discovery", type=Path)
    args = parser.parse_args()
    if args.discovery:
        print(json.dumps(discovery_summary(args.discovery)))
    else:
        print(json.dumps(dict(id=SPREADSHEET_ID, gid=SHEET_ID, host=SITE_HOST, headers=HEADERS)))
