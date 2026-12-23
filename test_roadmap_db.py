#!/usr/bin/env python3
"""PostgreSQL tests for the 2026 roadmap layer: persistent documents, goal spaces,
pins/forks/search/regenerate, quiz hints and confidence, practice states, question
bank + Anki export items, opt-in exams, study plan + LMS feeds + calendar, Today
digest/report, retention, backup/restore, export and privacy deletes.

Uses the dedicated test database ``zivo_tutor_test`` (never the app database).
"""
import hashlib
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

os.environ["ZIVO_DATABASE_URL"] = "postgresql:///zivo_tutor_test"

import history_db as h
import practice_blocks
import quiz_packs
import study_kit

TABLES = ["chat_sessions", "documents", "document_collections", "goal_spaces", "quiz_packs",
          "question_bank", "exam_sessions", "study_plan_items", "lms_feeds", "calendar_feed",
          "app_settings", "review_sync_state", "writing_reviews", "learner_profile", "learner_memories"]

QUIZ = {"question": "Why does ice float on water?",
        "options": ["Ice is warmer", "Ice is less dense than liquid water", "Ice has trapped air", "Ice is salty"],
        "answer": 1, "explanation": "Water expands when it freezes into an open lattice."}
QUIZ2 = {"question": "What is the SI unit of density?",
         "options": ["kilogram", "kilogram per cubic metre", "metre per second", "newton"],
         "answer": 1, "explanation": "Density is mass divided by volume."}
FLASHCARDS = {"type": "flashcards", "title": "Water cards", "cards": [
    {"front": "Why does ice float?", "back": "It is less dense than liquid water."},
    {"front": "What is density?", "back": "Mass per unit volume."}]}
CLOZE = {"type": "cloze", "title": "Density blanks", "items": [
    {"text": "Density equals {{mass|the mass}} divided by {{volume|the volume}}."}], "explanation": "Mass over volume."}
SHORT = {"type": "shortanswer", "title": "Density check", "prompt": "What is the density of water in kg/m3?",
         "accepted": ["1000"], "numeric": {"value": 1000, "tolerance": 1}, "explanation": "About 1000 kg/m3.",
         "hint": "One litre of water has a mass of one kilogram."}
WORKED = {"type": "worked", "title": "Worked density", "problem": "A 2 kg block has a volume of 0.004 m3. Find its density.",
          "steps": [{"title": "Formula", "detail": "Density is mass over volume.", "expr": "rho = m / V"},
                    {"title": "Substitute", "detail": "Use kilograms and cubic metres.", "expr": "rho = 2 / 0.004 = 500"}],
          "answer": {"value": 500, "tolerance": 0.5, "unit": "kg/m3"}, "hints": ["Mass divided by volume."],
          "explanation": "The density is 500 kg/m3."}


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class RoadmapDbBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        h.init_db(force=True)

    def setUp(self):
        with h._connect() as conn:
            conn.execute("TRUNCATE TABLE " + ", ".join(TABLES) + " RESTART IDENTITY CASCADE")
        h._SCHEMA_READY.add(h.database_url())

    def tearDown(self):
        with h._connect() as conn:
            conn.execute("TRUNCATE TABLE " + ", ".join(TABLES) + " RESTART IDENTITY CASCADE")


class DocumentShelfTests(RoadmapDbBase):
    def test_documents_dedupe_collections_edit_pin_search_and_delete(self):
        csv_text = "name,score\nAda,10\nLinus,9\n"
        saved = h.save_document("Scores.csv", "csv", csv_text, sha256=_sha(csv_text), bytes_len=len(csv_text),
                                mime="text/csv", meta={"format": "csv", "rows": 2, "columns": 2,
                                                       "profile": {"columns": [{"name": "name"}]}})
        self.assertTrue(saved["created"])
        self.assertFalse(saved["deduped"])
        doc1 = saved["document"]
        self.assertEqual(doc1["filename"], "Scores.csv")
        self.assertEqual(doc1["chars"], len(csv_text))
        self.assertEqual(doc1["meta"]["profile"]["columns"][0]["name"], "name")
        dup = h.save_document("copy-of-scores.csv", "csv", csv_text, sha256=_sha(csv_text))
        self.assertTrue(dup["deduped"])
        self.assertEqual(dup["document"]["id"], doc1["id"])
        self.assertEqual(dup["document"]["use_count"], 1)

        col = h.create_document_collection("Biology")
        col_id = col["id"]
        notes_text = "Photosynthesis converts sunlight, water and carbon dioxide into glucose and oxygen."
        doc2 = h.save_document("notes.txt", "txt", notes_text, sha256=_sha(notes_text),
                               meta={"format": "txt", "ocr_confidence": 62.0})["document"]
        self.assertEqual(doc2["ocr_confidence"], 62.0)
        moved = h.set_document_collection(doc2["id"], col_id)
        self.assertEqual(moved["collection_id"], col_id)
        self.assertEqual(moved["collection_name"], "Biology")
        with self.assertRaises(ValueError):
            h.set_document_collection(doc2["id"], 9999)

        pinned = h.set_document_pinned(doc2["id"], True)
        self.assertTrue(pinned["pinned"])
        updated = h.update_document_text(doc2["id"], "Plants use light energy to make glucose.")
        self.assertIn("light energy", updated["text"])
        renamed = h.rename_document(doc2["id"], "photosynthesis-notes.txt")
        self.assertEqual(renamed["filename"], "photosynthesis-notes.txt")

        found = h.find_document_by_sha256(_sha(notes_text))
        self.assertEqual(found["id"], doc2["id"])
        self.assertIn("light energy", found["text"])
        listed = h.list_documents()
        self.assertEqual(listed["total"], 2)
        self.assertEqual(listed["documents"][0]["id"], doc2["id"], "pinned documents sort first")
        self.assertEqual(listed["collections"][0]["document_count"], 1)
        self.assertEqual(listed["quota"]["docs"], 2)
        by_text = h.list_documents(query="glucose")
        self.assertEqual([d["id"] for d in by_text["documents"]], [doc2["id"]])
        by_name = h.list_documents(query="scores")
        self.assertEqual([d["id"] for d in by_name["documents"]], [doc1["id"]])
        in_col = h.list_documents(collection_id=col_id)
        self.assertEqual([d["id"] for d in in_col["documents"]], [doc2["id"]])
        self.assertEqual(h.touch_documents([doc1["id"], doc2["id"]]), 2)
        self.assertEqual(h.get_document(doc2["id"])["preview"][:6], "Plants")
        self.assertNotIn("text", h.get_document(doc2["id"]))
        self.assertIn("glucose", h.get_document(doc2["id"], include_text=True)["text"])

        renamed_col = h.rename_document_collection(col_id, "Cell biology")
        self.assertEqual(renamed_col["name"], "Cell biology")
        self.assertEqual(set(h.get_documents_by_ids([doc1["id"], doc2["id"]])) if isinstance(h.get_documents_by_ids([doc1["id"]]), dict) else {d["id"] for d in h.get_documents_by_ids([doc1["id"], doc2["id"], "missing"])}, {doc1["id"], doc2["id"]})
        self.assertTrue(h.delete_document_collection(col_id))
        self.assertIsNone(h.get_document(doc2["id"])["collection_id"])
        self.assertTrue(h.delete_document(doc2["id"]))
        self.assertIsNone(h.get_document(doc2["id"]))
        self.assertEqual(h.list_documents()["total"], 1)
        health = h.documents_health()
        self.assertTrue(health["ok"])
        self.assertEqual(health["docs"], 1)

    def test_document_quota_and_lru_eviction(self):
        with mock.patch.dict(os.environ, {"ZIVO_DOC_MAX_DOCS": "2", "ZIVO_DOC_MAX_CHARS": "100000"}):
            ids = []
            for i in range(2):
                text = "Document body %d with unique words." % i
                d = h.save_document("doc%d.txt" % i, "txt", text, sha256=_sha(text))["document"]
                ids.append(d["id"])
            h.touch_documents([ids[0]])
            text3 = "Third document body that is new."
            third = h.save_document("doc2.txt", "txt", text3, sha256=_sha(text3))
            self.assertTrue(third["created"])
            self.assertEqual([e if isinstance(e, str) else e.get("id") for e in third["evicted"]], [ids[1]])
            remaining = {d["id"] for d in h.list_documents()["documents"]}
            self.assertEqual(remaining, {ids[0], third["document"]["id"]})


class ProfileGoalsTests(RoadmapDbBase):
    def test_style_preferences_and_goal_spaces(self):
        saved = h.update_learner_profile({"name": "Asha", "explanation_style": "analogy", "answer_length": "brief",
                                          "prefs": {"reading_level": "simple", "tone": "warm"}})
        self.assertEqual(saved["reading_level"], "simple")
        self.assertEqual(saved["explanation_style"], "analogy")
        self.assertEqual(saved["tone"], "warm")
        self.assertEqual(saved["answer_length"], "brief")
        self.assertEqual(saved["prefs"]["reading_level"], "simple")
        changed = h.update_learner_profile({"prefs": {"reading_level": "expert"}})
        self.assertEqual(changed["reading_level"], "expert")
        self.assertEqual(changed["tone"], "warm")
        self.assertEqual(changed["name"], "Asha")
        with self.assertRaises(ValueError):
            h.update_learner_profile({"reading_level": "tiny"})
        allowed = ("cells", "genetics", "ecology")
        cleared = h.update_learner_profile({"reading_level": "", "tone": "direct"})
        self.assertEqual(cleared["reading_level"], "")
        self.assertEqual(cleared["tone"], "direct")
        self.assertEqual(cleared["name"], "Asha")

        g = h.create_goal_space("Biology final", "Cells, genetics and ecology", "2026-12-31")
        gid = g["id"]
        self.assertEqual(g["name"], "Biology final")
        self.assertEqual(g["target_date"], "2026-12-31")
        self.assertEqual(len(h.list_goal_spaces()), 1)
        up = h.update_goal_space(gid, {"name": "Bio exam", "description": "Focus on " + ", ".join(allowed), "target_date": "2027-01-15"})
        self.assertEqual(up["name"], "Bio exam")
        self.assertEqual(up["target_date"], "2027-01-15")
        self.assertEqual(h.get_goal_space(gid)["description"], "Focus on " + ", ".join(allowed))
        with self.assertRaises(ValueError):
            h.create_goal_space("   ")
        with self.assertRaises(ValueError):
            h.create_goal_space("Second", "", "not-a-date")
        self.assertTrue(h.delete_goal_space(gid))
        self.assertIsNone(h.get_goal_space(gid))
        self.assertFalse(h.delete_goal_space(gid))


class HistoryRoadmapTests(RoadmapDbBase):
    def _seed(self):
        text = "Photosynthesis notes for revision."
        doc = h.save_document("notes.txt", "txt", text, sha256=_sha(text))["document"]
        r1 = h.save_turn("s-1", "Why does ice float?", "Ice floats because hydrogen bonds make it less dense.", quiz=QUIZ,
                         blocks=[FLASHCARDS], document_ids=[doc["id"]])
        r2 = h.save_turn("s-1", "What is density?", "Density is mass divided by volume.", quiz=QUIZ2)
        r3 = h.save_turn("s-2", "Photosynthesis overview", "Plants convert light energy into chemical energy.")
        return doc, r1, r2, r3

    def test_pins_rename_search_documents_and_fork(self):
        doc, r1, r2, r3 = self._seed()
        docs = h.list_session_documents("s-1")
        self.assertEqual([d["id"] for d in docs], [doc["id"]])
        self.assertTrue(h.set_session_pinned("s-2", True))
        listed = h.list_sessions()
        self.assertEqual(listed[0]["id"], "s-2")
        self.assertTrue(listed[0]["pinned"])
        unpinned = h.set_session_pinned("s-2", False)
        self.assertFalse(unpinned["pinned"])
        self.assertEqual(h.list_sessions()[0]["id"], "s-2")
        self.assertFalse(h.list_sessions()[0]["pinned"])
        renamed = h.rename_session("s-1", "Ice and density")
        self.assertEqual(renamed["title"], "Ice and density")

        hits = h.search_messages("hydrogen")
        self.assertTrue(hits["results"])
        self.assertEqual(hits["results"][0]["session_id"], "s-1")
        quiz_hits = h.search_messages("density", kind="quiz")
        self.assertTrue(quiz_hits["results"])
        self.assertTrue(all(r["kind"] == "quiz" for r in quiz_hits["results"]))
        self.assertIn("snippet", quiz_hits["results"][0])
        self.assertEqual(h.search_messages("light energy")["results"][0]["session_id"], "s-2")

        forked = h.fork_session("s-1", message_id=r1["assistant_message_id"])
        self.assertEqual(forked["messages_copied"], 2)
        self.assertEqual(forked["fork_turn_index"], 1)
        new_id = forked["session"]["id"]
        self.assertEqual(forked["session"]["parent_session_id"], "s-1")
        self.assertEqual(forked["session"]["fork_turn_index"], 1)
        copied = h.get_session_with_messages(new_id)["messages"]
        self.assertEqual([m["role"] for m in copied], ["user", "assistant"])
        self.assertEqual(copied[1]["quiz"]["question"], QUIZ["question"])
        self.assertTrue(any(ri["kind"] == "flashcard" for ri in copied[1]["review_items"]))
        self.assertIn("hydrogen", copied[1]["content"])
        full_fork = h.fork_session("s-1")
        self.assertEqual(full_fork["messages_copied"], 4)
        self.assertEqual(full_fork["fork_turn_index"], 3)
        earlier = h.fork_session("s-1", turn_index=2)
        self.assertEqual(earlier["messages_copied"], 2)
        self.assertEqual(earlier["fork_turn_index"], 2)

    def test_regenerate_in_place_keeps_id_and_refreshes_items(self):
        _doc, r1, r2, r3 = self._seed()
        mid = r2["assistant_message_id"]
        first = h.record_quiz_answer("s-1", mid, 0, confidence="guess", hints_used=1)
        self.assertFalse(first["correct"])
        self.assertEqual(first["confidence"], "guess")
        self.assertEqual(first["hints_used"], 1)
        turn = h.get_turn_for_regenerate("s-1", mid)
        self.assertTrue(turn["is_latest"])
        self.assertEqual(turn["text"], "What is density?")
        self.assertFalse(h.get_turn_for_regenerate("s-1", r1["assistant_message_id"])["is_latest"])

        regen = h.regenerate_assistant_turn("s-1", mid, "Fresh take: density is mass per unit volume.",
                                            quiz={"question": "Density equals what ratio?",
                                                  "options": ["mass x volume", "mass / volume", "volume / mass", "mass + volume"],
                                                  "answer": 1, "explanation": "Mass divided by volume."},
                                            reasoning_effort="max")
        self.assertEqual(regen["assistant_message_id"], mid)
        msgs = h.get_session_with_messages("s-1")["messages"]
        bot = [m for m in msgs if m["id"] == mid][0]
        self.assertIn("Fresh take", bot["content"])
        self.assertEqual(bot["quiz"]["question"], "Density equals what ratio?")
        self.assertIsNone(bot["quiz_answer"], "clicking regenerate resets the old quiz answer")
        items = h.review_items_for_message(mid)
        self.assertEqual([it["kind"] for it in items], ["quiz"])
        internal = h.get_quiz_item_internal(message_id=mid)
        self.assertEqual(internal["question"], "Density equals what ratio?")
        self.assertEqual(internal["answer"], 1)
        self.assertGreaterEqual(items[0]["reps"], 1, "attempt history stays with the stable review item")

    def test_legacy_review_item_stays_when_stale_and_attempted(self):
        _doc, r1, r2, _r3 = self._seed()
        mid = r1["assistant_message_id"]
        h.record_quiz_answer("s-1", mid, 1)
        h.record_flashcard_grade(message_id=mid, block_index=0, card_index=0, grade="good")
        regen = h.regenerate_assistant_turn("s-1", mid, "A simpler take on why ice floats.", quiz=QUIZ, blocks=[FLASHCARDS])
        items = h.review_items_for_message(mid)
        self.assertEqual(len(items), 3)
        self.assertTrue(any(it["last_result"] == 1 for it in items if it["kind"] == "quiz"))
        self.assertTrue(regen["preview"].startswith("A simpler take"))


class PracticeBankExamTests(RoadmapDbBase):
    def _seed_practice_chat(self):
        r = h.save_turn("s-3", "Density lesson", "Density is mass divided by volume.", quiz=QUIZ,
                        blocks=[CLOZE, SHORT, WORKED])
        return r["assistant_message_id"]

    def _seed_flashcards_turn(self):
        r = h.save_turn("s-4", "Water flashcards", "Here are two cards about density.", quiz=QUIZ2, blocks=[FLASHCARDS])
        return r["assistant_message_id"]

    def test_confidence_context_hints_and_practice_state(self):
        mid = self._seed_practice_chat()
        wrong = h.record_quiz_answer("s-3", mid, 0, elapsed_ms=1500, confidence="sure", hints_used=2)
        self.assertFalse(wrong["correct"])
        self.assertEqual(wrong["correct_answer"], 1)
        self.assertEqual(wrong["confidence"], "sure")
        self.assertEqual(wrong["hints_used"], 2)
        ctx = h.quiz_context_for_followup("s-3", mid)
        self.assertEqual(ctx["selected_text"], "Ice is warmer")
        self.assertEqual(ctx["correct_text"], "Ice is less dense than liquid water")
        self.assertEqual(ctx["wrong_pick"], 0)
        self.assertEqual(ctx["confidence"], "sure")
        self.assertEqual(ctx["hints_used"], 0, "hints list starts empty on the review item")

        first = h.save_quiz_hint(message_id=mid, rung=1, hint="Compare solid water with liquid water.")
        self.assertTrue(first["found"])
        self.assertEqual(first["hints"][0], "Compare solid water with liquid water.")
        cached = h.get_quiz_hints(message_id=mid)
        self.assertEqual(cached["hints"][0], "Compare solid water with liquid water.")
        self.assertEqual(cached["count"], 1)
        second = h.save_quiz_hint(message_id=mid, rung=2, hint="Think about hydrogen bonds.")
        self.assertEqual(second["hints_used"], 2)
        item = h.get_quiz_item_internal(message_id=mid)
        self.assertEqual(item["id"], int(first["item_id"]))
        self.assertEqual(item["question"], QUIZ["question"])
        with self.assertRaises(ValueError):
            h.save_quiz_hint(message_id=mid, rung=1, hint="")
        self.assertEqual(h.get_quiz_hints(message_id=999999)["count"], 0)

        pb = h.get_message_practice_block("s-3", mid, 0)
        self.assertEqual(pb["block"]["type"], "cloze")
        grade = practice_blocks.grade_block(pb["block"], ["mass", "volume"])
        self.assertTrue(grade["correct"])
        state = practice_blocks.public_progress(pb["block"], grade)
        saved = h.save_practice_block("s-3", mid, 0, state)
        self.assertEqual(saved["state"]["type"], "cloze")
        self.assertEqual(saved["state"]["score"], 2)
        hydrated = h.get_message_practice_block("s-3", mid, 0)
        self.assertTrue(hydrated["state"]["correct"])
        self.assertEqual(hydrated["state"]["checked"], True)
        self.assertEqual(hydrated["state"]["type"], "cloze")
        short = h.get_message_practice_block("s-3", mid, 1)
        self.assertEqual(short["block"]["type"], "shortanswer")
        sgrade = practice_blocks.grade_block(short["block"], "1000 kg/m3")
        self.assertTrue(sgrade["correct"])
        h.save_practice_block("s-3", mid, 1, practice_blocks.public_progress(short["block"], sgrade))
        worked = h.get_message_practice_block("s-3", mid, 2)
        wgrade = practice_blocks.grade_block(worked["block"], "500 kg/m3")
        self.assertTrue(wgrade["correct"])
        self.assertIsNone(h.get_message_practice_block("s-3", 999999, 0))

    def test_question_bank_packs_anki_export_and_exams(self):
        self._seed_practice_chat()
        self._seed_flashcards_turn()
        bank0 = h.list_question_bank()
        self.assertEqual(bank0["total"], 4, "two quizzes plus two flashcards from the chat turns")
        kinds = sorted(it["kind"] for it in bank0["items"])
        self.assertEqual(kinds, ["flashcard", "flashcard", "quiz", "quiz"])
        self.assertTrue(all(it["source"] == "chat" for it in bank0["items"]))
        bank_quizzes = {it["prompt"] for it in bank0["items"] if it["kind"] == "quiz"}
        self.assertEqual(bank_quizzes, {QUIZ["question"], QUIZ2["question"]})

        pack = h.create_quiz_pack("Cells pack", "Cells", "notes.txt", [
            {"question": "Which organelle makes ATP?", "options": ["Nucleus", "Mitochondria", "Ribosome", "Golgi"], "answer": 1, "explanation": "Mitochondria."},
            {"question": "Which organelle makes ATP?", "options": ["Nucleus", "Mitochondria", "Ribosome", "Golgi"], "answer": 1, "explanation": "Mitochondria."},
            {"question": "Where is DNA stored?", "options": ["Cytoplasm", "Nucleus", "Membrane", "Vacuole"], "answer": 1, "explanation": "The nucleus."},
        ])
        self.assertEqual(pack["total_items"], 3)
        self.assertEqual(pack["duplicates"], 1)
        self.assertEqual(pack["added"], 2)
        self.assertGreater(pack["pack_id"], 0)
        bank1 = h.list_question_bank(kind="quiz")
        prompts = [it["prompt"] for it in bank1["items"]]
        self.assertEqual(prompts.count("Which organelle makes ATP?"), 1)
        self.assertIn("Where is DNA stored?", prompts)
        dup_add = h.add_question_bank_item({"kind": "quiz", "prompt": "Where is DNA stored?", "options": ["Cytoplasm", "Nucleus", "Membrane", "Vacuole"], "answer": 1})
        self.assertFalse(dup_add["created"])
        new_add = h.add_question_bank_item({"kind": "flashcard", "topic": "Cells", "prompt": "Powerhouse of the cell?", "answer_text": "Mitochondria"})
        self.assertTrue(new_add["created"])
        self.assertEqual(h.list_question_bank(topic="Cells")["total"], 3)
        self.assertEqual(h.list_question_bank(q="DNA")["total"], 1)
        self.assertTrue(h.delete_question_bank_item(new_add["item"]["id"]))
        self.assertFalse(h.delete_question_bank_item(new_add["item"]["id"]))
        self.assertEqual(len(h.question_bank_fingerprints()) >= 6, True)

        all_items = h.export_anki_items(scope="all")
        review_items = h.export_anki_items(scope="reviews")
        bank_items = h.export_anki_items(scope="bank")
        self.assertGreater(len(review_items), 0)
        self.assertGreater(len(bank_items), 0)
        self.assertEqual(len(all_items), len(review_items) + len(bank_items))
        self.assertTrue(all(it["prompt"] for it in all_items))
        tsv = study_kit.build_tsv(all_items, deck_name="Zivo test")
        self.assertIn("Which organelle makes ATP?", tsv)
        apkg = study_kit.build_apkg(all_items[:2], deck_name="Zivo test")
        self.assertEqual(apkg[:2], b"PK")
        cells_only = h.export_anki_items(scope="bank", topic="Cells")
        self.assertTrue(cells_only)
        self.assertTrue(all(it["topic"] == "Cells" for it in cells_only))

        exam = h.create_exam("Cells mock", time_limit_sec=600, count=10, source="bank")["exam"]
        self.assertEqual(exam["status"], "active")
        self.assertGreaterEqual(len(exam["items"]), 3)
        for it in exam["items"]:
            self.assertNotIn("answer", it, "active exams never expose the answer key")
            self.assertNotIn("explanation", it)
            self.assertIsNone(it["response"])
        eid = exam["id"]
        first_item = exam["items"][0]
        rec = h.record_exam_response(eid, first_item["id"], 0, elapsed_ms=250)
        self.assertTrue(rec["recorded"])
        self.assertFalse(rec["submitted"])
        self.assertEqual(rec["exam"]["items"][0]["response"], 0)
        still = h.get_exam(eid)
        self.assertEqual(still["status"], "active")
        self.assertEqual(still["items"][0]["response"], 0)
        self.assertNotIn("answer", still["items"][0])
        done = h.submit_exam(eid)
        self.assertEqual(done["status"], "submitted")
        self.assertEqual(done["score"]["total"], len(done["items"]))
        self.assertIn("answer", done["items"][0])
        self.assertIn("explanation", done["items"][0])
        self.assertIn("is_correct", done["items"][0])
        listed = h.list_exams()
        self.assertEqual(listed[0]["id"], eid)
        self.assertEqual(listed[0]["status"], "submitted")
        self.assertEqual(h.list_exams()[0]["score"]["total"], len(done["items"]))
        after = h.record_exam_response(eid, first_item["id"], 2)
        self.assertFalse(after["recorded"])
        self.assertTrue(after["submitted"])
        self.assertIsNone(h.get_exam("bad-id"))
        with self.assertRaises(ValueError):
            h.create_exam("Too short", time_limit_sec=5)

    def test_exam_auto_submit_and_explicit_items(self):
        fixed = datetime(2026, 12, 18, 10, 0, 0, tzinfo=timezone.utc)
        explicit = [{"topic": "Cells", "prompt": "Which organelle makes ATP?", "options": ["Nucleus", "Mitochondria", "Ribosome", "Golgi"], "answer": 1, "explanation": "Mitochondria."},
                    {"topic": "Cells", "prompt": "Where is DNA stored?", "options": ["Cytoplasm", "Nucleus", "Membrane", "Vacuole"], "answer": 1, "explanation": "Nucleus."}]
        with mock.patch.object(h, "_utc_now", return_value=fixed):
            ex = h.create_exam("Timed", time_limit_sec=60, count=3, items=explicit)["exam"]
        self.assertEqual(len(ex["items"]), 2)
        self.assertEqual(ex["remaining_sec"], 60)
        answered = h.record_exam_response(ex["id"], ex["items"][0]["id"], 1, now=fixed + timedelta(seconds=5))
        self.assertTrue(answered["recorded"])
        self.assertEqual(answered["exam"]["items"][0]["response"], 1)
        expired = h.get_exam(ex["id"], now=fixed + timedelta(seconds=90))
        self.assertEqual(expired["status"], "submitted")
        self.assertTrue(expired["score"]["timed_out"])
        self.assertEqual(expired["score"]["correct"], 1)
        self.assertEqual(expired["score"]["unanswered"], 1)
        self.assertEqual(expired["score"]["accuracy"], 50.0)
        self.assertIn("answer", expired["items"][0])


class PlanLmsCalendarTests(RoadmapDbBase):
    def test_plan_generation_manual_items_and_updates(self):
        with self.assertRaises(ValueError):
            h.add_plan_item("No date or start")
        manual = h.add_plan_item("Read chapter 4", topic="Cells", due_date="2026-12-20", duration_min=40, notes="Focus on mitochondria.")
        self.assertFalse(manual["done"])
        self.assertEqual(manual["source"], "manual")
        due = [{"topic": "Cells", "kind": "quiz", "prompt": "Which organelle makes ATP?", "due_at": datetime(2026, 12, 18, 9, 0, tzinfo=timezone.utc).isoformat()}]
        mastery = [{"topic": "Genetics", "total": 6, "quiz_accuracy": 40.0, "mastered": 1, "due": 3}]
        plan = study_kit.build_study_plan(due_items=due, mastery_topics=mastery, minutes_per_day=40, days=4, start=date(2026, 12, 18), loose_ends=1)
        self.assertTrue(plan["days"])
        generated = h.replace_generated_plan(plan)
        plan_items = [x for x in generated if x["source"] == "plan"]
        self.assertGreater(len(plan_items), 0)
        self.assertEqual(len([x for x in generated if x["source"] == "manual"]), 1, "manual item survives regeneration")
        self.assertTrue(any("Cells" in (x.get("topic") or "") or "Genetics" in (x.get("topic") or "") for x in plan_items))
        gen_id = plan_items[0]["id"]
        gen2 = h.replace_generated_plan(plan)
        self.assertEqual(len([x for x in gen2 if x["source"] == "plan"]), len(plan_items))
        self.assertFalse(any(x["id"] == gen_id for x in gen2), "generated plan items are replaced")
        self.assertTrue(any(x["id"] == manual["id"] for x in gen2))
        upd = h.update_plan_item(manual["id"], {"done": True})
        self.assertTrue(upd["done"])
        self.assertEqual(h.list_plan_items(include_done=False)[0]["id"] != manual["id"], True)
        self.assertTrue(h.delete_plan_item(manual["id"]))
        self.assertFalse(h.delete_plan_item(manual["id"]))
        self.assertIsNone(h.update_plan_item(999999, {"done": True}))

    def test_lms_feeds_refresh_etag_calendar_and_cleanup(self):
        bad = [("", "https://example.org/a.ics"), ("Canvas", "ftp://example.org/a.ics"), ("Canvas", "")]
        for name, url in bad:
            with self.assertRaises(ValueError):
                h.add_lms_feed(name, url)
        feed = h.add_lms_feed("Canvas Biology", "https://example.edu/feeds/class.ics?token=SECRETVALUE")
        fid = feed["id"]
        self.assertTrue(feed["name"])
        self.assertNotIn("SECRETVALUE", feed["url_masked"])
        self.assertEqual(feed["event_count"], 0)
        raw = h.get_lms_feed_raw(fid)
        self.assertIn("SECRETVALUE", raw["url"])
        events = [{"uid": "evt-1", "summary": "Essay deadline", "start": "2026-12-20T09:00:00Z", "end": "2026-12-20T10:00:00Z",
                   "all_day": False, "description": "Submit on Canvas", "location": "Room 4"},
                  {"uid": "evt-2", "summary": "Lab quiz", "start": "2026-12-21T11:00:00Z", "end": "", "all_day": False,
                   "description": "", "location": ""}]
        refreshed = h.refresh_lms_feed(fid, events, etag='W/"one"', status="ok")
        self.assertEqual(refreshed["event_count"], 2)
        self.assertEqual(refreshed["etag"], 'W/"one"')
        listed = h.list_lms_events(feed_id=fid)
        self.assertEqual([e["title"] for e in listed], ["Essay deadline", "Lab quiz"])
        self.assertEqual(listed[0]["feed_name"], "Canvas Biology")
        kept = h.refresh_lms_feed(fid, None, status="not_modified")
        self.assertEqual(len(h.list_lms_events(feed_id=fid)), 2, "not modified keeps existing events")
        self.assertEqual(kept["last_status"], "not_modified")
        updated = h.refresh_lms_feed(fid, [dict(events[0], summary="Essay deadline (extended)")], status="ok")
        self.assertEqual(updated["event_count"], 1)
        self.assertEqual(h.list_lms_events(feed_id=fid)[0]["title"], "Essay deadline (extended)")

        token = h.get_calendar_token(create=True)
        self.assertTrue(token)
        self.assertEqual(token, h.get_calendar_token(create=True))
        self.assertTrue(h.verify_calendar_token(token))
        self.assertFalse(h.verify_calendar_token("wrong"))
        now = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)
        cal = h.calendar_events(now=now)
        self.assertTrue(any("Essay deadline" in e["summary"] for e in cal))
        ics = study_kit.build_ics(cal, calendar_name="Zivo test", now=now)
        self.assertIn("BEGIN:VCALENDAR", ics)
        self.assertIn("Essay deadline", ics)
        parsed_cal = study_kit.parse_ics_events(ics)
        essay_ev = next(e for e in parsed_cal if "Essay deadline" in e["summary"])
        self.assertEqual(essay_ev["summary"], "Canvas Biology: Essay deadline (extended)")
        self.assertTrue(any(e["summary"] == "Zivo daily check-in" for e in parsed_cal))
        self.assertTrue(h.delete_lms_feed(fid))
        self.assertEqual(h.list_lms_events(fid), [])
        self.assertFalse(h.delete_lms_feed(fid))


class DigestRetentionBackupTests(RoadmapDbBase):
    def _seed_activity(self):
        r = h.save_turn("d-1", "Why does ice float?", "Ice is less dense because water expands when it freezes.", quiz=QUIZ, blocks=[FLASHCARDS])
        h.record_quiz_answer("d-1", r["assistant_message_id"], 0, confidence="unsure")
        h.record_flashcard_grade(message_id=r["assistant_message_id"], block_index=0, card_index=0, grade="good")
        h.update_learner_profile({"name": "Asha"})
        return r

    def test_digest_and_progress_reports(self):
        self._seed_activity()
        d = h.digest()
        self.assertEqual(len(d["date"]), 10)
        self.assertTrue(d["has_activity"])
        self.assertIn("Review", d["next_step"])
        self.assertEqual(d["today"]["learner_messages"], 1)
        self.assertEqual(d["today"]["assistant_messages"], 1)
        self.assertEqual(d["due"]["due_now"] >= 1, True)
        self.assertTrue(any(e["kind"] == "wrong_quiz" for e in d["loose_ends"]))
        self.assertNotIn("chat_sessions", d)
        rep7 = h.progress_report(7)
        self.assertEqual(rep7["range"]["days"], 7)
        self.assertEqual(set(rep7["windows"].keys()) >= {"7", "30", "90"}, True)
        w7 = rep7["windows"]["7"]
        self.assertEqual(w7["messages"], 2)
        self.assertEqual(w7["quizzes_answered"], 1)
        self.assertEqual(w7["quiz_correct"], 0)
        self.assertEqual(w7["quiz_accuracy"], 0.0)
        self.assertEqual(w7["review_quiz_attempts"], 1)
        self.assertEqual(w7["review_accuracy"], 0.0)
        self.assertEqual(rep7["learner"]["name"], "Asha")
        self.assertEqual(len(rep7["daily"]), 7)
        self.assertTrue(rep7["topics"] or rep7["mastery_now"]["total_items"] >= 3)
        self.assertIsInstance(rep7["notes"], list)
        rep30 = h.progress_report(30)
        rep90 = h.progress_report(90)
        self.assertEqual((rep30["range"]["days"], rep90["range"]["days"]), (30, 90))
        self.assertEqual(len(rep30["daily"]), 30)
        custom = h.progress_report(date_from="2026-12-01", date_to="2026-12-07")
        self.assertEqual(custom["range"]["days"], 7)
        with self.assertRaises(ValueError):
            h.progress_report(0)
        with self.assertRaises(ValueError):
            h.progress_report(500)
        with self.assertRaises(ValueError):
            h.digest("2026-13-99")

    def test_retention_prune_and_delete_all(self):
        self._seed_activity()
        r = h.save_turn("old-1", "Old question", "Old answer")
        h.save_turn("pin-old", "Pinned old question", "Pinned old answer")
        h.set_session_pinned("pin-old", True)
        with h._connect() as conn:
            conn.execute("UPDATE chat_sessions SET updated_at = now() - interval '120 days', created_at = now() - interval '120 days' WHERE id IN ('old-1', 'pin-old')")
            conn.execute("UPDATE messages SET created_at = now() - interval '120 days' WHERE session_id IN ('old-1', 'pin-old')")
        self.assertEqual(h.get_retention()["history_days"], 0)
        self.assertEqual(h.prune_history()["removed"], [])
        for bad in (1, 7, 400, "30", True, None):
            with self.assertRaises(ValueError):
                h.set_retention(bad)
        self.assertEqual(h.set_retention(30)["history_days"], 30)
        self.assertEqual(h.get_retention()["history_days"], 30)
        pruned = h.prune_history()
        self.assertEqual(pruned["removed"], ["old-1"])
        self.assertEqual(pruned["deleted_sessions"], 1)
        self.assertGreaterEqual(pruned["deleted_messages"], 2)
        ids = {s["id"] for s in h.list_sessions()}
        self.assertIn("pin-old", ids, "pinned chats survive pruning")
        self.assertIn("d-1", ids)
        everything = h.prune_history(include_pinned=True)
        self.assertIn("pin-old", everything["removed"])
        h.set_retention(0)
        self._seed_activity()
        counts = h.delete_all_data()
        self.assertTrue(counts["ok"])
        self.assertGreaterEqual(counts["counts"]["chat_sessions"], 1)
        self.assertEqual(h.list_sessions(), [])
        self.assertEqual(h.list_question_bank()["total"], 0)
        self.assertEqual(h.list_plan_items(), [])
        self.assertEqual(h.list_goal_spaces(), [])
        self.assertEqual(h.get_learner_profile()["name"], "")
        self.assertEqual(h.get_retention()["history_days"], 0)
        self.assertIsNone(h.find_document_by_sha256("0" * 64))

    def test_backup_verify_export_restore_replace_and_merge(self):
        self._seed_activity()
        h.save_turn("keep-2", "Second chat", "Second answer")
        tmp = tempfile.TemporaryDirectory(prefix="zivo_roadmap_backup_")
        try:
            with mock.patch.dict(os.environ, {"ZIVO_BACKUP_DIR": tmp.name}):
                text_doc = "Backup study notes."
                doc = h.save_document("backup-notes.txt", "txt", text_doc, sha256=_sha(text_doc))["document"]
                g = h.create_goal_space("Backup goal", "Keep this across restores", "2026-12-31")
                plan_item = h.add_plan_item("Backup plan item", due_date="2026-12-22", duration_min=25)
                info = h.write_backup()
                archive = Path(info["path"])
                self.assertTrue(archive.is_file())
                self.assertEqual(archive.parent.resolve(), Path(tmp.name).resolve())
                self.assertTrue(info["verified"])
                ver = h.verify_backup(archive)
                self.assertEqual(ver["schema_version"], h.SCHEMA_VERSION)
                self.assertEqual(ver["counts"]["chat_sessions"], 2)
                self.assertEqual(ver["counts"]["documents"], 1)
                self.assertEqual(ver["counts"]["goal_spaces"], 1)
                backs = h.list_backups()
                self.assertEqual(backs[0]["name"], archive.name)
                self.assertTrue(backs[0]["verified"])

                exported = h.export_all()
                self.assertIn("tables", exported)
                self.assertEqual(set(exported["tables"].keys()) >= {"chat_sessions", "documents", "goal_spaces", "messages"}, True)
                md = h.export_markdown(exported)
                self.assertIn("# ", md)
                self.assertIn("Ice is less dense", md)
                self.assertIn("backup-notes.txt", md)
                md_all = h.export_markdown()
                self.assertIn("Second chat", md_all)
                summary = h.data_summary()
                self.assertTrue(summary["ok"])
                self.assertEqual(summary["counts"]["documents"], 1)
                self.assertEqual(summary["counts"]["sessions"], 2)
                self.assertGreater(summary["bytes"], 0)
                single = h.export_all(session_id="d-1")
                self.assertEqual(len(single["tables"]["chat_sessions"]), 1)
                self.assertEqual(len(single["tables"]["messages"]), 2)

                h.save_turn("after-backup", "After backup", "Not in the archive")
                res = h.restore_backup(archive, merge=False)
                self.assertTrue(res["ok"])
                self.assertEqual(res["mode"], "replace")
                self.assertTrue(res["pre_restore_snapshot"]["name"].endswith(".zivo.tar.gz"))
                ids = {s["id"] for s in h.list_sessions()}
                self.assertEqual(ids, {"d-1", "keep-2"}, "replace removes sessions created after the backup")
                self.assertEqual(h.get_document(doc["id"])["filename"], "backup-notes.txt")
                self.assertEqual(h.get_goal_space(g["id"])["name"], "Backup goal")
                self.assertIn(plan_item["id"], [x["id"] for x in h.list_plan_items()])
                self.assertEqual(h.get_learner_profile()["name"], "Asha")
                self.assertIsNotNone(h.verify_backup(Path(res["pre_restore_snapshot"]["path"])))

                h.save_turn("merge-new", "Merge new chat", "Should stay after merge")
                merged = h.restore_backup(archive, merge=True)
                self.assertTrue(merged["ok"])
                self.assertEqual(merged["mode"], "merge")
                ids2 = {s["id"] for s in h.list_sessions()}
                self.assertIn("merge-new", ids2)
                self.assertIn("d-1", ids2)
                self.assertIn("keep-2", ids2)
                self.assertNotIn("after-backup", ids2)
                self.assertGreaterEqual(h.export_markdown().count("Merge new chat"), 1)
                self.assertGreaterEqual(len(h.list_backups()), 2)

                h.delete_all_data()
                self.assertEqual(h.list_sessions(), [])
                again = h.restore_backup(archive, merge=False, pre_snapshot=False)
                self.assertTrue(again["ok"])
                self.assertEqual({s["id"] for s in h.list_sessions()}, {"d-1", "keep-2"})
                self.assertEqual(h.get_document(doc["id"])["filename"], "backup-notes.txt")
        finally:
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
