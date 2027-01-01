#!/usr/bin/env python3
"""Tests for the standalone Zivo Audiobooks product surface at /audiobooks/."""
from __future__ import annotations

import http.client
import json
import re
import threading
import unittest
from pathlib import Path
from unittest import mock

import audiobooks_surface

ROOT = Path(__file__).resolve().parent
LONG_DASHES = {0x2012, 0x2013, 0x2014, 0x2015}


class AudiobooksSurfaceRenderTests(unittest.TestCase):
    def test_landing_renders_public_product_page(self):
        html = audiobooks_surface.render_landing(
            app_base="https://zivo.fyi", site_base="https://zivo.fyi/site")
        self.assertIn("<title>Zivo Audiobooks | Any book or text to a narrated audiobook</title>", html)
        self.assertIn('<link rel="canonical" href="https://zivo.fyi/audiobooks/">', html)
        self.assertIn('<meta name="robots" content="index,follow', html)
        self.assertEqual(html.count("<h1"), 1)
        self.assertIn('<main id="main">', html)
        self.assertIn('<a class="ab-skip" href="#main">Skip to content</a>', html)
        self.assertNotIn("<aside", html)
        self.assertNotIn("{{", html)
        self.assertIn("/audiobooks/assets/audiobooks-landing.css", html)
        self.assertIn("/audiobooks/assets/audiobooks-surface.js", html)
        self.assertIn("Study edition", html)
        self.assertIn("AI clean-up", html)
        self.assertIn("M4B", html)
        self.assertEqual(html.count("<details"), 6)
        self.assertIn('href="/login?next=%2Faudiobooks%2F"', html)
        self.assertIn("/notes/", html)
        self.assertIn("/mcq/", html)
        self.assertIn("/file-share/", html)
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
        self.assertEqual(app["url"], "https://zivo.fyi/audiobooks/")
        self.assertEqual(app["offers"]["price"], "0")
        self.assertTrue(app["featureList"])
        page = next(n for n in graph if n.get("@type") == "WebPage")
        self.assertEqual(page["mainEntity"], {"@id": "https://zivo.fyi/audiobooks/#faq"})
        self.assertIn("speakable", page)
        self.assertIn('property="og:image:alt"', html)
        self.assertIn('name="twitter:image:alt"', html)
        for code in LONG_DASHES:
            self.assertNotIn(chr(code), html)

    def test_start_url_and_surface_choice(self):
        self.assertEqual(audiobooks_surface.start_url_for(), "/login?next=%2Faudiobooks%2F")
        self.assertEqual(
            audiobooks_surface.start_url_for(
                auth_enabled=True, guest_enabled=True, auth_unconfigured=False,
                next_path="/audiobooks/",
            ),
            "/login?next=%2Faudiobooks%2F",
        )
        self.assertEqual(audiobooks_surface.sign_in_url(), "/login?next=%2Faudiobooks%2F")
        base = dict(authenticated=False, guest=False, auth_enabled=True, auth_unconfigured=False)
        self.assertEqual(audiobooks_surface.surface_for(**base), "landing")
        self.assertEqual(audiobooks_surface.surface_for(**dict(base, authenticated=True)), "app")
        self.assertEqual(audiobooks_surface.surface_for(**dict(base, guest=True)), "landing")
        self.assertEqual(audiobooks_surface.surface_for(**dict(base, force_landing=True)), "landing")
        self.assertEqual(
            audiobooks_surface.surface_for(**dict(base, auth_enabled=False, auth_unconfigured=False)),
            "app",
        )
        self.assertEqual(
            audiobooks_surface.surface_for(**dict(base, auth_enabled=False, auth_unconfigured=True)),
            "landing",
        )
        self.assertEqual(
            audiobooks_surface.surface_for(**dict(base, authenticated=True, force_landing=True)),
            "landing",
        )

    def test_app_shell_mounts_studio_without_workspace_chrome(self):
        html = audiobooks_surface.render_app(
            app_base="https://zivo.fyi", site_base="https://zivo.fyi/site")
        self.assertNotIn("{{", html)
        self.assertIn("<title>Audiobooks | Zivo Audiobooks</title>", html)
        self.assertIn('<meta name="robots" content="noindex,nofollow">', html)
        self.assertIn('id="pageAudiobooks"', html)
        self.assertIn('data-page="audiobooks"', html)
        self.assertIn('data-surface="audiobooks"', html)
        self.assertIn('class="ab-top"', html)
        self.assertIn('class="ab-foot"', html)
        self.assertIn('<a class="ab-skip" href="#pageAudiobooks">Skip to audiobooks</a>', html)
        self.assertIn("/audiobooks.css", html)
        self.assertIn("/audiobooks.js", html)
        self.assertIn("/audiobooks/assets/audiobooks-app.css", html)
        self.assertIn("/audiobooks/assets/audiobooks-surface.js", html)
        self.assertIn('href="https://zivo.fyi/audiobooks/"', html)
        self.assertIn('id="toast"', html)
        self.assertIn('data-audiobooks-theme-toggle', html)
        self.assertIn('data-audiobooks-account', html)
        self.assertLess(html.index("/audiobooks/assets/audiobooks-surface.js"), html.index("/audiobooks.js"))
        self.assertIn("/notes/", html)
        self.assertIn("/mcq/", html)
        self.assertIn("/file-share/", html)
        self.assertNotIn("historySidebar", html)
        self.assertNotIn('class="topbar"', html)
        self.assertNotIn("composer-wrap", html)
        self.assertNotIn("mobile-page-strip", html)
        for dash_code in LONG_DASHES:
            self.assertNotIn(chr(dash_code), html)

    def test_assets_exist_and_are_clean(self):
        for path, (name, ctype) in audiobooks_surface.AUDIOBOOKS_ASSETS.items():
            target = audiobooks_surface.ASSET_DIR / name
            self.assertTrue(target.is_file(), path)
            self.assertTrue(ctype.startswith("text/css") or ctype.startswith("application/javascript"), path)
            text = target.read_text(encoding="utf-8")
            for dash_code in LONG_DASHES:
                self.assertNotIn(chr(dash_code), text, name)
            if name == "audiobooks-surface.js":
                self.assertIn("data-audiobooks-theme-toggle", text)
                self.assertIn("pageHeader", text)
                self.assertIn("ZivoAudiobooks", text)
                self.assertIn("data-audiobooks-account", text)
                self.assertIn("zivo-theme", text)
            if name.endswith(".css"):
                self.assertIn("border-radius", text, name)
                self.assertIn("Inter", text, name)
                self.assertIn("#9e4422", text, name)
                self.assertIn("#f6f5f0", text, name)
                self.assertNotIn("url(http", text, name)

    def test_audiobooks_js_supports_standalone_shell(self):
        js = (ROOT / "web" / "audiobooks.js").read_text(encoding="utf-8")
        for needle in ("standaloneShell", "dataset.surface === 'audiobooks'", "Open standalone", "/audiobooks/"):
            self.assertIn(needle, js, needle)

    def test_site_discovery_and_cross_links_include_audiobooks(self):
        llms = (ROOT / "site" / "llms.txt").read_text(encoding="utf-8")
        self.assertIn("{{APP_BASE}}/audiobooks/", llms)
        self.assertIn("Zivo Audiobooks", llms)
        full = (ROOT / "site" / "llms-full.txt").read_text(encoding="utf-8")
        self.assertIn("Canonical URL: {{APP_BASE}}/audiobooks/", full)
        home = (ROOT / "site" / "index.html").read_text(encoding="utf-8")
        self.assertIn('href="{{APP_BASE}}/audiobooks/"', home)
        self.assertIn("Zivo Audiobooks", home)
        faq = (ROOT / "site" / "faq" / "index.html").read_text(encoding="utf-8")
        self.assertIn("Does Zivo turn documents into narrated audiobooks?", faq)
        self.assertIn('<a href="{{APP_BASE}}/audiobooks/">Audiobooks</a>', faq)
        for shell in ("notes/landing.html", "notes/app.html", "mcq/landing.html", "mcq/app.html",
                      "file-share/landing.html", "file-share/app.html"):
            text = (ROOT / "web" / shell).read_text(encoding="utf-8")
            self.assertIn('href="/audiobooks/"', text, shell)
        self.assertIn("{{APP_BASE}}/audiobooks/", (ROOT / "blog_site.py").read_text(encoding="utf-8"))
        self.assertIn('href="{{APP_BASE}}/audiobooks/"',
                      (ROOT / "site" / "blog" / "index.html").read_text(encoding="utf-8"))
        manifest = json.loads((ROOT / "web" / "manifest.webmanifest").read_text(encoding="utf-8"))
        self.assertTrue(any(item.get("url") == "/audiobooks/" for item in manifest.get("shortcuts") or []))
        login = (ROOT / "web" / "login.html").read_text(encoding="utf-8")
        self.assertIn('href="/audiobooks/"', login)


class AudiobooksSurfaceHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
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

    def _get(self, path):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=8)
        try:
            conn.request("GET", path, headers={"Connection": "close"})
            resp = conn.getresponse()
            body = resp.read().decode("utf-8", "replace")
            return resp.status, {k.lower(): v for k, v in resp.getheaders()}, body
        finally:
            conn.close()

    def test_live_landing_app_assets_and_redirect(self):
        # Local single-user server (no hosted auth gate) serves the app at /audiobooks/.
        status, headers, body = self._get("/audiobooks/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers.get("content-type", ""))
        self.assertIn('id="pageAudiobooks"', body)
        self.assertIn('data-surface="audiobooks"', body)
        self.assertIn("Audiobooks | Zivo Audiobooks", body)
        self.assertNotIn("{{", body)
        # Preview override renders the public landing for signed-out hosting.
        status, headers, body = self._get("/audiobooks/?preview=landing")
        self.assertEqual(status, 200)
        self.assertIn("Zivo Audiobooks | Any book or text to a narrated audiobook", body)
        self.assertIn("What is the Study edition?", body)
        self.assertNotIn("x-robots-tag", headers)
        self.assertEqual(body.count("{{"), 0)
        # /audiobooks without slash redirects to /audiobooks/.
        status, headers, _ = self._get("/audiobooks")
        self.assertIn(status, (301, 302))
        self.assertEqual(headers.get("location"), "/audiobooks/")
        # Static assets.
        for path, (_, ctype) in audiobooks_surface.AUDIOBOOKS_ASSETS.items():
            status, headers, _ = self._get(path)
            self.assertEqual(status, 200, path)
            self.assertTrue(headers.get("content-type", "").startswith(ctype.split(";")[0]), path)
        for path in ("/audiobooks.js", "/audiobooks.css"):
            status, headers, _ = self._get(path)
            self.assertEqual(status, 200, path)
        status, _, _ = self._get("/audiobooks/assets/../app.html")
        self.assertEqual(status, 404)
        # The workspace still embeds the same audiobook studio page for /?page=audiobooks.
        status, _, body = self._get("/")
        self.assertEqual(status, 200)
        self.assertIn('id="pageAudiobooks"', body)
        self.assertIn('data-page-link="audiobooks"', body)

    def test_signed_out_visitors_see_landing_when_auth_enabled(self):
        with mock.patch.object(self.tutor_app.google_auth, "enabled", return_value=True), \
                mock.patch.object(self.tutor_app, "_guest_access_enabled", return_value=False):
            status, _, body = self._get("/audiobooks/")
        self.assertEqual(status, 200)
        self.assertIn("Zivo Audiobooks | Any book or text to a narrated audiobook", body)
        self.assertIn('href="/login?next=%2Faudiobooks%2F"', body)
        self.assertNotIn('id="pageAudiobooks"', body)

    def test_guest_sees_landing_because_audiobooks_require_an_account(self):
        with mock.patch.object(self.tutor_app.google_auth, "enabled", return_value=True), \
                mock.patch.object(self.tutor_app, "_guest_access_enabled", return_value=True), \
                mock.patch.object(self.tutor_app.H, "_request_guest", return_value={"guest": True, "schema": "g_test"}):
            status, _, body = self._get("/audiobooks/")
        self.assertEqual(status, 200)
        self.assertIn("Zivo Audiobooks | Any book or text to a narrated audiobook", body)
        self.assertNotIn('id="pageAudiobooks"', body)


if __name__ == "__main__":
    unittest.main()
