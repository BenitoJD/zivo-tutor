#!/usr/bin/env python3
"""Tests for passage locators, focus excerpts, citation tokens, quotes and doc_citations persistence."""
import os
import unittest
from unittest import mock

os.environ["ZIVO_DATABASE_URL"] = "postgresql:///zivo_ws_d"

import doc_retrieval as dr
import history_db
import source_ingest
import tenant


class LocatorAndFocusTests(unittest.TestCase):
    def test_locators_for_pages_slides_headings_and_timestamps(self):
        text = (
            "Cover note before markers.\n\n"
            "[Page 1]\n# Introduction\nAlpha ice floats because it is less dense.\n\n"
            "[Page 2]\n# Methods\nBeta measurements follow the sample.\n\n"
            "[Slide 7]\nGamma slide content here.\n\n"
            "[00:05] Timed line about heat transfer.\n"
            "[01:12] Later timed line about entropy.\n"
        )
        pairs = dr.split_passages_with_locators(text)
        self.assertTrue(pairs)
        joined = "\n".join(c for c, _loc in pairs)
        self.assertNotIn("[Page 1]", joined)
        self.assertNotIn("[Slide 7]", joined)
        self.assertNotIn("[00:05]", joined)
        locs = [loc for _c, loc in pairs]
        self.assertTrue(any(l["page"] == 1 and l["section"] == "Introduction" for l in locs), locs)
        self.assertTrue(any(l["page"] == 2 and l["section"] == "Methods" for l in locs), locs)
        self.assertTrue(any(l["page"] == 7 and l["section"] is None for l in locs), locs)
        self.assertTrue(any(l["section"] == "00:05" for l in locs), locs)
        self.assertTrue(any(l["section"] == "01:12" for l in locs), locs)
        # Heading text stays in the passage.
        self.assertTrue(any("# Introduction" in c for c in joined.split("\n")))
        # Short split_passages keeps working.
        self.assertGreaterEqual(len(dr.split_passages(text)), 1)

    def test_focus_excerpt_short_unchanged_match_and_fallback(self):
        short = "Cells are the basic unit of life and contain organelles."
        self.assertEqual(dr.focus_excerpt(short, "organelles", 4000), short)
        self.assertEqual(dr.focus_excerpt("", "anything", 4000), "")

        marker = "The quasar redshift measurement uses the hydrogen alpha emission line as a distance marker."
        paras = ["Routine filler paragraph %d describes office hours, room booking and library rules." % i for i in range(80)]
        paras[61] = marker
        long_text = "\n\n".join(paras)
        out = dr.focus_excerpt(long_text, "quasar redshift hydrogen emission", 2500)
        self.assertLessEqual(len(out), 2600)
        self.assertIn("quasar redshift measurement", out)
        # Short budget still bounded and non-empty.
        tiny = dr.focus_excerpt(long_text, "quasar redshift", 600)
        self.assertGreater(len(tiny), 0)
        self.assertLessEqual(len(tiny), 620)
        # No keyword match falls back to the head of the text.
        fallback = dr.focus_excerpt(long_text, "xylophone orchestra", 900)
        self.assertLessEqual(len(fallback), 900)
        self.assertTrue(fallback.startswith("Routine filler paragraph 0"))
        # No focus at all also preserves the head.
        head = dr.focus_excerpt(long_text, "   ", 700)
        self.assertTrue(head.startswith("Routine filler paragraph 0"))
        self.assertLessEqual(len(head), 700)

    def test_focus_excerpt_uses_ranking_helpers(self):
        long_text = "\n\n".join("Paragraph %d discusses topic %d with ordinary details." % (i, i) for i in range(60))
        with mock.patch.object(dr, "select_passages", wraps=dr.select_passages) as sel:
            dr.focus_excerpt(long_text, "topic 40", 2000)
            self.assertTrue(sel.called)


class CitationHelperTests(unittest.TestCase):
    def test_token_format_key_and_quote(self):
        self.assertEqual(dr.citation_key(2, 5), "S2:P5")
        self.assertEqual(dr.format_citation_token(2, 5), "[S2:P5]")
        self.assertEqual(dr.citation_key(True, "x"), "S1:P1")
        quote = dr.clip_quote("# Heading\nThe first sentence explains density. The second sentence adds more detail for the learner.", 60)
        self.assertTrue(quote.startswith("Heading The first sentence explains density."))
        self.assertLessEqual(len(quote), 60)
        self.assertEqual(dr.clip_quote("", 100), "")
        no_heading = dr.clip_quote("[S1:P2] Ignore tokens and keep verbatim words here.", 100)
        self.assertEqual(no_heading, "Ignore tokens and keep verbatim words here.")
        # Long sentence cut at a word boundary without adding text.
        cut = dr.clip_quote("alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu", 24)
        self.assertLessEqual(len(cut), 24)
        self.assertEqual(cut, cut.strip())

    def test_allowlist_build_citable_context_and_token_extraction(self):
        doc = {
            "id": "doc-1", "filename": "bio.pdf", "format": "pdf",
            "text": "Cover\n\n[Page 1]\n# Cells\nCells are the basic unit of life and contain organelles.\n\n"
                    "[Page 2]\n# Energy\nMitochondria produce ATP through cellular respiration.",
        }
        allow = dr.build_passage_allowlist([doc])
        self.assertTrue(allow)
        self.assertIn("S1:P2", allow)
        self.assertEqual(allow["S1:P2"]["document_id"], "doc-1")
        self.assertEqual(allow["S1:P2"]["page"], 1)
        self.assertEqual(allow["S1:P2"]["filename"], "bio.pdf")
        self.assertTrue(allow["S1:P2"]["token"] == "[S1:P2]")

        ctx = dr.build_citable_context("mitochondria ATP", [doc], 6000)
        self.assertIn("[S1:", ctx["text"])
        self.assertIn("Mitochondria produce ATP", ctx["text"])
        self.assertTrue(ctx["allowlist"])
        for key, entry in ctx["allowlist"].items():
            self.assertIn("[" + key + "]", ctx["text"])
            self.assertEqual(entry["key"], key)

        reply = "Cells contain organelles [S1:P2]. Energy comes from mitochondria [S1:P3] and [S1:P3] again. Made up [S9:P9] and bad [S1:P99]."
        clean, citations = dr.extract_citation_tokens(reply, ctx["allowlist"])
        self.assertNotIn("[S1:", clean)
        self.assertNotIn("[S9:", clean)
        self.assertEqual(clean, "Cells contain organelles. Energy comes from mitochondria and again. Made up and bad.")
        self.assertEqual(len(citations), 2)
        self.assertEqual(citations[0]["token"], "[S1:P2]")
        self.assertEqual(citations[0]["document_id"], "doc-1")
        self.assertEqual(citations[0]["page"], 1)
        self.assertEqual(citations[0]["section"], "Cells")
        self.assertIn("Cells are the basic unit of life", citations[0]["quote"])
        self.assertEqual(citations[1]["page"], 2)
        self.assertEqual(citations[1]["url"] if "url" in citations[1] else "", "")

        # Allowlist accepts dicts keyed by token or bracketed keys, and strips all tokens when empty.
        alt = {"[S2:P1]": {"document_id": "d2", "passage_index": 1, "source_no": 2, "page": 4, "section": "X", "text": "Real quote text.", "filename": "f.txt"}}
        clean2, cites2 = dr.extract_citation_tokens("A claim [S2:P1]. Another [S2:P2].", alt)
        self.assertEqual(clean2, "A claim. Another.")
        self.assertEqual(len(cites2), 1)
        self.assertEqual(cites2[0]["document_id"], "d2")
        self.assertEqual(cites2[0]["quote"], "Real quote text.")
        clean3, cites3 = dr.extract_citation_tokens("No list [S1:P1].", None)
        self.assertEqual(clean3, "No list.")
        self.assertEqual(cites3, [])

        # Large documents stay within budget.
        big = {"id": "big", "filename": "big.txt", "text": "\n\n".join("Paragraph %d filler about history and geography details." % i for i in range(400))}
        big_ctx = dr.build_citable_context("history geography", [big], 3000)
        self.assertLessEqual(big_ctx["chars"], 3800)
        self.assertTrue(big_ctx["allowlist"])

    def test_strip_citation_tokens_cleanup(self):
        self.assertEqual(dr.strip_citation_tokens("Hello [S1:P1] world [S2:P3]."), "Hello world.")
        self.assertEqual(dr.strip_citation_tokens("Claim [S1:P1]."), "Claim.")
        self.assertEqual(dr.strip_citation_tokens(""), "")


class CitationPersistenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["ZIVO_DATABASE_URL"] = "postgresql:///zivo_ws_d"
        tenant.activate("public", None)
        history_db.init_db()

    def setUp(self):
        tenant.activate("public", None)
        with history_db._connect() as conn:
            conn.execute("TRUNCATE TABLE documents, document_collections, goal_spaces, goal_space_collections, doc_citations, chat_sessions, messages, jobs, notes_sheets, diagrams RESTART IDENTITY CASCADE")
        self.doc = history_db.save_document(
            "bio.txt", "txt",
            "Cells are the basic unit of life and contain organelles.\n\nMitochondria produce ATP through cellular respiration.",
            sha256="b" * 64, source="upload",
        )["document"]
        with history_db._connect() as conn:
            conn.execute("INSERT INTO chat_sessions (id, title) VALUES ('cite-sess', 'Citation test')")
            row = conn.execute(
                "INSERT INTO messages (session_id, turn_index, role, content) VALUES ('cite-sess', 1, 'assistant', 'Reply') RETURNING id"
            ).fetchone()
            self.msg_id = int(row["id"])
            row2 = conn.execute(
                "INSERT INTO messages (session_id, turn_index, role, content) VALUES ('cite-sess', 2, 'assistant', 'Other reply') RETURNING id"
            ).fetchone()
            self.msg2_id = int(row2["id"])

    def tearDown(self):
        with history_db._connect() as conn:
            conn.execute("TRUNCATE TABLE documents, document_collections, goal_spaces, goal_space_collections, doc_citations, chat_sessions, messages, jobs, notes_sheets, diagrams RESTART IDENTITY CASCADE")

    def _citations(self):
        return [
            {"document_id": self.doc["id"], "passage_index": 1, "page": 1, "section": "Cells",
             "quote": "Cells are the basic unit of life and contain organelles.", "token": "[S1:P1]"},
            {"document_id": self.doc["id"], "passage_index": 2, "page": None, "section": "",
             "quote": "Mitochondria produce ATP through cellular respiration.", "token": "[S1:P2]"},
        ]

    def test_save_get_replace_and_invalid_rows(self):
        saved = source_ingest.save_citations(self.msg_id, "cite-sess", self._citations())
        self.assertEqual(len(saved), 2)
        self.assertEqual(saved[0]["token"], "[S1:P1]")
        self.assertEqual(saved[0]["session_id"], "cite-sess")
        got = source_ingest.get_citations(self.msg_id)
        self.assertEqual([c["token"] for c in got], ["[S1:P1]", "[S1:P2]"])
        self.assertEqual(got[0]["quote"], "Cells are the basic unit of life and contain organelles.")
        self.assertEqual(got[0]["page"], 1)
        by_msg = source_ingest.get_citations_for_messages([self.msg_id, self.msg2_id])
        self.assertEqual(len(by_msg[str(self.msg_id)]), 2)
        self.assertEqual(by_msg[str(self.msg2_id)], [])
        sess = source_ingest.get_citations_for_session("cite-sess")
        self.assertEqual(len(sess), 2)

        # Duplicate token updates in place; bad documents are dropped silently.
        updated = source_ingest.save_citations(self.msg_id, "cite-sess", [
            {"document_id": self.doc["id"], "passage_index": 1, "page": 3, "section": "Cells 2", "quote": "Updated quote.", "token": "[S1:P1]"},
            {"document_id": "missing-doc", "passage_index": 1, "quote": "Nope", "token": "[S2:P1]"},
            {"document_id": self.doc["id"], "token": ""},
            "bad",
        ])
        self.assertEqual(len(updated), 1)
        got2 = source_ingest.get_citations(self.msg_id)
        self.assertEqual(len(got2), 2)
        self.assertEqual(got2[0]["quote"], "Updated quote.")
        self.assertEqual(got2[0]["page"], 3)

        # Replace removes stale tags (edit/regenerate behavior).
        replaced = source_ingest.replace_message_citations(self.msg_id, "cite-sess", [self._citations()[1]])
        self.assertEqual([c["token"] for c in replaced], ["[S1:P2]"])
        self.assertEqual([c["token"] for c in source_ingest.get_citations(self.msg_id)], ["[S1:P2]"])

        # Missing message or bad ids never write rows or crash.
        self.assertEqual(source_ingest.save_citations(999999, "cite-sess", self._citations()), [])
        self.assertEqual(source_ingest.save_citations("x", "cite-sess", self._citations()), [])
        self.assertEqual(source_ingest.save_citations(True, "cite-sess", self._citations()), [])

        # End-to-end helper pipeline: build context -> extract -> save.
        ctx = dr.build_citable_context("organelles", [{"id": self.doc["id"], "filename": "bio.txt", "text": self.doc["text"]}], 5000)
        clean, cites = dr.extract_citation_tokens("Cells have organelles [S1:P1].", ctx["allowlist"])
        self.assertEqual(clean, "Cells have organelles.")
        self.assertEqual(len(cites), 1)
        saved2 = source_ingest.replace_message_citations(self.msg2_id, "cite-sess", cites)
        self.assertEqual(len(saved2), 1)
        self.assertEqual(saved2[0]["quote"].startswith("Cells are the basic unit of life"), True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
