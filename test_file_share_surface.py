#!/usr/bin/env python3
"""Tests for the standalone Zivo File share product surface at /file-share/."""
from __future__ import annotations

import html as html_mod
import http.client
import json
import os
import re
import tempfile
import threading
import unittest
from pathlib import Path

import file_share
import file_share_surface

ROOT = Path(__file__).resolve().parent
LONG_DASHES = {0x2012, 0x2013, 0x2014, 0x2015}


class FileShareSurfaceRenderTests(unittest.TestCase):
    def test_landing_renders_public_product_page(self):
        html = file_share_surface.render_landing(
            app_base="https://zivo.fyi", site_base="https://zivo.fyi/site")
        self.assertIn("<title>Zivo File share | Send files with a link that expires</title>", html)
        self.assertIn('<link rel="canonical" href="https://zivo.fyi/file-share/">', html)
        self.assertIn('<meta name="robots" content="index,follow', html)
        self.assertEqual(html.count("<h1"), 1)
        self.assertIn('<main id="main">', html)
        self.assertIn('<a class="fh-skip" href="#main">Skip to content</a>', html)
        self.assertNotIn("<aside", html)
        self.assertNotIn("{{", html)
        self.assertIn("/file-share/assets/file-share-landing.css", html)
        self.assertIn("/file-share/assets/file-share-surface.js", html)
        self.assertIn("1 GB", html)
        self.assertIn("2 hours", html)
        self.assertIn("anonymous", html.lower())
        self.assertEqual(html.count("<details"), 6)
        self.assertIn("/file-share/app/", html)
        self.assertIn("/notes/", html)
        self.assertIn("/mcq/", html)
        # JSON-LD must survive token replacement as valid JSON.
        m = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
        self.assertTrue(m, "landing JSON-LD missing")
        data = json.loads(m.group(1))
        self.assertEqual(data["@context"], "https://schema.org")
        graph = data["@graph"]
        types = [n.get("@type") for n in graph]
        for expected in ("Organization", "Person", "WebSite", "WebApplication", "WebPage", "BreadcrumbList", "FAQPage"):
            self.assertIn(expected, types)
        faq = next(n for n in graph if n.get("@type") == "FAQPage")
        self.assertEqual(len(faq["mainEntity"]), 6)
        names = [q["name"] for q in faq["mainEntity"]]
        for name in names:
            self.assertIn(name, html)
        app = next(n for n in graph if n.get("@type") == "WebApplication")
        self.assertEqual(app["url"], "https://zivo.fyi/file-share/")
        self.assertEqual(app["offers"]["price"], "0")
        self.assertTrue(app["featureList"])
        page = next(n for n in graph if n.get("@type") == "WebPage")
        self.assertEqual(page["mainEntity"], {"@id": "https://zivo.fyi/file-share/#faq"})
        self.assertIn("speakable", page)
        self.assertIn('property="og:image:alt"', html)
        self.assertIn('name="twitter:image:alt"', html)
        for code in LONG_DASHES:
            self.assertNotIn(chr(code), html)

    def test_app_shell_mounts_uploader_without_workspace_chrome(self):
        html = file_share_surface.render_app(
            app_base="https://zivo.fyi", site_base="https://zivo.fyi/site")
        self.assertNotIn("{{", html)
        self.assertIn("<title>File share | Zivo File share</title>", html)
        self.assertIn('<meta name="robots" content="noindex,nofollow">', html)
        self.assertIn('data-zivo-file-share="upload"', html)
        self.assertIn('data-max-total-bytes="1073741824"', html)
        self.assertIn('data-ttl-seconds="7200"', html)
        self.assertIn('id="fsUploadCard"', html)
        self.assertIn('id="fsDrop"', html)
        self.assertIn('id="fsFileInput"', html)
        self.assertIn('id="fsShareBtn"', html)
        self.assertIn('class="fs-product-top"', html)
        self.assertIn('class="fs-product-foot"', html)
        self.assertIn('<a class="fs-skip" href="#main">Skip to content</a>', html)
        self.assertIn("/features/file_share.css", html)
        self.assertIn("/features/file_share.js", html)
        self.assertIn("/file-share/assets/file-share-app.css", html)
        self.assertIn("/file-share/assets/file-share-surface.js", html)
        self.assertIn('href="https://zivo.fyi/file-share/"', html)
        self.assertIn("data-file-share-theme-toggle", html)
        self.assertIn("/notes/", html)
        self.assertIn("/mcq/", html)
        self.assertLess(html.index("/file-share/assets/file-share-surface.js"), html.index("/features/file_share.js"))
        self.assertNotIn("historySidebar", html)
        self.assertNotIn('class="topbar"', html)
        self.assertNotIn("composer-wrap", html)
        self.assertNotIn("mobile-page-strip", html)
        for dash_code in LONG_DASHES:
            self.assertNotIn(chr(dash_code), html)

    def test_share_and_error_pages_keep_escaping_and_product_chrome(self):
        share = {
            "expires_at": 1000.0,
            "used_bytes": 4,
            "files": [{
                "id": "a" * 32,
                "name": '<img src=x onerror="alert(1)">.html',
                "size": 4,
                "mime": "text/html",
                "uploaded_at": 999.0,
            }],
        }
        page = file_share_surface.render_share_page("tok" * 10 + "123456789012", share)
        self.assertIn("&lt;img src=x onerror=&quot;alert(1)&quot;&gt;.html", page)
        self.assertNotIn('<img src=x onerror="alert(1)">', page)
        self.assertIn('data-zivo-file-share="view"', page)
        self.assertIn("noindex,nofollow", page)
        self.assertIn("Download", page)
        self.assertIn('class="fs-product-foot"', page)
        err = file_share_surface.render_error_page("Link not found", "No.", code="Not found")
        self.assertIn("Link not found", err)
        self.assertIn('href="/file-share/app/"', err)
        self.assertIn('<main class="fs-main" id="main">', err)
        for dash_code in LONG_DASHES:
            self.assertNotIn(chr(dash_code), page)
            self.assertNotIn(chr(dash_code), err)

    def test_assets_exist_and_are_clean(self):
        for path, (name, ctype) in file_share_surface.FILE_SHARE_ASSETS.items():
            target = file_share_surface.ASSET_DIR / name
            self.assertTrue(target.is_file(), path)
            self.assertTrue(ctype.startswith("text/css") or ctype.startswith("application/javascript"), path)
            text = target.read_text(encoding="utf-8")
            for dash_code in LONG_DASHES:
                self.assertNotIn(chr(dash_code), text, name)
            if name == "file-share-surface.js":
                self.assertIn("data-file-share-theme-toggle", text)
                self.assertIn("zivo-theme", text)
                self.assertIn("data-file-share-menu-toggle", text)
            if name.endswith(".css"):
                self.assertIn("border-radius", text, name)
                self.assertIn("Inter", text, name)
                self.assertIn("#c75f38", text, name)
                self.assertIn("#f6f5f0", text, name)
                self.assertNotIn("url(http", text, name)

    def test_site_discovery_files_include_file_share(self):
        robots = (ROOT / "site" / "robots.txt").read_text(encoding="utf-8")
        self.assertNotIn("Disallow: /file-share/", robots)
        llms = (ROOT / "site" / "llms.txt").read_text(encoding="utf-8")
        self.assertIn("{{APP_BASE}}/file-share/", llms)
        self.assertIn("Zivo File share", llms)
        sitemap = (ROOT / "site" / "sitemap.xml").read_text(encoding="utf-8")
        self.assertIn("<loc>{{APP_BASE}}/file-share/</loc>", sitemap)
        full = (ROOT / "site" / "llms-full.txt").read_text(encoding="utf-8")
        self.assertIn("Canonical URL: {{APP_BASE}}/file-share/", full)
        home = (ROOT / "site" / "index.html").read_text(encoding="utf-8")
        self.assertIn('href="{{APP_BASE}}/file-share/"', home)
        self.assertIn("Zivo File share", home)


class FileShareSurfaceHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._old_env = {k: os.environ.get(k) for k in ("ZIVO_S3_BUCKET", "ZIVO_FILE_SHARE_BUCKET", "ZIVO_OBJECT_STORE_DIR")}
        os.environ.pop("ZIVO_S3_BUCKET", None)
        os.environ.pop("ZIVO_FILE_SHARE_BUCKET", None)
        cls._tmp = tempfile.TemporaryDirectory()
        os.environ["ZIVO_OBJECT_STORE_DIR"] = cls._tmp.name
        import object_store
        object_store.reset_client_for_tests()
        import tutor_app
        from test_public_site import _QuietHandler as QuietHandler
        cls.tutor_app = tutor_app
        cls.server = tutor_app.ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
        cls.server.daemon_threads = True
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=3)
        os.environ.pop("ZIVO_OBJECT_STORE_DIR", None)
        for k, v in cls._old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        cls._tmp.cleanup()

    def _get(self, path, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=8)
        try:
            hdrs = {"Connection": "close"}
            if headers:
                hdrs.update(headers)
            conn.request("GET", path, headers=hdrs)
            resp = conn.getresponse()
            body = resp.read().decode("utf-8", "replace")
            return resp.status, {k.lower(): v for k, v in resp.getheaders()}, body
        finally:
            conn.close()

    def test_live_landing_app_assets_and_redirect(self):
        status, headers, body = self._get("/file-share")
        self.assertIn(status, (301, 302))
        self.assertEqual(headers.get("location"), "/file-share/")

        status, headers, body = self._get("/file-share/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers.get("content-type", ""))
        self.assertNotIn("x-robots-tag", headers)
        self.assertNotIn("content-security-policy", headers)
        self.assertIn("Zivo File share | Send files with a link that expires", body)
        self.assertIn('<link rel="canonical" href="http://127.0.0.1:%d/file-share/">' % self.port, body)
        self.assertEqual(body.count("{{"), 0)

        status, headers, body = self._get("/file-share/app/")
        self.assertEqual(status, 200)
        self.assertIn("noindex", headers.get("x-robots-tag", ""))
        self.assertIn("script-src 'self'", headers.get("content-security-policy", ""))
        self.assertIn('data-zivo-file-share="upload"', body)
        self.assertIn('data-max-total-bytes="1073741824"', body)
        self.assertIn('data-ttl-seconds="7200"', body)
        self.assertIn("File share | Zivo File share", body)

        status, headers, _ = self._get("/file-share/app")
        self.assertIn(status, (301, 302))
        self.assertEqual(headers.get("location"), "/file-share/app/")

        for path, (_, ctype) in file_share_surface.FILE_SHARE_ASSETS.items():
            status, headers, _ = self._get(path)
            self.assertEqual(status, 200, path)
            self.assertTrue(headers.get("content-type", "").startswith(ctype.split(";")[0]), path)
        status, _, _ = self._get("/file-share/assets/../app.html")
        self.assertEqual(status, 404)

        # Recipient page still works and carries product chrome plus privacy headers.
        file_share.reset_rate_limits()
        share = file_share.create_share()
        src = Path(self._tmp.name) / "hello.txt"
        src.write_text("hello", encoding="utf-8")
        file_share.store_upload(share["token"], "hello.txt", "text/plain", src, 5)
        status, headers, body = self._get("/file-share/" + share["token"])
        self.assertEqual(status, 200)
        self.assertIn("noindex", headers.get("x-robots-tag", ""))
        self.assertIn("frame-ancestors 'none'", headers.get("content-security-policy", ""))
        self.assertIn("hello.txt", body)
        self.assertIn('class="fs-product-top"', body)
        self.assertIn('href="/notes/"', body)
        self.assertIn('href="/mcq/"', body)
        self.assertEqual(body.count("{{"), 0)

    def test_anonymous_routes_stay_open_when_auth_is_enabled(self):
        from unittest import mock
        with mock.patch.object(self.tutor_app.google_auth, "enabled", return_value=True), \
                mock.patch.object(self.tutor_app, "_guest_access_enabled", return_value=False):
            status, _, body = self._get("/file-share/")
        self.assertEqual(status, 200)
        self.assertIn("Zivo File share | Send files with a link that expires", body)
        self.assertIn("/file-share/app/", body)


if __name__ == "__main__":
    unittest.main()
