#!/usr/bin/env python3
"""Sign-in prompt links: every user-facing sign-in ask should carry a clickable link."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent

import zivo_chat_tools


class SignInLinkWiringTests(unittest.TestCase):
    def test_index_sign_in_prompt_links(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        for needle in (
            "function signInAuthUrl()",
            "function setTextWithSignInLink(node, text, href)",
            "function handleAuthRequiredPayload(data)",
            "function installAuthResponseWatchers()",
            "installAuthResponseWatchers();",
            "window.zivoOnGuestLimit = showGuestSignInPrompt;",
            "window.ZivoAuth = {",
            "if (text) setTextWithSignInLink(text, msg || guestSignInMessage(g, ''), signInHref);",
            "if (link) link.setAttribute('href', signInHref);",
            "a.href = signInAuthUrl(); a.id = 'sidebarAccountSignIn'",
            "a.href = signInAuthUrl(); a.id = 'setAccountSignIn'",
            "signIn.href = signInAuthUrl(); signIn.id = 'accountPageSignIn'",
            "wsTextWithSignInLink('p', 'pg-card-sub'",
            "wsTextWithSignInLink('p', 'ui-muted'",
            "wsTextWithSignInLink('p', 'ui-empty-note'",
            "wsTextWithSignInLink('span', '', message || 'Something went wrong.')",
            "const linked = setTextWithSignInLink(t, text, signInAuthUrl());",
            "if (needsSignIn) setTextWithSignInLink(sub, actError",
            "const signIn = document.createElement('a'); signIn.className = 'tool-action-btn'; signIn.href = signInAuthUrl();",
            "if (needsSignIn) {",
            "handleAuthRequiredPayload(data);",
            "res.clone().json().then(function (data) { handleAuthRequiredPayload(data); })",
            "XMLHttpRequest.prototype.send = function ()",
            "a.className = 'auth-inline-link'",
            ".toast a{color:inherit;pointer-events:auto",
            "a.tool-action-btn{display:inline-flex;align-items:center;text-decoration:none}",
        ):
            self.assertIn(needle, html, needle)
        # The static guest prompt is a real link before JS hydrates it.
        self.assertRegex(
            html,
            r'<p id="guestLimitText"[^>]*>[^<]*Your free guest preview has ended\.\s*<a href="/login">Sign in with Google</a>',
        )
        # Sign-in asks in the account/help surfaces render anchors, not plain text.
        self.assertNotIn("statusCard.appendChild(wsNode('p', 'ui-muted', 'Sign in with Google on the hosted service", html)
        self.assertNotIn("usage.appendChild(wsNode('p', 'ui-empty-note', authEnabled && authenticated ? 'Usage counters", html)

    def test_supporting_modules_link_sign_in_asks(self):
        upload = (ROOT / "web" / "upload.js").read_text(encoding="utf-8")
        safety = (ROOT / "web" / "features" / "safety_ui.js").read_text(encoding="utf-8")
        self.assertIn("window.ZivoAuth.setLinkedText(d.meta, errText, window.ZivoAuth.signInUrl())", upload)
        self.assertIn("window.ZivoAuth.setLinkedText(els.notice, text, window.ZivoAuth.signInUrl())", upload)
        self.assertIn("window.ZivoAuth.setLinkedText(el, s, window.ZivoAuth.signInUrl())", safety)

    def test_guest_chat_tool_failures_mark_sign_in_required(self):
        res = zivo_chat_tools.execute_actions([
            {"type": "create_audiobook", "document_id": "latest"},
            {"type": "create_notes", "kind": "notes", "text": "enough text here to make notes"},
            {"type": "create_diagram", "prompt": "TCP handshake"},
            {"type": "create_mnemonic", "number": "4801"},
        ], sid="s", is_guest=True)
        self.assertEqual(len(res), 4)
        self.assertTrue(all((not r["ok"]) and r.get("requires_sign_in") is True and "Sign in" in r["error"] for r in res))
        # Ordinary action failures are not treated as sign-in prompts.
        ordinary = zivo_chat_tools._fail("create_diagram", "Describe what you want to diagram first.", title="Diagram")
        self.assertNotIn("requires_sign_in", ordinary)

    def test_login_and_mcq_surfaces_keep_sign_in_links(self):
        login = (ROOT / "web" / "login.html").read_text(encoding="utf-8")
        coach = (ROOT / "web" / "mcq" / "assets" / "mcq-coach.js").read_text(encoding="utf-8")
        surface = (ROOT / "web" / "mcq" / "assets" / "mcq-surface.js").read_text(encoding="utf-8")
        self.assertIn('class="google-btn" href="/auth/google"', login)
        self.assertIn("Continue with Google", login)
        self.assertIn("Sign in to keep asking", coach)
        self.assertIn("signIn.href = '/login?next=%2Fmcq%2F'", surface)


if __name__ == "__main__":
    unittest.main(verbosity=2)
