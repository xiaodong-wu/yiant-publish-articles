from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import runpy
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PIL import Image


SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "publish_article.py"
SPEC = importlib.util.spec_from_file_location("publish_article", SCRIPT_PATH)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError(f"Unable to load {SCRIPT_PATH}")
publisher = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(publisher)

upload_record = runpy.run_path(str(SCRIPT_PATH.with_name("yiant_config.py")))["upload_record"]
HOST = "www.yianttech.com"
TEST_KEY = "fixture-only-do-not-log"
ROUTE = "/index.php?m=autocreate&f=index&v=autocreate"
ENDPOINT = f"https://{HOST}{ROUTE}"


class EndpointValidationTests(unittest.TestCase):
    def test_builds_route_from_selected_site_host(self) -> None:
        self.assertEqual(publisher.build_endpoint(HOST), ENDPOINT)
        for host in ("yianttech.com", "www.example.com", HOST + ".example.org", "192.0.2.1"):
            with self.subTest(host=host), self.assertRaises(ValueError):
                publisher.build_endpoint(host)

    def test_equivalent_order_case_and_standard_port_are_canonicalized(self) -> None:
        for url in (
            ENDPOINT,
            f"https://{HOST}/index.php?v=autocreate&m=autocreate&f=index",
            f"https://WWW.YIANTTECH.COM:443{ROUTE}",
        ):
            with self.subTest(url=url):
                self.assertEqual(publisher.validate_endpoint(url, False, HOST), ENDPOINT)

    def test_rejects_wrong_or_ambiguous_routes(self) -> None:
        invalid_routes = (
            "/index.php?m=seo_article",
            "/index.php?m=seo_article&f=index&v=autocreate",
            "/index.php?m=autocreate&f=other&v=autocreate",
            "/index.php?m=autocreate&f=index&v=other",
            "/index.php?m=autocreate&f=index",
            "/index.php?m=autocreate&f=index&v=",
            ROUTE + "&m=autocreate",
            ROUTE + "&m=seo_article",
            ROUTE + "&key=unexpected",
            ROUTE + "&",
            ROUTE + ";m=seo_article",
            ROUTE.replace("m=", "m[]=", 1),
            ROUTE.replace("m=", "%6d=", 1),
            ROUTE.replace("autocreate", "%61utocreate", 1),
            ROUTE.replace("autocreate", "auto+create", 1),
            ROUTE.replace("&f", "&amp;f"),
            ROUTE.replace("/index.php", "/other.php"),
            ROUTE.replace("/index.php", "/admin/index.php"),
            ROUTE.replace("/index.php", "/%69ndex.php"),
            ROUTE.replace("/index.php", "/index.php/"),
            ROUTE.replace("/index.php", "/index.php;extra"),
            ROUTE.replace("/index.php", "/index.php;"),
            ROUTE.replace("/index.php", "/INDEX.php"),
            ROUTE + "#ignored",
            ROUTE + "#",
        )
        for route in invalid_routes:
            with self.subTest(route=route), self.assertRaises(ValueError):
                publisher.validate_endpoint(f"https://{HOST}{route}", False, HOST)

    def test_rejects_wrong_host_transport_or_authority(self) -> None:
        urls = (
            f"https://www.example.com{ROUTE}",
            f"https://yianttech.com{ROUTE}",
            f"https://{HOST}.example.com{ROUTE}",
            f"https://{HOST}.{ROUTE}",
            f"http://{HOST}{ROUTE}",
            f"ftp://{HOST}{ROUTE}",
            f"https://{HOST}:8443{ROUTE}",
            f"https://{HOST}:invalid{ROUTE}",
            f"https://{HOST}:99999{ROUTE}",
            f"https://{HOST}:{ROUTE}",
            f"https://user:secret@{HOST}{ROUTE}",
            f"https://@{HOST}{ROUTE}",
            f" https://{HOST}{ROUTE}",
            f"https://{HOST}{ROUTE}\n",
            f"https://www.yiant\ttech.com{ROUTE}",
            f"https://{HOST}\\{ROUTE}",
        )
        for url in urls:
            with self.subTest(url=url), self.assertRaises(ValueError):
                publisher.validate_endpoint(url, False, HOST)

    def test_rejects_url_components_in_site_host(self) -> None:
        for host in ("", "https://example.com", "example.com/path", "example.com:443",
                     "user@example.com", "example.com?m=other", "example.com#fragment",
                     "example.com ", "example.com\n", "example.com.", "example..com",
                     "-example.com", "example-.com", "exam_ple.com"):
            with self.subTest(host=host), self.assertRaises(ValueError):
                publisher.build_endpoint(host)

    def test_local_test_exception_preserves_route_and_host_checks(self) -> None:
        for host in ("localhost", "127.0.0.1"):
            url = f"http://{host}:8765{ROUTE}"
            with self.subTest(host=host):
                self.assertEqual(publisher.validate_endpoint(url, True, host), url)
                with self.assertRaises(ValueError):
                    publisher.validate_endpoint(url, False, host)
                with self.assertRaises(ValueError):
                    publisher.validate_endpoint(url, True, HOST)
                with self.assertRaises(ValueError):
                    publisher.validate_endpoint(f"http://{host}:8765/index.php?m=seo_article", True, host)
        with self.assertRaises(ValueError):
            publisher.validate_endpoint(f"http://{HOST}{ROUTE}", True, HOST)
        with self.assertRaises(ValueError):
            publisher.validate_endpoint(f"http://localhost:0{ROUTE}", True, "localhost")

    def test_check_endpoint_does_not_read_files_prompt_or_send_network(self) -> None:
        with mock.patch.object(sys, "argv", [str(SCRIPT_PATH), "--site-host", HOST, "--check-endpoint"]), \
             mock.patch.object(publisher, "read_text") as read_text, \
             mock.patch.object(publisher.getpass, "getpass") as prompt, \
             mock.patch.object(publisher.requests, "Session") as session, \
             contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(publisher.main(), 0)
        result = json.loads(output.getvalue())
        self.assertEqual(result["endpoint"], ENDPOINT)
        self.assertTrue(result["valid"])
        self.assertFalse(result["network_request_sent"])
        read_text.assert_not_called()
        prompt.assert_not_called()
        session.assert_not_called()

    def test_probe_only_sends_an_unauthenticated_get_without_redirects(self):
        for status, content_type, expected in (
            (405, "application/json; charset=utf-8", 0),
            (405, "text/html", 1), (200, "application/json", 1), (302, "application/json", 1),
        ):
            with self.subTest(status=status, mime=content_type), \
                 mock.patch.object(sys, "argv", ["publisher", "--site-host", HOST, "--probe"]), \
                 mock.patch.object(publisher.requests, "Session") as session, \
                 mock.patch.object(publisher.getpass, "getpass") as prompt, \
                 contextlib.redirect_stdout(io.StringIO()) as output:
                client = session.return_value.__enter__.return_value
                client.get.return_value = mock.Mock(status_code=status, headers={"Content-Type": content_type})
                self.assertEqual(publisher.main(), expected)
                self.assertEqual(json.loads(output.getvalue())["valid"], expected == 0)
                self.assertFalse(client.trust_env)
                client.get.assert_called_once_with(ENDPOINT, allow_redirects=False, timeout=(10, 20))
                client.post.assert_not_called()
                prompt.assert_not_called()

    def test_bad_route_stops_before_files_credentials_and_network_in_both_modes(self) -> None:
        argv = [str(SCRIPT_PATH), "--site-host", HOST, "--endpoint",
                f"https://{HOST}/index.php?m=seo_article"]
        for flag in ("--title-file", "--seo-title-file", "--remark-file", "--seo-desc-file", "--content-file", "--thumb"):
            argv.extend([flag, "/nonexistent/publisher-test-input"])
        for mode in ([], ["--dry-run"]):
            with self.subTest(mode=mode), \
                 mock.patch.object(sys, "argv", argv + mode), \
                 mock.patch.object(publisher, "read_text") as read_text, \
                 mock.patch.object(publisher.getpass, "getpass") as prompt, \
                 mock.patch.object(publisher.requests, "Session") as session:
                with self.assertRaisesRegex(ValueError, "Publishing route"):
                    publisher.main()
                read_text.assert_not_called()
                prompt.assert_not_called()
                session.assert_not_called()

    def test_cli_bad_route_exits_nonzero_without_echoing_sensitive_query(self) -> None:
        result = subprocess.run(
            [sys.executable, "-B", str(SCRIPT_PATH), "--site-host", HOST, "--check-endpoint",
             "--endpoint", f"https://{HOST}/index.php?m=seo_article&key=do-not-echo"],
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("Publishing route", result.stderr)
        self.assertNotIn("do-not-echo", result.stdout + result.stderr)


def success_data(count: int = 4) -> dict:
    return {
        "id": 1, "article_url": f"https://{HOST}/article.html",
        "thumb_path": "/thumb.webp",
        "content_images": [{"path": f"/body-{i}.webp"} for i in range(count)],
    }


class ReceiptTests(unittest.TestCase):
    def parse(self, payload, status=200):
        response = mock.Mock(status_code=status)
        if isinstance(payload, str):
            response.text = payload
            response.json.side_effect = ValueError(payload)
        else:
            response.json.return_value = payload
        return publisher.parse_receipt(response, TEST_KEY, 4)

    def test_request_rejection_is_separate_from_an_unknown_outcome(self):
        for code in (401, 403, 405, 422):
            with self.assertRaises(publisher.RejectedUpload):
                self.parse({"msg": TEST_KEY}, code)
        with self.assertRaises(RuntimeError) as err:
            self.parse({"msg": TEST_KEY}, 500)
        self.assertNotIsInstance(err.exception, publisher.RejectedUpload)

    def test_untrusted_response_fields_are_not_in_receipt(self):
        data = success_data()
        data.update(id=TEST_KEY, created_at=TEST_KEY, detail=TEST_KEY)
        data["content_images"][0]["detail"] = TEST_KEY
        result = self.parse({"code": 0, "msg": TEST_KEY, "data": data})
        self.assertNotIn(TEST_KEY, json.dumps(result))
        self.assertEqual(result["content_images"], success_data()["content_images"])
        self.assertNotIn("manual_review", result)

    def test_rejects_unconfirmed_or_unsafe_responses_without_echo(self):
        for status, payload in (
            (500, {"msg": TEST_KEY}), (200, "<html>" + TEST_KEY),
            (200, {"code": 1, "msg": TEST_KEY, "detail": TEST_KEY}),
            (200, {"code": False, "data": success_data()}),
            (200, {"code": 0, "data": {"article_url": f"https://{HOST}/{TEST_KEY}"}}),
            (200, {"code": 0, "data": {"article_url": "https://example.org/article.html"}}),
        ):
            with self.subTest(status=status):
                with self.assertRaises(RuntimeError) as error:
                    self.parse(payload, status)
                self.assertNotIn(TEST_KEY, str(error.exception))

    def test_invalid_images_keep_confirmed_url_for_manual_review(self):
        for replacement in (
            {"thumb_path": "https://example.org/thumb.webp"},
            {"thumb_path": f"/{TEST_KEY}.webp"},
            {"content_images": success_data(3)["content_images"]},
            {"content_images": success_data(5)["content_images"]},
            {"content_images": ["/repeated.webp"] * 4},
        ):
            with self.subTest(field=next(iter(replacement))):
                data = {**success_data(), **replacement}
                result = self.parse({"code": 0, "data": data})
                self.assertIn("manual_review", result)
                self.assertEqual(result["article_url"], data["article_url"])
                self.assertNotIn(TEST_KEY, json.dumps(result))
                self.assertNotIn("content_images", result)


class PublishingHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        self.server.requests_seen.append(("POST", self.path, body))
        status = self.server.publish_status
        self.send_response(status)
        if 300 <= status < 400:
            self.send_header("Location", "/index.php?m=seo_article")
        self.server.correct_auth = self.headers.get("Authorization") == f"Bearer {TEST_KEY}"
        data = success_data(body.count(b'name="content_img[]"'))
        data["article_url"] = f"http://127.0.0.1:{self.server.server_port}/article.html"
        payload = json.dumps({"code": 0, "msg": TEST_KEY, "data": data}).encode()
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self) -> None:
        self.server.requests_seen.append(("GET", self.path, b""))
        self.send_response(405)
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:
        return


class PublishingBoundaryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="publisher-route-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.base = [str(SCRIPT_PATH), "--site-host", "127.0.0.1", "--allow-http-localhost",
                     "--api-key-env", "PUBLISHER_TEST_KEY"]
        self.make_fixture(4)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), PublishingHandler)
        self.server.requests_seen = []
        self.server.publish_status = 200
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": .03}, daemon=True)
        self.thread.start()
        self.endpoint = f"http://127.0.0.1:{self.server.server_port}{ROUTE}"

    def make_fixture(self, count: int) -> None:
        self.argv = self.base.copy()
        self.files = {}
        fixtures = {"title-file": "Route validation test", "seo-title-file": "Route validation test",
                    "remark-file": "Local test only.", "seo-desc-file": "Local test only.",
                    "content-file": "<article>" + "[IMAGE_BASE64]" * count + "</article>"}
        for flag, value in fixtures.items():
            path = self.root / f"{flag}.txt"
            path.write_text(value, encoding="utf-8")
            self.files[flag.replace("-", "_")] = path
            self.argv.extend(["--" + flag, str(path)])
        for index in range(count + 1):
            flag = "--content-image" if index else "--thumb"
            path = self.root / f"fixture-{index}.webp"
            Image.new("RGB", (8, 8), (index * 20, 0, 0)).save(path, "WEBP")
            self.argv.extend([flag, str(path)])
            if flag == "--content-image":
                self.argv.extend(["--content-image-alt", f"Test image {index}"])

    def use_validated_dir(self):
        order = [3, 1, 4, 2]
        refs = self.root / "image-references.json"
        refs.write_text(json.dumps({
            "thumbnail": {"output_file": "fixture-0.webp"},
            "body": [{"output_file": f"fixture-{i}.webp"} for i in order],
        }), encoding="utf-8")
        args = SimpleNamespace(site_host=HOST, title_mode_seed=f"run-id|{HOST}|2|keyword",
                               target_country="US", target_customer="Importers",
                               image_reference_file=refs, **self.files)
        report = {"valid": True, "errors": [], "metrics": {"content_images": len(order)},
                  "upload": upload_record(args, [f"Test image {i}" for i in order])}
        (self.root / "validation.json").write_text(json.dumps(report), encoding="utf-8")
        self.argv = self.base + ["--validated-dir", str(self.root), "--endpoint", self.endpoint]
        return order

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def run_main(self, *extra: str) -> dict:
        with mock.patch.object(sys, "argv", self.argv + list(extra)), \
             mock.patch.dict(os.environ, {"PUBLISHER_TEST_KEY": TEST_KEY}, clear=True), \
             contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(publisher.main(), 0)
        self.assertNotIn(TEST_KEY, output.getvalue())
        return json.loads(output.getvalue())

    def test_unclosed_table_stops_before_credentials_or_post(self) -> None:
        content = Path(self.argv[self.argv.index("--content-file") + 1])
        content.write_text(
            '<article class="article-content"><div class="article-table-wrap">'
            '<table><tbody><tr><td>10.20 kWh</td></tr>'
            '<p>After the table</p>' + '[IMAGE_BASE64]' * 4 + '</article>',
            encoding="utf-8",
        )
        with mock.patch.object(publisher.getpass, "getpass") as prompt:
            for extra in ([], ["--dry-run"]):
                with self.assertRaisesRegex(ValueError, "Article structure"):
                    self.run_main("--endpoint", self.endpoint, *extra)
            prompt.assert_not_called()
        self.assertEqual(self.server.requests_seen, [])

    def test_valid_route_sends_one_multipart_post_to_exact_path(self) -> None:
        for count in (4, 5):
            with self.subTest(count=count):
                self.make_fixture(count)
                self.server.requests_seen.clear()
                result = self.run_main("--endpoint", self.endpoint)
                self.assertEqual(result["article_id"], 1)
                self.assertEqual(result["endpoint"], self.endpoint)
                self.assertEqual(len(result["content_images"]), count)
                self.assertEqual(len(self.server.requests_seen), 1)
                method, path, body = self.server.requests_seen[0]
                self.assertEqual((method, path), ("POST", ROUTE))
                self.assertTrue(self.server.correct_auth)
                self.assertNotIn(TEST_KEY.encode(), body)
                self.assertEqual(body.count(b'name="thumb"'), 1)
                self.assertEqual(body.count(b'name="content_img[]"'), count)
                self.assertEqual(body.count(b'name="content_img_alt[]"'), count)

    def test_wrong_image_count_never_posts(self):
        for count in (0, 2, 3, 6):
            self.make_fixture(count)
            with self.subTest(count=count), self.assertRaisesRegex(ValueError, "4 or 5"):
                self.run_main("--endpoint", self.endpoint)
        self.assertEqual(self.server.requests_seen, [])

    def test_validated_upload_preserves_order_and_prevents_replay(self):
        order = self.use_validated_dir()
        self.assertTrue(self.run_main("--dry-run")["dry_run"])
        self.assertFalse((self.root / "post-started").exists())
        self.assertFalse((self.root / "api-result.json").exists())
        self.assertEqual(self.server.requests_seen, [])
        result = self.run_main()
        body = self.server.requests_seen[0][2]
        for pattern in ('filename="fixture-{}.webp"', 'Test image {}'):
            positions = [body.index(pattern.format(i).encode()) for i in order]
            self.assertEqual(positions, sorted(positions))
        self.assertEqual(json.loads((self.root / "api-result.json").read_text()), result)
        self.assertTrue((self.root / "post-started").exists())
        with self.assertRaisesRegex(RuntimeError, "already recorded"):
            self.run_main()
        self.assertEqual(len(self.server.requests_seen), 1)

    def test_unknown_outcome_blocks_retry_without_receipt(self):
        self.use_validated_dir()
        self.server.publish_status = 500
        with self.assertRaisesRegex(RuntimeError, "HTTP 500"):
            self.run_main()
        self.assertFalse((self.root / "api-result.json").exists())
        with self.assertRaisesRegex(RuntimeError, "already recorded"):
            self.run_main()
        self.assertEqual(len(self.server.requests_seen), 1)

    def test_changed_files_stop_before_upload(self):
        self.use_validated_dir()
        for path in (self.files["content_file"], self.root / "fixture-3.webp"):
            original = path.read_bytes()
            path.write_bytes(original + b"edited")
            with self.subTest(file=path.name), self.assertRaisesRegex(ValueError, "changed"):
                self.run_main()
            path.write_bytes(original)
        self.assertFalse((self.root / "post-started").exists())
        self.assertEqual(self.server.requests_seen, [])

    def test_changed_image_during_hidden_prompt_stops_submission(self):
        self.use_validated_dir()
        def change_at_prompt(_):
            (self.root / "fixture-3.webp").write_bytes(b"changed during prompt")
            return TEST_KEY

        with mock.patch.object(sys, "argv", self.argv), mock.patch.dict(os.environ, {}, clear=True), \
             mock.patch.object(sys.stdin, "isatty", return_value=True), \
             mock.patch.object(publisher.getpass, "getpass", side_effect=change_at_prompt), \
             self.assertRaisesRegex(ValueError, "image changed"):
            publisher.main()
        self.assertFalse((self.root / "post-started").exists())
        self.assertEqual(self.server.requests_seen, [])

    def test_failed_or_foreign_validation_cannot_authorize_upload(self):
        self.use_validated_dir()
        report_path = self.root / "validation.json"
        original = json.loads(report_path.read_text())
        for change in ({"valid": False}, {"errors": ["invalid"]},
                       {"upload": {**original["upload"], "site_host": "example.org"}}):
            report_path.write_text(json.dumps({**original, **change}), encoding="utf-8")
            with self.subTest(field=next(iter(change))), self.assertRaises(ValueError):
                self.run_main()
        self.assertFalse((self.root / "post-started").exists())
        self.assertEqual(self.server.requests_seen, [])

    def test_production_requires_validated_dir_before_reading_key_or_post(self):
        self.argv = [str(SCRIPT_PATH), "--site-host", HOST] + self.argv[len(self.base):]
        with mock.patch.object(publisher.requests, "Session") as session, \
             mock.patch.object(publisher.getpass, "getpass") as prompt:
            with self.assertRaisesRegex(ValueError, "--validated-dir"):
                self.run_main()
            session.assert_not_called()
            prompt.assert_not_called()

    def test_loopback_rejects_sheet_and_default_keys(self):
        with self.assertRaisesRegex(ValueError, "Sheet credentials"):
            self.run_main("--endpoint", self.endpoint, "--sheet-key")
        with self.assertRaisesRegex(ValueError, "test credential"):
            self.run_main("--endpoint", self.endpoint, "--api-key-env", "YIANT_ARTICLE_WEBKEY")
        self.assertEqual(self.server.requests_seen, [])

    def test_invalid_route_sends_no_request_to_local_server(self) -> None:
        bad = self.endpoint.replace("m=autocreate", "m=seo_article")
        with self.assertRaisesRegex(ValueError, "Publishing route"):
            self.run_main("--endpoint", bad)
        self.assertEqual(self.server.requests_seen, [])

    def test_dry_run_defaults_to_generated_route_without_network(self) -> None:
        result = self.run_main("--dry-run")
        self.assertTrue(result["dry_run"])
        self.assertEqual(result["endpoint"], f"https://127.0.0.1{ROUTE}")
        self.assertEqual(result["route_validation"], "passed")
        self.assertEqual(self.server.requests_seen, [])

    def test_redirects_never_replay_post_or_follow_with_get(self) -> None:
        for status in (301, 302, 303, 307, 308):
            with self.subTest(status=status):
                self.server.publish_status = status
                self.server.requests_seen.clear()
                with self.assertRaisesRegex(RuntimeError, "redirect not followed"):
                    self.run_main("--endpoint", self.endpoint)
                self.assertEqual(len(self.server.requests_seen), 1)
                self.assertEqual(self.server.requests_seen[0][:2], ("POST", ROUTE))


if __name__ == "__main__":
    unittest.main()
