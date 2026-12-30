#!/usr/bin/env python3
"""Static contract tests for the simple study chatbot surface and minimal prompt."""
from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent


class SimpleStudySurfaceTests(unittest.TestCase):
    def test_loader_loads_simple_study_last(self):
        loader = (ROOT / "web" / "features" / "loader.js").read_text(encoding="utf-8")
        self.assertIn('"simple_study.js"', loader)
        self.assertIn('"simple_study.css"', loader)
        self.assertLess(loader.index('"agi_verify.js"'), loader.index('"simple_study.js"'))
        self.assertLess(loader.index('"companion.js"'), loader.index('"simple_study.js"'))

    def test_simple_shell_and_bottom_rails_contract(self):
        js = (ROOT / "web" / "features" / "simple_study.js").read_text(encoding="utf-8")
        css = (ROOT / "web" / "features" / "simple_study.css").read_text(encoding="utf-8")
        for needle in (
            "Make it stick", "What next?", "Quick check", "Flashcards", "Diagram",
            "Notes", "Listen", "More questions", "/api/study/next_questions",
            "/api/study/quick_check", "/api/study/quick_check_answer",
            "/api/study/flashcards", "ZivoTinyASR.transcribeBlob", "Z.startLive", "transcribeBlob(blob, live.lang)",
            "zsSpeakBtn", "zsMicBtn", "zsMicLive", "zsToolOverlay", "zivo-speak-replies",
            "zsSetSpeakToggle", "zs-set-layout", "hookHeroOrb", "updateMicLiveBar", "zs-side-art",
            "/site/assets/tools/settings.svg",
        ):
            self.assertIn(needle, js, needle)
        for selector in (
            "#zavDailyLoop", "#mobilePageStrip", "#starterModal", ".reply-practice",
            ".reply-followups", ".zl-lesson-wrap", "#heroOrbBtn", "#cpPathBar",
            ".zs-speak-switch", ".zs-mic-livebar", ".zs-mic-dot", "#welcome #heroOrbBtn.hero-orb-wrap",
            "#reviewOverlay #reviewPanel.review-panel", "#pageSettings .zs-set-layout",
            "#pageSettings .zs-set-nav", "#pageSettings .zs-set-pref", "#pageSettings .zs-switch",
            "#reviewOverlay .review-close:focus-visible", "#historySidebar #reviewOpenBtn .sidebar-mini-art",
            "#historySidebar #sideNavToolsBtn .side-nav-launcher-thumb", "#historySidebar .zs-side-row .zs-side-art",
            "#welcome .suggestion .sug-art", "#welcome .suggestion .sug-art img",
        ):
            self.assertIn(selector, css, selector)
        # The finished orb is back on the welcome screen, not hidden with the old chrome.
        hide_list = css.split(".history-sidebar .history-head", 1)[0]
        self.assertNotIn("#heroOrbBtn", hide_list)
        self.assertNotIn("ui_orb_hidden", js)

    def test_index_hooks_history_and_never_collapses_explanations(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn("row.dataset.sessionId = sessionIdForRow || ''", html)
        self.assertIn("row.dataset.history = history ? '1' : '0'", html)
        self.assertIn("nextQuestions: Array.isArray(m.next_questions) ? m.next_questions : null", html)
        self.assertIn("const shouldCompact = false;", html)
        self.assertIn("label: 'Tools', topbar: 'Tools'", html)

    def test_minimal_prompt_contract(self):
        import tutor_app
        prompt = tutor_app.SYSTEM
        low = prompt.lower()
        self.assertLess(len(prompt), 3200)
        self.assertIn("answer the actual question in your first sentence", low)
        self.assertIn("plain text is the default answer", low)
        self.assertIn("do not add quizzes, flashcards, lesson cards, diagrams", low)
        self.assertIn("unless the learner asks for them", low)
        self.assertIn("never use em dashes or en dashes", low)
        for old in ("lesson contract", "[[lesson]]", "zoom-out bridge", "block_instructions"):
            self.assertNotIn(old, low)
        self.assertNotIn("\u2014", prompt)
        self.assertNotIn("\u2013", prompt)


if __name__ == "__main__":
    unittest.main()
