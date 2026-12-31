#!/usr/bin/env python3
"""Static contract tests for the simple study chatbot surface and minimal prompt."""
from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent


class SimpleStudySurfaceTests(unittest.TestCase):
    def test_simple_study_loads_statically_in_head_for_first_paint(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        loader = (ROOT / "web" / "features" / "loader.js").read_text(encoding="utf-8")
        head = html.split("</head>", 1)[0]
        css_link = '<link rel="stylesheet" href="/features/simple_study.css">'
        js_tag = '<script src="/features/simple_study.js" defer></script>'
        self.assertIn(css_link, head)
        self.assertIn(js_tag, head)
        # The static shell stylesheet must come after every inline <style> block
        # so the first render-blocking paint already has the new design.
        self.assertGreater(head.rfind(css_link), head.rfind("</style>"))
        self.assertIn("simple_study", html[html.rfind(css_link):])
        # The async feature loader must not delay or double-load the shell files;
        # it re-appends the static stylesheet link to keep it last in the cascade.
        files_block = loader.split("var files = [", 1)[1].split("];", 1)[0]
        sheets_block = loader.split("var sheets = [", 1)[1].split("];", 1)[0]
        self.assertNotIn('"simple_study.js"', files_block)
        self.assertNotIn('"simple_study.css"', sheets_block)
        self.assertIn('href="/features/simple_study.css"', loader)
        self.assertIn("target.appendChild(studyCss)", loader)

    def test_simple_shell_and_bottom_rails_contract(self):
        js = (ROOT / "web" / "features" / "simple_study.js").read_text(encoding="utf-8")
        css = (ROOT / "web" / "features" / "simple_study.css").read_text(encoding="utf-8")
        for needle in (
            "Make it stick", "What next?", "Quick check", "Flashcards", "Diagram",
            "Notes", "Listen", "New questions", "/api/study/next_questions",
            "/api/study/quick_check", "/api/study/quick_check_answer",
            "/api/study/flashcards", "ZivoTinyASR.transcribeBlob", "Z.startLive", "transcribeBlob(blob, live.lang)",
            "zsSpeakBtn", "zsMicBtn", "zsMicLive", "zsToolOverlay", "zivo-speak-replies",
            "zsSetSpeakToggle", "zs-set-layout", "hookHeroOrb", "updateMicLiveBar", "zs-side-art",
            "finishMicAndSend", "hookMicSend", "micSendAfter", "micTranscribing",
            "/site/assets/tools/settings.svg",
            "openInlineDiagram", "startInlineDiagramJob", "pollInlineDiagram", "/api/diagram_job",
            "zs-diagram-wrap", "zs-diagram-card", "zs-diagram-pending", "zs-diagram-retry",
            "speechChunksFromUnits", "speechTimingForUnits", "speechFractions",
            "renderReadingWords", "startSpeechChunkHighlight", "renderNormalRowText",
            "zs-reading", "zs-read-active", "is-speaking",
            "zsNewChatBtn", "zsChatRow", "zsGuestStrip", "zs-top-newchat",
            "Read answers aloud", "overlayReturnFocus", "zs-partial-answer",
            "zs-tool-tile", "zs-tool-tile-art", "zs-set-more-btn", "zs-tools-feature",
        ):
            self.assertIn(needle, js, needle)
        self.assertNotIn("openToolArea('diagrams')", js)
        self.assertNotIn('openToolArea("diagrams")', js)
        for selector in (
            "#zavDailyLoop", "#mobilePageStrip", "#starterModal", ".reply-practice",
            ".reply-followups", ".zl-lesson-wrap", "#heroOrbBtn", "#cpPathBar",
            ".zs-speak-switch", ".zs-mic-livebar", ".zs-mic-dot", "#welcome #heroOrbBtn.hero-orb-wrap",
            "#reviewOverlay #reviewPanel.review-panel", "#pageSettings .zs-set-layout",
            "#pageSettings .zs-set-nav", "#pageSettings .zs-set-pref", "#pageSettings .zs-switch",
            "#reviewOverlay .review-close:focus-visible", "#historySidebar #reviewOpenBtn .sidebar-mini-art",
            "#historySidebar #sideNavToolsBtn .side-nav-launcher-thumb", "#historySidebar .zs-side-row .zs-side-art",
            "#welcome .suggestion .sug-art", "#welcome .suggestion .sug-art img",
            ".zs-diagram-wrap", ".zs-diagram-card", ".zs-diagram-card svg",
            ".zs-diagram-pending", ".zs-diagram-error", ".zs-diagram-retry",
            ".zs-action.is-speaking", ".ai-text.zs-reading .reveal-word", ".zs-read-active",
            ".zs-mcq-link", ".zs-mcq-ico", ".zs-more-tools",
            ".topbar #themeBtn.theme-btn", ".topbar #themeMenu",
            ".zs-tool-tile-art", ".zs-tool-tile-art img", ".zs-tool-tile-copy",
        ):
            self.assertIn(selector, css, selector)
        # The finished orb is back on the welcome screen, not hidden with the old chrome,
        # and the day/night appearance control stays available on every workspace page.
        hide_list = css.split(".history-sidebar .history-head", 1)[0]
        self.assertNotIn(".topbar #themeBtn,", hide_list)
        self.assertNotIn("#heroOrbBtn", hide_list)
        self.assertNotIn("ui_orb_hidden", js)

    def test_index_hooks_history_and_never_collapses_explanations(self):
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn("row.dataset.sessionId = sessionIdForRow || ''", html)
        self.assertIn("row.dataset.history = history ? '1' : '0'", html)
        self.assertIn("nextQuestions: Array.isArray(m.next_questions) ? m.next_questions : null", html)
        self.assertIn("const shouldCompact = false;", html)
        self.assertIn("balanceStreamingMarkdown", html)
        self.assertIn("renderStreamingText", html)
        self.assertIn("renderStreamingText(textEl, next)", html)
        self.assertIn("label: 'Tools', topbar: 'Tools'", html)
        # Static simple-shell marker lets first paint and sibling features agree
        # on the shell before any deferred feature script runs.
        self.assertIn('<body data-page="tutor" class="voice-off" data-zs-simple="1">', html)
        agi = (ROOT / "web" / "features" / "agi_verify.js").read_text(encoding="utf-8")
        self.assertIn('getAttribute("data-zs-simple") === "1"', agi)
        simple_js = (ROOT / "web" / "features" / "simple_study.js").read_text(encoding="utf-8")
        self.assertIn("document.body.dataset.zsBuilt === '1'", simple_js)
        # Saved conversations keep the history sidebar visible on the main chat,
        # and the composer mic stays visible while typing.
        self.assertIn("list.querySelector('.history-item')", simple_js)
        self.assertIn("historyEl", simple_js)
        css = (ROOT / "web" / "features" / "simple_study.css").read_text(encoding="utf-8")
        self.assertNotIn(".composer.zs-has-text:not(.zs-is-listening) #zsMicBtn { display: none", css)
        self.assertIn(".composer > #zsMicBtn { display: grid !important; }", css)

    def test_working_whiteboard_contract(self):
        root = ROOT
        loader = (root / "web" / "features" / "loader.js").read_text(encoding="utf-8")
        files_block = loader.split("var files = [", 1)[1].split("];", 1)[0]
        sheets_block = loader.split("var sheets = [", 1)[1].split("];", 1)[0]
        self.assertIn('"whiteboard.js"', files_block)
        self.assertIn('"whiteboard.css"', sheets_block)
        self.assertLess(files_block.index('"learning_chat.js"'), files_block.index('"whiteboard.js"'))
        self.assertLess(files_block.index('"whiteboard.js"'), files_block.index('"learning_visuals.js"'))

        js = (root / "web" / "features" / "whiteboard.js").read_text(encoding="utf-8")
        for needle in (
            "window.ZivoWhiteboard", "detectSubject", "physics", "chemistry", "math",
            "DOCK_QUERY = '(min-width: 1280px)'", "zsWhiteboard", "zsWbCanvas", "zsWbCheck",
            "Check my whiteboard working", "whiteboard.png", "image/png", "attach", "up.addFiles([file])", "window.ZivoUpload",
            "window.askFollowUp", "window.submitFromInput", "hookSendClick", "newChat",
            "openHistorySession", "zivo-whiteboard-change", "aria-modal", "Escape", "undo", "clearBoard",
            "eraser", "pointerdown", "setPointerCapture", "ResizeObserver", "buildPrompt", "checkWork",
            "not give the final answer yet", "zsWbLive", "wb.math", "wb.physics", "wb.chemistry"
        ):
            self.assertTrue(needle in js, needle)
        # The board is the single implementation: old visuals modal code is gone.
        visuals = (root / "web" / "features" / "learning_visuals.js").read_text(encoding="utf-8")
        self.assertIn("window.ZivoWhiteboard", visuals)
        self.assertNotIn("Whiteboard co-solve (modal + board panel)", visuals)
        self.assertNotIn("openVisualModal", visuals)
        visual_css = (root / "web" / "features" / "learning_visuals.css").read_text(encoding="utf-8")
        self.assertNotIn(".zl-wb-canvas", visual_css)
        self.assertNotIn("whiteboard modal", visual_css)

        css = (root / "web" / "features" / "whiteboard.css").read_text(encoding="utf-8")
        for selector in (
            ".zs-wb-backdrop", ".zs-wb", ".zs-wb-canvas", ".zs-wb-stage", ".zs-wb-tools",
            ".zs-wb-check", ".zs-wb-empty", "@media (min-width: 1280px)", "@media (min-width: 721px)",
            "body.zs-wb-open #mainContent", "body.zs-wb-open .composer-wrap", "body.zs-wb-open .topbar",
            "html body.zs-wb-modal.zs-wb-open", "touch-action: none", "height: 84dvh", "prefers-reduced-motion", "background: #ffffff"
        ):
            self.assertTrue(selector in css, selector)

        simple = (root / "web" / "features" / "simple_study.js").read_text(encoding="utf-8")
        for needle in ("openWhiteboardForRow", "shell.whiteboard", "action === 'whiteboard'", "detectSubject"):
            self.assertIn(needle, simple, needle)
        self.assertIn("var actions = ['quick', 'flashcards', 'diagram', 'whiteboard', 'listen'];", simple)

        import json
        en = json.loads((root / "web" / "locales" / "en.json").read_text(encoding="utf-8"))
        for key in ("shell.whiteboard", "wb.general", "wb.math", "wb.physics", "wb.chemistry", "wb.check", "wb.hint"):
            self.assertIn(key, en)
        for code in ("es", "hi", "mr"):
            data = json.loads((root / "web" / "locales" / f"{code}.json").read_text(encoding="utf-8"))
            self.assertEqual(set(data.keys()), set(en.keys()), code)
        qa = (root / "qa_math_whiteboard.js").read_text(encoding="utf-8")
        for needle in (
            "detectSubject", "Solve 2x + 5 = 13.", "A 5 kg box accelerates", "Balance the equation",
            "whiteboard.png", "zs-wb-open", "zs-wb-modal", "Math whiteboard", "Physics whiteboard",
            "Chemistry whiteboard", "ZivoI18n.setLang", "window.newChat", "zsWbCheck"
        ):
            self.assertTrue(needle in qa, needle)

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
