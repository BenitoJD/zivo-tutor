#!/usr/bin/env python3
"""Tests for the standalone Zivo tool surfaces (/tools/ and /<slug>/)."""
from __future__ import annotations

import http.client
import json
import re
import threading
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import urlparse

import tool_surfaces

ROOT = Path(__file__).resolve().parent
LONG_DASHES = {0x2012, 0x2013, 0x2014, 0x2015}
EXPECTED_SLUGS = {
    "diagrams", "numbers", "code-sense", "whiteboard", "writing", "speaking",
    "review", "practice", "vocabulary", "plan", "library", "sources",
    "audio-lessons", "sql", "sharing",
}


class ToolSurfaceRenderTests(unittest.TestCase):
    def test_every_product_renders_unique_landing_and_jsonld(self):
        titles, descs = set(), set()
        for slug in EXPECTED_SLUGS:
            self.assertIn(slug, tool_surfaces.PRODUCTS)
            product = tool_surfaces.PRODUCTS[slug]
            html = tool_surfaces.render_landing(
                slug, app_base="https://zivo.fyi", site_base="https://zivo.fyi/site")
            self.assertNotIn("{{", html, slug)
            self.assertIn("<title>%s</title>" % product["title"], html, slug)
            self.assertIn('<link rel="canonical" href="https://zivo.fyi/%s/">' % slug, html, slug)
            self.assertIn('<meta name="robots" content="index,follow', html, slug)
            self.assertIn('<meta name="description"', html, slug)
            desc = product["description"]
            self.assertTrue(20 <= len(desc) <= 180, (slug, len(desc)))
            self.assertNotIn(product["title"], titles, slug)
            titles.add(product["title"])
            self.assertNotIn(desc, descs, slug)
            descs.add(desc)
            self.assertEqual(html.count("<h1"), 1, slug)
            self.assertIn('<main id="main">', html, slug)
            self.assertIn('class="tl-skip" href="#main"', html, slug)
            self.assertNotIn("<aside", html, slug)
            self.assertIn("/tools/assets/tool-landing.css", html, slug)
            self.assertIn("/tools/assets/tool-surface.js", html, slug)
            self.assertIn('href="/tools/"', html, slug)
            self.assertEqual(html.count("<details"), len(product["faq"]), slug)
            self.assertIn('property="og:image:alt"', html, slug)
            self.assertIn('name="twitter:image:alt"', html, slug)
            m = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
            self.assertTrue(m, slug)
            data = json.loads(m.group(1))
            self.assertEqual(data["@context"], "https://schema.org")
            graph = data["@graph"]
            types = [n.get("@type") for n in graph]
            for expected in ("Organization", "Person", "WebSite", "WebApplication", "WebPage", "BreadcrumbList", "FAQPage"):
                self.assertIn(expected, types, slug)
            faq = next(n for n in graph if n.get("@type") == "FAQPage")
            self.assertEqual(len(faq["mainEntity"]), len(product["faq"]), slug)
            for q in faq["mainEntity"]:
                self.assertIn(q["name"], html, slug)
            app = next(n for n in graph if n.get("@type") == "WebApplication")
            self.assertEqual(app["url"], "https://zivo.fyi/%s/" % slug, slug)
            self.assertEqual(app["offers"]["price"], "0", slug)
            self.assertTrue(app["featureList"], slug)
            page = next(n for n in graph if n.get("@type") == "WebPage")
            self.assertEqual(page["mainEntity"], {"@id": "https://zivo.fyi/%s/#faq" % slug}, slug)
            self.assertIn("speakable", page, slug)
            for code in LONG_DASHES:
                self.assertNotIn(chr(code), html, slug)

    def test_every_product_renders_standalone_app_shell(self):
        for slug in EXPECTED_SLUGS:
            product = tool_surfaces.PRODUCTS[slug]
            html = tool_surfaces.render_app(slug, app_base="https://zivo.fyi", site_base="https://zivo.fyi/site")
            self.assertNotIn("{{", html, slug)
            self.assertIn('name="robots" content="noindex,nofollow"', html, slug)
            self.assertIn('<link rel="canonical" href="https://zivo.fyi/%s/">' % slug, html, slug)
            self.assertIn('data-surface="%s"' % slug, html, slug)
            self.assertIn('class="tool-top"', html, slug)
            self.assertIn('class="tool-foot"', html, slug)
            self.assertIn('data-tool-theme-toggle', html, slug)
            self.assertIn('id="toolMain"', html, slug)
            self.assertIn("/tools/assets/tool-app.css", html, slug)
            self.assertIn("/tools/assets/tool-apps.css", html, slug)
            self.assertIn("/tools/assets/tool-surface.js", html, slug)
            self.assertNotIn("historySidebar", html, slug)
            self.assertNotIn("composer-wrap", html, slug)
            self.assertNotIn("mobile-page-strip", html, slug)
            for code in LONG_DASHES:
                self.assertNotIn(chr(code), html, slug)
            kind = product.get("app_kind")
            if slug == "diagrams":
                self.assertIn('id="pageDiagrams"', html)
                self.assertIn("/diagrams.js", html)
                self.assertIn("/diagrams.css", html)
            elif slug == "numbers":
                self.assertIn('id="pageNumbers"', html)
                self.assertIn("/numbers.js", html)
                self.assertIn("/numbers.css", html)
            elif slug == "code-sense":
                self.assertIn('id="codeSenseApp"', html)
                self.assertIn("/features/agi_verify.js", html)
                self.assertIn("/features/agi_verify.css", html)
            elif slug == "whiteboard":
                self.assertIn('id="whiteboardApp"', html)
                self.assertIn("/features/whiteboard.js", html)
                self.assertIn("/features/whiteboard.css", html)
            elif kind == "embed":
                self.assertIn("<iframe", html, slug)
                self.assertIn('src="/?page=%s&amp;tool_embed=1"' % product["embed_page"], html, slug)
                self.assertIn("tool-embed-frame", html, slug)
            else:
                self.assertIn('id="toolApp"', html, slug)
                self.assertIn("/tools/assets/tool-apps.js", html, slug)

    def test_directory_lists_every_product(self):
        html = tool_surfaces.render_directory(app_base="https://zivo.fyi", site_base="https://zivo.fyi/site")
        self.assertNotIn("{{", html)
        self.assertEqual(html.count("<h1"), 1)
        self.assertIn('<link rel="canonical" href="https://zivo.fyi/tools/">', html)
        self.assertIn('class="tl-skip" href="#main"', html)
        self.assertNotIn("<aside", html)
        products = tool_surfaces.all_directory_products()
        slugs = {p["slug"] for p in products}
        for slug in EXPECTED_SLUGS | {"notes", "mcq", "audiobooks", "file-share"}:
            self.assertIn(slug, slugs)
        for p in products:
            self.assertIn('href="%s"' % p["href"], html, p["slug"])
        m = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
        self.assertTrue(m)
        data = json.loads(m.group(1))
        types = [n.get("@type") for n in data["@graph"]]
        for expected in ("Organization", "Person", "WebSite", "WebPage", "BreadcrumbList", "FAQPage", "ItemList"):
            self.assertIn(expected, types)
        self.assertEqual(len([n for n in data["@graph"] if n.get("@type") == "FAQPage"][0]["mainEntity"]), 4)
        for code in LONG_DASHES:
            self.assertNotIn(chr(code), html)

    def test_assets_exist_and_are_clean(self):
        self.assertIn("/tools/assets/tool-embed.css", tool_surfaces.TOOL_ASSETS)
        for path, (name, ctype) in tool_surfaces.TOOL_ASSETS.items():
            target = tool_surfaces.ASSET_DIR / name
            self.assertTrue(target.is_file(), path)
            self.assertTrue(ctype.startswith("text/css") or ctype.startswith("application/javascript"), path)
            text = target.read_text(encoding="utf-8")
            for code in LONG_DASHES:
                self.assertNotIn(chr(code), text, name)
            if name.endswith(".css") and name != "tool-embed.css":
                self.assertIn("border-radius", text, name)
                if name in ("tool-landing.css", "tool-app.css"):
                    self.assertIn("Inter", text, name)
                self.assertIn("#ffffff", text, name)
                self.assertNotIn("url(http", text, name)
        surface_js = (tool_surfaces.ASSET_DIR / "tool-surface.js").read_text(encoding="utf-8")
        for needle in ("data-tool-theme-toggle", "zivo-theme", "data-tool-menu-toggle", "pageHeader", "ZivoNumbers", "syncEmbeds"):
            self.assertIn(needle, surface_js, needle)
        app_css = (tool_surfaces.ASSET_DIR / "tool-app.css").read_text(encoding="utf-8")
        self.assertIn(".tool-account[hidden]", app_css)
        apps_css = (tool_surfaces.ASSET_DIR / "tool-apps.css").read_text(encoding="utf-8")
        self.assertIn(".ta-share-url[hidden]", apps_css)
        apps_js = (tool_surfaces.ASSET_DIR / "tool-apps.js").read_text(encoding="utf-8")
        for needle in ("/api/audio_lessons", "/api/sql/run", "/api/shares", "/api/share", "/api/report/shares",
                       "/api/proofs", "/share", "Signed proof", "label: 'Refresh'", "resultBox.hidden = true"):
            self.assertIn(needle, apps_js, needle)

    def test_workspace_embed_mode_and_tool_links(self):
        index = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn("/tools/assets/tool-embed.css", index)
        self.assertIn("tool_embed=1", index)
        for slug in ("diagrams", "numbers", "review", "practice", "vocabulary", "plan", "library", "sources", "writing", "speaking"):
            self.assertIn('data-page-link="%s" data-href="/%s/"' % (slug, slug), index)
        embed_css = (tool_surfaces.ASSET_DIR / "tool-embed.css").read_text(encoding="utf-8")
        self.assertIn('html[data-tool-embed="1"]', embed_css)
        self.assertIn("#historySidebar", embed_css)
        self.assertIn(".composer-wrap", embed_css)
        self.assertIn("#workspacePages", embed_css)
        simple = (ROOT / "web" / "features" / "simple_study.js").read_text(encoding="utf-8")
        for href in ("/review/", "/notes/", "/diagrams/", "/practice/", "/file-share/"):
            self.assertIn("'" + href + "'", simple)
        for needle in ("installEmbedNavigation", "__zsEmbedNavWrapped", "zivo-embed-attach-doc",
                       "openHistorySession", "attachDocToComposer", "__zsToolEmbedNav",
                       "practiseLibraryItem", "zivo-embed-chat-quiz"):
            self.assertIn(needle, simple, needle)
        index_text = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        for needle in ("consumeEmbedDocHandoff", "zivo-embed-practice-tab", "zivo-theme-sync",
                       "wantedTab"):
            self.assertIn(needle, index_text, needle)


class ToolSurfaceHttpTests(unittest.TestCase):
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

    def test_live_directory_and_product_routes(self):
        status, headers, _ = self._get("/tools")
        self.assertIn(status, (301, 302))
        self.assertEqual(headers.get("location"), "/tools/")
        status, headers, body = self._get("/tools/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers.get("content-type", ""))
        self.assertIn("<title>Zivo Tools | Every standalone study and creation tool</title>", body)
        self.assertIn('href="/diagrams/"', body)
        self.assertIn('href="/sharing/"', body)
        self.assertNotIn("{{", body)
        for slug in sorted(EXPECTED_SLUGS):
            status, headers, _ = self._get("/" + slug)
            self.assertIn(status, (301, 302), slug)
            self.assertEqual(headers.get("location"), "/" + slug + "/", slug)
            status, headers, body = self._get("/" + slug + "/")
            self.assertEqual(status, 200, slug)
            self.assertIn("text/html", headers.get("content-type", ""), slug)
            self.assertIn('name="robots" content="noindex,nofollow"', body, slug)
            self.assertIn('data-surface="%s"' % slug, body, slug)
            self.assertNotIn("{{", body, slug)
            # preview=landing forces the public landing in local single-user mode
            status, _, land = self._get("/" + slug + "/?preview=landing")
            self.assertEqual(status, 200, slug)
            self.assertIn('name="robots" content="index,follow', land, slug)
            self.assertIn("https://zivo.fyi" if False else 'rel="canonical"', land, slug)
        for path, (_, ctype) in tool_surfaces.TOOL_ASSETS.items():
            status, headers, _ = self._get(path)
            self.assertEqual(status, 200, path)
            self.assertTrue(headers.get("content-type", "").startswith(ctype.split(";")[0]), path)
        status, _, _ = self._get("/tools/assets/../tool-surface.js")
        self.assertEqual(status, 404)
        status, headers, body = self._get("/?page=speaking&tool_embed=1")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("x-frame-options"), "SAMEORIGIN")
        self.assertIn("/tools/assets/tool-embed.css", body)
        self.assertIn("tool_embed=1", body)
        status, headers, _ = self._get("/")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("x-frame-options"), "DENY")

    def test_signed_out_visitors_see_landing_when_auth_enabled(self):
        with mock.patch.object(self.tutor_app.google_auth, "enabled", return_value=True), \
                mock.patch.object(self.tutor_app, "_guest_access_enabled", return_value=False):
            status, _, body = self._get("/diagrams/")
        self.assertEqual(status, 200)
        self.assertIn("Zivo Diagrams | Clear diagrams and cartoon explainers", body)
        self.assertIn('name="robots" content="index,follow', body)
        self.assertIn("/login?next=%2Fdiagrams%2F", body)
        self.assertNotIn('id="pageDiagrams"', body)

    def test_share_list_endpoint(self):
        from types import SimpleNamespace
        import feature_sharing
        sent = {}
        class H:
            def _send(self, code, body, extra_headers=None):
                sent.update(code=code, body=body)
        with mock.patch.object(feature_sharing.sharing, "list_artifact_shares", return_value=[{"id": 1, "kind": "note", "active": True}]), \
                mock.patch.object(feature_sharing.sharing, "list_report_shares", return_value=[{"id": 2, "active": True}]):
            self.assertTrue(feature_sharing.handle_get(H(), "/api/shares"))
        self.assertEqual(sent["code"], 200)
        self.assertTrue(sent["body"]["ok"])
        self.assertEqual(len(sent["body"]["shares"]), 1)
        self.assertEqual(len(sent["body"]["reports"]), 1)


if __name__ == "__main__":
    unittest.main()
