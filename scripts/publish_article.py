#!/usr/bin/env python3
"""Validate and publish one article through the WUZHICMS multipart API."""

from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import re
import runpy
import sys
import warnings
from pathlib import Path
from urllib.parse import urlsplit

warnings.filterwarnings("ignore", message=r"urllib3 v2 only supports OpenSSL.*")

import requests
from PIL import Image


# Load the sibling by path, including when invoked through importlib.
article_structure_error = runpy.run_path(
    str(Path(__file__).with_name("article_structure.py"))
)["article_structure_error"]

SITE_HOST = runpy.run_path(str(Path(__file__).with_name("yiant_config.py")))["SITE_HOST"]
PLACEHOLDER = "[IMAGE_BASE64]"
PUBLISH_PATH = "/index.php"
PUBLISH_QUERY = "m=autocreate&f=index&v=autocreate"
LOCAL_TEST_HOSTS = {"127.0.0.1", "localhost"}


def read_text(path: Path) -> str:
    if not path.is_file():
        raise FileNotFoundError(path)
    return path.read_text(encoding="utf-8").strip()


def validate_webp(path: Path) -> dict[str, object]:
    if not path.is_file():
        raise FileNotFoundError(path)
    if path.suffix.lower() != ".webp":
        raise ValueError(f"{path.name} must use the .webp extension")
    with Image.open(path) as image:
        image.verify()
    with Image.open(path) as image:
        if image.format != "WEBP":
            raise ValueError(f"{path.name} must contain WebP data")
        width, height = image.size
    return {
        "path": str(path.resolve()),
        "bytes": path.stat().st_size,
        "width": width,
        "height": height,
    }


def validate_site_host(site_host: str) -> str:
    """Accept only a bare Sheet tab host, without URL components or a port."""
    host = site_host.lower()
    labels = host.split(".")
    if not site_host.isascii() or len(host) > 253 or not all(
        re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
        for label in labels
    ):
        raise ValueError("Site host must be the bare domain from the selected Sheet tab")
    if host not in LOCAL_TEST_HOSTS and host != SITE_HOST:
        raise ValueError("Only the configured Yiant host is permitted")
    return host


def build_endpoint(site_host: str) -> str:
    return f"https://{validate_site_host(site_host)}{PUBLISH_PATH}?{PUBLISH_QUERY}"


def validate_endpoint(
    endpoint: str, allow_http_localhost: bool, site_host: str
) -> str:
    """Fail closed on a wrong route or host; return the canonical validated URL."""
    expected_host = validate_site_host(site_host)
    if any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in endpoint):
        raise ValueError("Endpoint must not contain whitespace or control characters")
    if "\\" in endpoint:
        raise ValueError("Endpoint must not contain backslashes")
    parsed = urlsplit(endpoint)
    host = (parsed.hostname or "").lower()
    if parsed.username is not None or parsed.password is not None or "#" in endpoint:
        raise ValueError("Endpoint must not contain credentials or a fragment")
    if host != expected_host:
        raise ValueError("Endpoint host must exactly match --site-host from the selected Sheet tab")
    local_http = (
        allow_http_localhost and parsed.scheme == "http" and host in LOCAL_TEST_HOSTS
    )
    if parsed.scheme != "https" and not local_http:
        raise ValueError("Endpoint must use HTTPS; HTTP is allowed only for explicit localhost tests")
    if not re.fullmatch(r"[A-Za-z0-9.-]+(?::[0-9]+)?", parsed.netloc):
        raise ValueError("Endpoint authority must contain only the host and an optional numeric port")
    port = parsed.port
    if local_http:
        if port is not None and port < 1:
            raise ValueError("Local test endpoint port must be between 1 and 65535")
    elif port not in {None, 443}:
        raise ValueError("Production endpoint must use the standard HTTPS port 443")
    if parsed.path != PUBLISH_PATH:
        raise ValueError(f"Publishing endpoint path must be exactly {PUBLISH_PATH}")
    # Compare raw tokens, not a dict: duplicates, encoded aliases and extra keys
    # must not be collapsed or decoded into an apparently valid route.
    if sorted(parsed.query.split("&")) != sorted(PUBLISH_QUERY.split("&")):
        raise ValueError(
            f"Publishing route must contain exactly {PUBLISH_QUERY}, each parameter once"
        )
    authority = expected_host
    if local_http and port is not None:
        authority += f":{port}"
    return f"{parsed.scheme}://{authority}{PUBLISH_PATH}?{PUBLISH_QUERY}"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--site-host", required=True,
        help="Exact bare domain from the selected Sheet tab",
    )
    parser.add_argument(
        "--endpoint",
        help="Optional URL assertion; defaults to the fixed route for --site-host",
    )
    parser.add_argument("--validated-dir", type=Path,
                        help="Use validation.json and the checked files in this row directory")
    parser.add_argument("--sheet-key", action="store_true",
                        help="Use the hidden TTY prompt, ignoring environment credentials")
    parser.add_argument("--title-file", type=Path)
    parser.add_argument("--seo-title-file", type=Path)
    parser.add_argument("--remark-file", type=Path)
    parser.add_argument("--seo-desc-file", type=Path)
    parser.add_argument("--content-file", type=Path)
    parser.add_argument("--thumb", type=Path)
    parser.add_argument("--content-image", type=Path, action="append", default=[])
    parser.add_argument("--content-image-alt", action="append", default=[])
    parser.add_argument(
        "--api-key-env",
        default="YIANT_ARTICLE_WEBKEY",
        help="Read the publishing key from this environment variable; otherwise prompt securely",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--dry-run", action="store_true",
        help="Validate local route and payload only; no HTTP request",
    )
    mode.add_argument(
        "--check-endpoint", action="store_true",
        help="Validate and print the route only; no files, key, or HTTP request",
    )
    mode.add_argument("--probe", action="store_true",
                      help="Credential-free GET to the configured production endpoint, expect JSON HTTP 405")
    parser.add_argument("--allow-http-localhost", action="store_true")
    args = parser.parse_args()
    if not (args.check_endpoint or args.probe or args.validated_dir):
        required_files = (
            "title_file", "seo_title_file", "remark_file", "seo_desc_file", "content_file", "thumb",
        )
        missing = [
            "--" + name.replace("_", "-")
            for name in required_files if getattr(args, name) is None
        ]
        if missing:
            parser.error("the following arguments are required: " + ", ".join(missing))
    return args


def load_validated_files(args: argparse.Namespace) -> None:
    root = args.validated_dir.resolve()
    report = json.loads(read_text(root / "validation.json"))
    upload = report.get("upload", {})
    n = report.get("metrics", {}).get("content_images")
    if (report.get("valid") is not True or report.get("errors") != []
            or upload.get("site_host") != SITE_HOST or n not in (4, 5)
            or len(upload.get("files", [])) != 6 + n):
        raise ValueError("Expected a clean Yiant validation report and complete upload plan")
    paths = []
    for entry in upload["files"]:
        path = Path(entry["path"]).resolve()
        if root not in path.parents or hashlib.sha256(path.read_bytes()).hexdigest() != entry["sha256"]:
            raise ValueError("Upload file changed or is outside the validated row directory")
        paths.append(path)
    (args.title_file, args.seo_title_file, args.remark_file, args.seo_desc_file,
     args.content_file, args.thumb, *args.content_image) = paths
    args.content_image_alt = upload["alt_texts"]
    args.image_hashes = [entry["sha256"] for entry in upload["files"][5:]]


class RejectedUpload(RuntimeError):
    """The server explicitly rejected the request before article creation."""


def parse_receipt(response, key, count, local=False):
    # Neither a CMS error page nor free-form JSON fields are safe to log.
    if 300 <= response.status_code < 400:
        raise RuntimeError("Publishing endpoint redirect not followed. Inspect before any retry")
    if response.status_code in {401, 403, 405, 422}:
        raise RejectedUpload(f"Submission rejected (HTTP {response.status_code})")
    if response.status_code != 200:
        raise RuntimeError(f"Publishing API returned HTTP {response.status_code}. Check before any retry")
    try:
        payload = response.json()
    except ValueError:
        raise RuntimeError("Non-JSON publish response. Inspect before any retry") from None
    if not isinstance(payload, dict) or type(payload.get("code")) is not int or payload["code"] != 0:
        raise RuntimeError("Publishing API did not confirm success. Inspect before any retry")
    data = payload.get("data")
    if not isinstance(data, dict):
        raise RuntimeError("API reported success without a receipt. Do not repost")
    article_url = data.get("article_url") or data.get("url")
    if not isinstance(article_url, str) or not article_url:
        raise RuntimeError("API reported success without an article URL. Do not repost")
    verifier = runpy.run_path(str(Path(__file__).with_name("verify_article.py")))
    if not local:
        try:
            verifier["check_url"](article_url)
            verifier["origin"](article_url, False)
        except ValueError:
            raise RuntimeError("API reported success with an invalid article URL. Do not repost") from None
    if key in article_url:
        raise RuntimeError("Unsafe article URL in success receipt. Do not repost")
    receipt = {"article_url": article_url}
    if re.fullmatch(r"[0-9]+", str(data.get("id", ""))):
        receipt["article_id"] = data["id"]
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}", str(data.get("created_at", ""))):
        receipt["created_at"] = data["created_at"]
    try:
        thumb = data.get("thumb_path") or data.get("thumb_url")
        if not isinstance(data.get("content_images"), list):
            raise ValueError
        paths = [(i.get("path") or i.get("url")) if isinstance(i, dict) else i
                 for i in data["content_images"]]
        if any(not isinstance(v, str) or key in v for v in [thumb, *paths]):
            raise ValueError
        verifier["validate_targets"](article_url, article_url, thumb, paths, count, local)
        receipt.update(thumb_path=thumb, content_images=[{"path": path} for path in paths])
    except (KeyError, TypeError, ValueError):
        # Retain a confirmed article URL even if the image receipt cannot be verified.
        receipt["manual_review"] = "Incomplete or invalid image receipt. Do not repost"
    if key in json.dumps(receipt):
        raise RuntimeError("Unsafe data in success receipt. Do not repost")
    return receipt


def main() -> int:
    args = parse_args()
    endpoint = validate_endpoint(
        args.endpoint if args.endpoint is not None else build_endpoint(args.site_host),
        args.allow_http_localhost,
        args.site_host,
    )
    if args.probe:
        if args.site_host.lower() != SITE_HOST:
            raise ValueError("Preflight requires the configured production site")
        with requests.Session() as session:
            session.trust_env = False
            response = session.get(endpoint, allow_redirects=False, timeout=(10, 20))
        ok = response.status_code == 405 and "application/json" in response.headers.get("Content-Type", "").lower()
        print(json.dumps(dict(valid=ok, endpoint=endpoint, method="GET", http_status=response.status_code)))
        return 0 if ok else 1
    if args.check_endpoint:
        print(json.dumps({
            "valid": True,
            "site_host": validate_site_host(args.site_host),
            "endpoint": endpoint,
            "validation_scope": "local-route-only",
            "network_request_sent": False,
        }, ensure_ascii=False, indent=2))
        return 0
    local = args.site_host.lower() in LOCAL_TEST_HOSTS
    if local and not args.allow_http_localhost:
        raise ValueError("Loopback requires explicit --allow-http-localhost")
    if args.sheet_key and local:
        raise ValueError("Sheet credentials cannot be sent to a test server")
    if args.validated_dir:
        load_validated_files(args)
    elif not local and not args.dry_run:
        raise ValueError("Live Yiant upload requires --validated-dir after validation")
    title = read_text(args.title_file)
    seo_title = read_text(args.seo_title_file)
    remark = read_text(args.remark_file)
    seo_desc = read_text(args.seo_desc_file)
    content = read_text(args.content_file)
    if title != seo_title:
        raise ValueError("seo_title1 must equal title")
    if remark != seo_desc:
        raise ValueError("remark must equal seo_desc")
    if len(args.content_image) not in (4, 5):
        raise ValueError("Provide 4 or 5 --content-image files")
    if len(args.content_image_alt) != len(args.content_image):
        raise ValueError("Provide one --content-image-alt value per body image")
    if (any(not isinstance(alt, str) or not alt.strip() for alt in args.content_image_alt)
            or len({alt.strip().casefold() for alt in args.content_image_alt}) != len(args.content_image)):
        raise ValueError("Each image requires a distinct non-empty alt text")
    if content.count(PLACEHOLDER) != len(args.content_image):
        raise ValueError("Placeholder count must match the body-image count")

    structure_error = article_structure_error(content)
    if structure_error:
        raise ValueError(structure_error)

    image_metrics = {
        "thumb": validate_webp(args.thumb),
        "content": [validate_webp(path) for path in args.content_image],
    }
    result: dict[str, object] = {
        "dry_run": args.dry_run,
        "endpoint": endpoint,
        "route_validation": "passed",
        "fields": {
            "title_characters": len(title),
            "seo_title_characters": len(seo_title),
            "remark_characters": len(remark),
            "seo_desc_characters": len(seo_desc),
            "placeholders": content.count(PLACEHOLDER),
        },
        "images": image_metrics,
    }
    if args.dry_run:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    if args.validated_dir:
        marker = args.validated_dir / "post-started"
        if marker.exists() or (args.validated_dir / "api-result.json").exists():
            raise RuntimeError("Submission already recorded. Inspect before any retry")
    if local and args.api_key_env == "YIANT_ARTICLE_WEBKEY":
        raise ValueError("Use a dedicated test credential variable for localhost")
    api_key = "" if args.sheet_key else os.environ.get(args.api_key_env, "").strip()
    if not api_key:
        if not sys.stdin.isatty():
            raise RuntimeError("A private terminal is required for the publishing key")
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            api_key = getpass.getpass("Publishing key: ").strip()
    if not re.fullmatch(r"[!-~]+", api_key):
        raise RuntimeError("Publishing key is missing or invalid")

    headers = {"Authorization": f"Bearer {api_key}"}
    data: list[tuple[str, str]] = [
        ("title", title),
        ("seo_title1", seo_title),
        ("remark", remark),
        ("seo_desc", seo_desc),
        ("content", content),
    ]
    data.extend(("content_img_alt[]", alt) for alt in args.content_image_alt)

    # Pin the bytes actually passed to requests, even if a file changed at the prompt.
    files = []
    for index, path in enumerate([args.thumb, *args.content_image]):
        image = path.read_bytes()
        if args.validated_dir and hashlib.sha256(image).hexdigest() != args.image_hashes[index]:
            raise ValueError("Upload image changed after validation")
        field = "thumb" if index == 0 else "content_img[]"
        files.append((field, (path.name, image, "image/webp")))
    with requests.Session() as session:
        session.trust_env = False
        if args.validated_dir:
            marker.touch(exist_ok=False)
        try:
            response = session.post(
                endpoint,
                headers=headers,
                data=data,
                files=files,
                timeout=(15, 120),
                allow_redirects=False,
            )
        except requests.RequestException:
            raise RuntimeError(
                "Publish request outcome is unknown; inspect the site before any retry"
            ) from None

    result.update(parse_receipt(response, api_key, len(args.content_image), local))
    if args.validated_dir:
        with (args.validated_dir / "api-result.json").open("x", encoding="utf-8") as out:
            json.dump(result, out, ensure_ascii=False, indent=2)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except RejectedUpload as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(3)
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(1)
