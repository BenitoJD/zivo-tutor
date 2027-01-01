#!/usr/bin/env python3
"""Tests that raw uploaded/downloaded files are discarded after extraction."""
from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")

import object_store
import upload_service
from eta.workflows import ops_and_ingest


class UploadDiscardTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="zivo-discard-test-")
        self._old_obj = os.environ.get("ZIVO_OBJECT_STORE_DIR")
        os.environ["ZIVO_OBJECT_STORE_DIR"] = self._td.name
        object_store.reset_client_for_tests()

    def tearDown(self):
        if self._old_obj is None:
            os.environ.pop("ZIVO_OBJECT_STORE_DIR", None)
        else:
            os.environ["ZIVO_OBJECT_STORE_DIR"] = self._old_obj
        object_store.reset_client_for_tests()
        self._td.cleanup()

    def test_upload_and_extract_jobs_always_clean_their_staged_object(self):
        sentinel = object()
        with mock.patch.object(ops_and_ingest, "submit_job", return_value=sentinel) as submit:
            self.assertIs(ops_and_ingest.submit_upload_doc_job(
                filename="paper.pdf", mime="application/pdf",
                object_key="upload-tmp/public/abc-paper.pdf", schema_name="public",
            ), sentinel)
            payload = submit.call_args.kwargs["payload"]
            self.assertTrue(payload["cleanup"])
            self.assertEqual(payload["object_key"], "upload-tmp/public/abc-paper.pdf")
            submit.reset_mock()
            self.assertIs(ops_and_ingest.submit_file_extract_job(
                filename="paper.pdf", mime="application/pdf",
                object_key="ingest-tmp/public/abc-paper.pdf", schema_name="public",
            ), sentinel)
            payload = submit.call_args.kwargs["payload"]
            self.assertTrue(payload["cleanup"])
            self.assertEqual(payload["object_key"], "ingest-tmp/public/abc-paper.pdf")

    def test_finish_upload_object_deletes_raw_bytes_after_extraction(self):
        key = "upload-tmp/public/paper.pdf"
        object_store.put_bytes(key, b"%PDF-1.4 raw upload bytes", content_type="application/pdf")
        self.assertTrue(object_store.exists(key))
        with mock.patch.object(upload_service, "finish_upload_record", return_value=(200, {"ok": True})) as finish:
            status, body = upload_service.finish_upload_object(key, "paper.pdf", "application/pdf")
        self.assertEqual((status, body), (200, {"ok": True}))
        finish.assert_called_once()
        self.assertFalse(object_store.exists(key))

    def test_upload_extraction_stores_text_only_and_deletes_raw_pdf(self):
        key = "upload-tmp/public/study.pdf"
        raw = b"%PDF-1.4 secret raw bytes"
        object_store.put_bytes(key, raw, content_type="application/pdf")
        extracted = {"ok": True, "text": "Clean extracted study text.", "meta": {"format": "pdf", "pages": 1}, "truncated": False}
        captured = {}

        def fake_save(filename, fmt, text, **kwargs):
            captured.update({"filename": filename, "fmt": fmt, "text": text, "kwargs": kwargs})
            return {"document": {"id": "doc-1", "collection_id": None}}

        rec = {"id": "att-1", "filename": "study.pdf", "chars": 26, "truncated": False, "format": "pdf"}
        with mock.patch.object(upload_service.history_db, "find_document_by_sha256", return_value=None), \
             mock.patch.object(upload_service.file_ingest, "extract_text", return_value=extracted), \
             mock.patch.object(upload_service.history_db, "save_document", side_effect=fake_save), \
             mock.patch.object(upload_service, "_store_attachment", return_value=rec):
            status, body = upload_service.finish_upload_object(key, "study.pdf", "application/pdf")
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(captured["text"], "Clean extracted study text.")
        self.assertEqual(captured["fmt"], "pdf")
        self.assertNotIn(raw, repr(captured).encode("utf-8"))
        self.assertNotIn("secret raw bytes", repr(captured))
        self.assertFalse(object_store.exists(key))

    def test_upload_worker_deletes_staged_object_after_success_and_terminal_failure(self):
        key = "upload-tmp/public/worker-success.pdf"
        object_store.put_bytes(key, b"%PDF-1.4 success", content_type="application/pdf")
        with mock.patch.object(upload_service, "finish_upload_object", return_value=(200, {"ok": True})):
            res = ops_and_ingest.handle_upload_doc_cpu({
                "object_key": key, "filename": "worker-success.pdf",
                "mime": "application/pdf", "cleanup": False,
            })
        self.assertTrue(res["ok"])
        self.assertFalse(object_store.exists(key))

        fail_key = "upload-tmp/public/worker-fail.pdf"
        object_store.put_bytes(fail_key, b"%PDF-1.4 fail", content_type="application/pdf")
        with mock.patch.object(upload_service, "finish_upload_object", side_effect=RuntimeError("extract failed")), \
             mock.patch.object(ops_and_ingest, "is_terminal_attempt", return_value=True):
            with self.assertRaises(RuntimeError):
                ops_and_ingest.handle_upload_doc_cpu({
                    "object_key": fail_key, "filename": "worker-fail.pdf",
                    "mime": "application/pdf", "cleanup": False,
                })
        self.assertFalse(object_store.exists(fail_key))

    def test_file_extract_worker_discards_object_even_when_legacy_payload_says_keep(self):
        key = "ingest-tmp/public/extract.pdf"
        object_store.put_bytes(key, b"%PDF-1.4 extract", content_type="application/pdf")
        with mock.patch("file_ingest.extract_text", return_value={"ok": True, "text": "Extracted text"}):
            res = ops_and_ingest.handle_file_extract_cpu({
                "object_key": key, "filename": "extract.pdf",
                "mime": "application/pdf", "cleanup": False,
            })
        self.assertTrue(res["ok"])
        self.assertFalse(object_store.exists(key))

    def test_temp_object_sweep_deletes_only_stale_temp_prefixes(self):
        now = time.time()
        old = now - 7200.0
        fresh = now - 60.0
        keys = {
            "old_upload": ("upload-tmp/public/old.pdf", old),
            "new_upload": ("upload-tmp/public/new.pdf", fresh),
            "old_audio": ("audio-uploads/public/old.m4a", old),
            "old_ingest": ("ingest-tmp/public/old.bin", old),
            "file_share": ("file-share/abc/files/keep.bin", old),
            "audiobook": ("audiobooks/public/1/book.mp3", old),
        }
        root = object_store.local_root()
        for key, (rel, mtime) in keys.items():
            object_store.put_bytes(rel, b"bytes")
            target = root / rel
            os.utime(target, (mtime, mtime))
        res = upload_service.cleanup_temp_objects(max_age_sec=3600.0, now=now)
        self.assertTrue(res["ok"])
        self.assertEqual(res["deleted"], 3)
        self.assertEqual(res["prefixes"], {"upload-tmp": 1, "audio-uploads": 1, "ingest-tmp": 1})
        self.assertFalse(object_store.exists(keys["old_upload"][0]))
        self.assertFalse(object_store.exists(keys["old_audio"][0]))
        self.assertFalse(object_store.exists(keys["old_ingest"][0]))
        self.assertTrue(object_store.exists(keys["new_upload"][0]))
        self.assertTrue(object_store.exists(keys["file_share"][0]))
        self.assertTrue(object_store.exists(keys["audiobook"][0]))

    def test_local_temp_file_sweep_removes_old_upload_artifacts_only(self):
        with tempfile.TemporaryDirectory(prefix="zivo-local-temp-test-") as td:
            now = time.time()
            old = now - 7200.0
            fresh = now - 60.0
            old_file = Path(td) / "zivo-upload-t12345678-abc.bin"
            fresh_file = Path(td) / "zivo-upload-t12345678-new.bin"
            old_dir = Path(td) / "zivo_ingest_pdf_t12345678_abc"
            keep_file = Path(td) / "zivo-keep.pdf"
            old_file.write_bytes(b"old")
            fresh_file.write_bytes(b"fresh")
            old_dir.mkdir()
            (old_dir / "input.pdf").write_bytes(b"pdf")
            keep_file.write_bytes(b"keep")
            os.utime(old_file, (old, old))
            os.utime(fresh_file, (fresh, fresh))
            os.utime(old_dir, (old, old))
            os.utime(keep_file, (old, old))
            with mock.patch("tempfile.gettempdir", return_value=td), \
                 mock.patch("audio_ingest.upload_dir", return_value=td):
                removed = upload_service.cleanup_local_upload_temp_files(max_age_sec=3600.0, now=now)
            self.assertEqual(removed, 2)
            self.assertFalse(old_file.exists())
            self.assertFalse(old_dir.exists())
            self.assertTrue(fresh_file.exists())
            self.assertTrue(keep_file.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
