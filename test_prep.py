#!/usr/bin/env python3
"""End-to-end tests for the MCQ Machine / Prep: catalog migrations, chooser API,
no-repeat sessions, instant feedback, resume, reports and ETA triage wiring."""
from __future__ import annotations

import concurrent.futures
import io
import json
import os
import re
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")

import api_tokens  # noqa: E402
import catalog_ops  # noqa: E402
import catalog_seed  # noqa: E402
import eta  # noqa: E402
import eta_test_support  # noqa: E402
import feature_prep  # noqa: E402
import history_db  # noqa: E402
import prep_service  # noqa: E402
import prep_coach  # noqa: E402
import quiz_packs  # noqa: E402
import tenant  # noqa: E402
import eta.handlers.io  # noqa: E402,F401  (register catalog ETA handler)

ROOT = Path(__file__).resolve().parent


def _drop_schema(name):
    try:
        with history_db._raw_connect("public") as conn:
            conn.execute('DROP SCHEMA IF EXISTS "%s" CASCADE' % name)
            conn.commit()
    except Exception:
        pass


class FakeHandler:
    def __init__(self, path, data=None):
        self.path = path
        self.data = data
        self.sent = []
        self.close_connection = False

    def _send(self, code, body, ctype="application/json", extra_headers=None):
        self.sent.append((code, body, extra_headers or {}))

    def last(self):
        return self.sent[-1][0], self.sent[-1][1]


class PrepEndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")
        cls._old_catalog_agent = os.environ.get("ZIVO_CATALOG_AGENT")
        os.environ["ZIVO_CATALOG_AGENT"] = "0"
        tenant.activate("public", None)
        history_db.init_db()
        catalog_seed.ensure_catalog(force=True)
        eta_test_support.clear_eta_tables()
        cls.eta_stop, cls.eta_thread = eta_test_support.start_io_worker(clear_pending=True)

    @classmethod
    def tearDownClass(cls):
        try:
            eta_test_support.stop_io_worker(cls.eta_stop, cls.eta_thread)
        except Exception:
            pass
        try:
            eta_test_support.clear_eta_tables()
        except Exception:
            pass
        if cls._old_catalog_agent is None:
            os.environ.pop("ZIVO_CATALOG_AGENT", None)
        else:
            os.environ["ZIVO_CATALOG_AGENT"] = cls._old_catalog_agent

    def setUp(self):
        os.environ.pop("ZIVO_PREP", None)
        os.environ.pop("ZIVO_PREP_REPORT_PER_MIN", None)
        self._old_catalog_repair = os.environ.get("ZIVO_CATALOG_REPAIR")
        os.environ["ZIVO_CATALOG_REPAIR"] = "0"
        self.schema = "prep_qa_" + uuid.uuid4().hex[:10]
        tenant.activate("public", None)
        self.tokens = None
        self.topics = []
        self.items = []
        self.extra_exams = []
        self.extra_subjects = []
        self._new_tenant()

    def tearDown(self):
        os.environ.pop("ZIVO_PREP", None)
        os.environ.pop("ZIVO_PREP_REPORT_PER_MIN", None)
        if getattr(self, "_old_catalog_repair", None) is None:
            os.environ.pop("ZIVO_CATALOG_REPAIR", None)
        else:
            os.environ["ZIVO_CATALOG_REPAIR"] = self._old_catalog_repair
        if self.tokens is not None:
            tenant.reset(self.tokens)
        tenant.activate("public", None)
        _drop_schema(self.schema)
        try:
            with history_db._raw_connect("public") as conn:
                with conn.transaction():
                    if self.items:
                        conn.execute(
                            "DELETE FROM catalog.agent_tasks WHERE kind = 'report_triage' "
                            "AND (target->>'item_id')::bigint = ANY(%s::bigint[])",
                            (self.items,),
                        )
                        conn.execute("DELETE FROM catalog.items WHERE id = ANY(%s::bigint[])", (self.items,))
                    for tid in self.topics:
                        conn.execute(
                            "DELETE FROM catalog.agent_tasks WHERE kind = 'refill' "
                            "AND (target->'scope'->>'topic_id' = %s OR dedupe_key IN ('refill:current_affairs', 'refill:weak', 'refill:mixed', 'refill:random'))",
                            (str(tid),),
                        )
                        conn.execute("DELETE FROM catalog.topics WHERE id = %s", (tid,))
                    for slug in self.extra_exams:
                        conn.execute(
                            "DELETE FROM catalog.agent_tasks WHERE kind = 'refill' AND target->'scope'->>'exam_slug' = %s",
                            (slug,),
                        )
                        conn.execute("DELETE FROM catalog.exams WHERE slug = %s", (slug,))
                    for slug in self.extra_subjects:
                        conn.execute("DELETE FROM catalog.subjects WHERE slug = %s", (slug,))
        except Exception as exc:
            print("[test_prep] cleanup warning: %r" % (exc,), flush=True)

    # ── helpers ────────────────────────────────────────────────────────────
    def _new_tenant(self):
        if self.tokens is not None:
            tenant.reset(self.tokens)
        tenant.activate("public", None)
        self.tokens = tenant.activate(self.schema, None)
        history_db.init_db()

    def _make_topic(self, item_count=4, subject_slug="polity", prefix="Fundamental Rights") -> tuple:
        slug = "qa-prep-" + uuid.uuid4().hex[:12]
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                srow = conn.execute("SELECT id FROM catalog.subjects WHERE slug = %s", (subject_slug,)).fetchone()
                if not srow:
                    srow = conn.execute(
                        "INSERT INTO catalog.subjects (slug, title, ord) VALUES (%s, %s, 99) "
                        "ON CONFLICT (slug) DO UPDATE SET title = EXCLUDED.title RETURNING id",
                        (subject_slug, subject_slug.title()),
                    ).fetchone()
                    self.extra_subjects.append(subject_slug)
                sid = int(srow["id"])
                trow = conn.execute(
                    "INSERT INTO catalog.topics (slug, title, subject_id, scope_summary, status, ord) "
                    "VALUES (%s, %s, %s, 'QA topic', 'active', 99) RETURNING id",
                    (slug, prefix + " QA " + slug[-4:], sid),
                ).fetchone()
                tid = int(trow["id"])
                item_ids = []
                for i in range(int(item_count)):
                    stem = "QA %s question %d for topic %s?" % (prefix, i + 1, slug[-4:])
                    options = ["Fundamental principle %d" % (i + 1), "Doctrine alpha %d" % (i + 1),
                               "Doctrine beta %d" % (i + 1), "Doctrine gamma %d" % (i + 1)]
                    answer_idx = i % 4
                    options = options[1:]
                    options.insert(answer_idx, "Fundamental principle %d" % (i + 1))
                    fp = quiz_packs.fingerprint({"question": stem, "options": options})
                    expl = {
                        "core": (
                            "Fundamental principle %d is right because QA explanation %d. "
                            "Doctrine alpha %d, doctrine beta %d and doctrine gamma %d do not state that rule."
                            % (i + 1, i + 1, i + 1, i + 1, i + 1)
                        ),
                        "option_notes": [
                            ("Correct - %s." if idx == answer_idx else "Incorrect - %s.")
                            % options[idx] for idx in range(4)
                        ],
                        "takeaway": "QA takeaway %d." % (i + 1),
                    }
                    irow = conn.execute(
                        "INSERT INTO catalog.items (fingerprint, topic_id, format, stem, options, answer, "
                        "explanation, source_ref, difficulty, cognitive, status, quality) "
                        "VALUES (%s, %s, 'single_best', %s, %s, %s, %s, %s, 'medium', 'recall', 'approved', 85) "
                        "RETURNING id",
                        (
                            fp, tid, stem, history_db._jsonb(options), history_db._jsonb(answer_idx),
                            history_db._jsonb(expl), history_db._jsonb({"label": "QA source ref"}),
                        ),
                    ).fetchone()
                    item_ids.append(int(irow["id"]))
        self.topics.append(tid)
        self.items.extend(item_ids)
        return tid, item_ids

    def _get(self, full_path, route_path=None):
        h = FakeHandler(full_path)
        handled = feature_prep.handle_get(h, route_path if route_path is not None else full_path.split("?", 1)[0])
        self.assertTrue(handled)
        return h.last()

    def _post(self, path, data=None):
        h = FakeHandler(path, data)
        handled = feature_prep.handle_post_json(h, path, {} if data is None else data)
        self.assertTrue(handled)
        return h.last()

    def _start(self, scope, limit=8):
        code, body = self._post("/api/prep/sessions", {"scope": scope, "limit": limit})
        self.assertEqual(code, 200, body)
        return body

    # ── tests ──────────────────────────────────────────────────────────────
    def test_seed_taxonomy_home_search_exam_and_health(self):
        code, home = self._get("/api/prep/home")
        self.assertEqual(code, 200)
        self.assertTrue(home["ok"])
        self.assertGreaterEqual(len(home["exams"]), 12)
        self.assertGreaterEqual(len(home["subjects"]), 8)
        self.assertGreaterEqual(home["pool"]["items"], 39)
        self.assertTrue(home["topics"])
        self.assertTrue(all("subject_title" in t and t["item_count"] > 0 for t in home["topics"]))
        self.assertEqual(sum(s["item_count"] for s in home["subjects"]), home["pool"]["items"])
        self.assertEqual(sum(t["item_count"] for t in home["topics"]), home["pool"]["items"])
        slugs = {e["slug"] for e in home["exams"]}
        for needed in ("upsc-cse-prelims", "software-engineering", "aptitude", "school-boards", "neet-ug", "jee-main"):
            self.assertIn(needed, slugs)
        for exam in home["exams"]:
            self.assertTrue(exam["subjects"], exam["slug"])
            self.assertEqual(exam["item_count"], sum(s["item_count"] for s in exam["subjects"]), exam["slug"])
        sw_exam = next(e for e in home["exams"] if e["slug"] == "software-engineering")
        sw_subjects = {s["slug"] for s in sw_exam["subjects"]}
        for soft in ("programming", "web-development", "sql", "data-structures", "devops",
                     "computer-fundamentals", "software-testing", "cybersecurity", "system-design",
                     "data-ai", "mobile-development", "company-interview"):
            self.assertIn(soft, sw_subjects)
        for unrelated in ("mathematics", "reasoning", "verbal-ability"):
            self.assertNotIn(unrelated, sw_subjects)
        code, sw_detail = self._get("/api/prep/exams/software-engineering")
        self.assertEqual(code, 200)
        sw_topic_slugs = {t["slug"] for s in sw_detail["exam"]["subjects"] for t in s["topics"]}
        self.assertIn("python-fundamentals", sw_topic_slugs)
        self.assertIn("react", sw_topic_slugs)
        for unrelated_topic in ("percentages", "ratio-proportion-averages", "grammar-usage",
                                "number-series", "logical-reasoning-puzzles", "verbal-reasoning"):
            self.assertNotIn(unrelated_topic, sw_topic_slugs)

        apt_exam = next(e for e in home["exams"] if e["slug"] == "aptitude")
        self.assertEqual(apt_exam["title"], "Aptitude")
        self.assertEqual(apt_exam["kind"], "track")
        self.assertEqual({s["slug"] for s in apt_exam["subjects"]},
                         {"mathematics", "reasoning", "verbal-ability"})
        code, apt_detail = self._get("/api/prep/exams/aptitude")
        self.assertEqual(code, 200)
        self.assertEqual({s["slug"] for s in apt_detail["exam"]["subjects"]},
                         {"mathematics", "reasoning", "verbal-ability"})
        apt_topic_slugs = {t["slug"] for s in apt_detail["exam"]["subjects"] for t in s["topics"]}
        for aptitude_topic in ("percentages", "ratio-proportion-averages", "profit-loss-interest",
                               "time-speed-work", "probability-permutations",
                               "number-system-data-interpretation", "number-series",
                               "logical-reasoning-puzzles", "coding-decoding-syllogisms",
                               "grammar-usage", "reading-comprehension", "verbal-reasoning"):
            self.assertIn(aptitude_topic, apt_topic_slugs)
        for software_topic in ("python-fundamentals", "react", "docker-kubernetes"):
            self.assertNotIn(software_topic, apt_topic_slugs)

        code, search = self._get("/api/prep/search?q=fundamental", "/api/prep/search")
        self.assertEqual(code, 200)
        self.assertTrue(any(t["slug"] == "fundamental-rights" for t in search["results"]["topics"]))
        code, search2 = self._get("/api/prep/search?q=python", "/api/prep/search")
        self.assertTrue(any(t["slug"] == "python-fundamentals" for t in search2["results"]["topics"]))
        code, search3 = self._get("/api/prep/search?q=zzzznotfound", "/api/prep/search")
        self.assertEqual(search3["results"], {"exams": [], "subjects": [], "topics": []})
        code, search4 = self._get("/api/prep/search?q=upsc", "/api/prep/search")
        self.assertTrue(any(e["slug"] == "upsc-cse-prelims" for e in search4["results"]["exams"]))

        code, exam = self._get("/api/prep/exams/upsc-cse-prelims")
        self.assertEqual(code, 200)
        self.assertEqual(exam["exam"]["slug"], "upsc-cse-prelims")
        self.assertTrue(exam["exam"]["subjects"])
        topics = [t for s in exam["exam"]["subjects"] for t in s["topics"]]
        self.assertTrue(any(t["slug"] == "fundamental-rights" and t["exam_slug"] == "upsc-cse-prelims" for t in topics))

        code, health = self._get("/api/prep/health")
        self.assertEqual(code, 200)
        self.assertTrue(health["ok"])
        tick = catalog_ops.ops_tick()
        self.assertIn("events", tick)
        code, health2 = self._get("/api/prep/health")
        self.assertEqual(health2["status"], "ok")
        self.assertTrue(health2["fresh"])
        self.assertIn("catalog.ops_tick", health2["pipelines"])

    def test_start_hides_answer_key_and_answer_reveals_verified_feedback(self):
        tid, item_ids = self._make_topic(4)
        body = self._start({"kind": "topic", "topic_id": tid}, limit=3)
        session = body["session"]
        self.assertEqual(session["scope_kind"], "topic")
        self.assertEqual(session["status"], "active")
        self.assertEqual(len(body["questions"]), 3)
        self.assertFalse(body["exhausted"])
        raw = json.dumps(body)
        for forbidden in ("answer_idx", "correct_index", "correct_display_idx", "explanation", "correct_answer", "source_ref"):
            self.assertNotIn(forbidden, raw)
        q0 = body["questions"][0]
        self.assertEqual(len(q0["options"]), 4)
        self.assertEqual(q0["topic"]["id"], tid)
        self.assertTrue(q0["payload"] is not None)
        sid = session["id"]
        with history_db._connect() as conn:
            rows = conn.execute(
                "SELECT ord, catalog_item_id, option_order, correct_display, answer FROM prep_session_items psi "
                "JOIN catalog.items ci ON ci.id = psi.catalog_item_id WHERE psi.session_id = %s ORDER BY ord", (sid,)
            ).fetchall()
            self.assertEqual(len(rows), 3)
            self.assertEqual(len({int(r["catalog_item_id"]) for r in rows}), 3)
            correct0 = int(rows[0]["correct_display"])
            correct1 = int(rows[1]["correct_display"])
            item0 = int(rows[0]["catalog_item_id"])
            item1 = int(rows[1]["catalog_item_id"])
        code, fb = self._post("/api/prep/sessions/%s/answer" % sid, {"ord": 0, "choice": correct0, "elapsed_ms": 900})
        self.assertEqual(code, 200, fb)
        self.assertTrue(fb["ok"])
        self.assertTrue(fb["correct"])
        self.assertEqual(fb["correct_index"], correct0)
        self.assertEqual(fb["chosen_index"], correct0)
        self.assertFalse(fb["already_answered"])
        self.assertEqual(len(fb["explanation"]["option_notes"]), 4)
        self.assertTrue(fb["explanation"]["core"].startswith("Fundamental principle"))
        self.assertEqual(fb["citation"], "QA source ref")
        self.assertEqual(fb["session"]["answered"], 1)
        self.assertEqual(fb["session"]["correct"], 1)
        raw_fb = json.dumps(fb)
        self.assertNotIn(str(item0) + "_answer", raw_fb)
        # Idempotent retry with a different choice keeps the original answer and does not double count.
        code, fb_again = self._post("/api/prep/sessions/%s/answer" % sid, {"ord": 0, "choice": (correct0 + 1) % 4})
        self.assertEqual(code, 200)
        self.assertTrue(fb_again["already_answered"])
        self.assertEqual(fb_again["chosen_index"], correct0)
        self.assertEqual(fb_again["session"]["answered"], 1)
        # Wrong answer on question 1 reveals the correct option and stores a review item.
        wrong = (correct1 + 1) % 4
        code, fb_wrong = self._post("/api/prep/sessions/%s/answer" % sid, {"ord": 1, "choice": wrong})
        self.assertEqual(code, 200)
        self.assertFalse(fb_wrong["correct"])
        self.assertEqual(fb_wrong["correct_index"], correct1)
        self.assertEqual(fb_wrong["chosen_index"], wrong)
        self.assertIn("Incorrect -", fb_wrong["explanation"]["option_notes"][wrong])
        self.assertEqual(fb_wrong["session"]["answered"], 2)
        self.assertEqual(fb_wrong["session"]["correct"], 1)
        with history_db._connect() as conn:
            hist = conn.execute(
                "SELECT correct_count, wrong_count FROM prep_item_history WHERE catalog_item_id = %s", (item0,)
            ).fetchone()
            self.assertEqual((int(hist["correct_count"]), int(hist["wrong_count"])), (1, 0))
            hist1 = conn.execute(
                "SELECT correct_count, wrong_count, state FROM prep_item_history WHERE catalog_item_id = %s", (item1,)
            ).fetchone()
            self.assertEqual((int(hist1["correct_count"]), int(hist1["wrong_count"]), hist1["state"]), (0, 1, "answered"))
            rev = conn.execute("SELECT kind, answer FROM review_items WHERE item_key = %s", ("catalog:%d" % item1,)).fetchone()
            self.assertIsNotNone(rev)
            self.assertEqual(rev["kind"], "quiz")
        # Invalid payloads are rejected with 400.
        code, bad = self._post("/api/prep/sessions/%s/answer" % sid, {"ord": 0, "choice": 9})
        self.assertEqual(code, 400)
        code, bad2 = self._post("/api/prep/sessions/%s/answer" % sid, {"ord": 99, "choice": 0})
        self.assertEqual(code, 404)
        code, bad3 = self._post("/api/prep/sessions/%s/answer" % sid, {"choice": 0})
        self.assertEqual(code, 400)

    def test_no_repeat_resume_end_continue_and_route_contract(self):
        tid, _ids = self._make_topic(6)
        first = self._start({"kind": "topic", "topic_id": tid}, limit=4)
        sid1 = first["session"]["id"]
        ords = [q["ord"] for q in first["questions"]]
        second = self._start({"kind": "topic", "topic_id": tid}, limit=4)
        sid2 = second["session"]["id"]
        self.assertEqual(len(second["questions"]), 2)
        self.assertFalse(second["exhausted"])
        ids1 = {q["item_id"] for q in first["questions"]}
        ids2 = {q["item_id"] for q in second["questions"]}
        self.assertFalse(ids1 & ids2, "sessions must never share unseen items")
        self.assertEqual(ids1 | ids2, set(_ids))
        # Answer one question on session 1, then end through the route.
        with history_db._connect() as conn:
            correct0 = int(conn.execute(
                "SELECT correct_display FROM prep_session_items WHERE session_id = %s AND ord = %s", (sid1, ords[0])
            ).fetchone()["correct_display"])
        code, fb = self._post("/api/prep/sessions/%s/answer" % sid1, {"ord": ords[0], "choice": correct0})
        self.assertEqual(code, 200)
        self.assertTrue(fb["correct"])
        code, cur = self._get("/api/prep/sessions/%s/current" % sid1)
        self.assertEqual(code, 200)
        self.assertEqual(len(cur["questions"]), 3)
        self.assertEqual([q["ord"] for q in cur["questions"]], ords[1:])
        self.assertFalse(cur["needs_next"])
        # End -> summary; ended sessions refuse next until continue.
        code, ended = self._post("/api/prep/sessions/%s/end" % sid1, {})
        self.assertEqual(code, 200)
        self.assertEqual(ended["session"]["status"], "ended")
        self.assertEqual(ended["summary"]["answered"], 1)
        self.assertEqual(ended["summary"]["correct"], 1)
        self.assertEqual(ended["summary"]["accuracy"], 100.0)
        self.assertEqual(len(ended["summary"]["topics"]), 1)
        self.assertEqual(ended["summary"]["topics"][0]["answered"], 1)
        code, refused = self._post("/api/prep/sessions/%s/next" % sid1, {"limit": 2})
        self.assertEqual(code, 409)
        self.assertEqual(refused["error_code"], "session_ended")
        code, cont = self._post("/api/prep/sessions/%s/continue" % sid1, {})
        self.assertEqual(code, 200)
        self.assertEqual(cont["session"]["status"], "active")
        self.assertEqual(len(cont["questions"]), 3)
        # All 6 unseen items are now claimed across the two sessions: next exhausts with choices + refill task.
        code, nx = self._post("/api/prep/sessions/%s/next" % sid1, {"limit": 4})
        self.assertEqual(code, 200)
        self.assertEqual(nx["questions"], [])
        self.assertTrue(nx["exhausted"])
        self.assertTrue(nx["refill_requested"])
        kinds = [s["kind"] for s in nx["suggestions"]]
        self.assertIn("mixed", kinds)
        self.assertTrue(nx["suggestions"][0]["topic_id"] != tid or nx["suggestions"][0]["kind"] != "topic")

    def test_weak_scope_and_random_and_current_affairs_and_zero_pool(self):
        tid, _ids = self._make_topic(3)
        first = self._start({"kind": "topic", "topic_id": tid}, limit=1)
        sid = first["session"]["id"]
        q0 = first["questions"][0]
        with history_db._connect() as conn:
            correct = int(conn.execute(
                "SELECT correct_display FROM prep_session_items WHERE session_id = %s AND ord = %s", (sid, q0["ord"])
            ).fetchone()["correct_display"])
        wrong = (correct + 1) % 4
        code, fb = self._post("/api/prep/sessions/%s/answer" % sid, {"ord": q0["ord"], "choice": wrong})
        self.assertEqual(code, 200)
        self.assertFalse(fb["correct"])
        weak = self._start({"kind": "weak"}, limit=8)
        self.assertEqual(len(weak["questions"]), 2)
        self.assertTrue(all(q["topic"]["id"] == tid for q in weak["questions"]))
        self.assertFalse({q["item_id"] for q in weak["questions"]} & {q0["item_id"]})
        rnd = self._start({"kind": "random"}, limit=3)
        self.assertEqual(len(rnd["questions"]), 3)
        mixed = self._start({"kind": "mixed"}, limit=3)
        self.assertEqual(len(mixed["questions"]), 3)
        empty = self._start({"kind": "current_affairs"}, limit=3)
        self.assertEqual(empty["questions"], [])
        self.assertTrue(empty["exhausted"])
        self.assertTrue(empty["refill_requested"])
        self.assertIn("mixed", [s["kind"] for s in empty["suggestions"]])
        # Zero-item topic starts exhausted and enqueues exactly one active refill task.
        empty_tid, _ = self._make_topic(0)
        empty2 = self._start({"kind": "topic", "topic_id": empty_tid}, limit=3)
        self.assertEqual(empty2["questions"], [])
        self.assertTrue(empty2["exhausted"])
        self.assertTrue(empty2["refill_task_id"])
        code, again = self._post("/api/prep/sessions/%s/next" % empty2["session"]["id"], {"limit": 3})
        self.assertTrue(again["exhausted"])
        with history_db._raw_connect("public") as conn:
            n = conn.execute(
                "SELECT count(*) AS c FROM catalog.agent_tasks WHERE kind = 'refill' "
                "AND target->'scope'->>'topic_id' = %s AND status IN ('queued', 'submitted', 'running')",
                (str(empty_tid),),
            ).fetchone()
            self.assertEqual(int(n["c"]), 1)
            self.assertEqual(int(again["refill_task_id"]), int(empty2["refill_task_id"]))

    def test_mixed_fresh_window_and_current_affairs_archive_filters(self):
        from unittest import mock

        today = "2026-12-31"
        ca_tid, ca_ids = self._make_topic(7, subject_slug="current-affairs", prefix="Daily Current Affairs")
        other_tid, other_ids = self._make_topic(1, subject_slug="polity", prefix="Old But Not News")
        # Current affairs: today, yesterday and day before are fresh; older,
        # undated and future-dated items never enter mixed practice.
        dates = ["2026-12-31", "2026-12-30", "2026-12-29", "2026-12-28", None, "2027-06-01", "2026-12-31"]
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                for item_id, value in zip(ca_ids, dates):
                    conn.execute(
                        "UPDATE catalog.items SET as_of_date = %s::date WHERE id = %s",
                        (value, item_id),
                    )
                conn.execute(
                    "UPDATE catalog.items SET as_of_date = DATE '2020-01-01' WHERE id = %s",
                    (other_ids[0],),
                )
        fresh = set(ca_ids[:3]) | {ca_ids[6]}
        older = {ca_ids[3], ca_ids[4]}
        future = {ca_ids[5]}
        archive = fresh | older
        with mock.patch.dict(os.environ, {"ZIVO_CATALOG_NEWS_TODAY": today}):
            with history_db._connect() as conn:
                mixed_ids = set(prep_service._candidate_ids(conn, {"kind": "mixed"}, 1000))
                self.assertTrue(fresh <= mixed_ids, (fresh, mixed_ids))
                self.assertFalse((older | future) & mixed_ids)
                self.assertIn(other_ids[0], mixed_ids, "old non-current-affairs items stay eligible")

                # Current-affairs-only practice reaches the full archive.
                resolved = prep_service._resolve_scope(conn, {"kind": "current_affairs"})
                ca_scope_ids = set(prep_service._candidate_ids(conn, resolved, 1000))
                self.assertTrue(archive <= ca_scope_ids, (archive, ca_scope_ids))
                self.assertFalse(future & ca_scope_ids)
                self.assertEqual(resolved["title"], "All current affairs")

                recent = prep_service._resolve_scope(conn, {"kind": "current_affairs", "period": "recent"})
                recent_ids = set(prep_service._candidate_ids(conn, recent, 1000))
                self.assertTrue(fresh <= recent_ids)
                self.assertFalse((older | future) & recent_ids)

                year_scope = prep_service._resolve_scope(conn, {"kind": "current_affairs", "year": "2026"})
                year_ids = set(prep_service._candidate_ids(conn, year_scope, 1000))
                self.assertTrue(fresh <= year_ids)
                self.assertIn(ca_ids[3], year_ids)
                self.assertFalse((older - {ca_ids[3]}) & year_ids)
                self.assertFalse(future & year_ids)

                day_scope = prep_service._resolve_scope(
                    conn, {"kind": "current_affairs", "date": "2026-12-30"}
                )
                self.assertEqual(set(prep_service._candidate_ids(conn, day_scope, 1000)), {ca_ids[1]})

                week_scope = prep_service._resolve_scope(
                    conn, {"kind": "current_affairs", "week_start": "2026-12-28"}
                )
                week_ids = set(prep_service._candidate_ids(conn, week_scope, 1000))
                self.assertTrue({ca_ids[0], ca_ids[1], ca_ids[2], ca_ids[3]} <= week_ids)
                self.assertFalse(({ca_ids[4], ca_ids[5]}) & week_ids)

                topic_scope = prep_service._resolve_scope(
                    conn, {"kind": "topic", "topic_id": ca_tid}
                )
                topic_ids = set(prep_service._candidate_ids(conn, topic_scope, 1000))
                self.assertTrue(archive <= topic_ids)
                self.assertFalse(future & topic_ids)
            overview = prep_service.current_affairs_overview()
            overview_ids = {int(it["item_id"]) for it in overview["items"]}
            self.assertTrue(fresh <= overview_ids, (fresh, overview_ids))
            self.assertFalse((older | future) & overview_ids)
            self.assertEqual(overview["window"], {"start": "2026-12-29", "end": "2026-12-31", "days": 3})
            self.assertTrue(all("answer" not in it and "explanation" not in it for it in overview["items"]))
            archive_overview = prep_service.current_affairs_overview({"period": "all"})
            archive_ids = {int(it["item_id"]) for it in archive_overview["items"]}
            self.assertTrue(archive <= archive_ids)
            self.assertFalse(future & archive_ids)
            self.assertTrue(any(y["year"] == "2026" for y in archive_overview["years"]))
            year_overview = prep_service.current_affairs_overview({"period": "year", "year": "2026"})
            year_view_ids = {int(it["item_id"]) for it in year_overview["items"]}
            self.assertIn(ca_ids[3], year_view_ids)
            self.assertNotIn(ca_ids[4], year_view_ids)

    def test_dynamic_public_explainers_and_current_affairs_page_for_catalog_items(self):
        from unittest import mock

        import mcq_explainers
        import mcq_public

        tid, item_ids = self._make_topic(2, subject_slug="current-affairs", prefix="Fresh Affairs")
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute(
                    "UPDATE catalog.items SET as_of_date = DATE '2026-12-31' WHERE id = %s",
                    (item_ids[0],),
                )
                conn.execute(
                    "UPDATE catalog.items SET as_of_date = DATE '2026-12-20' WHERE id = %s",
                    (item_ids[1],),
                )
                row = conn.execute(
                    "SELECT stem, options FROM catalog.items WHERE id = %s", (item_ids[0],),
                ).fetchone()
        slug = mcq_public.fallback_slug(row["stem"], row["options"])
        with mock.patch.dict(os.environ, {"ZIVO_CATALOG_NEWS_TODAY": "2026-12-31"}):
            html = mcq_explainers.render_item_page(
                slug, app_base="https://zivo.fyi", site_base="https://zivo.fyi/site"
            )
            self.assertTrue(html)
            self.assertIn("Fresh Affairs", html)
            self.assertIn("BlogPosting", html)
            self.assertIn(row["stem"], html)
            self.assertNotIn("{{SITE_BASE}}", html)
            self.assertNotIn("{{APP_BASE}}", html)
            self.assertTrue(mcq_explainers.render_item_cover(
                slug, app_base="https://zivo.fyi", site_base="https://zivo.fyi/site"
            ).startswith("<svg"))
            affairs = mcq_explainers.render_current_affairs_page(
                app_base="https://zivo.fyi", site_base="https://zivo.fyi/site"
            )
            self.assertIn(row["stem"], affairs)
            self.assertIn("../%s/" % slug, affairs)
            self.assertIn("Current affairs MCQs", affairs)
            overview = prep_service.current_affairs_overview()
            overview_ids = {int(it["item_id"]) for it in overview["items"]}
            self.assertIn(item_ids[0], overview_ids)
            self.assertNotIn(item_ids[1], overview_ids)
            archive_page = mcq_explainers.render_current_affairs_page(
                app_base="https://zivo.fyi", site_base="https://zivo.fyi/site", params={"period": "all"}
            )
            self.assertIn(row["stem"], archive_page)
            self.assertIn("period=all", archive_page)
            old_row = None
            with history_db._raw_connect("public") as conn:
                old_row = conn.execute(
                    "SELECT stem FROM catalog.items WHERE id = %s", (item_ids[1],),
                ).fetchone()
            self.assertIn(old_row["stem"], archive_page)

    def test_concurrent_sessions_never_double_serve(self):
        tid, ids = self._make_topic(8)
        def run_one():
            tok = tenant.activate(self.schema, None)
            try:
                return prep_service.start_session({"kind": "topic", "topic_id": tid}, limit=4)
            finally:
                tenant.reset(tok)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(run_one)
            f2 = pool.submit(run_one)
            r1 = f1.result(timeout=20)
            r2 = f2.result(timeout=20)
        self.assertEqual(len(r1["questions"]), 4)
        self.assertEqual(len(r2["questions"]), 4)
        a = {q["item_id"] for q in r1["questions"]}
        b = {q["item_id"] for q in r2["questions"]}
        self.assertFalse(a & b)
        self.assertEqual(a | b, set(ids))

    def test_report_quarantine_refill_and_eta_triage(self):
        tid, ids = self._make_topic(2)
        item0, item1 = ids
        with history_db._raw_connect("public") as conn:
            conn.execute("UPDATE catalog.items SET status = 'approved' WHERE id = ANY(%s::bigint[])", ([item0, item1],))
            conn.commit()
        eta_test_support.clear_eta_tables()
        code, rep = self._post("/api/prep/items/%d/report" % item0, {"reason_code": "wrong_answer", "note": "key looks wrong"})
        self.assertEqual(code, 200, rep)
        self.assertTrue(rep["ok"])
        self.assertTrue(rep["quarantined"])
        self.assertEqual(rep["status"], "open")
        report_id = int(rep["report_id"])
        code, rep_again = self._post("/api/prep/items/%d/report" % item0, {"reason_code": "wrong_answer"})
        self.assertEqual(code, 200)
        self.assertTrue(rep_again["already_reported"])
        self.assertEqual(int(rep_again["report_id"]), report_id)
        with history_db._raw_connect("public") as conn:
            item0_row = conn.execute("SELECT status FROM catalog.items WHERE id = %s", (item0,)).fetchone()
            self.assertEqual(item0_row["status"], "quarantined")
            nreports = conn.execute("SELECT count(*) AS c FROM catalog.item_reports WHERE item_id = %s", (item0,)).fetchone()
            self.assertEqual(int(nreports["c"]), 1)
        with history_db._connect() as conn:
            preps = conn.execute("SELECT count(*) AS c FROM prep_reports WHERE catalog_item_id = %s", (item0,)).fetchone()
            self.assertEqual(int(preps["c"]), 1)
        # Every new report hides the item while the repair agent checks it.
        code, rep2 = self._post("/api/prep/items/%d/report" % item1, {"reason_code": "unclear", "note": "typo"})
        self.assertEqual(code, 200)
        self.assertTrue(rep2["quarantined"])
        self.assertEqual(rep2["status"], "open")
        with history_db._raw_connect("public") as conn:
            self.assertEqual(conn.execute("SELECT status FROM catalog.items WHERE id = %s", (item1,)).fetchone()["status"], "quarantined")
        # Scheduler tick submits ETA jobs; the IO worker runs the handler.
        tick = catalog_ops.ops_tick()
        self.assertGreaterEqual(int(tick["submitted"]), 2)
        with history_db._raw_connect("public") as conn:
            jobs = conn.execute(
                "SELECT id, dedupe_key, status FROM public.eta_jobs WHERE name = %s ORDER BY created_at", (catalog_ops.NODE_REPORT_TRIAGE,)
            ).fetchall()
        self.assertGreaterEqual(len(jobs), 2)
        for job in jobs:
            done = eta_test_support.wait_job(str(job["id"]), timeout=15.0)
            self.assertIsNotNone(done)
            self.assertEqual(done.status.value, "succeeded", getattr(done, "error", ""))
        with history_db._raw_connect("public") as conn:
            r0 = conn.execute("SELECT status, resolution FROM catalog.item_reports WHERE id = %s", (report_id,)).fetchone()
            self.assertEqual((r0["status"], r0["resolution"]), ("confirmed", "auto_quarantined"))
            r1 = conn.execute("SELECT status, resolution FROM catalog.item_reports WHERE id = %s", (int(rep2["report_id"]),)).fetchone()
            self.assertEqual((r1["status"], r1["resolution"]), ("reviewed", "recorded_for_audit"))
            self.assertEqual(conn.execute("SELECT status FROM catalog.items WHERE id = %s", (item1,)).fetchone()["status"], "quarantined")
            tasks = conn.execute(
                "SELECT status FROM catalog.agent_tasks WHERE kind = 'report_triage' AND (target->>'item_id')::bigint = ANY(%s::bigint[])",
                ([item0, item1],),
            ).fetchall()
            self.assertTrue(tasks and all(t["status"] == "done" for t in tasks))
            hb = conn.execute("SELECT last_ok_at FROM catalog.pipeline_heartbeats WHERE pipeline = 'catalog.report_triage'").fetchone()
            self.assertIsNotNone(hb)
        # Both items are now quarantined, so a fresh session on the topic is exhausted.
        empty = self._start({"kind": "topic", "topic_id": tid}, limit=2)
        self.assertEqual(empty["questions"], [])
        self.assertTrue(empty["exhausted"])
        # Invalid report inputs.
        code, bad = self._post("/api/prep/items/%d/report" % item0, {"reason_code": "not_a_reason"})
        self.assertEqual(code, 400)
        code, missing = self._post("/api/prep/items/999999999/report", {"reason_code": "unclear"})
        self.assertEqual(code, 404)

    def test_report_auto_fix_over_eta_and_repair_revision(self):
        import tutor_harness
        tid, ids = self._make_topic(1)
        item0 = ids[0]
        with history_db._raw_connect("public") as conn:
            conn.execute("UPDATE catalog.items SET status = 'approved' WHERE id = %s", (item0,))
            conn.commit()
            row = conn.execute("SELECT stem, options FROM catalog.items WHERE id = %s", (item0,)).fetchone()
        eta_test_support.clear_eta_tables()
        choice_options = list(row["options"])
        correct_choice = str(choice_options[1])
        other_choices = [str(o) for i, o in enumerate(choice_options) if i != 1]
        payload = {
            "action": "fix",
            "issue": "wrong_answer",
            "confidence": 0.93,
            "reasoning": "The helper question keyed the wrong option.",
            "summary": "Corrected the answer key.",
            "fixed": {
                "question": str(row["stem"]),
                "options": choice_options,
                "answer": 1,
                "explanation": (
                    "%s matches the stated fact and is correct because it follows the rule established "
                    "in this topic. %s, %s and %s are incorrect distractors that contradict the same fact."
                    % (correct_choice, other_choices[0], other_choices[1], other_choices[2])
                ),
                "passage": (
                    "Fundamental Rights are protected by the Constitution of India. They guarantee "
                    "equality, freedom, dignity and remedies for citizens. The Supreme Court can enforce "
                    "these rights when they are violated. Public authorities must respect these guarantees "
                    "in their actions and decisions."
                ),
            },
        }
        os.environ["ZIVO_CATALOG_REPAIR"] = "1"
        reply = {"text": json.dumps(payload), "usage": {"input": 90, "output": 40}}
        with mock.patch.object(tutor_harness, "pi_mcq_repair_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_mcq_repair", return_value=reply) as call:
            code, rep = self._post("/api/prep/items/%d/report" % item0, {"reason_code": "wrong_answer", "note": "key is wrong"})
            self.assertEqual(code, 200, rep)
            self.assertTrue(rep["quarantined"])
            report_id = int(rep["report_id"])
            tick = catalog_ops.ops_tick()
            self.assertGreaterEqual(int(tick["submitted"]), 1)
            with history_db._raw_connect("public") as conn:
                job = conn.execute(
                    "SELECT id FROM public.eta_jobs WHERE name = %s ORDER BY created_at DESC LIMIT 1",
                    (catalog_ops.NODE_REPORT_TRIAGE,),
                ).fetchone()
            done = eta_test_support.wait_job(str(job["id"]), timeout=15.0)
            self.assertEqual(done.status.value, "succeeded", getattr(done, "error", ""))
            self.assertEqual(call.call_count, 1)
        with history_db._raw_connect("public") as conn:
            item = conn.execute("SELECT status, answer, explanation FROM catalog.items WHERE id = %s", (item0,)).fetchone()
            self.assertEqual(item["status"], "approved")
            self.assertEqual(int(item["answer"]), 1)
            self.assertIn("matches the stated fact", item["explanation"]["core"])
            rep_row = conn.execute(
                "SELECT status, resolution FROM catalog.item_reports WHERE id = %s", (report_id,)
            ).fetchone()
            self.assertEqual((rep_row["status"], rep_row["resolution"]), ("confirmed", "auto_fixed"))
            rev = conn.execute(
                "SELECT action, before_state, after_state FROM catalog.item_revisions "
                "WHERE report_id = %s ORDER BY id DESC LIMIT 1", (report_id,)
            ).fetchone()
            self.assertIsNotNone(rev)
            self.assertEqual(rev["action"], "fixed")
            self.assertEqual(int(rev["before_state"]["answer"]), 0)
            self.assertEqual(int(rev["after_state"]["answer"]), 1)

    def _make_format_topic(self):
        slug = "qa-fmt-" + uuid.uuid4().hex[:12]
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                srow = conn.execute("SELECT id FROM catalog.subjects WHERE slug = 'polity'").fetchone()
                if not srow:
                    srow = conn.execute(
                        "INSERT INTO catalog.subjects (slug, title, ord) VALUES ('polity', 'Polity', 99) "
                        "ON CONFLICT (slug) DO UPDATE SET title = EXCLUDED.title RETURNING id",
                    ).fetchone()
                tid = int(conn.execute(
                    "INSERT INTO catalog.topics (slug, title, subject_id, scope_summary, status, ord) "
                    "VALUES (%s, %s, %s, 'QA format topic', 'active', 99) RETURNING id",
                    (slug, "QA format topic " + slug[-4:], int(srow["id"])),
                ).fetchone()["id"])
                specs = [
                    ("multi_select", "Which two options are prime numbers in this QA question?",
                     ["2", "4", "5", "9"], [1, 3] if False else [0, 2], ["prime", "composite", "prime", "composite"]),
                    ("multi_select", "Which two options are vowels in this QA question?",
                     ["a", "b", "e", "c"], [0, 2], ["vowel", "consonant", "vowel", "consonant"]),
                    ("numerical_entry", "A body travels 75 m in 6 s. What is its speed in m/s?",
                     [], {"value": 12.5, "tolerance": 0.05}, []),
                    ("numerical_entry", "What is 6 multiplied by 7 in this QA calculation?",
                     [], {"value": 42.0, "tolerance": 0.0}, []),
                ]
                item_ids = []
                for idx, (fmt, stem, options, answer, kinds) in enumerate(specs):
                    if fmt == "multi_select":
                        correct = set(answer)
                        notes = [
                            ("Correct - option %d matches the tested fact." if i in correct
                             else "Incorrect - option %d does not match the tested fact.") % i
                            for i in range(len(options))
                        ]
                        core = "The correct statements are %s because each satisfies the tested property." % ", ".join(
                            options[i] for i in answer
                        )
                    else:
                        notes = []
                        core = "The calculated value is %s from the printed data." % (
                            "12.5" if answer["value"] == 12.5 else "42"
                        )
                    expl = {"core": core, "option_notes": notes, "takeaway": "QA format takeaway %d." % idx}
                    fp = quiz_packs.fingerprint({"question": stem, "options": options})
                    row = conn.execute(
                        "INSERT INTO catalog.items (fingerprint, topic_id, format, stem, options, answer, "
                        "explanation, source_ref, difficulty, cognitive, status, quality) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'medium', 'recall', 'approved', 85) RETURNING id",
                        (
                            fp, tid, fmt, stem, history_db._jsonb(options), history_db._jsonb(answer),
                            history_db._jsonb(expl), history_db._jsonb({"label": "QA format source"}),
                        ),
                    ).fetchone()
                    item_ids.append(int(row["id"]))
        self.topics.append(tid)
        self.items.extend(item_ids)
        return tid, item_ids

    def test_multi_select_and_numeric_entry_practice_and_public_explainers(self):
        import mcq_explainers

        tid, item_ids = self._make_format_topic()
        started = self._start({"kind": "topic", "topic_id": tid}, limit=8)
        sid = started["session"]["id"]
        self.assertEqual(len(started["questions"]), 4)
        by_id = {q["item_id"]: q for q in started["questions"]}
        multi1, multi2, num1, num2 = item_ids
        q_m1 = by_id[multi1]
        q_m2 = by_id[multi2]
        q_n1 = by_id[num1]
        q_n2 = by_id[num2]
        self.assertEqual(q_m1["format"], "multi_select")
        self.assertEqual(q_m1["input_mode"], "multiple")
        self.assertEqual(q_n1["format"], "numerical_entry")
        self.assertEqual(q_n1["input_mode"], "numeric")
        self.assertEqual(q_n1["options"], [])
        self.assertIsNone(q_n1.get("answer"))
        with history_db._connect() as conn:
            rows = conn.execute(
                "SELECT catalog_item_id, option_order, correct_display, response FROM prep_session_items "
                "WHERE session_id = %s", (sid,),
            ).fetchall()
        snap = {int(r["catalog_item_id"]): r for r in rows}
        order_m1 = snap[multi1]["option_order"]
        expected_m1 = sorted(order_m1.index(i) for i in (0, 2))
        self.assertEqual(snap[multi1]["correct_display"], expected_m1)
        order_m2 = snap[multi2]["option_order"]
        expected_m2 = sorted(order_m2.index(i) for i in (0, 2))
        self.assertEqual(snap[multi2]["correct_display"], expected_m2)
        self.assertEqual(snap[num1]["option_order"], [])
        self.assertEqual(snap[num1]["correct_display"], {"value": 12.5, "tolerance": 0.05})
        self.assertEqual(snap[num2]["correct_display"], {"value": 42.0, "tolerance": 0.0})
        # Coach dossier exposes structured format data without leaking before answer.
        doc_m = prep_service.coach_dossier(sid, q_m1["ord"], multi1)
        self.assertEqual(doc_m["input_mode"], "multiple")
        self.assertEqual(doc_m["correct_indices"], expected_m1)
        self.assertFalse(doc_m["answered"])
        doc_n = prep_service.coach_dossier(sid, q_n1["ord"], num1)
        self.assertEqual(doc_n["input_mode"], "numeric")
        self.assertEqual(doc_n["options"], [])
        self.assertAlmostEqual(doc_n["correct_value"], 12.5)
        self.assertAlmostEqual(doc_n["tolerance"], 0.05)
        # Invalid payloads are rejected.
        code, body = self._post("/api/prep/sessions/%s/answer" % sid, {"ord": q_m1["ord"], "choice": []})
        self.assertEqual(code, 400, body)
        code, body = self._post("/api/prep/sessions/%s/answer" % sid, {"ord": q_m1["ord"], "choice": [9]})
        self.assertEqual(code, 400, body)
        code, body = self._post("/api/prep/sessions/%s/answer" % sid, {"ord": q_n1["ord"], "choice": "abc"})
        self.assertEqual(code, 400, body)
        code, body = self._post("/api/prep/sessions/%s/answer" % sid, {"ord": q_n1["ord"], "choice": True})
        self.assertEqual(code, 400, body)
        # Multi-select correct answer.
        code, fb = self._post(
            "/api/prep/sessions/%s/answer" % sid,
            {"ord": q_m1["ord"], "choice": expected_m1, "elapsed_ms": 700},
        )
        self.assertEqual(code, 200, fb)
        self.assertTrue(fb["correct"])
        self.assertEqual(fb["input_mode"], "multiple")
        self.assertIsNone(fb["correct_index"])
        self.assertEqual(fb["correct_indices"], expected_m1)
        self.assertEqual(fb["chosen_indices"], expected_m1)
        self.assertEqual(fb["session"]["correct"], 1)
        # Idempotent retry keeps the original selection.
        code, again = self._post("/api/prep/sessions/%s/answer" % sid, {"ord": q_m1["ord"], "choice": [0]})
        self.assertEqual(code, 200)
        self.assertTrue(again["already_answered"])
        self.assertTrue(again["correct"])
        self.assertEqual(again["chosen_indices"], expected_m1)
        # Multi-select partial answer is wrong.
        partial = [expected_m2[0]]
        code, wrong_m = self._post("/api/prep/sessions/%s/answer" % sid, {"ord": q_m2["ord"], "choice": partial})
        self.assertEqual(code, 200, wrong_m)
        self.assertFalse(wrong_m["correct"])
        self.assertEqual(wrong_m["correct_indices"], expected_m2)
        self.assertEqual(wrong_m["chosen_indices"], partial)
        # Numeric answer within tolerance is correct.
        code, fb_n = self._post(
            "/api/prep/sessions/%s/answer" % sid, {"ord": q_n1["ord"], "choice": 12.52},
        )
        self.assertEqual(code, 200, fb_n)
        self.assertTrue(fb_n["correct"])
        self.assertEqual(fb_n["input_mode"], "numeric")
        self.assertAlmostEqual(fb_n["correct_value"], 12.5)
        self.assertAlmostEqual(fb_n["tolerance"], 0.05)
        self.assertAlmostEqual(fb_n["chosen_value"], 12.52)
        self.assertEqual(fb_n["correct_indices"], [])
        self.assertIn("12.5", fb_n["explanation"]["core"])
        # Numeric answer outside tolerance is wrong.
        code, wrong_n = self._post(
            "/api/prep/sessions/%s/answer" % sid, {"ord": q_n2["ord"], "choice": 43},
        )
        self.assertEqual(code, 200, wrong_n)
        self.assertFalse(wrong_n["correct"])
        self.assertAlmostEqual(wrong_n["correct_value"], 42.0)
        self.assertAlmostEqual(wrong_n["chosen_value"], 43.0)
        with history_db._connect() as conn:
            stored = conn.execute(
                "SELECT response, correct FROM prep_session_items WHERE session_id = %s AND catalog_item_id = %s",
                (sid, multi1),
            ).fetchone()
            self.assertEqual(stored["response"], expected_m1)
            self.assertTrue(stored["correct"])
            stored_n = conn.execute(
                "SELECT response, correct FROM prep_session_items WHERE session_id = %s AND catalog_item_id = %s",
                (sid, num1),
            ).fetchone()
            self.assertAlmostEqual(float(stored_n["response"]), 12.52)
            self.assertTrue(stored_n["correct"])
        # Dynamic public explainers render multi-select and numeric-entry formats.
        for q, expect_kind, expect_text in (
            (q_m1, "multi", "The correct answers are"),
            (q_m2, "multi", "The correct answers are"),
            (q_n1, "numeric", "The correct answer is"),
            (q_n2, "numeric", "The correct answer is"),
        ):
            self.assertTrue(q["slug"])
            html = mcq_explainers.render_item_page(
                q["slug"], app_base="https://zivo.fyi", site_base="https://zivo.fyi/site",
            )
            self.assertIsNotNone(html, q["slug"])
            self.assertIn('data-answer-kind="%s"' % expect_kind, html)
            self.assertIn(expect_text, html)
        html_m = mcq_explainers.render_item_page(
            q_m1["slug"], app_base="https://zivo.fyi", site_base="https://zivo.fyi/site",
        )
        self.assertIn("data-correct-indices=", html_m)
        self.assertIn("data-mcq-check", html_m)
        self.assertIn("Multiple-select question", html_m)
        html_n = mcq_explainers.render_item_page(
            q_n1["slug"], app_base="https://zivo.fyi", site_base="https://zivo.fyi/site",
        )
        self.assertIn('data-correct-value="12.5"', html_n)
        self.assertIn("data-mcq-numeric", html_n)
        self.assertIn("Numerical-entry question", html_n)
        self.assertIn("12.5", html_n)

    def test_routes_auth_scope_rules_and_feature_flag(self):
        code, body = self._get("/api/prep/home")
        self.assertEqual(code, 200)
        h = FakeHandler("/api/prep/unknown")
        self.assertTrue(feature_prep.handle_get(h, "/api/prep/unknown"))
        self.assertEqual(h.last()[0], 404)
        h2 = FakeHandler("/api/prep/unknown")
        self.assertTrue(feature_prep.handle_post_json(h2, "/api/prep/unknown", {}))
        self.assertEqual(h2.last()[0], 404)
        self.assertFalse(feature_prep.handle_get(FakeHandler("/api/other"), "/api/other"))
        self.assertFalse(feature_prep.handle_post_json(FakeHandler("/api/other"), "/api/other", {}))

        os.environ["ZIVO_PREP"] = "0"
        h3 = FakeHandler("/api/prep/home")
        self.assertTrue(feature_prep.handle_get(h3, "/api/prep/home"))
        self.assertEqual(h3.last()[0], 404)
        self.assertEqual(h3.last()[1]["error_code"], "feature_disabled")
        h4 = FakeHandler("/api/prep/sessions", {"scope": {"kind": "mixed"}})
        self.assertTrue(feature_prep.handle_post_json(h4, "/api/prep/sessions", {"scope": {"kind": "mixed"}}))
        self.assertEqual(h4.last()[0], 404)
        os.environ.pop("ZIVO_PREP", None)

        self.assertTrue(api_tokens.scope_allows("GET", "/api/prep/home", ["read"]))
        self.assertTrue(api_tokens.scope_allows("GET", "/api/prep/search?q=x", ["read"]))
        self.assertTrue(api_tokens.scope_allows("GET", "/api/prep/sessions/%s/current" % uuid.uuid4(), ["read"]))
        self.assertTrue(api_tokens.scope_allows("POST", "/api/prep/sessions", ["write"]))
        self.assertTrue(api_tokens.scope_allows("POST", "/api/prep/sessions/%s/answer" % uuid.uuid4(), ["review"]))
        self.assertTrue(api_tokens.scope_allows("POST", "/api/prep/items/12/report", ["write"]))
        self.assertFalse(api_tokens.scope_allows("GET", "/api/prep/home", ["write"]))
        self.assertFalse(api_tokens.scope_allows("GET", "/api/prep/home", ["chat"]))
        self.assertFalse(api_tokens.scope_allows("POST", "/api/prep/unknown", ["write"]))

        code, body = self._post("/api/prep/sessions", {"scope": {"kind": "nonsense"}, "limit": 2})
        self.assertEqual(code, 400)
        self.assertEqual(body["error_code"], "invalid_scope")
        code, missing = self._post("/api/prep/sessions", {"scope": {"kind": "topic", "topic_id": 999999999}})
        self.assertEqual(code, 404)
        code, no_sid = self._post("/api/prep/sessions/%s/next" % uuid.uuid4(), {"limit": 2})
        self.assertEqual(code, 404)

    def _add_item_to_topic(self, topic_id, idx, prefix="Extra"):
        stem = "QA %s question %d for topic %s?" % (prefix, idx, topic_id)
        options = ["Correct option %d" % idx, "Wrong option A %d" % idx, "Wrong option B %d" % idx, "Wrong option C %d" % idx]
        answer_idx = idx % 4
        if answer_idx != 0:
            options.remove(options[answer_idx])
            options.insert(answer_idx, "Correct option %d" % idx)
        fp = quiz_packs.fingerprint({"question": stem, "options": options})
        expl = {"core": "Core %d." % idx, "option_notes": ["Note %d %d." % (idx, i) for i in range(4)], "takeaway": "Takeaway %d." % idx}
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                row = conn.execute(
                    "INSERT INTO catalog.items (fingerprint, topic_id, format, stem, options, answer, explanation, "
                    "source_ref, difficulty, cognitive, status, quality) VALUES (%s, %s, 'single_best', %s, %s, %s, %s, "
                    "%s, 'easy', 'recall', 'approved', 85) RETURNING id",
                    (fp, int(topic_id), stem, history_db._jsonb(options), history_db._jsonb(answer_idx), history_db._jsonb(expl),
                     history_db._jsonb({"label": "QA extra"})),
                ).fetchone()
        item_id = int(row["id"])
        self.items.append(item_id)
        return item_id

    def test_schedule_registered_and_new_topic_items_flow_into_exam_scope(self):
        import importlib
        import eta.scheduler_registry
        import eta.schedules.catalog
        importlib.reload(eta.schedules.catalog)
        self.assertIsNotNone(eta.scheduler_registry.get_scheduler_definition("zivo.catalog.ops"))
        subj_slug = "qa-subj-" + uuid.uuid4().hex[:8]
        exam_slug = "qa-exam-" + uuid.uuid4().hex[:8]
        tid, ids = self._make_topic(1, subject_slug=subj_slug)
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                sid = int(conn.execute("SELECT id FROM catalog.subjects WHERE slug = %s", (subj_slug,)).fetchone()["id"])
                eid = int(conn.execute(
                    "INSERT INTO catalog.exams (slug, title, category, kind, description, ord) "
                    "VALUES (%s, %s, 'QA', 'exam', 'QA exam', 999) RETURNING id",
                    (exam_slug, "QA exam " + exam_slug[-4:]),
                ).fetchone()["id"])
                conn.execute(
                    "INSERT INTO catalog.exam_subjects (exam_id, subject_id, weight, ord) VALUES (%s, %s, 1, 0)",
                    (eid, sid),
                )
        self.extra_exams.append(exam_slug)
        self.extra_subjects.append(subj_slug)
        first = self._start({"kind": "exam", "exam_slug": exam_slug}, limit=4)
        self.assertEqual([q["item_id"] for q in first["questions"]], ids)
        self.assertFalse(first["exhausted"])
        sid = first["session"]["id"]
        # A new question published to the topic later is immediately eligible for the exam stream.
        new_id = self._add_item_to_topic(tid, 2, "New in exam")
        code, nxt = self._post("/api/prep/sessions/%s/next" % sid, {"limit": 4})
        self.assertEqual(code, 200)
        self.assertEqual([q["item_id"] for q in nxt["questions"]], [new_id])
        self.assertFalse(nxt["exhausted"])
        # And it is visible in the exam detail endpoint too (subject topics count).
        code, exam = self._get("/api/prep/exams/" + exam_slug)
        self.assertEqual(code, 200)
        topics = [t for s in exam["exam"]["subjects"] for t in s["topics"]]
        self.assertTrue(any(t["id"] == tid and t["item_count"] == 2 for t in topics))

    def test_coach_dossier_grounds_on_server_side_question_state(self):
        tid, _ = self._make_topic(item_count=2)
        started = self._start({"kind": "topic", "topic_id": tid}, limit=2)
        sid = started["session"]["id"]
        q = started["questions"][0]
        doc = prep_service.coach_dossier(sid, q["ord"], q["item_id"])
        self.assertEqual(doc["stem"], q["stem"])
        self.assertEqual(doc["options"], q["options"])
        self.assertFalse(doc["answered"])
        self.assertIn(doc["correct_index"], (0, 1, 2, 3))
        self.assertEqual(doc["correct_option"], doc["options"][doc["correct_index"]])
        self.assertTrue(doc["core"])
        self.assertEqual(len(doc["option_notes"]), 4)
        # Answer through the real endpoint; the coach dossier reflects DB truth.
        code, ans = self._post("/api/prep/sessions/%s/answer" % sid, {"ord": q["ord"], "choice": 0})
        self.assertEqual(code, 200)
        doc2 = prep_service.coach_dossier(sid, q["ord"], q["item_id"])
        self.assertTrue(doc2["answered"])
        self.assertEqual(doc2["chosen_index"], 0)
        self.assertEqual(doc2["chosen_correct"], bool(ans["correct"]))
        self.assertEqual(doc2["correct_index"], int(ans["correct_index"]))
        # A stale browser context gets a clean 409 so the client can refresh.
        with self.assertRaises(prep_service.PrepError) as ctx:
            prep_service.coach_dossier(sid, q["ord"], 99999999)
        self.assertEqual(ctx.exception.status, 409)
        self.assertEqual(ctx.exception.code, "context_changed")

    def test_legacy_catalog_long_dashes_never_reach_prep_or_coach_output(self):
        em = chr(0x2014)
        en = chr(0x2013)
        tid, ids = self._make_topic(item_count=8)
        item_id = int(ids[0])
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute(
                    "UPDATE catalog.items SET stem = %s, options = %s, explanation = %s, "
                    "source_ref = %s, payload = %s WHERE id = %s",
                    (
                        "Legacy " + em + " stem?",
                        history_db._jsonb(["Option " + em + " A", "Option " + en + " B", "Option C", "Option D"]),
                        history_db._jsonb({
                            "core": "Core " + em + " explanation.",
                            "option_notes": [
                                "Correct " + em + " note.", "Incorrect " + en + " note.",
                                "Incorrect note.", "Incorrect note.",
                            ],
                            "takeaway": "Take " + em + " away.",
                        }),
                        history_db._jsonb({"label": "Source " + em + " label"}),
                        history_db._jsonb({"code": "x = '" + em + "'", "language": "Python"}),
                        item_id,
                    ),
                )
        started = self._start({"kind": "topic", "topic_id": tid}, limit=8)
        sid = started["session"]["id"]
        q = next(q for q in started["questions"] if q["item_id"] == item_id)
        with history_db._connect() as conn:
            with conn.transaction():
                row = conn.execute("SELECT scope FROM prep_sessions WHERE id = %s", (sid,)).fetchone()
                scope = dict(row["scope"])
                scope["title"] = "Legacy " + em + " scope"
                conn.execute(
                    "UPDATE prep_sessions SET title = %s, scope = %s WHERE id = %s",
                    ("Legacy " + em + " session", history_db._jsonb(scope), sid),
                )
        doc = prep_service.coach_dossier(sid, q["ord"], item_id)
        choice = 0 if int(doc["correct_index"]) != 0 else 1
        code, ans = self._post("/api/prep/sessions/%s/answer" % sid, {"ord": q["ord"], "choice": choice})
        self.assertEqual(code, 200, ans)
        for label, payload in (("start", started), ("question", q), ("dossier", doc), ("answer", ans)):
            blob = json.dumps(payload, ensure_ascii=False)
            self.assertNotIn(em, blob, label)
            self.assertNotIn(en, blob, label)
        self.assertEqual(q["stem"], "Legacy - stem?")
        self.assertEqual(doc["citation"], "Source - label")
        self.assertEqual(ans["session"]["title"], "Legacy - session")
        self.assertEqual(ans["session"]["scope"]["title"], "Legacy - scope")

    def test_coach_route_streams_grounded_reply_and_falls_back(self):
        tid, _ = self._make_topic(item_count=1)
        started = self._start({"kind": "topic", "topic_id": tid}, limit=1)
        sid = started["session"]["id"]
        q = started["questions"][0]
        ctx = {"session_id": sid, "ord": q["ord"], "item_id": q["item_id"], "label": "Q.01"}

        class SseHandler(FakeHandler):
            def __init__(self):
                super().__init__("/api/prep/coach")
                self.events = []
                self.raw = ""

            def _sse_begin(self, meta=None):
                self.events.append(("meta", dict(meta or {})))

            def _sse_emit(self, event, payload):
                self.events.append((event, dict(payload or {})))
                return True

            def _sse_answer_progress(self, ev):
                typ = ev.get("type")
                if typ == "phase" and ev.get("phase"):
                    self._sse_emit("phase", {"phase": ev.get("phase")})
                elif typ == "answer":
                    if ev.get("reset"):
                        self.raw = ""
                    self.raw += prep_coach.clean_delta(ev.get("delta") or "")
                    if self.raw:
                        self._sse_emit("answer", {"text": self.raw, "chars": len(self.raw)})

            def _sse_close(self):
                self.events.append(("close", {}))

        seen = {}

        def fake_run(prompt, on_progress=None):
            seen["prompt"] = prompt
            if on_progress:
                on_progress({"type": "phase", "phase": "thinking"})
                on_progress({"type": "answer", "delta": "Start with **the rule** "})
                on_progress({"type": "answer", "delta": "and test each option."})
            return {"text": "Start with **the rule** and test each option.", "seconds": 0.12, "stop_reason": "stop"}

        old = prep_coach.run_coach
        prep_coach.run_coach = fake_run
        try:
            h = SseHandler()
            handled = feature_prep.handle_post_json(h, "/api/prep/coach", {
                "message": "Give me a hint", "history": [{"role": "user", "content": "hello"}],
                "context": ctx, "stream": True,
            })
        finally:
            prep_coach.run_coach = old
        self.assertTrue(handled)
        events = h.events
        names = [e[0] for e in events]
        self.assertEqual(names[0], "meta")
        self.assertIn("phase", names)
        self.assertIn("answer", names)
        self.assertEqual(names[-2], "done")
        self.assertEqual(names[-1], "close")
        done = [e[1] for e in events if e[0] == "done"][0]
        self.assertTrue(done["ok"])
        self.assertFalse(done["fallback"])
        self.assertEqual(done["reply"], "Start with **the rule** and test each option.")
        self.assertEqual(done["question"]["qno"], "01")
        self.assertIn("GROUNDING DOSSIER", seen.get("prompt", ""))
        self.assertIn(q["stem"], seen.get("prompt", ""))
        self.assertIn("Official answer", seen.get("prompt", ""))
        self.assertIn("Give me a hint", seen.get("prompt", ""))

        # Missing context: deterministic product fallback works without the LLM.
        def boom(prompt, on_progress=None):
            raise RuntimeError("model offline")

        prep_coach.run_coach = boom
        try:
            code, body = self._post("/api/prep/coach", {"message": "How does no-repeat practice work?"})
        finally:
            prep_coach.run_coach = old
        self.assertEqual(code, 200)
        self.assertTrue(body["ok"])
        self.assertTrue(body["fallback"])
        self.assertIn("No question comes back twice", body["reply"])
        # Bad payloads are clean 400s, not 500s.
        code, body = self._post("/api/prep/coach", {"message": "   "})
        self.assertEqual(code, 400)
        code, body = self._post("/api/prep/coach", {
            "message": "hello",
            "context": {"session_id": sid, "ord": q["ord"], "item_id": 99999999},
        })
        self.assertEqual(code, 409)
        self.assertEqual(body.get("error_code"), "context_changed")

    def test_today_callbacks_and_frontend_contract(self):
        js = (ROOT / "web" / "features" / "prep.js").read_text(encoding="utf-8")
        css = (ROOT / "web" / "features" / "prep.css").read_text(encoding="utf-8")
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        loader = (ROOT / "web" / "features" / "loader.js").read_text(encoding="utf-8")
        manifest = (ROOT / "web" / "manifest.webmanifest").read_text(encoding="utf-8")
        app = (ROOT / "web" / "mcq" / "app.html").read_text(encoding="utf-8")
        landing = (ROOT / "web" / "mcq" / "landing.html").read_text(encoding="utf-8")
        # The workspace no longer loads any Prep asset or embeds the practice
        # page as a tool; Today links out to the standalone product.
        self.assertNotIn("prep.js", loader)
        self.assertNotIn("prep.css", loader)
        for needle in ("todayStartSessionBtn", "label: 'Start MCQs'", "action-mcq", "refreshMcqTodayCta", "/mcq/?resume=latest"):
            self.assertIn(needle, html)
        self.assertNotIn("window.ZivoPrep", html)
        self.assertNotIn('id="pagePrepare"', html)
        self.assertNotIn('data-page-link="prepare"', html)
        self.assertNotIn("navigatePage('prepare')", html)
        self.assertNotIn("prepare: { label:", html)
        self.assertIn("/mcq/", html)
        # Zivo MCQ is now its own product surface mounted by web/mcq/app.html.
        for needle in ('id="pagePrepare"', 'data-page="prepare"', 'data-surface="mcq"', "mcq-top", "mcq-foot", "mcqCoach",
                       "/features/prep.css", "/features/prep.js", "/mcq/assets/mcq-app.css", "/mcq/assets/mcq-surface.js",
                       "/mcq/assets/mcq-coach.css", "/mcq/assets/mcq-coach.js"):
            self.assertIn(needle, app)
        self.assertNotIn("historySidebar", app)
        self.assertNotIn('class="topbar"', app)
        self.assertIn("<!--MCQ_DEMO-->", landing)
        self.assertIn("{{MCQ_START_URL}}", landing)
        self.assertIn("/mcq/assets/mcq-landing.css", landing)
        for needle in ("window.ZivoPrep", "prepRoom", "prepOpt-", "prepNextBtn", "prepEndBtn", "prepReportBtn",
                       "prepSummary", "prepExhausted", "prepResume", "prepSearchInput", "/mcq/?resume=latest",
                       "resumeLatest", "isStandalone", "coachContext", "prepAskBtn"):
            self.assertIn(needle, js)
        self.assertIn("/mcq/", manifest)
        self.assertNotIn("?page=prepare", manifest)
        self.assertIn("body.prep-immersive", css)
        # Studio theme contract: soft grey canvas, rounded cards, no thick card top stripes.
        self.assertIn("#f3f3f3", css)
        self.assertIn("Inter", css)
        self.assertIn("border-radius: 28px", css)
        self.assertNotIn("height: 3px", css)
        # No answer keys are accepted from a plain question payload.
        self.assertNotIn("answer:", js)
        self.assertNotIn("correct_answer:", js)

if __name__ == "__main__":
    unittest.main()
