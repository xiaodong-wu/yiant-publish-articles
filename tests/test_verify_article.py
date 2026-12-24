from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock


SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "verify_article.py"
SPEC = importlib.util.spec_from_file_location("verify_article", SCRIPT_PATH)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError(f"Unable to load {SCRIPT_PATH}")
verify_article = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(verify_article)

TITLE = "A Verified Article"
THUMBNAIL_PATH = "/upload/thumb.webp"
CONTENT_IMAGE_PATH = "/upload/body.webp"
THEME_COLORS = {
    "--article-accent": "#112233",
    "--article-text": "#445566",
}
ARTICLE_HTML = f"""
<html>
  <body>
    <style data-article-style="responsive-v1">
      .article-content {{
        --article-accent: #112233;
        --article-text: #445566;
      }}
    </style>
    <article class="article-content">
      <h1>{TITLE}</h1>
      <img src="{CONTENT_IMAGE_PATH}" alt="">
    </article>
  </body>
</html>
""".encode()
LISTING_HTML = (
    f'<html><body><img src="{THUMBNAIL_PATH}" alt=""></body></html>'.encode()
)
WEBP_BYTES = b"RIFF\x00\x00\x00\x00WEBPVP8 "


class RouteHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.server.requests_seen.append(self.path)
        status, content_type, body = self.server.routes.get(  # type: ignore[attr-defined]
            self.path,
            (404, "text/plain", b"not found"),
        )
        self.send_response(status)
        if 300 <= status < 400:
            self.send_header("Location", "/redirect-target")
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        return


class VerifyArticleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), RouteHandler)
        self.server.requests_seen = []
        self.server.routes = {  # type: ignore[attr-defined]
            "/article.html": (200, "text/html; charset=utf-8", ARTICLE_HTML),
            "/blog/": (200, "text/html; charset=utf-8", LISTING_HTML),
            THUMBNAIL_PATH: (200, "image/webp", WEBP_BYTES),
        }
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.origin = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def check(self) -> dict[str, object]:
        with verify_article.requests.Session() as session:
            session.trust_env = False
            return verify_article.check_once(
                session,
                f"{self.origin}/article.html",
                f"{self.origin}/blog/",
                TITLE,
                THUMBNAIL_PATH,
                [CONTENT_IMAGE_PATH],
                THEME_COLORS,
                allow_http_localhost=True,
            )

    def test_redirects_are_never_followed(self):
        for path in self.server.routes:
            original = self.server.routes[path]
            self.server.routes[path] = (302, "text/plain", b"redirect")
            self.assertFalse(self.check()["verified"])
            self.assertNotIn("/redirect-target", self.server.requests_seen)
            self.server.routes[path] = original

    def test_title_only_in_hidden_markup_is_insufficient(self):
        for tag in ("script", "style", "title", "noscript", "template"):
            body = ARTICLE_HTML.replace(
                f"<h1>{TITLE}</h1>".encode(), f"<{tag}>{TITLE}</{tag}>".encode()
            )
            self.server.routes["/article.html"] = (200, "text/html", body)
            result = self.check()
            self.assertFalse(result["verified"])
            self.assertIn("title not found on article page", result["errors"])

    def test_remote_images_and_script_strings_do_not_satisfy_presence(self):
        for page, path in (("/article.html", CONTENT_IMAGE_PATH), ("/blog/", THUMBNAIL_PATH)):
            original = self.server.routes[page]
            markup = original[2].replace(path.encode(), f"https://example.com{path}".encode())
            self.server.routes[page] = (200, "text/html", markup + f"<script>{path}</script>".encode())
            self.assertFalse(self.check()["verified"])
            self.server.routes[page] = original

    def test_combined_caller_can_disable_internal_retry(self):
        self.server.routes["/article.html"] = (404, "text/plain", b"missing")
        argv = ["verify_article.py", "--allow-http-localhost", "--url", self.origin + "/article.html",
                "--listing-url", self.origin + "/blog/", "--title-file", "title.txt",
                "--theme-colors-file", "theme.json", "--thumbnail-path", THUMBNAIL_PATH,
                "--content-image-path", CONTENT_IMAGE_PATH]
        for flags, count in ((["--single-attempt"], 1), ([], 2)):
            self.server.requests_seen.clear()
            with mock.patch.object(sys, "argv", argv + flags), \
                 mock.patch.object(verify_article, "read_text", return_value=TITLE), \
                 mock.patch.object(verify_article, "read_theme_colors", return_value=THEME_COLORS), \
                 mock.patch.object(verify_article.time, "sleep") as sleep, \
                 contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(verify_article.main(), 2)
            self.assertEqual(len(json.loads(output.getvalue())["attempts"]), count)
            self.assertEqual(self.server.requests_seen, ["/article.html", "/blog/", THUMBNAIL_PATH] * count)
            self.assertEqual(sleep.call_args_list, [mock.call(30)] * (count - 1))

    def test_template_navigation_before_and_after_article_is_ignored(self):
        nav = b'<nav class="sticky article-toc"><a href="#first">Contents</a></nav>'
        markup = ARTICLE_HTML.replace(
            b"<article ", b'<div class="article-layout">' + nav + b"<article "
        ).replace(b"</article>", b"</article>" + nav + b"</div>")
        self.server.routes["/article.html"] = (200, "text/html; charset=utf-8", markup)
        result = self.check()
        self.assertTrue(result["verified"], result["errors"])
        self.assertEqual(result["article_page"]["article_toc_count"], 0)
        self.assertEqual(result["article_page"]["ignored_template_toc_count"], 2)

    def test_body_navigation_fails_even_with_an_outer_toc_and_nested_article(self):
        markup = ARTICLE_HTML.replace(
            b"</article>",
            b"<article>Nested</article><section><nav class='sticky article-toc'>"
            b"</nav></section></article><nav class=article-toc></nav>",
        )
        self.server.routes["/article.html"] = (200, "text/html; charset=utf-8", markup)
        result = self.check()
        self.assertFalse(result["verified"])
        self.assertIn("article table of contents must not be present", result["errors"])
        self.assertEqual(result["article_page"]["article_toc_count"], 1)
        self.assertEqual(result["article_page"]["ignored_template_toc_count"], 1)

    def test_no_unique_body_fails_even_without_a_toc(self):
        for markup in (
            ARTICLE_HTML.replace(b'<article class=', b'<article data-class='),
            ARTICLE_HTML.replace(b"</article>", b"</article><article class=article-content></article>"),
        ):
            with self.subTest(markup=markup):
                self.server.routes["/article.html"] = (200, "text/html; charset=utf-8", markup)
                result = self.check()
                self.assertFalse(result["verified"])
                self.assertTrue(any("wrapper" in e for e in result["errors"]))

    def test_cms_closing_table_at_article_end_still_fails(self) -> None:
        markup = ARTICLE_HTML.replace(
            b"</article>",
            b'<div class="article-table-wrap"><table><tbody><tr><td>10.20</td></tr>'
            b'<p>Misplaced explanation</p><h2>FAQ</h2></tbody></table></div></article>',
        )
        self.server.routes["/article.html"] = (200, "text/html; charset=utf-8", markup)
        result = self.check()
        self.assertFalse(result["verified"])
        self.assertTrue(any("Article structure" in e for e in result["errors"]))

    def test_thumbnail_need_not_appear_on_article_detail_page(self) -> None:
        result = self.check()

        self.assertTrue(result["verified"])
        self.assertNotIn(THUMBNAIL_PATH, ARTICLE_HTML.decode())
        self.assertTrue(result["article_page"]["content_images_present"])
        self.assertEqual(result["thumbnail_asset"]["http_status"], 200)
        self.assertTrue(result["article_listing_page"]["thumbnail_present"])

    def test_missing_thumbnail_on_listing_page_fails(self) -> None:
        self.server.routes["/blog/"] = (  # type: ignore[attr-defined]
            200,
            "text/html; charset=utf-8",
            b"<html><body>No thumbnail yet</body></html>",
        )

        result = self.check()

        self.assertFalse(result["verified"])
        self.assertTrue(
            any(
                "thumbnail path not found on article listing page" in error
                for error in result["errors"]
            )
        )

    def test_unavailable_thumbnail_asset_fails(self) -> None:
        self.server.routes[THUMBNAIL_PATH] = (  # type: ignore[attr-defined]
            404,
            "text/plain",
            b"not found",
        )

        result = self.check()

        self.assertFalse(result["verified"])
        self.assertIn("thumbnail asset HTTP 404", result["errors"])

    def test_missing_content_image_on_article_page_fails(self) -> None:
        self.server.routes["/article.html"] = (  # type: ignore[attr-defined]
            200,
            "text/html; charset=utf-8",
            ARTICLE_HTML.replace(CONTENT_IMAGE_PATH.encode(), b"/upload/other.webp"),
        )

        result = self.check()

        self.assertFalse(result["verified"])
        self.assertTrue(
            any(
                "missing content image paths on article page" in error
                for error in result["errors"]
            )
        )


class TargetTests(unittest.TestCase):
    base = "https://www.yianttech.com"
    body = [f"/body-{i}.webp" for i in range(4)]

    def test_yiant_four_and_five_image_plans(self):
        for paths in (self.body, self.body + ["/body-4.webp"]):
            result = verify_article.validate_targets(
                self.base + "/a.html", self.base + ":443/news/", THUMBNAIL_PATH,
                paths, len(paths), False,
            )
            self.assertEqual(result, [THUMBNAIL_PATH, *paths])

    def test_wrong_counts_and_duplicates_are_rejected(self):
        for paths, count in (
            (self.body, None), (self.body, 5), (self.body[:3], 3),
            (self.body + [self.body[0] + "?v=2"], 5),
            (self.body + [self.base + THUMBNAIL_PATH], 5),
            (self.body + ["/invalid.png"], 5),
        ):
            with self.assertRaises(ValueError):
                verify_article.validate_targets(
                    self.base, self.base + "/news/", THUMBNAIL_PATH, paths, count, False,
                )

    def test_wrong_origin_or_credentials_rejected_before_request(self):
        for url in (
            "https://yianttech.com", "https://user@www.yianttech.com",
            self.base + ":8443", self.base + ".example.com", "http://www.yianttech.com",
            "http://localhost:8080", "https://www.yianttech.com\\@example.com",
        ):
            for target in range(4):
                args = [self.base + "/article", self.base + "/news/", THUMBNAIL_PATH, self.body]
                args[target] = url + "/test.webp" if target != 3 else [url + "/a.webp", *self.body[1:]]
                session = mock.Mock()
                with self.subTest(url=url, target=target), self.assertRaises(ValueError):
                    verify_article.check_once(
                        session, args[0], args[1], TITLE, args[2], args[3],
                        THEME_COLORS, expected_content_images=4,
                    )
                session.get.assert_not_called()


if __name__ == "__main__":
    unittest.main()
