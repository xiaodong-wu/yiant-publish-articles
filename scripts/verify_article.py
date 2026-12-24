#!/usr/bin/env python3
"""Verify a published article immediately and once more after a delay."""

from __future__ import annotations

import argparse
import json
import re
import runpy
import sys
import time
import warnings
from pathlib import Path
from urllib.parse import urljoin, urlsplit

warnings.filterwarnings("ignore", message=r"urllib3 v2 only supports OpenSSL.*")

import requests


# Load the sibling by path, including when invoked through importlib.
_structure = runpy.run_path(str(Path(__file__).with_name("article_structure.py")))
ArticleScopeParser = _structure["ArticleScopeParser"]
article_structure_error = _structure["article_structure_error"]
SITE_HOST = runpy.run_path(str(Path(__file__).with_name("yiant_config.py")))["SITE_HOST"]

SPACE_RE = re.compile(r"\s+")
REQUEST_TIMEOUT = (15, 45)


class TextExtractor(ArticleScopeParser):
    NON_VISIBLE = {"script", "style", "title", "template", "noscript"}

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.skipped = 0
        self.images: list[str] = []
        self.article_images: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in self.NON_VISIBLE:
            self.skipped += 1
        if self.skipped:
            return
        super().handle_starttag(tag, attrs)
        if tag == "img":
            for name, value in attrs:
                if value and name in {"src", "data-src", "data-original", "data-lazy-src"}:
                    self.images.append(value)
                    if self._article_depth:
                        self.article_images.append(value)

    def handle_endtag(self, tag):
        if not self.skipped:
            super().handle_endtag(tag)
        if tag in self.NON_VISIBLE and self.skipped:
            self.skipped -= 1

    def handle_data(self, data: str) -> None:
        if not self.skipped:
            self.parts.append(data)


def read_text(path: Path) -> str:
    if not path.is_file():
        raise FileNotFoundError(path)
    return path.read_text(encoding="utf-8").strip()


def normalize_space(value: str) -> str:
    return SPACE_RE.sub(" ", value).strip()


def read_theme_colors(path: Path) -> dict[str, str]:
    value = json.loads(read_text(path))
    colors = value.get("colors") if isinstance(value, dict) else None
    if not isinstance(colors, dict) or not colors:
        raise ValueError("Theme colors file must contain a non-empty colors object")
    normalized: dict[str, str] = {}
    for variable, color in colors.items():
        variable_text = normalize_space(str(variable))
        color_text = normalize_space(str(color))
        if not re.fullmatch(r"--article-[a-z0-9-]+", variable_text):
            raise ValueError(f"Invalid article theme variable: {variable_text}")
        if not re.fullmatch(r"#[0-9A-Fa-f]{6}", color_text):
            raise ValueError(f"Invalid theme color for {variable_text}: {color_text}")
        normalized[variable_text] = color_text.upper()
    return normalized


def origin(url: str, allow_http_localhost: bool) -> tuple[str, str, int]:
    parsed = urlsplit(url)
    if not re.fullmatch(r"[a-zA-Z0-9.-]+(?::[0-9]+)?", parsed.netloc):
        raise ValueError("Invalid URL authority or embedded credentials")
    host = parsed.hostname or ""
    if parsed.scheme == "https" and host == SITE_HOST and parsed.port in (None, 443):
        return "https", host, 443
    if (allow_http_localhost and parsed.scheme == "http"
            and host in {"localhost", "127.0.0.1"} and parsed.port != 0):
        return "http", host, parsed.port or 80
    raise ValueError(f"Expected HTTPS on {SITE_HOST} port 443")


def check_url(value: str) -> None:
    if (not value or "\\" in value or "#" in value
            or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in value)):
        raise ValueError("Invalid verification URL")


def image_path(page: str, image: str, allow_http_localhost: bool) -> str:
    check_url(image)
    resolved = urljoin(page, image)
    if origin(resolved, allow_http_localhost) != origin(page, allow_http_localhost):
        raise ValueError("Images must have the same origin as the article")
    return urlsplit(resolved).path


def page_images(page: str, images: list[str], allow_http_localhost: bool) -> set[str]:
    paths = set()
    for image in images:
        try:
            paths.add(image_path(page, image, allow_http_localhost))
        except ValueError:
            # Unrelated page assets do not count toward article image coverage.
            continue
    return paths


def validate_targets(
    url: str, listing_url: str, thumbnail_path: str, content_image_paths: list[str],
    expected_content_images: int | None, allow_http_localhost: bool,
) -> list[str]:
    check_url(url)
    check_url(listing_url)
    article_origin = origin(url, allow_http_localhost)
    if origin(listing_url, allow_http_localhost) != article_origin:
        raise ValueError("Listing and article must have the same origin")
    if article_origin[0] == "https" and expected_content_images not in (4, 5):
        raise ValueError("Provide --expected-content-images 4 or 5 from the upload plan")
    if not content_image_paths or (
        expected_content_images is not None and len(content_image_paths) != expected_content_images
    ):
        raise ValueError("Returned content image count does not match the upload plan")
    paths = [image_path(url, ref, allow_http_localhost)
             for ref in [thumbnail_path, *content_image_paths]]
    if any(not path.lower().endswith(".webp") for path in paths):
        raise ValueError("All article images must use WebP paths")
    if len(set(paths)) != len(paths):
        raise ValueError("Thumbnail and body image paths must be distinct")
    return paths


def get_response(
    session: requests.Session,
    url: str,
    label: str,
) -> tuple[requests.Response | None, str | None]:
    try:
        return session.get(url, timeout=REQUEST_TIMEOUT, allow_redirects=False), None
    except requests.RequestException as exc:
        return None, f"{label} request failed: {type(exc).__name__}"


def check_once(
    session: requests.Session,
    url: str,
    listing_url: str,
    title: str,
    thumbnail_path: str,
    content_image_paths: list[str],
    theme_colors: dict[str, str],
    *,
    expected_content_images: int | None = None,
    allow_http_localhost: bool = False,
) -> dict[str, object]:
    thumbnail, *body = validate_targets(
        url, listing_url, thumbnail_path, content_image_paths,
        expected_content_images, allow_http_localhost,
    )
    if not normalize_space(title):
        raise ValueError("Empty article title")
    errors: list[str] = []
    article_response, article_request_error = get_response(session, url, "article page")
    listing_response, listing_request_error = get_response(
        session, listing_url, "article listing page"
    )
    thumbnail_url = urljoin(url, thumbnail_path)
    thumbnail_response, thumbnail_request_error = get_response(
        session, thumbnail_url, "thumbnail asset"
    )

    article_status = article_response.status_code if article_response is not None else None
    listing_status = listing_response.status_code if listing_response is not None else None
    thumbnail_status = (
        thumbnail_response.status_code if thumbnail_response is not None else None
    )
    content_images_present = False
    thumbnail_present_on_listing = False
    thumbnail_content_type = ""

    parser = TextExtractor()
    if article_request_error:
        errors.append(article_request_error)
    elif article_response is not None:
        parser.feed(article_response.text)
        parser.close()
        structure_error = article_structure_error(article_response.text)
        if structure_error:
            errors.append(structure_error)
        page_text = normalize_space("".join(parser.parts))
        present = page_images(url, parser.article_images, allow_http_localhost)
        missing_content_images = [path for path in body if path not in present]
        content_images_present = not missing_content_images
        if article_response.status_code != 200:
            errors.append(f"article page HTTP {article_response.status_code}")
        if normalize_space(title) not in page_text:
            errors.append("title not found on article page")
        if missing_content_images:
            errors.append(
                "missing content image paths on article page: "
                + ", ".join(missing_content_images)
            )
        if not re.search(
            r"<style\b[^>]*\bdata-article-style=[\"']responsive-v1[\"']",
            article_response.text,
            flags=re.IGNORECASE,
        ):
            errors.append("responsive article style marker not found")
        if not parser.article_wrapper_count:
            errors.append("article-content wrapper not found")
        elif parser.article_wrapper_count != 1:
            errors.append("multiple article-content wrappers found")
        missing_theme_colors = [
            variable
            for variable, color in theme_colors.items()
            if not re.search(
                rf"{re.escape(variable)}\s*:\s*{re.escape(color)}\s*;",
                article_response.text,
                flags=re.IGNORECASE,
            )
        ]
        if missing_theme_colors:
            errors.append(
                "missing site-theme color variables: " + ", ".join(missing_theme_colors)
            )
        if parser.article_toc_count:
            errors.append("article table of contents must not be present")
        if "[IMAGE_BASE64]" in article_response.text:
            errors.append("unreplaced image placeholder found")

    if thumbnail_request_error:
        errors.append(thumbnail_request_error)
    elif thumbnail_response is not None:
        thumbnail_content_type = thumbnail_response.headers.get("Content-Type", "")
        if thumbnail_response.status_code != 200:
            errors.append(f"thumbnail asset HTTP {thumbnail_response.status_code}")
        if not thumbnail_response.content:
            errors.append("thumbnail asset is empty")

    if listing_request_error:
        errors.append(listing_request_error)
    elif listing_response is not None:
        if listing_response.status_code != 200:
            errors.append(f"article listing page HTTP {listing_response.status_code}")
        listing = TextExtractor()
        listing.feed(listing_response.text)
        listing.close()
        thumbnail_present_on_listing = thumbnail in page_images(
            listing_url, listing.images, allow_http_localhost
        )
        if not thumbnail_present_on_listing:
            errors.append(
                "thumbnail path not found on article listing page: " + thumbnail_path
            )

    return {
        "verified": not errors,
        "http_status": article_status,
        "article_page": {
            "url": url,
            "http_status": article_status,
            "article_wrappers": parser.article_wrapper_count,
            "article_toc_count": parser.article_toc_count,
            "ignored_template_toc_count": parser.ignored_template_toc_count,
            "content_images_present": content_images_present,
        },
        "thumbnail_asset": {
            "url": thumbnail_url,
            "http_status": thumbnail_status,
            "content_type": thumbnail_content_type,
        },
        "article_listing_page": {
            "url": listing_url,
            "http_status": listing_status,
            "thumbnail_present": thumbnail_present_on_listing,
        },
        "errors": errors,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--listing-url", required=True)
    parser.add_argument("--title-file", type=Path, required=True)
    parser.add_argument("--theme-colors-file", type=Path, required=True)
    parser.add_argument("--thumbnail-path", required=True)
    parser.add_argument("--content-image-path", action="append", default=[])
    parser.add_argument("--expected-content-images", type=int,
                        help="Body image count from the pre-upload plan (4 or 5 in production)")
    parser.add_argument("--single-attempt", action="store_true",
                        help="Let the combined HTTP and browser verification caller handle retries")
    parser.add_argument("--retry-delay", type=int, default=30)
    parser.add_argument("--allow-http-localhost", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.retry_delay < 0 or args.retry_delay > 60:
        raise ValueError("--retry-delay must be between 0 and 60 seconds")
    title = read_text(args.title_file)
    theme_colors = read_theme_colors(args.theme_colors_file)

    attempts = []
    with requests.Session() as session:
        if args.allow_http_localhost and urlsplit(args.url).scheme == "http":
            session.trust_env = False
        for index in range(1 if args.single_attempt else 2):
            if index:
                time.sleep(args.retry_delay)
            attempt = check_once(
                session, args.url, args.listing_url, title, args.thumbnail_path,
                args.content_image_path, theme_colors,
                expected_content_images=args.expected_content_images,
                allow_http_localhost=args.allow_http_localhost,
            )
            attempts.append(attempt)
            if attempt["verified"]:
                break

    status = "check_failed" if args.single_attempt else "manual_review"
    result = {"status": "verified" if attempts[-1]["verified"] else status, "attempts": attempts}
    if len(attempts) > 1:
        result["retry_delay_seconds"] = args.retry_delay
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if attempts[-1]["verified"] else 2


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(1)
