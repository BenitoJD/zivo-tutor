#!/usr/bin/env python3
"""Public share assets: /share.css, /share.js and generated SVG Open Graph cards."""
import os
import re
import unittest
import uuid

os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")

import feature_sharing
import history_db
import sharing
import tenant


class _Handler:
    def __init__(self, path="/", headers=None):
        self.path = path
        self.headers = headers or {}
        self.sent = None

    def _send(self, code, body, ctype="application/json", extra_headers=None):
        self.sent = {"code": code, "body": body, "ctype": ctype, "headers": dict(extra_headers or {})}


class ShareCardTests(unittest.TestCase):
    def setUp(self):
        history_db._ensure_auth_tables(force=True)
        self.schema = "ws_og_" + uuid.uuid4().hex[:10]
        tokens = tenant.activate(self.schema, None)
        try:
            history_db.ensure_user_schema(self.schema)
        finally:
            tenant.reset(tokens)
        self.tokens = tenant.activate(self.schema, None)
        sharing.reset_rate_limits()

    def tearDown(self):
        tenant.reset(self.tokens)
        try:
            with history_db._raw_connect("public") as conn:
                conn.execute("DELETE FROM public.share_registry WHERE user_schema = %s", (self.schema,))
                conn.execute('DROP SCHEMA IF EXISTS "%s" CASCADE' % self.schema)
                conn.commit()
        except Exception:
            pass

    def test_svg_card_escapes_and_is_flat(self):
        svg = sharing.render_og_card_svg({
            "kind": "report",
            "title": 'Progress <script>alert(1)</script> \u2014 plan',
            "subtitle": 'Summary "quoted" & <b>bold</b>',
            "stats": ["7 active days", "<bad>"],
        })
        self.assertTrue(svg.startswith("<svg "))
        self.assertIn("<title>Progress &lt;script&gt;alert(1)&lt;/script&gt; - plan</title>", svg)
        self.assertNotIn("<script", svg.lower())
        self.assertNotIn("gradient", svg.lower())
        self.assertNotIn("box-shadow", svg.lower())
        self.assertNotIn("\u2014", svg)
        self.assertIn("SHARED PROGRESS REPORT", svg)

    def test_public_css_js_and_og_card_routes(self):
        note = history_db.save_note(
            title='Cell <script>alert(1)</script> notes', subtitle='Energy sheet', mode='detailed',
            style='student', paper='ruled', kind='notes',
            content={'title': 'Cell <script>alert(1)</script> notes', 'subtitle': 'Energy sheet',
                     'sections': [{'heading': 'Powerhouse', 'points': ['Mitochondria make ATP.']}]},
        )
        share = sharing.create_artifact_share('note', note['id'], expires_days=7)
        token = share['token']
        hcss = _Handler('/share.css')
        self.assertTrue(feature_sharing.handle_pre_auth_get(hcss, '/share.css'))
        self.assertEqual(hcss.sent['code'], 200)
        self.assertIn('text/css', hcss.sent['ctype'])
        self.assertIn('.zsh-page', hcss.sent['body'].decode('utf-8'))
        self.assertIn('X-Robots-Tag', hcss.sent['headers'])
        hjs = _Handler('/share.js')
        self.assertTrue(feature_sharing.handle_pre_auth_get(hjs, '/share.js'))
        self.assertEqual(hjs.sent['code'], 200)
        self.assertIn('javascript', hjs.sent['ctype'])
        # Public note page links the static stylesheet and generated OG image.
        page = _Handler('/s/' + token, headers={'Host': 'zivo.example', 'X-Forwarded-Proto': 'https'})
        self.assertTrue(feature_sharing.handle_pre_auth_get(page, '/s/' + token))
        self.assertEqual(page.sent['code'], 200)
        page_html = sharing.public_artifact_page(token, base_url='https://zivo.example')['html']
        self.assertIn('href="/share.css"', page_html)
        self.assertIn('property="og:image"', page_html)
        self.assertIn('/share/og/%s.svg' % token, page_html)
        self.assertIn('https://zivo.example/share/og/%s.svg' % token, page_html)
        # Card route returns a flat SVG with no-store and noindex headers.
        hog = _Handler('/share/og/%s.svg' % token)
        self.assertTrue(feature_sharing.handle_pre_auth_get(hog, '/share/og/%s.svg' % token))
        self.assertEqual(hog.sent['code'], 200)
        self.assertIn('image/svg+xml', hog.sent['ctype'])
        svg = hog.sent['body'].decode('utf-8') if isinstance(hog.sent['body'], bytes) else hog.sent['body']
        self.assertIn('<svg ', svg)
        self.assertNotIn('<script', svg.lower())
        self.assertEqual(hog.sent['headers'].get('X-Robots-Tag'), sharing.X_ROBOTS_TAG)
        self.assertEqual(hog.sent['headers'].get('Content-Security-Policy'), sharing.PUBLIC_CSP)
        self.assertIn('Mitochondria', page_html)
        # Revoking invalidates the OG card and page.
        self.assertTrue(sharing.revoke_artifact_share(share['id']))
        hgone = _Handler('/share/og/%s.svg' % token)
        self.assertTrue(feature_sharing.handle_pre_auth_get(hgone, '/share/og/%s.svg' % token))
        self.assertEqual(hgone.sent['code'], 404)
        self.assertIsNone(sharing.public_og_card(token))
        # Report share card also works and does not bump view counts when rendered as OG only.
        report = sharing.create_report_share(days=7)
        before = sharing.list_report_shares()[0]['view_count']
        card = sharing.public_og_card(report['token'])
        self.assertIsNotNone(card)
        self.assertIn('Zivo progress report', card['svg'])
        self.assertEqual(sharing.list_report_shares()[0]['view_count'], before)


if __name__ == "__main__":
    unittest.main()
