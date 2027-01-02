#!/usr/bin/env python3
"""Tests for the standalone Zivo Notes product surface at /notes/."""
from __future__ import annotations

import http.client
import json
import re
import threading
import unittest
from pathlib import Path
from unittest import mock

import notes_surface

ROOT = Path(__file__).resolve().parent
LONG_DASHES = {0x2012, 0x2013, 0x2014, 0x2015}


class NotesSurfaceRenderTests(unittest.TestCase):
    def test_landing_renders_public_product_page(self):
        html = notes_surface.render_landing(
            app_base="https://zivo.fyi", site_base="https://zivo.fyi/site",
            start_url="/auth/guest?next=%2Fnotes%2F",
        )
        self.assertIn("<title>Zivo Notes | Any source to handwritten notes and PDF</title>", html)
        self.assertIn('<link rel="canonical" href="https://zivo.fyi/notes/">', html)
        self.assertEqual(html.count("<h1"), 1)
        self.assertIn('<main id="main">', html)
        self.assertIn('<a class="n-skip" href="#main">Skip to content</a>', html)
        self.assertNotIn("<aside", html)
        self.assertNotIn("{{", html)
        self.assertIn('href="/auth/guest?next=%2Fnotes%2F"', html)
        self.assertIn('href="/login?next=%2Fnotes%2F"', html)
        self.assertIn("/notes/assets/notes-landing.css", html)
        self.assertIn("/notes/assets/notes-surface.js", html)
        self.assertIn("Photosynthesis", html)
        self.assertEqual(html.count('<details'), 6)
        self.assertIn("Zivo Notes", html)
        self.assertIn("written-format PDF", html)
        self.assertIn("PDF", html)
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
        self.assertEqual(app["url"], "https://zivo.fyi/notes/")
        self.assertEqual(app["offers"]["price"], "0")
        page = next(n for n in graph if n.get("@type") == "WebPage")
        self.assertEqual(page["mainEntity"], {"@id": "https://zivo.fyi/notes/#faq"})
        for code in LONG_DASHES:
            self.assertNotIn(chr(code), html)

    def test_landing_start_url_follows_guest_access(self):
        self.assertEqual(
            notes_surface.start_url_for(auth_enabled=True, guest_enabled=True, auth_unconfigured=False),
            "/auth/guest?next=%2Fnotes%2F",
        )
        self.assertEqual(
            notes_surface.start_url_for(auth_enabled=True, guest_enabled=False, auth_unconfigured=False),
            "/login?next=%2Fnotes%2F",
        )
        self.assertEqual(
            notes_surface.start_url_for(auth_enabled=False, guest_enabled=True, auth_unconfigured=False),
            "/login?next=%2Fnotes%2F",
        )
        self.assertEqual(notes_surface.sign_in_url(), "/login?next=%2Fnotes%2F")
        self.assertEqual(
            notes_surface.start_url_for(
                auth_enabled=True, guest_enabled=True, auth_unconfigured=False,
                next_path="/notes/",
            ),
            "/auth/guest?next=%2Fnotes%2F",
        )

    def test_surface_choice_matrix(self):
        base = dict(authenticated=False, guest=False, auth_enabled=True, auth_unconfigured=False)
        self.assertEqual(notes_surface.surface_for(**base), "landing")
        self.assertEqual(notes_surface.surface_for(**dict(base, authenticated=True)), "app")
        self.assertEqual(notes_surface.surface_for(**dict(base, guest=True)), "app")
        self.assertEqual(notes_surface.surface_for(**dict(base, force_landing=True)), "landing")
        self.assertEqual(
            notes_surface.surface_for(**dict(base, auth_enabled=False, auth_unconfigured=False)),
            "app",
        )
        self.assertEqual(
            notes_surface.surface_for(**dict(base, auth_enabled=False, auth_unconfigured=True)),
            "landing",
        )
        self.assertEqual(
            notes_surface.surface_for(**dict(base, authenticated=True, force_landing=True)),
            "landing",
        )

    def test_app_shell_mounts_studio_without_workspace_chrome(self):
        html = notes_surface.render_app(app_base="https://zivo.fyi", site_base="https://zivo.fyi/site")
        self.assertNotIn("{{", html)
        self.assertIn("<title>Notes studio | Zivo Notes</title>", html)
        self.assertIn('id="pageNotes"', html)
        self.assertIn('data-page="notes"', html)
        self.assertIn('data-surface="notes"', html)
        self.assertIn('class="notes-top"', html)
        self.assertIn('class="notes-foot"', html)
        self.assertIn('<a class="notes-skip" href="#pageNotes">Skip to notes</a>', html)
        self.assertIn("/notes.css", html)
        self.assertIn("/notes.js", html)
        self.assertIn("/notes/assets/notes-app.css", html)
        self.assertIn("/notes/assets/notes-surface.js", html)
        self.assertIn("/features/eta_client.js", html)
        self.assertIn('href="https://zivo.fyi/notes/"', html)
        self.assertIn('id="toast"', html)
        self.assertIn('data-notes-theme-toggle', html)
        self.assertIn('data-notes-account', html)
        # Helper script must define toast and pageHeader before notes.js boots.
        self.assertLess(html.index("/features/eta_client.js"), html.index("/notes.js"))
        self.assertLess(html.index("/notes/assets/notes-surface.js"), html.index("/notes.js"))
        self.assertNotIn("historySidebar", html)
        self.assertNotIn('class="topbar"', html)
        self.assertNotIn("composer-wrap", html)
        self.assertNotIn("mobile-page-strip", html)
        for dash_code in LONG_DASHES:
            self.assertNotIn(chr(dash_code), html)

    def test_assets_exist_and_are_clean(self):
        for path, (name, ctype) in notes_surface.NOTES_ASSETS.items():
            target = notes_surface.ASSET_DIR / name
            self.assertTrue(target.is_file(), path)
            self.assertTrue(ctype.startswith("text/css") or ctype.startswith("application/javascript"), path)
            text = target.read_text(encoding="utf-8")
            for dash_code in LONG_DASHES:
                self.assertNotIn(chr(dash_code), text, name)
            if name == "notes-surface.js":
                self.assertIn("data-notes-theme-toggle", text)
                self.assertIn("pageHeader", text)
                self.assertIn("ZivoNotes", text)
                self.assertIn("data-notes-account", text)
            if name.endswith(".css"):
                self.assertIn("border-radius", text, name)
                self.assertIn("Inter", text, name)
                self.assertIn("#9e4422", text, name)
                self.assertIn("#ffffff", text, name)
                self.assertNotIn("url(http", text, name)

    def test_notes_js_supports_standalone_shell(self):
        js = (ROOT / "web" / "notes.js").read_text(encoding="utf-8")
        for needle in ("standaloneShell", "dataset.surface === 'notes'", "Download PDF", "ns-pdf-btn", "standalone"):
            self.assertIn(needle, js, needle)


class NotesSurfaceHttpTests(unittest.TestCase):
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
        # Local single-user server (no hosted auth gate) serves the app at /notes/.
        status, headers, body = self._get("/notes/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers.get("content-type", ""))
        self.assertIn('id="pageNotes"', body)
        self.assertIn('data-surface="notes"', body)
        self.assertIn("Notes studio | Zivo Notes", body)
        # Preview override renders the public landing for signed-out hosting.
        status, headers, body = self._get("/notes/?preview=landing")
        self.assertEqual(status, 200)
        self.assertIn("Zivo Notes | Any source to handwritten notes and PDF", body)
        self.assertIn("Photosynthesis", body)
        self.assertEqual(body.count("{{"), 0)
        # /notes without slash redirects to /notes/.
        status, headers, _ = self._get("/notes")
        self.assertIn(status, (301, 302))
        self.assertEqual(headers.get("location"), "/notes/")
        # Static assets.
        for path, (_, ctype) in notes_surface.NOTES_ASSETS.items():
            status, headers, body = self._get(path)
            self.assertEqual(status, 200, path)
            self.assertTrue(headers.get("content-type", "").startswith(ctype.split(";")[0]), path)
        for path in ("/notes.js", "/notes.css", "/features/eta_client.js"):
            status, headers, _ = self._get(path)
            self.assertEqual(status, 200, path)
        status, _, _ = self._get("/notes/assets/../app.html")
        self.assertEqual(status, 404)
        # The workspace still embeds the same notes studio page for /?page=notes.
        status, _, body = self._get("/")
        self.assertEqual(status, 200)
        self.assertIn('id="pageNotes"', body)
        self.assertIn('data-page-link="notes"', body)

    def test_signed_out_visitors_see_landing_when_auth_enabled(self):
        with mock.patch.object(self.tutor_app.google_auth, "enabled", return_value=True), \
                mock.patch.object(self.tutor_app, "_guest_access_enabled", return_value=False):
            status, _, body = self._get("/notes/")
        self.assertEqual(status, 200)
        self.assertIn("Zivo Notes | Any source to handwritten notes and PDF", body)
        self.assertIn('href="/login?next=%2Fnotes%2F"', body)
        self.assertNotIn('id="pageNotes"', body)


if __name__ == "__main__":
    unittest.main()
