#!/usr/bin/env python3
"""Accessibility, SEO and GEO contract tests for public surfaces and app shells."""
from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

import audiobooks_surface
import file_share_surface
import mcq_surface

ROOT = Path(__file__).resolve().parent
SITE = ROOT / "site"
PUBLIC_PAGES = [
    "index.html", "how-it-works/index.html", "compare/index.html", "pricing/index.html",
    "faq/index.html", "privacy/index.html", "terms/index.html", "about/index.html",
    "contact/index.html",
]


def contrast(fg: str, bg: str) -> float:
    def lum(value: str) -> float:
        h = value.lstrip("#")
        r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))

        def f(c: float) -> float:
            return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

        return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)
    a, b = sorted((lum(fg), lum(bg)), reverse=True)
    return (a + 0.05) / (b + 0.05)


def jsonld_nodes(html: str):
    nodes = []
    for raw in re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S):
        data = json.loads(raw)
        graph = data.get("@graph")
        if isinstance(graph, list):
            nodes.extend(graph)
        else:
            nodes.append(data)
    return nodes


class AccessibilityAndSeoContractTests(unittest.TestCase):
    def test_pages_allow_zoom_and_keep_basic_landmarks(self):
        files = list(SITE.rglob("*.html")) + [
            ROOT / "web" / "index.html", ROOT / "web" / "login.html",
            ROOT / "web" / "mcq" / "landing.html", ROOT / "web" / "mcq" / "app.html",
            ROOT / "web" / "notes" / "landing.html", ROOT / "web" / "notes" / "app.html",
            ROOT / "web" / "audiobooks" / "landing.html", ROOT / "web" / "audiobooks" / "app.html",
            ROOT / "web" / "file-share" / "landing.html", ROOT / "web" / "file-share" / "app.html",
        ]
        for path in files:
            text = path.read_text(encoding="utf-8")
            self.assertNotRegex(text.lower(), r"user-scalable\s*=\s*no|maximum-scale\s*=\s*1(?:[.,\d]*)\b", str(path))
            self.assertIn('<html lang="en"', text, str(path))
        for rel in PUBLIC_PAGES:
            text = (SITE / rel).read_text(encoding="utf-8")
            self.assertRegex(text, r'<a class="skip" href="#main">', rel)
            self.assertIn('id="main"', text, rel)
            self.assertEqual(text.count("<h1"), 1, rel)
            self.assertIn('<main id="main"', text, rel)
        # No nested hero/practice asides on the landing; the corner link lives in a landmark.
        landing = (SITE / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("<aside", landing)
        self.assertNotIn("<aside", (ROOT / "web" / "mcq" / "landing.html").read_text(encoding="utf-8"))

    def test_corner_orb_links_are_inside_navigation_landmarks(self):
        wrapped = 0
        for path in SITE.rglob("*.html"):
            text = path.read_text(encoding="utf-8")
            if 'class="corner-orb"' not in text:
                continue
            wrapped += 1
            self.assertIn('<nav class="corner-orb-nav" aria-label="Ask Zivo quick link">', text, str(path))
            self.assertNotRegex(text, r'</footer>\s*<a class="corner-orb"', str(path))
        self.assertGreaterEqual(wrapped, 80)

    def test_landing_renders_accessible_seo_geo_head_and_jsonld(self):
        html = mcq_surface.render_landing(app_base="https://zivo.fyi", site_base="https://zivo.fyi/site")
        self.assertNotIn("<aside", html)
        self.assertIn('<div class="m-demo" id="demo"', html)
        self.assertIn('<meta property="og:image:width" content="1200">', html)
        self.assertIn('<meta property="og:image:height" content="630">', html)
        self.assertIn('<meta property="og:image:alt"', html)
        self.assertIn('<meta name="twitter:image:alt"', html)
        self.assertIn('<link rel="alternate" type="text/plain" title="Zivo llms.txt" href="https://zivo.fyi/site/llms.txt">', html)
        nodes = jsonld_nodes(html)
        types = [n.get("@type") for n in nodes]
        for expected in ("Organization", "Person", "WebSite", "WebApplication", "WebPage", "BreadcrumbList", "FAQPage"):
            self.assertIn(expected, types)
        org = next(n for n in nodes if n.get("@type") == "Organization")
        site_org = next(n for n in jsonld_nodes((SITE / "index.html").read_text(encoding="utf-8")) if n.get("@type") == "Organization")

        def resolve(value):
            if isinstance(value, str):
                return value.replace("{{APP_BASE}}", "https://zivo.fyi").replace("{{SITE_BASE}}", "https://zivo.fyi/site")
            if isinstance(value, list):
                return [resolve(v) for v in value]
            if isinstance(value, dict):
                return {k: resolve(v) for k, v in value.items()}
            return value

        site_org = resolve(site_org)
        for key in ("@id", "name", "alternateName", "description", "logo", "sameAs", "contactPoint", "founder"):
            self.assertEqual(org.get(key), site_org.get(key), key)
        app = next(n for n in nodes if n.get("@type") == "WebApplication")
        self.assertTrue(app.get("featureList"))
        self.assertEqual(app["offers"]["price"], "0")
        page = next(n for n in nodes if n.get("@type") == "WebPage")
        self.assertEqual(page.get("inLanguage"), "en")
        self.assertIn("speakable", page)
        self.assertEqual(page["mainEntity"], {"@id": "https://zivo.fyi/mcq/#faq"})

    def test_robots_llms_and_social_metadata_cover_public_surfaces(self):
        robots = (SITE / "robots.txt").read_text(encoding="utf-8")
        blocks = [b for b in re.split(r"\n(?=User-agent: )", robots) if b.startswith("User-agent: ")]
        self.assertGreaterEqual(len(blocks), 20)
        for block in blocks:
            self.assertIn("Disallow: /admin", block)
            self.assertIn("Disallow: /api/", block)
        self.assertIn("Content-Signal: search=yes, ai-input=yes, ai-train=yes", robots)
        llms = (SITE / "llms.txt").read_text(encoding="utf-8")
        self.assertIn("Zivo MCQ practice desk", llms)
        self.assertIn("{{APP_BASE}}/mcq/", llms)
        self.assertIn("{{SITE_BASE}}/mcq/", llms)
        self.assertIn("Zivo File share", llms)
        self.assertIn("{{APP_BASE}}/file-share/", llms)
        self.assertIn("Zivo Audiobooks", llms)
        self.assertIn("{{APP_BASE}}/audiobooks/", llms)
        for path in list(SITE.rglob("*.html")):
            if path.name == "404.html":
                continue
            text = path.read_text(encoding="utf-8")
            if 'property="og:image"' not in text:
                continue
            self.assertIn('property="og:image:alt"', text, str(path))
            self.assertIn('name="twitter:image:alt"', text, str(path))
        # FAQ and How it works carry fresh, speakable structured data.
        faq = jsonld_nodes((SITE / "faq" / "index.html").read_text(encoding="utf-8"))
        faq_page = next(n for n in faq if n.get("@type") == "WebPage")
        self.assertIn("speakable", faq_page)
        self.assertEqual(faq_page.get("dateModified"), "2026-12-31")
        how = jsonld_nodes((SITE / "how-it-works" / "index.html").read_text(encoding="utf-8"))
        how_page = next(n for n in how if n.get("@type") == "WebPage")
        self.assertIn("speakable", how_page)

    def test_contrast_tokens_and_cta_band_are_accessible(self):
        self.assertGreaterEqual(contrast("#5d625a", "#f6f5f0"), 4.5)
        self.assertGreaterEqual(contrast("#5d625a", "#ffffff"), 4.5)
        self.assertGreaterEqual(contrast("#676c62", "#f6f5f0"), 4.5)
        self.assertGreaterEqual(contrast("#676c62", "#ffffff"), 4.5)
        self.assertGreaterEqual(contrast("#9a9c91", "#111310"), 4.5)
        self.assertGreaterEqual(contrast("#9a9c91", "#1a1d18"), 4.5)
        self.assertGreaterEqual(contrast("#ffffff", "#9e4422"), 4.5)
        self.assertGreaterEqual(contrast("#8d3f1f", "#ffffff"), 4.5)
        clarity = (SITE / "assets" / "clarity.css").read_text(encoding="utf-8")
        self.assertIn("background: #9e4422;", clarity)
        self.assertIn("--faint: #5d625a;", clarity)
        self.assertNotIn("color: #ffffff !important;\n}\n.cta-band .btn-light:hover {\n  background: rgba(255, 255, 255, 0.28);", clarity)
        blog = (SITE / "assets" / "blog.css").read_text(encoding="utf-8")
        self.assertIn(".blog-cta-band .kicker { margin-bottom: 6px; color: #ffffff; }", blog)

    def test_app_shells_have_landmarks_labels_and_focus_support(self):
        app = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertRegex(app, r'<a[^>]+class="skip-link"[^>]+href="#mainContent"[^>]*>Skip to content</a>')
        self.assertIn('<div class="composer-wrap" role="region" aria-label="Message composer">', app)
        self.assertIn('<link rel="alternate" type="text/plain" title="Zivo llms.txt" href="/site/llms.txt">', app)
        studio_css = (ROOT / "web" / "features" / "studio_theme.css").read_text(encoding="utf-8")
        self.assertIn("focus-visible", studio_css)
        self.assertIn("@media (pointer: coarse)", studio_css)
        login = (ROOT / "web" / "login.html").read_text(encoding="utf-8")
        self.assertIn('<a class="skip" href="#main">Skip to content</a>', login)
        self.assertIn('<main class="auth-main" id="main">', login)
        self.assertNotIn('<section class="auth">', login)
        mcq_app = (ROOT / "web" / "mcq" / "app.html").read_text(encoding="utf-8")
        self.assertIn('<a class="mcq-skip" href="#pagePrepare">Skip to practice</a>', mcq_app)
        self.assertIn('class="coach-mic-live-time" aria-hidden="true"', mcq_app)
        notes_app = (ROOT / "web" / "notes" / "app.html").read_text(encoding="utf-8")
        self.assertIn('<a class="notes-skip" href="#pageNotes">Skip to notes</a>', notes_app)
        self.assertIn('data-surface="notes"', notes_app)
        notes_landing = (ROOT / "web" / "notes" / "landing.html").read_text(encoding="utf-8")
        self.assertIn('<a class="n-skip" href="#main">Skip to content</a>', notes_landing)
        self.assertIn('<main id="main">', notes_landing)
        self.assertEqual(notes_landing.count("<h1"), 1)
        self.assertNotIn("<aside", notes_landing)
        file_share_landing = (ROOT / "web" / "file-share" / "landing.html").read_text(encoding="utf-8")
        self.assertIn('<a class="fh-skip" href="#main">Skip to content</a>', file_share_landing)
        self.assertIn('<main id="main">', file_share_landing)
        self.assertEqual(file_share_landing.count("<h1"), 1)
        self.assertNotIn("<aside", file_share_landing)
        file_share_app = (ROOT / "web" / "file-share" / "app.html").read_text(encoding="utf-8")
        self.assertIn('<a class="fs-skip" href="#main">Skip to content</a>', file_share_app)
        self.assertIn('<main class="fs-main" id="main">', file_share_app)
        self.assertIn('data-surface="file-share"', file_share_app)
        self.assertNotIn("historySidebar", file_share_app)
        self.assertNotIn("composer-wrap", file_share_app)
        self.assertNotIn("<aside", file_share_app)
        # File share landing carries the same accessible SEO/GEO head and entity graph.
        fs_html = file_share_surface.render_landing(
            app_base="https://zivo.fyi", site_base="https://zivo.fyi/site")
        self.assertNotIn("<aside", fs_html)
        ab_landing = (ROOT / "web" / "audiobooks" / "landing.html").read_text(encoding="utf-8")
        self.assertIn('<a class="ab-skip" href="#main">Skip to content</a>', ab_landing)
        self.assertIn('<main id="main">', ab_landing)
        self.assertEqual(ab_landing.count("<h1"), 1)
        self.assertNotIn("<aside", ab_landing)
        ab_app = (ROOT / "web" / "audiobooks" / "app.html").read_text(encoding="utf-8")
        self.assertIn('<a class="ab-skip" href="#pageAudiobooks">Skip to audiobooks</a>', ab_app)
        self.assertIn('data-surface="audiobooks"', ab_app)
        self.assertIn('id="pageAudiobooks"', ab_app)
        self.assertNotIn("historySidebar", ab_app)
        self.assertNotIn("composer-wrap", ab_app)
        ab_html = audiobooks_surface.render_landing(
            app_base="https://zivo.fyi", site_base="https://zivo.fyi/site")
        self.assertNotIn("<aside", ab_html)
        self.assertIn('<meta property="og:image:width" content="1200">', ab_html)
        self.assertIn('<meta property="og:image:height" content="630">', ab_html)
        self.assertIn('<meta property="og:image:alt"', ab_html)
        self.assertIn('<meta name="twitter:image:alt"', ab_html)
        self.assertIn('<link rel="alternate" type="text/plain" title="Zivo llms.txt" href="https://zivo.fyi/site/llms.txt">', ab_html)
        ab_nodes = jsonld_nodes(ab_html)
        ab_types = [n.get("@type") for n in ab_nodes]
        for expected in ("Organization", "Person", "WebSite", "WebApplication", "WebPage", "BreadcrumbList", "FAQPage"):
            self.assertIn(expected, ab_types)
        ab_webapp = next(n for n in ab_nodes if n.get("@type") == "WebApplication")
        self.assertEqual(ab_webapp["url"], "https://zivo.fyi/audiobooks/")
        self.assertTrue(ab_webapp.get("featureList"))
        self.assertEqual(ab_webapp["offers"]["price"], "0")
        ab_page = next(n for n in ab_nodes if n.get("@type") == "WebPage")
        self.assertEqual(ab_page.get("inLanguage"), "en")
        self.assertIn("speakable", ab_page)
        self.assertEqual(ab_page["mainEntity"], {"@id": "https://zivo.fyi/audiobooks/#faq"})
        self.assertIn('<meta property="og:image:width" content="1200">', fs_html)
        self.assertIn('<meta property="og:image:height" content="630">', fs_html)
        self.assertIn('<meta property="og:image:alt"', fs_html)
        self.assertIn('<meta name="twitter:image:alt"', fs_html)
        self.assertIn('<link rel="alternate" type="text/plain" title="Zivo llms.txt" href="https://zivo.fyi/site/llms.txt">', fs_html)
        fs_nodes = jsonld_nodes(fs_html)
        fs_types = [n.get("@type") for n in fs_nodes]
        for expected in ("Organization", "Person", "WebSite", "WebApplication", "WebPage", "BreadcrumbList", "FAQPage"):
            self.assertIn(expected, fs_types)
        fs_app = next(n for n in fs_nodes if n.get("@type") == "WebApplication")
        self.assertEqual(fs_app["url"], "https://zivo.fyi/file-share/")
        self.assertTrue(fs_app.get("featureList"))
        self.assertEqual(fs_app["offers"]["price"], "0")
        fs_page = next(n for n in fs_nodes if n.get("@type") == "WebPage")
        self.assertEqual(fs_page.get("inLanguage"), "en")
        self.assertIn("speakable", fs_page)
        self.assertEqual(fs_page["mainEntity"], {"@id": "https://zivo.fyi/file-share/#faq"})
        prep = (ROOT / "web" / "features" / "prep.js").read_text(encoding="utf-8")
        self.assertNotIn("mk('aside', 'prep-shelf-card')", prep)
        self.assertIn("prep-shelf-card", prep)


if __name__ == "__main__":
    unittest.main()
