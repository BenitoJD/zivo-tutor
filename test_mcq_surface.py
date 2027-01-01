#!/usr/bin/env python3
"""Tests for the standalone Zivo MCQ product surface at /mcq/."""
from __future__ import annotations

import http.client
import json
import re
import tempfile
import threading
import unittest
from pathlib import Path

import mcq_surface

ROOT = Path(__file__).resolve().parent
LONG_DASHES = {0x2012, 0x2013, 0x2014, 0x2015}


class McqSurfaceRenderTests(unittest.TestCase):
    def test_landing_renders_live_catalog(self):
        html = mcq_surface.render_landing(
            app_base="https://zivo.fyi", site_base="https://zivo.fyi/site",
            start_url="/auth/guest?next=%2Fmcq%2F",
        )
        self.assertIn("<title>Zivo MCQ | Exam practice with instant answers</title>", html)
        self.assertIn('<link rel="canonical" href="https://zivo.fyi/mcq/">', html)
        self.assertIn("<h1>Prepare for <em>what's next.</em></h1>", html)
        self.assertNotIn("{{", html)
        facts = mcq_surface.catalog_facts()
        live_subjects = [r for r in facts["subject_rows"] if int(r.get("count") or 0) > 0]
        self.assertEqual(html.count('class="m-exam-row '), facts["exams"])
        self.assertEqual(html.count('class="m-how-step"'), 4)
        self.assertGreaterEqual(html.count("<details"), 5)
        self.assertIn("data-mcq-demo", html)
        self.assertIn('data-source-url="/site/mcq/source/constitution-fundamental-rights/"', html)
        self.assertIn("data-fb-source", html)
        self.assertIn("Read the source", html)
        self.assertIn('href="/auth/guest?next=%2Fmcq%2F"', html)
        self.assertIn("/mcq/assets/mcq-landing.css", html)
        self.assertIn("/mcq/assets/mcq-surface.js", html)
        self.assertIn("UPSC Civil Services - Prelims", html)
        self.assertNotIn("UPSC Civil Services " + chr(0x2014) + " Prelims", html)
        self.assertIn(str(facts["items"]), html)
        self.assertIn(str(facts["exams"]), html)
        self.assertIn(str(facts["subjects"]), html)
        self.assertIn(str(facts["topics"]), html)
        self.assertIn('data-mcq-breakdown-toggle', html)
        self.assertIn('id="mcqBreakdown"', html)
        self.assertEqual(html.count('class="m-breakdown-col"'), 3)
        self.assertEqual(
            html.count('class="m-breakdown-row"'),
            len(facts["exam_rows"]) + len(live_subjects) + len(facts["topic_rows"]),
        )
        self.assertIn('data-breakdown-kind="exam"', html)
        self.assertIn('data-breakdown-kind="subject"', html)
        self.assertIn('data-breakdown-kind="topic"', html)
        self.assertIn("Every question, broken down.", html)
        self.assertNotIn(chr(0x2014), html)
        self.assertNotIn(chr(0x2013), html)
        # JSON-LD must survive token replacement as valid JSON.
        m = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
        self.assertTrue(m, "landing JSON-LD missing")
        data = json.loads(m.group(1))
        self.assertEqual(data["@context"], "https://schema.org")
        graph = data["@graph"]
        self.assertTrue(any(n.get("@type") == "FAQPage" for n in graph))
        self.assertTrue(any(n.get("@id") == "https://zivo.fyi/mcq/#page" for n in graph))
        faq = next(n for n in graph if n.get("@type") == "FAQPage")
        self.assertGreaterEqual(len(faq["mainEntity"]), 5)

    def test_landing_sample_randomizes_option_order_and_notes(self):
        seed = json.loads((mcq_surface.ROOT / "catalog_seed.json").read_text(encoding="utf-8"))
        demo, _library = mcq_surface._sample_items(seed)
        self.assertIsNotNone(demo)
        correct_text = demo["options"][int(demo["answer"])]
        seen = set()
        for _ in range(120):
            ctx = mcq_surface._item_context(demo, seed)
            self.assertEqual(ctx["options"][ctx["answer_idx"]], correct_text)
            if ctx["notes"]:
                self.assertTrue(ctx["notes"][ctx["answer_idx"]].lower().startswith("correct"))
            seen.add(ctx["answer_idx"])
        self.assertEqual(seen, {0, 1, 2, 3})

    def test_landing_start_url_follows_guest_access(self):
        self.assertEqual(
            mcq_surface.start_url_for(auth_enabled=True, guest_enabled=True, auth_unconfigured=False),
            "/auth/guest?next=%2Fmcq%2F",
        )
        self.assertEqual(
            mcq_surface.start_url_for(auth_enabled=True, guest_enabled=False, auth_unconfigured=False),
            "/login?next=%2Fmcq%2F",
        )
        self.assertEqual(
            mcq_surface.start_url_for(auth_enabled=False, guest_enabled=True, auth_unconfigured=False),
            "/login?next=%2Fmcq%2F",
        )
        self.assertEqual(mcq_surface.sign_in_url(), "/login?next=%2Fmcq%2F")

    def test_current_affairs_app_surface_and_targeted_signin(self):
        html = mcq_surface.render_app(
            app_base="https://zivo.fyi", site_base="https://zivo.fyi/site", current_affairs=True
        )
        self.assertIn('data-mcq-view="current-affairs"', html)
        self.assertIn("<title>Current affairs | Zivo MCQ</title>", html)
        self.assertIn('href="/mcq/current-affairs/" class="is-current"', html)
        self.assertIn("Daily current affairs", html)
        self.assertEqual(
            mcq_surface.start_url_for(
                auth_enabled=True, guest_enabled=True, auth_unconfigured=False,
                next_path="/mcq/current-affairs/",
            ),
            "/auth/guest?next=%2Fmcq%2Fcurrent-affairs%2F",
        )

    def test_surface_choice_matrix(self):
        base = dict(authenticated=False, guest=False, auth_enabled=True, auth_unconfigured=False)
        self.assertEqual(mcq_surface.surface_for(**base), "landing")
        self.assertEqual(mcq_surface.surface_for(**dict(base, authenticated=True)), "app")
        self.assertEqual(mcq_surface.surface_for(**dict(base, guest=True)), "app")
        self.assertEqual(mcq_surface.surface_for(**dict(base, force_landing=True)), "landing")
        self.assertEqual(
            mcq_surface.surface_for(**dict(base, auth_enabled=False, auth_unconfigured=False)),
            "app",
        )
        self.assertEqual(
            mcq_surface.surface_for(**dict(base, auth_enabled=False, auth_unconfigured=True)),
            "landing",
        )
        self.assertEqual(
            mcq_surface.surface_for(**dict(base, authenticated=True, force_landing=True)),
            "landing",
        )

    def test_landing_escapes_untrusted_seed_copy(self):
        original = mcq_surface.SEED_PATH
        seed = {
            "subjects": [{"slug": "polity", "title": "Polity"}],
            "exams": [{"slug": "demo", "title": "<script>alert(1)</script>", "category": "<b>x</b>", "subjects": ["polity"]}],
            "topics": [{"slug": "rights", "title": "Rights", "subject": "polity"}],
            "items": [{
                "slug": "rights-demo",
                "topic": "rights",
                "stem": "Which <i>Article</i> is safe?",
                "options": ["<b>A</b>", "B", "C", "D"],
                "answer": 0,
                "explanation": {
                    "core": "A <script>x</script> core",
                    "option_notes": ["Correct <img src=x>", "Wrong", "Wrong", "Wrong"],
                    "takeaway": "Keep <svg> out",
                },
                "source_ref": {"label": "Source <tag>"},
            }, {
                "slug": "rights-second",
                "topic": "rights",
                "stem": "Second <b>question</b>?",
                "options": ["One", "Two", "Three", "Four"],
                "answer": 1,
                "explanation": {"core": "Core two", "takeaway": "Take two", "option_notes": ["", "Correct", "", ""]},
                "source_ref": {"label": "Source two"},
            }],
        }
        try:
            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as fh:
                json.dump(seed, fh)
                temp_path = Path(fh.name)
            mcq_surface.SEED_PATH = temp_path
            html = mcq_surface.render_landing(
                app_base="https://zivo.fyi", site_base="https://zivo.fyi/site",
            )
        finally:
            mcq_surface.SEED_PATH = original
            try:
                temp_path.unlink()
            except Exception:
                pass
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertNotIn("<b>x</b>", html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)
        self.assertNotIn("<img src=x>", html)
        self.assertNotIn("<svg>", html)
        self.assertIn("&lt;b&gt;A&lt;/b&gt;", html)
        # Only the two real inline scripts (theme boot + JSON-LD) should exist.
        self.assertEqual(len(re.findall(r"<script(?:\s[^>]*)?>", html)), 3)

    def test_app_shell_mounts_prep_without_workspace_chrome(self):
        html = mcq_surface.render_app(app_base="https://zivo.fyi", site_base="https://zivo.fyi/site")
        self.assertNotIn("{{", html)
        self.assertIn('id="pagePrepare"', html)
        self.assertIn('data-page="prepare"', html)
        self.assertIn('data-surface="mcq"', html)
        self.assertIn('class="mcq-top"', html)
        self.assertIn('class="mcq-foot"', html)
        self.assertIn("/features/prep.css", html)
        self.assertIn("/features/prep.js", html)
        self.assertIn("/features/tinyasr_client.js", html)
        self.assertIn("/mcq/assets/mcq-app.css", html)
        self.assertIn("/mcq/assets/mcq-surface.js", html)
        self.assertIn("/mcq/assets/mcq-coach.css", html)
        self.assertIn("/mcq/assets/mcq-coach.js", html)
        self.assertIn('id="mcqCoach"', html)
        self.assertIn('id="coachLauncher"', html)
        self.assertIn('id="coachHideBtn"', html)
        self.assertIn('id="coachGrab"', html)
        self.assertIn('id="coachSizeBtn"', html)
        self.assertIn('id="coachMicBtn"', html)
        self.assertIn('id="coachMicLive"', html)
        self.assertIn('aria-label="Speak your question"', html)
        # The on-device speech client must load before the coach script uses it.
        self.assertLess(html.index("/features/tinyasr_client.js"), html.index("/mcq/assets/mcq-coach.js"))
        self.assertIn('href="https://zivo.fyi/mcq/"', html)
        self.assertNotIn("historySidebar", html)
        self.assertNotIn('class="topbar"', html)
        self.assertNotIn("composer-wrap", html)
        self.assertNotIn("mobile-page-strip", html)
        for dash_code in LONG_DASHES:
            self.assertNotIn(chr(dash_code), html)

    def test_assets_exist_and_are_clean(self):
        for path, (name, ctype) in mcq_surface.MCQ_ASSETS.items():
            target = mcq_surface.ASSET_DIR / name
            self.assertTrue(target.is_file(), path)
            self.assertTrue(ctype.startswith("text/css") or ctype.startswith("application/javascript"), path)
            text = target.read_text(encoding="utf-8")
            for dash_code in LONG_DASHES:
                self.assertNotIn(chr(dash_code), text, name)
            if name == "mcq-surface.js":
                self.assertIn("data-mcq-breakdown-toggle", text)
                self.assertIn("data-mcq-breakdown-close", text)
            if name.endswith(".css"):
                # Studio theme contract: soft grey canvas, rounded cards, clay accent, local assets only.
                if name in ("mcq-landing.css", "mcq-app.css"):
                    self.assertIn("#f6f5f0", text, name)
                self.assertIn("border-radius", text, name)
                self.assertIn("Inter", text, name)
                self.assertIn("#9e4422", text, name)
                self.assertNotIn("url(http", text, name)
                self.assertNotIn("height: 3px", text, name)



class McqSurfaceHttpTests(unittest.TestCase):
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

    def test_live_landing_app_assets_and_legacy_redirects(self):
        # Local single-user server (no hosted auth gate) serves the app at /mcq/.
        status, headers, body = self._get("/mcq/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers.get("content-type", ""))
        self.assertIn('id="pagePrepare"', body)
        self.assertIn('data-surface="mcq"', body)
        self.assertIn("Practice | Zivo MCQ", body)
        status, headers, body = self._get("/site/mcq/source/constitution-fundamental-rights/")
        self.assertEqual(status, 200)
        self.assertIn("Read the source", body)
        self.assertIn("Zivo curated original study notes", body)
        self.assertIn("Questions from this source", body)
        status, headers, body = self._get("/mcq/current-affairs/")
        self.assertEqual(status, 200)
        self.assertIn("Current affairs | Zivo MCQ", body)
        self.assertIn('data-mcq-view="current-affairs"', body)
        self.assertIn("Current affairs", body)
        status, headers, _ = self._get("/mcq/current-affairs")
        self.assertIn(status, (301, 302))
        self.assertEqual(headers.get("location"), "/mcq/current-affairs/")
        # Preview override renders the public landing for visual QA and signed-out hosting.
        status, headers, body = self._get("/mcq/?preview=landing")
        self.assertEqual(status, 200)
        self.assertIn("Zivo MCQ | Exam practice with instant answers", body)
        self.assertIn("data-mcq-demo", body)
        self.assertIn('class="m-exam-row ', body)
        self.assertEqual(body.count("{{"), 0)
        # Static assets.
        for path, (_, ctype) in mcq_surface.MCQ_ASSETS.items():
            status, headers, body = self._get(path)
            self.assertEqual(status, 200, path)
            self.assertTrue(headers.get("content-type", "").startswith(ctype.split(";")[0]), path)
        status, _, _ = self._get("/mcq/assets/../app.html")
        self.assertEqual(status, 404)
        # Legacy in-app links now land at the dedicated product URL.
        for old in ("/prep", "/prep/", "/?page=prepare"):
            status, headers, _ = self._get(old)
            self.assertIn(status, (301, 302), old)
            self.assertEqual(headers.get("location"), "/mcq/", old)
        # The workspace no longer embeds the practice desk or lists it as a tool.
        status, _, body = self._get("/")
        self.assertEqual(status, 200)
        self.assertNotIn('id="pagePrepare"', body)
        self.assertNotIn('data-page-link="prepare"', body)
        # Manifest shortcut points at the product URL.
        status, _, manifest = self._get("/manifest.webmanifest")
        self.assertEqual(status, 200)
        data = json.loads(manifest)
        urls = [item.get("url") for item in data.get("shortcuts", [])]
        self.assertIn("/mcq/", urls)
        self.assertNotIn("/?page=prepare", urls)


if __name__ == "__main__":
    unittest.main()
