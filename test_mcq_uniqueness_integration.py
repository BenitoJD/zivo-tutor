#!/usr/bin/env python3
"""Integration tests for the MCQ uniqueness gate across catalog and Studio paths."""
from __future__ import annotations

import json
import os
import unittest
import uuid
from pathlib import Path

os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")

import catalog_seed  # noqa: E402
import catalog_supply  # noqa: E402
import exam_profiles  # noqa: E402
import feature_admin  # noqa: E402
import history_db  # noqa: E402
import mcq_studio  # noqa: E402
import mcq_uniqueness  # noqa: E402
import tenant  # noqa: E402

SOURCE_TEXT = (
    "The Golgi apparatus modifies and packages proteins into membrane-bound vesicles for secretion. "
    "Lysosomes contain digestive enzymes that break down worn-out organelles and macromolecules. "
    "Peroxisomes carry out oxidative reactions that break down fatty acids and detoxify harmful substances. "
    "The nucleolus is the site where ribosomal RNA is transcribed and ribosomal subunits are assembled."
)
QUOTE = "The Golgi apparatus modifies and packages proteins into membrane-bound vesicles for secretion."
QUESTION = "Which organelle modifies and packages proteins into membrane-bound vesicles for secretion?"
OPTIONS = ["Golgi apparatus", "Lysosome", "Peroxisome", "Nucleolus"]


class FakeHandler:
    def __init__(self, path: str):
        self.path = path
        self.sent = []

    def _send(self, code, body, ctype="application/json", extra_headers=None):
        self.sent.append((code, body, extra_headers or {}))

    def last(self):
        return self.sent[-1][0], self.sent[-1][1]


class StudioUniquenessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")
        tenant.activate("public", None)
        history_db.init_db()

    def setUp(self):
        tenant.activate("public", None)
        self.slug = "qa-uniq-pack-" + uuid.uuid4().hex[:8]
        self.pack_ids = []
        self.bank_ids = []
        self.sessions = []

    def tearDown(self):
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                if self.pack_ids:
                    conn.execute("DELETE FROM quiz_pack_items WHERE pack_id = ANY(%s::bigint[])", (self.pack_ids,))
                    conn.execute("DELETE FROM question_bank WHERE pack_id = ANY(%s::bigint[])", (self.pack_ids,))
                    conn.execute("DELETE FROM quiz_packs WHERE id = ANY(%s::bigint[])", (self.pack_ids,))
        tenant.activate("public", None)

    def _pack(self):
        pack = history_db.create_mcq_pack(
            "QA Uniqueness " + self.slug, "Biology", "QA source", status="generating",
        )
        pid = int(pack["pack"]["id"])
        self.pack_ids.append(pid)
        return pid

    def _item(self, question=QUESTION, options=None, answer=0, *, fmt="single_best", quote=QUOTE):
        return {
            "question": question,
            "options": list(options or OPTIONS),
            "answer": answer,
            "explanation": "The Golgi apparatus modifies proteins and packages them into vesicles for secretion.",
            "source_quote": quote,
            "passage": (
                "The Golgi apparatus modifies proteins and packages them into membrane-bound vesicles "
                "for secretion. It receives proteins from the endoplasmic reticulum, adjusts their "
                "structure and sorts them for delivery inside or outside the cell. Lysosomes digest "
                "waste while the nucleolus assembles ribosomal subunits."
            ),
            "question_format": fmt,
            "cognitive_level": "conceptual",
            "difficulty": "medium",
            "topic": "Cell Biology",
        }

    def test_studio_gate_rejects_paraphrase_and_records_metadata(self):
        pid = self._pack()
        first = self._item()
        paraphrase = self._item(
            "Which cell organelle modifies proteins and packages them into membrane-bound vesicles for secretion?",
            ["Lysosome", "Golgi apparatus", "Peroxisome", "Nucleolus"], answer=1,
        )
        distinct = self._item(
            "Where are ribosomal subunits assembled?",
            ["Nucleolus", "Golgi apparatus", "Lysosome", "Peroxisome"], answer=0,
            quote="The nucleolus is the site where ribosomal RNA is transcribed and ribosomal subunits are assembled.",
        )
        res = history_db.append_quiz_pack_items(pid, [first, paraphrase, distinct])
        self.assertEqual(res["added"], 2, res)
        self.assertEqual(res["uniqueness_rejected"], 1, res)
        self.assertEqual(res["saved"], 2)
        self.assertEqual(len(res["items"]), 2)
        with history_db._raw_connect("public") as conn:
            rows = conn.execute(
                "SELECT provenance FROM question_bank WHERE pack_id = %s ORDER BY id", (pid,)
            ).fetchall()
        self.assertEqual(len(rows), 2)
        for row in rows:
            prov = row["provenance"] if isinstance(row["provenance"], dict) else {}
            self.assertIn("uniqueness", prov)
            self.assertTrue(prov["uniqueness"].get("question_key"))
            self.assertTrue(prov["uniqueness"].get("fact_key"))
            self.assertTrue(prov["uniqueness"].get("perspective_key"))

        # Appending the same or a near-duplicate question in another pack is rejected
        # against the existing workspace bank.
        pid2 = self._pack()
        res2 = history_db.append_quiz_pack_items(pid2, [paraphrase])
        self.assertEqual(res2["added"], 0, res2)
        self.assertGreaterEqual(res2["uniqueness_rejected"], 1)
        self.assertEqual(res2["saved"], 0)

    def test_studio_gate_allows_same_fact_different_perspective(self):
        pid = self._pack()
        single = self._item()
        assertion = self._item(
            "Assertion (A): The Golgi apparatus packages proteins into membrane-bound vesicles for secretion. "
            "Reason (R): These vesicles carry proteins to their cellular destinations.",
            ["Both A and R are true and R is the correct explanation of A",
             "Both A and R are true but R is not the correct explanation of A",
             "A is true but R is false", "A is false but R is true"],
            answer=0, fmt="assertion_reason",
        )
        res = history_db.append_quiz_pack_items(pid, [single, assertion])
        self.assertEqual(res["added"], 2, res)
        self.assertEqual(res["uniqueness_rejected"], 0, res)
        with history_db._raw_connect("public") as conn:
            rows = conn.execute(
                "SELECT prompt, provenance FROM question_bank WHERE pack_id = %s ORDER BY id", (pid,)
            ).fetchall()
        relations = {}
        for row in rows:
            prov = row["provenance"] if isinstance(row["provenance"], dict) else {}
            relations[row["prompt"]] = (prov.get("uniqueness") or {}).get("relation")
        self.assertEqual(relations[single["question"]], "new")
        self.assertEqual(relations[assertion["question"]], "perspective_variant")

    def test_parse_chunk_reply_rejects_existing_duplicate_with_uniqueness_report(self):
        profile = exam_profiles.load_profile("professional-cert")
        chunk = {"chunk_id": "uniq-c1", "text": SOURCE_TEXT, "kind": "prose",
                 "primary_locator": {"page": 1}, "provenance": []}
        existing = [{
            "id": 9001, "topic_id": 1, "question": QUESTION, "options": OPTIONS, "answer": 0,
            "source_quote": QUOTE, "question_format": "single_best",
        }]
        reply = {"concepts": [{"id": "c1", "label": "Golgi apparatus"}],
                 "items": [self._item(
                     "Which cell organelle modifies proteins and packages them into vesicles for secretion?",
                     ["Lysosome", "Golgi apparatus", "Peroxisome", "Nucleolus"], answer=1,
                 )]}
        parsed = mcq_studio.parse_chunk_reply(json.dumps(reply), chunk, profile, existing_items=existing)
        self.assertEqual(parsed["items"], [], parsed)
        self.assertTrue(parsed.get("uniqueness", {}).get("rejected"))
        self.assertTrue(parsed["errors"])

        fresh = {"concepts": [{"id": "c1", "label": "Nucleolus"}],
                 "items": [self._item(
                     "Where are ribosomal subunits assembled?",
                     ["Nucleolus", "Golgi apparatus", "Lysosome", "Peroxisome"], answer=0,
                     quote="The nucleolus is the site where ribosomal RNA is transcribed and ribosomal subunits are assembled.",
                 )]}
        parsed2 = mcq_studio.parse_chunk_reply(json.dumps(fresh), chunk, profile, existing_items=existing)
        self.assertEqual(len(parsed2["items"]), 1, parsed2)
        self.assertIn("uniqueness", parsed2["items"][0])


class CatalogUniquenessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")
        tenant.activate("public", None)
        history_db.init_db()
        catalog_seed.ensure_catalog()

    def setUp(self):
        tenant.activate("public", None)
        self.suffix = uuid.uuid4().hex[:8]
        self.topic_ids = []
        self.doc_ids = []

    def tearDown(self):
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                if self.topic_ids:
                    conn.execute("DELETE FROM catalog.items WHERE topic_id = ANY(%s::bigint[])", (self.topic_ids,))
                    conn.execute("DELETE FROM catalog.source_docs WHERE topic_id = ANY(%s::bigint[])", (self.topic_ids,))
                    conn.execute("DELETE FROM catalog.topics WHERE id = ANY(%s::bigint[])", (self.topic_ids,))
        tenant.activate("public", None)

    def _topic(self, label):
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                subject = conn.execute("SELECT id FROM catalog.subjects ORDER BY id LIMIT 1").fetchone()
                row = conn.execute(
                    "INSERT INTO catalog.topics (slug, title, subject_id, scope_summary, status, ord) "
                    "VALUES (%s, %s, %s, 'QA uniqueness topic', 'active', 9998) RETURNING id, slug, title, subject_id",
                    ("qa-uniq-%s-%s" % (label, self.suffix), "QA Uniq " + label, int(subject["id"])),
                ).fetchone()
                topic = dict(row)
                self.topic_ids.append(int(topic["id"]))
                doc = conn.execute(
                    "INSERT INTO catalog.source_docs (slug, topic_id, title, text, source_label, license, checksum) "
                    "VALUES (%s, %s, %s, %s, 'QA', 'test', %s) RETURNING id",
                    ("%s-doc" % topic["slug"], int(topic["id"]), "QA Golgi Notes", SOURCE_TEXT,
                     catalog_seed.source_checksum("qa-uniq-%s-%s" % (label, self.suffix))),
                ).fetchone()
                doc_id = int(doc["id"])
                self.doc_ids.append(doc_id)
                return topic, doc_id

    def _payload(self, question=QUESTION, options=None, answer=0):
        return {
            "question": question,
            "options": list(options or OPTIONS),
            "answer": answer,
            "explanation": (
                "The Golgi apparatus modifies and packages proteins into vesicles for secretion, "
                "while lysosomes digest waste, peroxisomes break down fatty acids and the nucleolus "
                "assembles ribosomal subunits."
            ),
            "topic": "Cell Biology",
            "difficulty": "medium",
            "question_format": "single_best",
            "cognitive_level": "conceptual",
            "source_quote": QUOTE,
            "passage": (
                "The Golgi apparatus modifies and packages proteins into vesicles for secretion. "
                "It receives proteins from the endoplasmic reticulum, adjusts their structure and "
                "sorts them for delivery inside or outside the cell. Lysosomes digest waste while the "
                "nucleolus assembles ribosomal subunits."
            ),
        }

    def test_publish_gate_is_global_across_topics_and_records_uniqueness(self):
        topic1, doc1 = self._topic("a")
        topic2, doc2 = self._topic("b")
        profile = catalog_supply._catalog_profile(topic1)
        with history_db._raw_connect("public") as conn:
            doc = {"id": doc1, "slug": topic1["slug"] + "-doc", "title": "QA Golgi Notes",
                   "source_label": "QA", "license": "test"}
            chunk = {"chunk_id": "qa-uniq-chunk", "text": SOURCE_TEXT, "kind": "prose",
                     "primary_locator": {"page": 1}, "provenance": []}
            with conn.transaction():
                ids1, dup1 = catalog_supply._publish_items(
                    conn, topic=topic1, doc=doc, chunk=chunk, items=[self._payload()], profile=profile,
                )
            self.assertEqual(len(ids1), 1, dup1)
            self.assertEqual(dup1, 0)
            row = conn.execute(
                "SELECT payload FROM catalog.items WHERE id = %s", (ids1[0],)
            ).fetchone()
            payload = row["payload"] if isinstance(row["payload"], dict) else {}
            self.assertIn("uniqueness", payload)
            self.assertTrue(payload["uniqueness"].get("question_key"))
            self.assertTrue(payload["uniqueness"].get("fact_key"))
            self.assertTrue(payload["uniqueness"].get("perspective_key"))

            # Same fact reworded and published under a different topic must be rejected
            # by the global uniqueness gate.
            doc2_obj = {"id": doc2, "slug": topic2["slug"] + "-doc", "title": "QA Golgi Notes",
                        "source_label": "QA", "license": "test"}
            reworded = self._payload(
                "Which cell organelle modifies proteins and packages them into membrane-bound vesicles for secretion?",
                ["Lysosome", "Golgi apparatus", "Peroxisome", "Nucleolus"], answer=1,
            )
            with conn.transaction():
                ids2, dup2 = catalog_supply._publish_items(
                    conn, topic=topic2, doc=doc2_obj, chunk=chunk, items=[reworded], profile=profile,
                )
            self.assertEqual(ids2, [])
            self.assertEqual(dup2, 1)
            count2 = conn.execute("SELECT count(*) AS c FROM catalog.items WHERE topic_id = %s",
                                  (int(topic2["id"]),)).fetchone()["c"]
            self.assertEqual(int(count2), 0)


    def test_catalog_uniqueness_report_endpoint(self):
        h = FakeHandler("/api/admin/mcq/uniqueness?limit=200")
        self.assertTrue(feature_admin.handle_get(h, "/api/admin/mcq/uniqueness"))
        code, body = h.last()
        self.assertEqual(code, 200, body)
        self.assertTrue(body.get("ok"))
        self.assertIn("duplicate_pairs", body)
        self.assertIn("unique_facts", body)
        self.assertIn("findings", body)
        self.assertIn("recent_tasks", body)

        h2 = FakeHandler("/api/admin/mcq/uniqueness?limit=oops")
        self.assertTrue(feature_admin.handle_get(h2, "/api/admin/mcq/uniqueness"))
        self.assertEqual(h2.last()[0], 400)

        tenant.activate("u_not_owner", None)
        h3 = FakeHandler("/api/admin/mcq/uniqueness")
        self.assertTrue(feature_admin.handle_get(h3, "/api/admin/mcq/uniqueness"))
        self.assertEqual(h3.last()[0], 403)
        tenant.activate("public", None)


if __name__ == "__main__":
    unittest.main(verbosity=2)
