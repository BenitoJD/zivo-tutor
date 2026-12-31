#!/usr/bin/env python3
"""Unit tests for universal chat tool calls (zivo_chat_tools.py + zivo-tools.ts)."""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import tenant
import zivo_chat_tools


class WorkspaceSnapshotTests(unittest.TestCase):
    def test_guest_snapshot_skips_db_and_includes_attached_docs(self):
        with mock.patch.object(zivo_chat_tools.history_db, "list_documents", side_effect=AssertionError("must not query DB")):
            snap = zivo_chat_tools.build_workspace_snapshot(
                [{"document_id": "doc_1234", "filename": "Lecture.pdf", "format": "pdf", "text": "hello world"}],
                ["doc_1234"],
                "sess-1",
                is_guest=True,
            )
        self.assertTrue(snap["is_guest"])
        self.assertEqual(snap["session_id"], "sess-1")
        self.assertEqual(len(snap["attached_documents"]), 1)
        self.assertEqual(snap["attached_documents"][0]["filename"], "Lecture.pdf")
        self.assertEqual(snap["sources"], [])
        self.assertIn("tts_available", snap["capabilities"])
        serialized = json.dumps(snap)
        for secret_key in ("DEEPINFRA_API_KEY", "OPENCODE_API_KEY", "AMR_LINK_API_KEY", "DATABASE_URL", "GOOGLE_CLIENT_SECRET"):
            self.assertNotIn(secret_key, serialized)

    def test_signed_in_snapshot_reads_vocab_entries_and_review_counts(self):
        with mock.patch.object(zivo_chat_tools.history_db, "list_documents", return_value={"documents": [{"document_id": "doc_abcd", "filename": "Cell.pdf", "format": "pdf", "chars": 500}]}), \
             mock.patch.object(zivo_chat_tools.history_db, "list_notes", return_value=[{"id": 3, "title": "Mitosis", "kind": "notes"}]), \
             mock.patch.object(zivo_chat_tools.history_db, "list_diagrams", return_value=[{"id": 4, "title": "Flow", "diagram_type": "flowchart"}]), \
             mock.patch.object(zivo_chat_tools.audiobooks, "list_books", return_value=[{"id": 5, "title": "Book", "status": "ready", "mode": "verbatim", "chapter_count": 2}]), \
             mock.patch.object(zivo_chat_tools.audio_lessons, "list_lessons", return_value=[{"id": 6, "title": "Lesson", "status": "ready"}]), \
             mock.patch.object(zivo_chat_tools.job_service, "list_jobs", return_value=[{"id": "job-1", "kind": "notes", "status": "queued", "title": "Note job"}]), \
             mock.patch.object(zivo_chat_tools.history_db, "review_summary", return_value={"due_now": 4, "mastered": 9, "familiar": 3, "total_items": 16}), \
             mock.patch.object(zivo_chat_tools.history_db, "list_vocabulary", return_value={"entries": [{"id": 7, "term": "entropy"}], "total": 12, "due_now": 2}), \
             mock.patch.object(zivo_chat_tools.history_db, "list_plan_items", return_value=[{"id": 8, "title": "Read Ch 2", "due_date": "2026-12-27"}]):
            snap = zivo_chat_tools.build_workspace_snapshot([], [], "sess-2", is_guest=False)
        self.assertEqual(snap["sources"][0]["document_id"], "doc_abcd")
        self.assertEqual(snap["vocab"]["count"], 12)
        self.assertEqual(snap["vocab"]["due_now"], 2)
        self.assertEqual(snap["vocab"]["recent"][0]["id"], 7)
        self.assertEqual(snap["vocab"]["recent"][0]["term"], "entropy")
        self.assertIn("meaning", snap["vocab"]["recent"][0])
        self.assertEqual(snap["review_summary"]["due_now"], 4)
        self.assertEqual(snap["plan"][0]["title"], "Read Ch 2")


class SpoolAndResolverTests(unittest.TestCase):
    def test_read_action_spool_validates_offset_and_limit(self):
        with tempfile.NamedTemporaryFile("w+", suffix=".jsonl", delete=False) as tf:
            tf.write(json.dumps({"type": "navigate_ui", "page": "notes"}) + "\n")
            offset = tf.tell()
            tf.write("not json\n")
            tf.write(json.dumps({"type": "unknown_evil_tool"}) + "\n")
            for _ in range(12):
                tf.write(json.dumps({"type": "set_preference", "theme": "dark"}) + "\n")
            path = tf.name
        try:
            actions = zivo_chat_tools.read_action_spool(path, start_offset=offset)
        finally:
            os.remove(path)
        self.assertEqual(len(actions), zivo_chat_tools.MAX_ACTIONS_PER_TURN)
        self.assertTrue(all(a["type"] == "set_preference" for a in actions))

    def test_resolve_document_source_prefers_attached_then_id_then_filename(self):
        atts = [
            {"document_id": "doc_1111", "filename": "Biology_Intro.pdf", "format": "pdf", "text": "cells and DNA"},
            {"document_id": "doc_2222", "filename": "Physics_Ch1.pdf", "format": "pdf", "text": "Newton laws"},
        ]
        src, err = zivo_chat_tools._resolve_document_source("latest", atts, [])
        self.assertIsNone(err)
        self.assertEqual(src["filename"], "Physics_Ch1.pdf")

        src2, err2 = zivo_chat_tools._resolve_document_source("biology", atts, [])
        self.assertIsNone(err2)
        self.assertEqual(src2["document_id"] if "document_id" in src2 else src2["id"], "doc_1111")

        src3, err3 = zivo_chat_tools._resolve_document_source("doc_1111", atts, [])
        self.assertIsNone(err3)
        self.assertEqual(src3["text"], "cells and DNA")

        with mock.patch.object(zivo_chat_tools.history_db, "list_documents", return_value={"documents": []}):
            src4, err4 = zivo_chat_tools._resolve_document_source("latest", [], [])
        self.assertIsNone(src4)
        self.assertIn("Upload one first", err4)


class ExecuteActionsTests(unittest.TestCase):
    def test_guest_is_blocked_from_write_actions_but_can_navigate_and_set_theme(self):
        actions = [
            {"type": "create_audiobook", "document_id": "latest"},
            {"type": "create_audio_lesson", "document_id": "latest"},
            {"type": "create_notes", "kind": "notes", "text": "enough text here to make notes"},
            {"type": "create_diagram", "prompt": "TCP handshake"},
            {"type": "create_quiz_pack", "topic": "TCP"},
            {"type": "save_vocabulary", "term": "entropy", "meaning": "disorder"},
            {"type": "manage_plan", "action": "add", "title": "Study"},
            {"type": "manage_item", "target": "note", "action": "delete", "id": 1},
        ]
        res = zivo_chat_tools.execute_actions(actions, sid="s", is_guest=True)
        self.assertEqual(len(res), len(actions))
        self.assertTrue(all((not r["ok"]) and "Sign in" in r["error"] for r in res))

        res_ui = zivo_chat_tools.execute_actions([
            {"type": "navigate_ui", "page": "tools"},
            {"type": "navigate_ui", "overlay": "files"},
            {"type": "set_preference", "theme": "dark", "voice_enabled": False, "reasoning_mode": "high"},
        ], sid="s", is_guest=True)
        self.assertTrue(all(r["ok"] for r in res_ui))
        self.assertEqual(res_ui[0]["ui_action"], {"type": "navigate", "page": "tools"})
        self.assertEqual(res_ui[1]["ui_action"], {"type": "overlay", "overlay": "files"})
        self.assertEqual(res_ui[2]["ui_action"]["changes"], {"theme": "dark", "voice_enabled": False, "reasoning_mode": "high"})

    def test_create_quiz_pack_builds_eta_plan_and_queues_job(self):
        text = " ".join(
            "Cells store energy and move water across membranes in steady cycles." for _ in range(90)
        )
        atts = [{"document_id": "doc_cells1", "filename": "Cells.pdf", "format": "pdf", "text": text}]
        with mock.patch.object(zivo_chat_tools.tutor_harness, "pi_mcq_available", return_value=True), \
             mock.patch.object(zivo_chat_tools.tenant, "current_schema", return_value="public"), \
             mock.patch.object(zivo_chat_tools.history_db, "create_mcq_pack", return_value={"pack": {"id": 42}}) as create_mock, \
             mock.patch.object(zivo_chat_tools.history_db, "attach_mcq_job") as attach_mock, \
             mock.patch.object(zivo_chat_tools.job_service, "submit", return_value={"id": "job-42"}) as submit_mock:
            res = zivo_chat_tools._exec_create_quiz_pack(
                {"topic": "Cells", "count": 3, "document_id": "doc_cells1"},
                atts, [], is_guest=False,
            )
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["job_id"], "job-42")
        self.assertEqual(submit_mock.call_args.args[0], "mcq_generate")
        self.assertEqual(submit_mock.call_args.args[1], {"pack_id": 42})
        self.assertEqual(submit_mock.call_args.kwargs.get("dedupe_key"), "mcq:42:r1")
        meta = create_mock.call_args.kwargs["meta"]
        self.assertIn("plan", meta)
        self.assertTrue(meta["plan"]["batches"])
        self.assertEqual(meta["plan"]["profile"]["id"], "custom")
        self.assertEqual(meta["mcq"]["batches_total"], len(meta["plan"]["batches"]))
        attach_mock.assert_called_once_with(42, "job-42")


    def test_audio_tools_fail_honestly_when_tts_unavailable(self):
        with mock.patch.object(zivo_chat_tools.local_tts, "tts_available", return_value=False):
            res = zivo_chat_tools.execute_actions([
                {"type": "create_audiobook", "document_id": "latest"},
                {"type": "create_audio_lesson", "document_id": "latest"},
            ], sid="s", is_guest=False)
        self.assertEqual(len(res), 2)
        for r in res:
            self.assertFalse(r["ok"])
            self.assertIn("speech synthesis is unavailable", r["error"])

    def test_error_isolation_and_valid_actions(self):
        atts = [{"document_id": "doc_9999", "filename": "Notes.pdf", "format": "pdf", "text": "Quantum tunneling lets particles pass through barriers. " * 3}]
        with mock.patch.object(zivo_chat_tools.studio_jobs, "submit_notes_job", return_value={"id": "job_notes_1"}), \
             mock.patch.object(zivo_chat_tools.studio_jobs, "submit_diagram_generate_job", return_value={"id": "job_dg_1"}), \
             mock.patch.object(zivo_chat_tools.tutor_harness, "pi_notes_available", return_value=True), \
             mock.patch.object(zivo_chat_tools.tutor_harness, "pi_diagrams_available", return_value=True), \
             mock.patch.object(zivo_chat_tools.diagrams_studio, "renderer_available", return_value=True), \
             mock.patch.object(zivo_chat_tools.diagram_harness, "pi_available", return_value=True), \
             mock.patch.object(zivo_chat_tools.history_db, "save_vocabulary", return_value={"id": 42}), \
             mock.patch.object(zivo_chat_tools.history_db, "add_plan_item", return_value={"id": 77}), \
             mock.patch.object(zivo_chat_tools.history_db, "update_plan_item", return_value={"id": 77, "title": "Review QT"}), \
             mock.patch.object(zivo_chat_tools.history_db, "rename_session", return_value={"id": "s1"}), \
             mock.patch.object(zivo_chat_tools.job_service, "cancel", return_value={"id": "job_notes_1", "status": "cancelled"}):
            res = zivo_chat_tools.execute_actions([
                {"type": "navigate_ui", "page": "nonexistent"},
                {"type": "create_notes", "kind": "flashcards", "document_id": "latest"},
                {"type": "create_diagram", "prompt": "TCP handshake"},
                {"type": "create_diagram", "prompt": "Photosynthesis story", "preset": "cartoon"},
                {"type": "save_vocabulary", "term": "tunneling", "meaning": "barrier crossing"},
                {"type": "manage_plan", "action": "add", "title": "Review QT", "due_date": "2026-12-27"},
                {"type": "manage_plan", "action": "complete", "item_id": 77},
                {"type": "cancel_job", "job_id": "job_notes_1"},
            ], sid="s1", atts=atts, assistant_message_id=9, is_guest=False)
            res_rename = zivo_chat_tools.execute_actions(
                [{"type": "rename_chat", "title": "Quantum chat"}],
                sid="s1", atts=atts, assistant_message_id=9, is_guest=False,
            )
        self.assertFalse(res[0]["ok"])
        self.assertTrue(all(r["ok"] for r in res[1:]))
        self.assertEqual(res[1]["page"], "notes")
        self.assertEqual(res[1]["job_id"], "job_notes_1")
        self.assertEqual(res[2]["page"], "diagrams")
        self.assertEqual(res[3]["page"], "diagrams")
        self.assertTrue(res_rename[0]["ok"])
        self.assertEqual(res_rename[0]["ui_action"], {"type": "rename_chat", "title": "Quantum chat"})

    def test_audiobook_retry_checks_existence_readiness_and_tts(self):
        with mock.patch.object(zivo_chat_tools.audiobooks, "get_book", return_value=None), \
             mock.patch.object(zivo_chat_tools.audiobooks, "start_job_for_book", side_effect=AssertionError("must not queue missing book")):
            res_missing = zivo_chat_tools.execute_actions(
                [{"type": "manage_item", "target": "audiobook", "action": "retry", "id": 9999}],
                sid="s1", is_guest=False,
            )
        self.assertFalse(res_missing[0]["ok"])
        self.assertIn("not found", res_missing[0]["error"])

        ready_book = {"id": 3, "title": "Ready Book", "status": "ready", "job_id": ""}
        with mock.patch.object(zivo_chat_tools.audiobooks, "get_book", return_value=ready_book), \
             mock.patch.object(zivo_chat_tools.audiobooks, "start_job_for_book", side_effect=AssertionError("must not rebuild ready book")):
            res_ready = zivo_chat_tools.execute_actions(
                [{"type": "manage_item", "target": "audiobook", "action": "retry", "id": 3}],
                sid="s1", is_guest=False,
            )
        self.assertTrue(res_ready[0]["ok"])
        self.assertEqual(res_ready[0]["status"], "ready")
        self.assertIn("already ready", res_ready[0]["summary"])

        failed_book = {"id": 4, "title": "Failed Book", "status": "failed", "job_id": ""}
        with mock.patch.object(zivo_chat_tools.audiobooks, "get_book", return_value=failed_book), \
             mock.patch.object(zivo_chat_tools.local_tts, "tts_available", return_value=False):
            res_no_tts = zivo_chat_tools.execute_actions(
                [{"type": "manage_item", "target": "audiobook", "action": "retry", "id": 4}],
                sid="s1", is_guest=False,
            )
        self.assertFalse(res_no_tts[0]["ok"])
        self.assertIn("speech synthesis is unavailable", res_no_tts[0]["error"])

        with mock.patch.object(zivo_chat_tools.audiobooks, "get_book", return_value=failed_book), \
             mock.patch.object(zivo_chat_tools.local_tts, "tts_available", return_value=True), \
             mock.patch.object(zivo_chat_tools.audiobooks, "reset_for_retry", return_value={**failed_book, "status": "queued"}), \
             mock.patch.object(zivo_chat_tools.audiobooks, "start_job_for_book", return_value={"id": "job_retry_1"}) as start_job:
            res_retry = zivo_chat_tools.execute_actions(
                [{"type": "manage_item", "target": "audiobook", "action": "retry", "id": 4}],
                sid="s1", is_guest=False,
            )
        self.assertTrue(res_retry[0]["ok"])
        self.assertEqual(res_retry[0]["job_id"], "job_retry_1")
        start_job.assert_called_once_with(4)

    def test_frontend_focus_sprint_action_opens_current_or_starts_sprint(self):
        html = (Path(__file__).resolve().parent / "web" / "index.html").read_text(encoding="utf-8")
        snippet = html[html.index("ua.overlay === 'focus_sprint'"):html.index("ua.overlay === 'new_chat'")]
        self.assertIn("/api/focus/current", snippet)
        self.assertIn("openFocusOverlay(sess)", snippet)
        self.assertIn("startFocusSprint(25)", snippet)

    def test_tutor_system_prompt_documents_workspace_chat_tools(self):
        import tutor_app
        from pathlib import Path
        sys = tutor_app.SYSTEM
        self.assertIn("at most 8 workspace actions", sys)
        self.assertIn("get_workspace_state", sys)
        self.assertIn("create_study_material", sys)
        self.assertLess(len(sys), 3200)
        ext = (Path(__file__).resolve().parent / "harness" / "extensions" / "zivo-tools.ts").read_text(encoding="utf-8")
        for tool_name in ("create_audiobook", "encode_number", "save_mnemonic", "manage_review", "manage_sources", "manage_profile", "manage_today", "manage_practice", "manage_account"):
            self.assertIn(tool_name, ext)

    def test_guest_is_blocked_from_new_write_actions_and_can_open_new_panels(self):
        actions = [
            {"type": "manage_review", "operation": "answer", "item_id": 1, "selected": 0},
            {"type": "manage_sources", "operation": "add_text", "text": "A long enough source text for testing."},
            {"type": "manage_profile", "operation": "update_profile", "name": "Ada"},
            {"type": "manage_today", "operation": "complete_task", "task_key": "x"},
            {"type": "manage_practice", "operation": "create_exam"},
            {"type": "manage_account", "operation": "backup"},
            {"type": "create_recap", "text": "Study recap notes."},
        ]
        res = zivo_chat_tools.execute_actions(actions, sid="s", is_guest=True)
        self.assertEqual(len(res), len(actions))
        self.assertTrue(all((not r["ok"]) and "Sign in" in r["error"] for r in res))
        ui = zivo_chat_tools.execute_actions([
            {"type": "navigate_ui", "overlay": "writing_panel"},
            {"type": "navigate_ui", "overlay": "speaking_start"},
        ], sid="s", is_guest=True)
        self.assertTrue(all(r["ok"] for r in ui))
        self.assertEqual(ui[0]["ui_action"], {"type": "overlay", "overlay": "writing_panel"})
        self.assertEqual(ui[1]["ui_action"], {"type": "overlay", "overlay": "speaking_start"})

    def test_new_feature_actions_return_honest_cards(self):
        with mock.patch.object(zivo_chat_tools.history_db, "review_quiz_answer", return_value={
                 "correct": True, "correct_text": "Cells", "explanation": "Cells divide."}), \
             mock.patch.object(zivo_chat_tools.history_db, "update_learner_profile", return_value={"name": "Ada", "prefs": {}}), \
             mock.patch.object(zivo_chat_tools.history_db, "set_daily_task_done", return_value={"day": "2026-12-26", "task_key": "warmup", "done": True}), \
             mock.patch.object(zivo_chat_tools.history_db, "write_backup", return_value={"name": "b.tar.gz", "archive_bytes": 123}):
            res = zivo_chat_tools.execute_actions([
                {"type": "manage_review", "operation": "answer", "item_id": 3, "selected": 0, "confidence": "sure"},
                {"type": "manage_profile", "operation": "update_profile", "name": "Ada", "explanation_style": "steps"},
                {"type": "manage_today", "operation": "complete_task", "task_key": "warmup"},
                {"type": "manage_account", "operation": "backup"},
            ], sid="s", is_guest=False)
        self.assertTrue(all(r["ok"] for r in res))
        self.assertIn("Correct", res[0]["summary"])
        self.assertEqual(res[1]["ui_action"]["type"], "profile")
        self.assertEqual(res[2]["page"], "today")
        self.assertIn("123", res[3]["summary"])

        denied = zivo_chat_tools.execute_actions([
            {"type": "manage_account", "operation": "delete_chats"},
            {"type": "manage_account", "operation": "delete_everything", "confirm": "nope"},
        ], sid="s", is_guest=False)
        self.assertTrue(all((not r["ok"]) and "confirm" in r["error"] for r in denied))

    def test_child_env_allows_spool_and_context_without_secrets(self):
        self.assertIn("ZIVO_ACTION_SPOOL", tenant._CHILD_ENV_KEYS)
        self.assertIn("ZIVO_CONTEXT_FILE", tenant._CHILD_ENV_KEYS)
        with mock.patch.dict(os.environ, {
            "ZIVO_ACTION_SPOOL": "/tmp/a.jsonl",
            "ZIVO_CONTEXT_FILE": "/tmp/c.json",
            "DEEPINFRA_API_KEY": "secret-tts",
            "DATABASE_URL": "postgres://secret",
            "SESSION_SECRET": "secret-sess",
        }, clear=False):
            env = tenant.safe_child_env()
        self.assertEqual(env.get("ZIVO_ACTION_SPOOL"), "/tmp/a.jsonl")
        self.assertEqual(env.get("ZIVO_CONTEXT_FILE"), "/tmp/c.json")
        self.assertNotIn("DEEPINFRA_API_KEY", env)
        self.assertNotIn("DATABASE_URL", env)
        self.assertNotIn("SESSION_SECRET", env)


class PiExtensionRoundTripTests(unittest.TestCase):
    def test_zivo_tools_extension_reads_snapshot_and_writes_valid_spool(self):
        with tempfile.TemporaryDirectory() as td:
            ctx_path = os.path.join(td, "ctx.json")
            spool_path = os.path.join(td, "actions.jsonl")
            with open(ctx_path, "w", encoding="utf-8") as fh:
                json.dump({"attached_documents": [{"filename": "Bio.pdf"}], "capabilities": {"tts_available": False}}, fh)
            script = r"""
(async () => {
  const { createJiti } = await import('@earendil-works/pi-coding-agent/node_modules/jiti/lib/jiti.mjs').catch(async () => import('jiti'));
  const jiti = createJiti(import.meta.url);
  const mod = await jiti.import('./extensions/zivo-tools.ts');
  const tools = new Map();
  mod.default({ registerTool: (t) => tools.set(t.name, t) });
  const ws = await tools.get('get_workspace_state').execute('1', {});
  const ab = await tools.get('create_audiobook').execute('2', { format: 'audiobook', document_id: 'latest', mode: 'read' });
  const sm = await tools.get('create_study_material').execute('3', { kind: 'quiz_pack', topic: 'Cells', count: 5, difficulty: 'easy' });
  const mi = await tools.get('manage_study_items').execute('4', { operation: 'plan_add', title: 'Revise Bio', due_date: '2026-12-28' });
  const cw = await tools.get('control_workspace').execute('5', { page: 'audiobooks', rename_chat_title: 'Bio Audio' });
  const us = await tools.get('update_ui_settings').execute('6', { theme: 'dark', reasoning_mode: 'high' });
  console.log(JSON.stringify({ ws: JSON.parse(ws.content[0].text), abDetails: ab.details, smOk: sm.details.ok, miOk: mi.details.ok, cwOk: cw.details.ok, usOk: us.details.ok }));
})().catch((e) => { console.error(e); process.exit(1); });
"""
            env = dict(os.environ, ZIVO_CONTEXT_FILE=ctx_path, ZIVO_ACTION_SPOOL=spool_path)
            proc = subprocess.run(
                ["node", "-e", script],
                cwd=os.path.join(os.path.dirname(os.path.abspath(__file__)), "harness"),
                env=env, capture_output=True, text=True, check=True,
            )
            summary = json.loads(proc.stdout.strip())
            self.assertEqual(summary["ws"]["attached_documents"][0]["filename"], "Bio.pdf")
            self.assertFalse(summary["abDetails"]["ok"])
            self.assertTrue(summary["abDetails"]["queued"])
            actions = zivo_chat_tools.read_action_spool(spool_path)
            self.assertEqual([a["type"] for a in actions], [
                "create_audiobook", "create_quiz_pack", "manage_plan", "rename_chat", "navigate_ui", "set_preference"
            ])

    def test_zivo_tools_extension_exposes_and_spools_new_feature_tools(self):
        with tempfile.TemporaryDirectory() as td:
            ctx_path = os.path.join(td, "ctx.json")
            spool_path = os.path.join(td, "actions.jsonl")
            with open(ctx_path, "w", encoding="utf-8") as fh:
                json.dump({"review_due": [{"id": 4, "kind": "quiz", "prompt": "Q?", "options": ["a", "b", "c", "d"]}], "profile": {"name": "Ada"}}, fh)
            script = r"""
(async () => {
  const { createJiti } = await import('@earendil-works/pi-coding-agent/node_modules/jiti/lib/jiti.mjs').catch(async () => import('jiti'));
  const jiti = createJiti(import.meta.url);
  const mod = await jiti.import('./extensions/zivo-tools.ts');
  const tools = new Map();
  mod.default({ registerTool: (t) => tools.set(t.name, t) });
  const names = [...tools.keys()].sort();
  await tools.get('manage_review').execute('1', { operation: 'answer', item_id: 4, selected: 1, confidence: 'sure' });
  await tools.get('manage_sources').execute('2', { operation: 'add_text', title: 'Bio notes', text: 'Cells divide by mitosis.' });
  await tools.get('manage_profile').execute('3', { operation: 'update_profile', name: 'Ada', explanation_style: 'steps' });
  await tools.get('manage_today').execute('4', { operation: 'complete_task', task_key: 'warmup' });
  await tools.get('manage_practice').execute('5', { operation: 'create_exam', title: 'Bio mock', count: 5 });
  await tools.get('manage_account').execute('6', { operation: 'list_backups' });
  await tools.get('create_study_material').execute('7', { kind: 'recap' });
  await tools.get('control_workspace').execute('8', { overlay: 'writing_panel' });
  console.log(JSON.stringify({ names }));
})().catch((e) => { console.error(e); process.exit(1); });
"""
            env = dict(os.environ, ZIVO_CONTEXT_FILE=ctx_path, ZIVO_ACTION_SPOOL=spool_path)
            proc = subprocess.run(
                ["node", "-e", script],
                cwd=os.path.join(os.path.dirname(os.path.abspath(__file__)), "harness"),
                env=env, capture_output=True, text=True, check=True,
            )
            names = json.loads(proc.stdout.strip())["names"]
            self.assertEqual(names, sorted([
                "get_workspace_state", "create_audiobook", "create_study_material",
                "encode_number", "save_mnemonic",
                "manage_study_items", "manage_review", "manage_sources", "manage_profile",
                "manage_today", "manage_practice", "manage_account", "control_workspace",
                "update_ui_settings",
            ]))
            actions = zivo_chat_tools.read_action_spool(spool_path)
            self.assertEqual([a["type"] for a in actions], [
                "manage_review", "manage_sources", "manage_profile", "manage_today",
                "manage_practice", "manage_account", "create_recap", "navigate_ui",
            ])
            self.assertEqual(actions[0]["selected"], 1)
            self.assertEqual(actions[7]["overlay"], "writing_panel")

    def test_number_memory_tools_encode_and_save_mnemonic(self):
        with tempfile.TemporaryDirectory() as td:
            ctx_path = os.path.join(td, "ctx.json")
            spool_path = os.path.join(td, "actions.jsonl")
            digits = ["O", "A", "B", "C", "D", "E", "S", "H", "G", "N"]
            with open(ctx_path, "w", encoding="utf-8") as fh:
                json.dump({
                    "number_memory": {
                        "digit_letters": {str(i): ch for i, ch in enumerate(digits)},
                        "active_set_id": 7,
                        "pegs": {
                            "48": {"initials": "DG", "character": "david gutta", "action": "Disk jockey"},
                            "01": {"initials": "OA", "character": "Orphan Annie", "action": "playing with doll"},
                        },
                    }
                }, fh)
            script = r"""
(async () => {
  const { createJiti } = await import('@earendil-works/pi-coding-agent/node_modules/jiti/lib/jiti.mjs').catch(async () => import('jiti'));
  const jiti = createJiti(import.meta.url);
  const mod = await jiti.import('./extensions/zivo-tools.ts');
  const tools = new Map();
  mod.default({ registerTool: (t) => tools.set(t.name, t) });
  const enc = await tools.get('encode_number').execute('1', { number: '4801', chunk_size: 4 });
  const sv = await tools.get('save_mnemonic').execute('2', { number: '4801', chunk_size: 4, title: 'Jockey story' });
  console.log(JSON.stringify({ enc: JSON.parse(enc.content[0].text), sv: sv.details }));
})().catch((e) => { console.error(e); process.exit(1); });
"""
            env = dict(os.environ, ZIVO_CONTEXT_FILE=ctx_path, ZIVO_ACTION_SPOOL=spool_path)
            proc = subprocess.run(
                ["node", "-e", script],
                cwd=os.path.join(os.path.dirname(os.path.abspath(__file__)), "harness"),
                env=env, capture_output=True, text=True, check=True,
            )
            out = json.loads(proc.stdout.strip())
            enc = out["enc"]
            self.assertTrue(enc["ok"])
            self.assertEqual(enc["number"], "4801")
            self.assertEqual(enc["chunk_size"], 4)
            self.assertEqual(enc["chunks"][0]["digits"], "4801")
            self.assertEqual([p["slot"] for p in enc["chunks"][0]["pairs"]], ["48", "01"])
            self.assertIn("david gutta", enc["story"])
            self.assertIn("Orphan Annie", enc["story"])
            self.assertTrue(out["sv"]["ok"])
            actions = zivo_chat_tools.read_action_spool(spool_path)
            self.assertEqual(actions[0]["type"], "create_mnemonic")
            self.assertEqual(actions[0]["number"], "4801")
            self.assertEqual(actions[0]["chunk_size"], 4)
            self.assertEqual(actions[0]["title"], "Jockey story")
            self.assertTrue(actions[0]["study"])

    def test_create_mnemonic_action_saves_story_and_seeds_review(self):
        with mock.patch.object(zivo_chat_tools.mnemonic_db, "create_story", return_value={"story": {"id": 5, "number": "4801", "chunk_count": 1, "title": "Jockey story"}}), \
             mock.patch.object(zivo_chat_tools.mnemonic_db, "seed_story_items", return_value={"added": 1, "existing": 0, "total": 1}):
            res = zivo_chat_tools.execute_actions([
                {"type": "create_mnemonic", "number": "4801", "chunk_size": 4, "title": "Jockey story", "study": True},
            ], sid="s1", is_guest=False)
        self.assertTrue(res[0]["ok"])
        self.assertEqual(res[0]["page"], "numbers")
        self.assertEqual(res[0]["story_id"], 5)
        self.assertTrue(res[0]["refresh_review"])
        self.assertIn("1 review card", res[0]["summary"])
        guest = zivo_chat_tools.execute_actions([{"type": "create_mnemonic", "number": "4801"}], sid="s1", is_guest=True)
        self.assertFalse(guest[0]["ok"])
        self.assertIn("Sign in", guest[0]["error"])


if __name__ == "__main__":
    unittest.main()
