#!/usr/bin/env python3
"""Static checks for qa_wave_features.js (no browser required).

Verifies the browser QA script is valid JavaScript, contains no forbidden long dashes,
references every wave feature module and only IDs that exist in the shipped web sources.
"""
from __future__ import annotations

import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
QA = ROOT / "qa_wave_features.js"
FORBIDDEN = (chr(0x2014), chr(0x2013), chr(0x2015), chr(0x2012))

MODULES = (
    "reading_comfort.js", "growth.js", "ledger.js", "listen_pipeline.js", "sources.js",
    "practice_tools.js", "sharing.js", "tokens.js", "safety_ui.js", "retry.js", "personalization.js",
)
SELECTORS = (
    "starterModal", "zfgSampleModal", "zrcReadingCard", "zprTzValue", "zprUndoToast",
    "zshPanel", "zshReportCreate", "ztkTokenReveal", "zhtReportModal", "zht-backup-delete",
    "ptSqlLabInput", "ptAnkiFile", "zshPackToolsCard", "examOverlay", "listenTranscriptToggle",
    "spokenReviewOverlay", "zir-retry-btn", "zsAddLinkPanel", "zsAddLinkBtn", "nsFocusInput",
    "dgFocusInput", "weeklyGoalSelect", "rptShareBtn", "todayPageFocus25", "reviewPageStartBtn2",
)


class WaveFeatureQaStaticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qa = QA.read_text(encoding="utf-8")
        cls.web = "\n".join(
            p.read_text(encoding="utf-8", errors="replace")
            for p in [ROOT / "web" / "index.html", ROOT / "web" / "diagrams.js", ROOT / "web" / "notes.js"]
            + sorted((ROOT / "web" / "features").glob("*.js"))
        )

    def test_script_exists_and_has_no_long_dashes(self):
        self.assertTrue(QA.is_file())
        for ch in FORBIDDEN:
            self.assertNotIn(ch, self.qa)
        self.assertIn("ZIVO_URL", self.qa)
        self.assertIn("CDP_URL", self.qa)
        self.assertIn("process.exit(fail ? 1 : 0)", self.qa)

    def test_script_passes_node_syntax_check(self):
        proc = subprocess.run(["node", "--check", str(QA)], cwd=str(ROOT), capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        loader = subprocess.run(["node", "--check", str(ROOT / "web" / "features" / "loader.js")], cwd=str(ROOT), capture_output=True, text=True)
        self.assertEqual(loader.returncode, 0, loader.stderr)

    def test_loader_and_qa_reference_all_eleven_modules(self):
        loader_text = (ROOT / "web" / "features" / "loader.js").read_text(encoding="utf-8")
        self.assertNotIn("offline_outbox.js", loader_text)
        for name in MODULES:
            self.assertIn(name, loader_text)
            self.assertIn(name, self.qa)
            self.assertTrue((ROOT / "web" / "features" / name).is_file())

    def test_qa_ids_exist_in_web_sources(self):
        missing = [sid for sid in SELECTORS if sid not in self.web]
        self.assertEqual(missing, [])

    def test_listen_pipeline_uses_defined_pipe_pointer(self):
        src = (ROOT / "web" / "features" / "listen_pipeline.js").read_text(encoding="utf-8")
        self.assertNotIn("listPipe", src)
        start = src.index("function updateTranscriptActive()")
        self.assertIn("listenPipe", src[start:start + 500])
        proc = subprocess.run(["node", "--check", str(ROOT / "web" / "features" / "listen_pipeline.js")],
                              cwd=str(ROOT), capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_postgres_seed_cleanup_and_flat_guard_present(self):
        self.assertIn("history_db.init_db()", self.qa)
        self.assertIn("TRUNCATE TABLE", self.qa)
        self.assertIn("ZIVO_DATABASE_URL", self.qa)
        self.assertIn("FLAT_AUDIT", self.qa)
        self.assertIn("boxShadow", self.qa)
        self.assertIn("backgroundImage", self.qa)


if __name__ == "__main__":
    unittest.main()
