#!/usr/bin/env python3
"""Unit tests for universal chat tool calls (zivo_chat_tools.py + zivo-tools.ts)."""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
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
        for secret_key in ("DEEPINFRA_API_KEY", "OPENCODE_API_KEY", "DATABASE_URL", "GOOGLE_CLIENT_SECRET"):
            self.assertNotIn(secret_key, serialized)

    def test_signed_in_snapshot_reads_vocab_entries_and_review_counts(self):
        with mock.patch.object(zivo_chat_tools.history_db, "list_documents", return_value={"documents": [{"document_id": "doc_abcd", "filename": "Cell.pdf", "format": "pdf", "chars": 500}]}), \
             mock.patch.object(zivo_chat_tools.history_db, "list_notes", return_value=[{"id": 3, "title": "Mitosis", "kind": "notes"}]), \
             mock.patch.object(zivo_chat_tools.history_db, "list_diagrams", return_value=[{"id": 4, "title": "Flow", "diagram_type": "flowchart"}]), \
             mock.patch.object(zivo_chat_tools.audiobooks, "list_books", return_value=[{"id": 5, "title": "Book", "status": "ready", "mode": "verbatim", "chapter_count": 2}]), \
             mock.patch.object(zivo_chat_tools.audio_lessons, "list_lessons", return_value=[{"id": 6, "title": "Lesson", "status": "ready"}]), \
             mock.patch.object(zivo_chat_tools.job_runner, "list_jobs", return_value=[{"id": "job-1", "kind": "notes", "status": "queued", "title": "Note job"}]), \
             mock.patch.object(zivo_chat_tools.history_db, "review_summary", return_value={"due_now": 4, "mastered": 9, "familiar": 3, "total_items": 16}), \
             mock.patch.object(zivo_chat_tools.history_db, "list_vocabulary", return_value={"entries": [{"id": 7, "term": "entropy"}], "total": 12, "due_now": 2}), \
             mock.patch.object(zivo_chat_tools.history_db, "list_plan_items", return_value=[{"id": 8, "title": "Read Ch 2", "due_date": "2026-12-27"}]):
            snap = zivo_chat_tools.build_workspace_snapshot([], [], "sess-2", is_guest=False)
        self.assertEqual(snap["sources"][0]["document_id"], "doc_abcd")
        self.assertEqual(snap["vocab"]["count"], 12)
        self.assertEqual(snap["vocab"]["due_now"], 2)
        self.assertEqual(snap["vocab"]["recent"], [{"id": 7, "term": "entropy"}])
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

    def test_audio_tools_fail_honestly_when_tts_unavailable(self):
        with mock.patch.object(zivo_chat_tools.cloud_speech, "tts_available", return_value=False):
            res = zivo_chat_tools.execute_actions([
                {"type": "create_audiobook", "document_id": "latest"},
                {"type": "create_audio_lesson", "document_id": "latest"},
            ], sid="s", is_guest=False)
        self.assertEqual(len(res), 2)
        for r in res:
            self.assertFalse(r["ok"])
            self.assertIn("DEEPINFRA_API_KEY", r["error"])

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
             mock.patch.object(zivo_chat_tools.job_runner, "cancel", return_value={"id": "job_notes_1", "status": "cancelled"}):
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


if __name__ == "__main__":
    unittest.main()
