#!/usr/bin/env python3
"""Regression tests for bugs found during the full button-by-button verification round.

Pure module guards (math DoS, hint leaks, ICS time zones, feed fetch, TTS sidecars, CSV export)
plus PostgreSQL integration tests (goal-linked restore ordering, idempotent merge with id remap,
Pi session restore, delete-all-chats scope, review quiz mirroring, metadata merge, exam answer
redaction, revealed-hint chat hydration).
"""
import io
import json
import os
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

os.environ["ZIVO_DATABASE_URL"] = "postgresql:///zivo_tutor_test"

import backup_kit
import feed_fetch
import history_db as h
import practice_blocks
import progress_report
import remediation
import stem_calc
import study_kit
import tts_cache
import voice_commands

TABLES = ["chat_sessions", "documents", "document_collections", "goal_spaces", "quiz_packs",
          "question_bank", "exam_sessions", "study_plan_items", "lms_feeds", "calendar_feed",
          "app_settings", "review_sync_state", "writing_reviews", "learner_profile", "learner_memories"]

QUIZ = {"question": "Why does ice float on water?",
        "options": ["Ice is warmer", "Ice is less dense than liquid water", "Ice has trapped air", "Ice is salty"],
        "answer": 1, "explanation": "Water expands when it freezes into an open lattice."}
QUIZ2 = {"question": "What is the SI unit of density?",
         "options": ["kilogram", "kilogram per cubic metre", "metre per second", "newton"],
         "answer": 1, "explanation": "Density is mass divided by volume."}
BLOCKS = [
    {"type": "cloze", "title": "Blanks", "items": [{"text": "Density equals {{mass}} over {{volume}}."}], "explanation": "Mass over volume."},
    {"type": "flashcards", "title": "Cards", "cards": [{"front": "Ice floats?", "back": "It is less dense."}]},
]


def _sha(text):
    import hashlib
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class StemCalcRegressionTests(unittest.TestCase):
    def test_pow_function_cannot_bypass_exponent_guard(self):
        started = time.time()
        out = stem_calc.calculate("pow(2, 2**40)")
        self.assertFalse(out["ok"])
        self.assertLess(time.time() - started, 1.0)
        self.assertEqual(stem_calc.calculate("pow(2, 10)")["value"], 1024)
        self.assertFalse(stem_calc.calculate("pow(2, 3, 5)")["ok"])

    def test_huge_combinatorics_are_rejected_or_displayed_safely(self):
        self.assertFalse(stem_calc.calculate("perm(10000, 5000)")["ok"])
        combo = stem_calc.calculate("comb(10000, 5000)")
        self.assertTrue(combo["ok"])
        self.assertLess(len(combo["display"]), 5000)
        huge = 10 ** 600
        self.assertIsInstance(stem_calc.format_number(huge), str)

    def test_unicode_minus_is_accepted(self):
        self.assertEqual(stem_calc.parse_numeric_answer("\u22125"), -5.0)
        self.assertEqual(stem_calc.calculate("\u22122 + 5")["value"], 3)


class PracticeBlockRegressionTests(unittest.TestCase):
    def test_leading_dot_decimal_keeps_its_unit(self):
        spec = {"value": 50, "tolerance": 0.01, "unit": "cm"}
        value, unit = practice_blocks._parse_quantity(".5 m")
        self.assertEqual((value, unit), (0.5, "m"))
        out = practice_blocks.grade_block({"type": "worked", "problem": "p", "steps": [
            {"title": "a", "detail": "b"}, {"title": "c", "detail": "d"}],
            "answer": {"value": 50, "tolerance": 0.01, "unit": "cm"}}, ".5 m")
        self.assertTrue(out["correct"], out)

    def test_unicode_minus_grades_negative_answers(self):
        out = practice_blocks.grade_block({"type": "worked", "problem": "p", "steps": [
            {"title": "a", "detail": "b"}, {"title": "c", "detail": "d"}],
            "answer": {"value": -5, "tolerance": 0.01}}, "\u22125")
        self.assertTrue(out["correct"], out)


class RemediationRegressionTests(unittest.TestCase):
    def test_numeric_and_letter_leaks_are_blocked_without_false_positives(self):
        quiz42 = {"question": "What is 6 x 7?", "options": ["41", "42", "43", "44"], "answer": 1,
                  "explanation": "Six groups of seven make 42."}
        for leak in ("Think of six times seven: you get 42.",
                     "Eliminate A and C. B is the one that fits.",
                     "The answer is clearly B."):
            self.assertIsNone(remediation.clean_hint(leak, quiz42, 1), leak)
        for ok in ("Try multiplying six by seven.",
                   "Select a number that is even.",
                   "Pick a side of the equation.",
                   "The correct answer is a matter of units."):
            self.assertIsNotNone(remediation.clean_hint(ok, quiz42, 1), ok)
        quiz_up = {"question": "Which way?", "options": ["Up", "Down"], "answer": 0,
                   "explanation": "Lift pushes the ball up."}
        self.assertIsNone(remediation.clean_hint("The answer is Up.", quiz_up, 1))
        self.assertIsNotNone(remediation.clean_hint("Look at which way the moving air pushes the wing.", quiz_up, 1))


class VoiceRegressionTests(unittest.TestCase):
    def test_turn_off_text_only_restores_voice(self):
        self.assertEqual(voice_commands.parse_voice_command("turn off text only")["action"], "voice_on")
        self.assertEqual(voice_commands.parse_voice_command("turn on text only")["action"], "voice_off")
        self.assertEqual(voice_commands.parse_voice_command("turn off quiet mode")["action"], "voice_on")


class StudyKitRegressionTests(unittest.TestCase):
    def test_aware_datetimes_emit_utc_z_designator(self):
        events = [{"summary": "Exam", "start": datetime(2026, 12, 20, 18, 0, tzinfo=timezone(timedelta(hours=1))),
                   "end": datetime(2026, 12, 20, 19, 0, tzinfo=timezone(timedelta(hours=1)))}]
        ics = study_kit.build_ics(events, now=datetime(2026, 12, 18, tzinfo=timezone.utc))
        self.assertIn("DTSTART:20261220T170000Z", ics)
        self.assertIn("DTEND:20261220T180000Z", ics)

    def test_parse_tzid_and_normalize_to_utc(self):
        feed = ("BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nUID:x\r\nSUMMARY:NY class\r\n"
                "DTSTART;TZID=America/New_York:20261220T090000\r\n"
                "DTEND;TZID=America/New_York:20261220T100000\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
        parsed = study_kit.parse_ics_events(feed)[0]
        self.assertEqual(parsed["start_tzid"], "America/New_York")
        self.assertEqual(study_kit.normalize_ics_datetime(parsed["start"], parsed["start_tzid"]), "2026-12-20T14:00:00Z")
        self.assertEqual(study_kit.normalize_ics_datetime(parsed["end"], parsed["end_tzid"]), "2026-12-20T15:00:00Z")
        self.assertEqual(study_kit.normalize_ics_datetime(parsed["start"]), "2026-12-20T09:00:00")

    def test_all_day_end_is_exclusive(self):
        ics = study_kit.build_ics([{"summary": "A", "start": datetime(2026, 12, 20, 9, 0),
                                    "end": datetime(2026, 12, 20, 23, 0), "all_day": True}],
                                  now=datetime(2026, 12, 18, tzinfo=timezone.utc))
        self.assertIn("DTSTART;VALUE=DATE:20261220", ics)
        self.assertIn("DTEND;VALUE=DATE:20261221", ics)

    def test_tsv_sanitizes_tabs(self):
        tsv = study_kit.build_tsv([{"front": "What is A\tB?", "back": "x\ty"}])
        data = [line for line in tsv.splitlines() if line and not line.startswith("#")]
        self.assertEqual(len(data), 1)
        self.assertEqual(len(data[0].split("\t")), 2)


class FeedFetchRegressionTests(unittest.TestCase):
    def test_bad_ports_raise_feed_error_and_cgnat_blocked(self):
        for url in ("http://example.com:99999/x.ics", "http://example.com:abc/x.ics"):
            with self.assertRaises(feed_fetch.FeedError):
                feed_fetch.validate_feed_url(url)
        self.assertTrue(feed_fetch._is_blocked_ip(feed_fetch.ipaddress.ip_address("100.64.0.1")))

    def test_stalled_body_returns_error_instead_of_raising(self):
        class Stalled(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/calendar")
                self.send_header("Content-Length", "9999")
                self.end_headers()
                self.wfile.flush()
                time.sleep(2.0)

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Stalled)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with mock.patch.dict(os.environ, {"ZIVO_ALLOW_PRIVATE_FEEDS": "1"}):
                started = time.time()
                res = feed_fetch.fetch_feed_text("http://127.0.0.1:%d/x.ics" % port, timeout=1.0)
                self.assertFalse(res["ok"])
                self.assertIn("timed out", res["error"])
                self.assertLess(time.time() - started, 1.8)
        finally:
            server.shutdown()
            server.server_close()


class BackupKitRegressionTests(unittest.TestCase):
    def test_empty_path_tamper_and_none_markdown(self):
        with self.assertRaises(backup_kit.BackupError):
            backup_kit.write_archive("", {}, {})
        self.assertTrue(backup_kit.database_to_markdown(None).startswith("# Zivo data export"))
        import tarfile
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tf:
            def add(name, data):
                info = tarfile.TarInfo(name)
                info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
            add("manifest.json", json.dumps({"format": "zivo-backup-v1", "files": {"database.json": {"bytes": "oops", "sha256": "x"}}}).encode())
            add("database.json", b"{}")
        with tempfile.NamedTemporaryFile(suffix=".zivo.tar.gz", delete=False) as fp:
            fp.write(buf.getvalue())
            path = fp.name
        try:
            with self.assertRaises(backup_kit.BackupError):
                backup_kit.verify_archive(path)
        finally:
            os.unlink(path)

    def test_markdown_includes_goals_packs_exams_and_plan(self):
        export = {"tables": {
            "learner_profile": [{"name": "Asha"}],
            "goal_spaces": [{"name": "Biology final", "description": "Cells", "target_date": "2027-01-15"}],
            "documents": [{"filename": "scores.csv", "format": "csv", "chars": 10}],
            "quiz_packs": [{"title": "Cells pack", "topic": "Cells", "item_count": 2}],
            "exam_sessions": [{"title": "Exam 1", "status": "submitted", "score": {"accuracy": 50, "correct": 1, "total": 2}}],
            "study_plan_items": [{"title": "Read chapter 2", "due_date": "2026-12-20", "done": True}],
        }}
        md = backup_kit.database_to_markdown(export)
        for expected in ("## Goal spaces", "**Biology final** (target 2027-01-15; Cells)",
                         "## Practice and plan", "**Cells pack** (Cells, 2 questions)",
                         "**Exam 1** (submitted, 50% accuracy, 1 of 2 right)",
                         "**Read chapter 2** (2026-12-20, done)"):
            self.assertIn(expected, md)


class TtsCacheRegressionTests(unittest.TestCase):
    def test_corrupted_sidecar_returns_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"ZIVO_TTS_CACHE_DIR": tmp, "ZIVO_TTS_CACHE": "1"}):
                base = Path(tmp)
                (base / "k.wav").write_bytes(b"RIFF" + b"\x00" * 40)
                (base / "k.json").write_text(json.dumps({"bytes": "abc", "duration": "bad", "speed": 1}), encoding="utf-8")
                self.assertIsNone(tts_cache.get_cached("k"))
                self.assertEqual(tts_cache.clear_cache(), 1)
                self.assertFalse((base / "k.json").exists())


class ProgressReportRegressionTests(unittest.TestCase):
    def test_csv_neutralizes_formula_injection(self):
        report = {"learner": {"name": "=cmd|' /C calc'!A0"},
                  "range": {"from": "2026-12-01", "to": "2026-12-18", "days": 7},
                  "windows": {"7": {"from": "2026-12-01", "to": "2026-12-18", "active_days": 2, "sessions": 1}},
                  "topics": [{"topic": "=1+1", "total": 2}]}
        csv_text = progress_report.report_csv(report)
        self.assertIn("'=cmd|' /C calc'!A0", csv_text)
        self.assertIn("'=1+1", csv_text)
        self.assertNotIn(",=cmd", csv_text)


class DbAuditRegressionTests(unittest.TestCase):
    def setUp(self):
        os.environ["ZIVO_DATABASE_URL"] = "postgresql:///zivo_tutor_test"
        h.init_db(force=False)
        with h._connect() as conn:
            conn.execute("TRUNCATE TABLE " + ", ".join(TABLES) + " RESTART IDENTITY CASCADE")

    def tearDown(self):
        with h._connect() as conn:
            conn.execute("TRUNCATE TABLE " + ", ".join(TABLES) + " RESTART IDENTITY CASCADE")

    def _count(self, sql, params=()):
        with h._connect() as conn:
            return conn.execute(sql, params).fetchone()["c"]

    def test_replace_restore_restores_goal_linked_chats_and_pi_sessions(self):
        goal = h.create_goal_space("Bio final", "Cells", "2027-01-15")
        h.save_turn("s-goal", "Why ice?", "Because density.", quiz=QUIZ)
        with h._connect() as conn:
            conn.execute("UPDATE chat_sessions SET goal_space_id = %s WHERE id = 's-goal'", (goal["id"],))
        h.create_quiz_pack("Cells pack", "Cells", "notes", [dict(QUIZ), dict(QUIZ2)])
        doc = h.save_document("notes.txt", "txt", "Cell notes text.", sha256="1" * 64)["document"]
        col = h.create_document_collection("Biology")
        h.set_document_collection(doc["id"], col["id"])
        h.add_plan_item("Review cells", due_date="2026-12-22", duration_min=25)
        h.add_lms_feed("Canvas", "https://example.edu/cal.ics")
        export = h.export_all()
        with tempfile.TemporaryDirectory() as tmp:
            arch = Path(tmp) / "with-pi.zivo.tar.gz"
            backup_kit.write_archive(arch, export, {"pi_sessions/sess1.jsonl": b'{"role":"user"}\n'},
                                     schema_version=h.SCHEMA_VERSION)
            pi_dir = Path(tmp) / "pi"
            pi_dir.mkdir()
            h.delete_all_data()
            self.assertEqual(self._count("SELECT count(*) AS c FROM chat_sessions"), 0)
            import tutor_harness
            with mock.patch.object(tutor_harness, "TUTOR_SESSIONS", pi_dir):
                res = h.restore_backup(arch, merge=False, pre_snapshot=False)
                self.assertTrue(res["ok"])
                self.assertEqual(res["restored_pi_sessions"], 1)
                self.assertTrue((pi_dir / "sess1.jsonl").is_file())
                self.assertEqual((pi_dir / "sess1.jsonl").read_bytes(), b'{"role":"user"}\n')
                # Replace removes stale Pi files before writing the archived ones.
                (pi_dir / "stale.jsonl").write_text("old", encoding="utf-8")
                h.restore_backup(arch, merge=False, pre_snapshot=False)
                self.assertFalse((pi_dir / "stale.jsonl").exists())
                self.assertTrue((pi_dir / "sess1.jsonl").is_file())
        self.assertEqual(self._count("SELECT count(*) AS c FROM chat_sessions WHERE id = 's-goal' AND goal_space_id = %s", (goal["id"],)), 1)
        self.assertEqual(self._count("SELECT count(*) AS c FROM quiz_packs"), 1)
        self.assertEqual(self._count("SELECT count(*) AS c FROM question_bank"), 2)
        self.assertEqual(self._count("SELECT count(*) AS c FROM documents WHERE collection_id = %s", (col["id"],)), 1)
        self.assertEqual(self._count("SELECT count(*) AS c FROM study_plan_items"), 1)
        self.assertEqual(self._count("SELECT count(*) AS c FROM lms_feeds"), 1)
        self.assertEqual(h.list_goal_spaces()[0]["name"], "Bio final")

    def test_merge_restore_remaps_ids_is_idempotent_and_keeps_sequences(self):
        goal = h.create_goal_space("Merge goal", "Focus", "2027-01-15")
        saved = h.save_turn("s-a", "Why ice?", "Density.", quiz=QUIZ, blocks=BLOCKS)
        mid_a = saved["assistant_message_id"]
        with h._connect() as conn:
            conn.execute("UPDATE chat_sessions SET goal_space_id = %s WHERE id = 's-a'", (goal["id"],))
        doc1 = h.save_document("one.txt", "txt", "First doc.", sha256="2" * 64)["document"]
        doc2 = h.save_document("two.txt", "txt", "Second doc.", sha256="3" * 64)["document"]
        h.set_document_pinned(doc2["id"], True)
        h.save_turn("s-doc", "Use doc two", "Done.", document_ids=[doc2["id"]])
        pack = h.create_quiz_pack("Cells pack", "Cells", "notes", [dict(QUIZ), dict(QUIZ2)])
        plan = h.add_plan_item("Backup plan", due_date="2026-12-22", duration_min=25)
        feed = h.add_lms_feed("Canvas", "https://example.edu/cal.ics?token=SECRET")
        h.refresh_lms_feed(feed["id"], [{"uid": "u1", "summary": "Essay", "start": "2026-12-20T09:00:00Z",
                                         "end": "2026-12-20T10:00:00Z", "all_day": False}], status="ok")
        h.record_quiz_answer("s-a", mid_a, 0, confidence="guess")
        export = h.export_all()
        with tempfile.TemporaryDirectory() as tmp:
            arch = Path(tmp) / "merge.zivo.tar.gz"
            backup_kit.write_archive(arch, export, {}, schema_version=h.SCHEMA_VERSION)
            # Mutate current data: drop the goal-linked chat, doc1, pack, plan and feed.
            with h._connect() as conn:
                conn.execute("DELETE FROM chat_sessions WHERE id = 's-a'")
            h.delete_document(doc1["id"])
            with h._connect() as conn:
                conn.execute("DELETE FROM quiz_packs WHERE id = %s", (pack["pack_id"],))
            with h._connect() as conn:
                conn.execute("DELETE FROM study_plan_items WHERE id = %s", (plan["id"],))
            h.delete_lms_feed(feed["id"])
            h.save_turn("extra", "Extra chat stays", "Extra answer.")
            extra_doc_text = "Extra doc."
            extra_doc = h.save_document("extra.txt", "txt", extra_doc_text, sha256="4" * 64)["document"]
            merged = h.restore_backup(arch, merge=True, pre_snapshot=False)
            self.assertTrue(merged["ok"])
            self.assertEqual(merged["mode"], "merge")
            with h._connect() as conn:
                sessions = {r["id"] for r in conn.execute("SELECT id FROM chat_sessions").fetchall()}
                restored = conn.execute("SELECT id, goal_space_id FROM chat_sessions WHERE id = 's-a'").fetchone()
                linked = conn.execute("SELECT count(*) AS c FROM session_documents WHERE session_id = 's-doc'").fetchone()["c"]
            self.assertEqual(sessions, {"s-a", "s-doc", "extra"})
            self.assertIsNotNone(restored)
            self.assertEqual(restored["goal_space_id"], goal["id"])
            self.assertEqual(linked, 1)
            self.assertEqual(self._count("SELECT count(*) AS c FROM documents"), 3)
            self.assertEqual(self._count("SELECT count(*) AS c FROM goal_spaces"), 1)
            self.assertEqual(self._count("SELECT count(*) AS c FROM quiz_packs"), 1)
            self.assertEqual(self._count("SELECT count(*) AS c FROM question_bank"), 3)
            self.assertEqual(self._count("SELECT count(*) AS c FROM study_plan_items"), 1)
            self.assertEqual(self._count("SELECT count(*) AS c FROM lms_feeds"), 1)
            self.assertEqual(self._count("SELECT count(*) AS c FROM lms_events"), 1)
            self.assertEqual(self._count("SELECT count(*) AS c FROM review_items"), 4)
            self.assertEqual(self._count("SELECT count(*) AS c FROM review_attempts"), 1)
            bank_pack_links = self._count("SELECT count(*) AS c FROM question_bank WHERE pack_id IS NOT NULL")
            self.assertEqual(bank_pack_links, 1)
            restored_pack = self._count("SELECT id AS c FROM quiz_packs WHERE title = 'Cells pack'")
            self.assertEqual(self._count("SELECT count(*) AS c FROM question_bank WHERE pack_id = %s", (restored_pack,)), 1)
            # Restored review items point at the newly created message ids and have fresh keys.
            with h._connect() as conn:
                row = conn.execute("SELECT m.id, m.quiz_answer FROM messages m WHERE m.session_id = 's-a' AND m.role = 'assistant'").fetchone()
                qitem = conn.execute("SELECT item_key FROM review_items WHERE source_message_id = %s AND kind = 'quiz'", (row["id"],)).fetchone()
                self.assertEqual(qitem["item_key"], "q:%d" % row["id"])
            self.assertEqual(row["quiz_answer"], 0)
            counts_before = {t: self._count('SELECT count(*) AS c FROM "%s"' % t) for t in
                             ("chat_sessions", "messages", "documents", "review_items", "review_attempts", "question_bank",
                              "quiz_packs", "study_plan_items", "lms_feeds", "lms_events", "session_documents")}
            again = h.restore_backup(arch, merge=True, pre_snapshot=False)
            self.assertTrue(again["ok"])
            self.assertEqual(again["restored"].get("chat_sessions", 0), 0)
            counts_after = {t: self._count('SELECT count(*) AS c FROM "%s"' % t) for t in counts_before}
            self.assertEqual(counts_before, counts_after)
            # Serial sequences still work after explicit id inserts.
            h.add_plan_item("After merge plan", due_date="2026-12-23")
            h.create_quiz_pack("After merge pack", "Cells", "notes", [{
                "question": "Which organelle makes ATP?", "options": ["Nucleus", "Mitochondria", "Ribosome", "Golgi"],
                "answer": 1, "explanation": "Mitochondria produce ATP."}])
            self.assertEqual(self._count("SELECT count(*) AS c FROM study_plan_items"), 2)
            self.assertEqual(self._count("SELECT count(*) AS c FROM quiz_packs"), 2)

    def test_merge_restore_handles_singleton_tables_with_existing_rows(self):
        h.set_retention(30)
        backup_token = h.get_calendar_token(True)
        backup_mark = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
        with h._connect() as conn:
            conn.execute(
                "INSERT INTO review_sync_state (id, backfilled_at) VALUES (1, %s) "
                "ON CONFLICT (id) DO UPDATE SET backfilled_at = EXCLUDED.backfilled_at",
                (backup_mark,),
            )
        h.save_turn("s-merge-singleton", "Why ice?", "Density.")
        export = h.export_all()
        with tempfile.TemporaryDirectory() as tmp:
            arch = Path(tmp) / "singletons.zivo.tar.gz"
            backup_kit.write_archive(arch, export, {}, schema_version=h.SCHEMA_VERSION)
            # Change the live singleton rows and drop the chat that is only in the backup.
            h.set_retention(90)
            live_token = "live-calendar-token"
            with h._connect() as conn:
                conn.execute("UPDATE calendar_feed SET token = %s WHERE id = 1", (live_token,))
                conn.execute("UPDATE review_sync_state SET backfilled_at = now() WHERE id = 1")
                live_mark = conn.execute("SELECT backfilled_at FROM review_sync_state WHERE id = 1").fetchone()["backfilled_at"]
                conn.execute("DELETE FROM chat_sessions WHERE id = 's-merge-singleton'")
            merged = h.restore_backup(arch, merge=True, pre_snapshot=False)
            self.assertTrue(merged["ok"])
            self.assertEqual(merged["mode"], "merge")
            self.assertEqual(merged["restored"].get("chat_sessions"), 1)
            self.assertEqual(h.get_retention()["history_days"], 90)
            self.assertEqual(h.get_calendar_token(False), live_token)
            self.assertNotEqual(backup_token, live_token)
            with h._connect() as conn:
                row = conn.execute("SELECT backfilled_at FROM review_sync_state WHERE id = 1").fetchone()
                self.assertEqual(row["backfilled_at"], live_mark)
                for table in ("app_settings", "calendar_feed", "review_sync_state"):
                    self.assertEqual(conn.execute('SELECT count(*) AS c FROM "%s"' % table).fetchone()["c"], 1, table)
            self.assertIsNotNone(h.get_session_with_messages("s-merge-singleton"))
            # Merge into a cleared target restores the archived singleton rows too.
            h.delete_all_data()
            emptied = h.restore_backup(arch, merge=True, pre_snapshot=False)
            self.assertTrue(emptied["ok"])
            self.assertEqual(h.get_retention()["history_days"], 30)
            self.assertEqual(h.get_calendar_token(False), backup_token)
            with h._connect() as conn:
                row = conn.execute("SELECT backfilled_at FROM review_sync_state WHERE id = 1").fetchone()
                self.assertEqual(row["backfilled_at"], backup_mark)
            self.assertIsNotNone(h.get_session_with_messages("s-merge-singleton"))

    def test_question_bank_dedupes_chat_quick_check_and_quiz_pack(self):
        h.save_turn("s-dedupe", "Why ice?", "Density.", quiz=QUIZ)
        first = h.list_question_bank(limit=20)
        self.assertEqual(first["total"], 1)
        pack = h.create_quiz_pack("Cells pack", "Cells", "notes", [dict(QUIZ), dict(QUIZ2)])
        self.assertEqual(pack["added"], 1)
        self.assertEqual(pack["duplicates"], 1)
        bank = h.list_question_bank(limit=20)
        self.assertEqual(bank["total"], 2)
        prompts = {x["prompt"] for x in bank["items"]}
        self.assertEqual(prompts, {QUIZ["question"], QUIZ2["question"]})

    def test_delete_all_chats_clears_chat_library_but_keeps_documents_profile_goals(self):
        h.update_learner_profile({"name": "Asha"})
        goal = h.create_goal_space("Keep goal", "Focus", "")
        h.save_document("keep.txt", "txt", "Keep this doc.", sha256="5" * 64)
        saved = h.save_turn("s-1", "Q?", "A.", quiz=QUIZ)
        h.create_quiz_pack("Pack", "Cells", "notes", [dict(QUIZ), dict(QUIZ2)])
        h.add_plan_item("Plan item", due_date="2026-12-22")
        h.add_lms_feed("Canvas", "https://example.edu/cal.ics")
        h.create_exam("Exam", time_limit_sec=300, count=5, source="bank")
        with h._connect() as conn:
            conn.execute("INSERT INTO writing_reviews (fingerprint, message_count, result) VALUES ('fp-keep', 2, '{\"ok\": true}'::jsonb)")
        result = h.delete_all_sessions()
        self.assertEqual(result["deleted_sessions"], 1)
        self.assertEqual(result["deleted_quiz_packs"], 1)
        self.assertEqual(result["deleted_question_bank"], 2)
        self.assertEqual(result["deleted_plan_items"], 1)
        self.assertEqual(result["deleted_lms_feeds"], 1)
        for table in ("chat_sessions", "messages", "review_items", "review_attempts", "quiz_packs",
                      "question_bank", "exam_sessions", "exam_items", "study_plan_items", "lms_feeds", "lms_events"):
            self.assertEqual(self._count('SELECT count(*) AS c FROM "%s"' % table), 0, table)
        self.assertEqual(self._count("SELECT count(*) AS c FROM documents"), 1)
        self.assertEqual(self._count("SELECT count(*) AS c FROM goal_spaces"), 1)
        self.assertEqual(h.get_learner_profile()["name"], "Asha")
        self.assertEqual(self._count("SELECT count(*) AS c FROM writing_reviews"), 1)
        h.delete_all_data()
        for table in ("chat_sessions", "documents", "goal_spaces", "learner_profile", "learner_memories",
                      "writing_reviews", "app_settings", "calendar_feed", "review_sync_state"):
            self.assertEqual(self._count('SELECT count(*) AS c FROM "%s"' % table), 0, table)

    def test_review_quiz_answer_updates_message_state_and_clears_digest_loose_end(self):
        saved = h.save_turn("s-q", "Why ice?", "Density.", quiz=QUIZ)
        mid = saved["assistant_message_id"]
        item = [x for x in h.review_items_for_message(mid) if x["kind"] == "quiz"][0]
        loose_before = [e for e in h.digest()["loose_ends"] if e.get("message_id") == mid and e.get("kind") == "unanswered_quiz"]
        self.assertTrue(loose_before)
        res = h.review_quiz_answer(item["id"], 0, confidence="unsure")
        self.assertFalse(res["correct"])
        with h._connect() as conn:
            row = conn.execute("SELECT quiz_answer, quiz_answered_at FROM messages WHERE id = %s", (mid,)).fetchone()
        self.assertEqual(row["quiz_answer"], 0)
        self.assertIsNotNone(row["quiz_answered_at"])
        loose_after = [e for e in h.digest()["loose_ends"] if e.get("message_id") == mid and e.get("kind") == "unanswered_quiz"]
        self.assertFalse(loose_after)

    def test_update_session_meta_merges_instead_of_replacing(self):
        h.save_turn("s-meta", "Hello", "Hi there.")
        h.set_session_persona("s-meta", "exam")
        self.assertTrue(h.update_session_meta("s-meta", {"pending_notes": ["remember this"], "last_effort": "high"}))
        meta = h.get_session_meta("s-meta")["metadata"]
        self.assertEqual(meta["persona"], "exam")
        self.assertEqual(meta["pending_notes"], ["remember this"])
        self.assertEqual(meta["last_effort"], "high")

    def test_exam_answer_key_hidden_while_active_and_inputs_validated(self):
        h.save_turn("s-ex", "Q?", "A.", quiz=QUIZ)
        exam = h.create_exam("Mock exam", time_limit_sec=300, count=5, source="bank")["exam"]
        detail = h.get_exam(exam["id"])
        item = detail["items"][0]
        for key in ("answer", "explanation", "is_correct"):
            self.assertNotIn(key, item)
        answer = h.record_exam_response(exam["id"], item["id"], 1)
        self.assertFalse(answer["submitted"])
        self.assertNotIn("is_correct", answer["exam"]["items"][0])
        submitted = h.submit_exam(exam["id"])
        self.assertEqual(submitted["status"], "submitted")
        self.assertIn("answer", submitted["items"][0])
        self.assertIn("is_correct", submitted["items"][0])
        self.assertIn("explanation", submitted["items"][0])
        with self.assertRaises(ValueError):
            h.create_exam("Bad bank", bank_ids=5)
        with self.assertRaises(ValueError):
            h.create_exam("Bad session", session_id={"a": 1})
        with self.assertRaises(ValueError):
            h.create_exam("Bad items", items="nope")

    def test_session_hydration_only_exposes_revealed_hints(self):
        saved = h.save_turn("s-hint", "Why ice?", "Density.", quiz=QUIZ)
        mid = saved["assistant_message_id"]
        h.save_quiz_hint(message_id=mid, rung=1, hint="Think about how water expands when it freezes.")
        rev = [x for x in h.get_session_with_messages("s-hint")["messages"][1]["review_items"] if x["kind"] == "quiz"][0]
        self.assertEqual(rev["hints"], [])
        self.assertEqual(rev["hints_revealed"], 0)
        h.mark_quiz_hint_revealed(message_id=mid, rung=1)
        rev2 = [x for x in h.get_session_with_messages("s-hint")["messages"][1]["review_items"] if x["kind"] == "quiz"][0]
        self.assertEqual(rev2["hints"], ["Think about how water expands when it freezes."])
        self.assertEqual(rev2["hints_revealed"], 1)
        h.mark_quiz_hint_revealed(message_id=mid, rung=1)
        rev3 = [x for x in h.get_session_with_messages("s-hint")["messages"][1]["review_items"] if x["kind"] == "quiz"][0]
        self.assertEqual(rev3["hints_revealed"], 1)
        self.assertEqual(rev3["last_confidence"], None)


if __name__ == "__main__":
    unittest.main()
