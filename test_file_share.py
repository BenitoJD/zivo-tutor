#!/usr/bin/env python3
"""Tests for anonymous temporary file sharing (2-hour links, 1 GB total cap)."""
from __future__ import annotations

import io
import os
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import feature_file_share
import file_share
import file_share_surface
import object_store
from eta.workflows import file_share_upload


class _FakeS3Client:
    def __init__(self):
        self.objects = {}
        self.buckets = set()

    def put_object(self, Bucket, Key, Body, ContentType=""):
        self.objects[(Bucket, Key)] = bytes(Body)
        self.buckets.add(Bucket)

    def get_object(self, Bucket, Key):
        if (Bucket, Key) not in self.objects:
            err = RuntimeError("NoSuchKey")
            err.response = {"Error": {"Code": "NoSuchKey"}}
            raise err
        return {"Body": io.BytesIO(self.objects[(Bucket, Key)])}

    def head_object(self, Bucket, Key):
        if (Bucket, Key) not in self.objects:
            err = RuntimeError("404")
            err.response = {"Error": {"Code": "404"}}
            raise err
        return {}

    def delete_object(self, Bucket, Key):
        self.objects.pop((Bucket, Key), None)

    def upload_file(self, Filename, Bucket, Key, ExtraArgs=None):
        self.objects[(Bucket, Key)] = Path(Filename).read_bytes()
        self.buckets.add(Bucket)

    def download_file(self, Bucket, Key, Filename):
        Path(Filename).write_bytes(self.objects[(Bucket, Key)])

    def copy_object(self, Bucket, Key, CopySource, ContentType=None, MetadataDirective=None):
        src = CopySource.get("Key") if isinstance(CopySource, dict) else str(CopySource)
        if (Bucket, src) not in self.objects:
            err = RuntimeError("NoSuchKey")
            err.response = {"Error": {"Code": "NoSuchKey"}}
            raise err
        self.objects[(Bucket, Key)] = self.objects[(Bucket, src)]

    def list_objects_v2(self, Bucket, Prefix="", MaxKeys=1000, ContinuationToken=None):
        keys = sorted(k for (b, k) in self.objects if b == Bucket and k.startswith(Prefix))
        return {"Contents": [{"Key": k} for k in keys[:MaxKeys]], "IsTruncated": False}


class _FakeHandler:
    def __init__(self, path="/", headers=None, body=b"", client_address=("198.51.100.10", 50000)):
        self.path = path
        self.headers = dict(headers or {})
        if body and "Content-Length" not in self.headers:
            self.headers["Content-Length"] = str(len(body))
        self.rfile = io.BytesIO(body)
        self.client_address = client_address
        self.close_connection = False
        self.sent = None
        self.web = None
        self.wfile = io.BytesIO()
        self.status = None
        self.out_headers = {}
        self.ended = False

    def _send(self, code, body, ctype="application/json", extra_headers=None):
        self.sent = {
            "code": code,
            "body": body,
            "ctype": ctype,
            "headers": dict(extra_headers or {}),
        }

    def _send_web_bytes(self, raw, ctype, cache="no-cache", extra_headers=None, frame_options="DENY"):
        self.web = {
            "raw": bytes(raw),
            "ctype": ctype,
            "cache": cache,
            "headers": dict(extra_headers or {}),
            "frame_options": frame_options,
        }

    def send_response(self, code):
        self.status = code

    def send_header(self, key, value):
        self.out_headers[str(key)] = str(value)

    def end_headers(self):
        self.ended = True


class FileShareTests(unittest.TestCase):
    def setUp(self):
        self._old_env = {
            k: os.environ.get(k)
            for k in ("ZIVO_S3_BUCKET", "ZIVO_FILE_SHARE_BUCKET", "ZIVO_OBJECT_STORE_DIR")
        }
        os.environ.pop("ZIVO_S3_BUCKET", None)
        os.environ.pop("ZIVO_FILE_SHARE_BUCKET", None)
        self._tmp = tempfile.TemporaryDirectory()
        os.environ["ZIVO_OBJECT_STORE_DIR"] = self._tmp.name
        object_store.reset_client_for_tests()
        file_share.reset_rate_limits()
        file_share.stop_cleanup_thread()

    def tearDown(self):
        file_share.reset_rate_limits()
        file_share.stop_cleanup_thread()
        object_store.reset_client_for_tests()
        for k, v in self._old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    def _create(self, handler_cls=_FakeHandler):
        h = handler_cls("/api/public/file-share")
        data = feature_file_share.handle_public_post(h, "/api/public/file-share", {})
        self.assertTrue(data)
        self.assertEqual(h.sent["code"], 200)
        self.assertTrue(h.sent["body"]["ok"])
        return h.sent["body"]["share"]

    def _upload_handler(self, token, filename, mime, body, *, headers=None):
        merged = {"Content-Length": str(len(body))}
        if headers:
            merged.update(headers)
        h = _FakeHandler(
            f"/api/public/file-share/{token}/files?filename={filename}&mime={mime}",
            headers=merged,
            body=body,
        )
        handled = feature_file_share.handle_pre_auth_post(h, h.path.split("?", 1)[0])
        self.assertTrue(handled)
        return h

    def _queue_and_commit(self, token, filename, mime, body, *, headers=None):
        """Web stages + queues; the ETA IO handler commits the file."""
        captured = {}
        job_id = str(uuid.uuid4())

        def fake_submit(**kwargs):
            captured.update(kwargs)
            return SimpleNamespace(id=job_id)

        h = _FakeHandler(
            f"/api/public/file-share/{token}/files?filename={filename}&mime={mime}",
            headers=dict({"Content-Length": str(len(body))}, **(headers or {})),
            body=body,
        )
        with mock.patch.object(feature_file_share, "_submit_upload_job", side_effect=fake_submit):
            self.assertTrue(feature_file_share.handle_pre_auth_post(h, h.path.split("?", 1)[0]))
        if h.sent["code"] != 202:
            return h, None, None, None, None
        body_json = h.sent["body"]
        self.assertTrue(body_json["queued"])
        self.assertEqual(body_json["status"], "queued")
        self.assertEqual(body_json["job_id"], job_id)
        upload_id = body_json["upload_id"]
        self.assertEqual(body_json["file_id"], upload_id)
        self.assertEqual(captured["share_hash"], file_share.token_hash(token))
        self.assertEqual(captured["upload_id"], upload_id)
        self.assertEqual(captured["size"], len(body))
        self.assertNotIn(token, json_text(captured))
        payload = {
            "share_hash": captured["share_hash"],
            "upload_id": upload_id,
            "filename": captured["filename"],
            "mime": captured["mime"],
            "size": captured["size"],
        }
        with mock.patch.object(file_share_upload, "is_terminal_attempt", return_value=True):
            result = file_share_upload.handle_file_share_upload_io(payload)
        self.assertFalse(object_store.exists(file_share.staging_key(payload["share_hash"], upload_id)))
        job = SimpleNamespace(
            id=job_id,
            name="zivo.file_share.upload",
            status=SimpleNamespace(value="succeeded"),
            payload=payload,
            result=result,
            error=None,
            progress=100,
            stage="done",
        )
        return h, captured, result, job, upload_id

    def test_upload_queues_eta_job_then_worker_commits_and_downloads(self):
        share = self._create()
        token = share["token"]
        self.assertTrue(file_share.validate_token_format(token))
        self.assertEqual(share["ttl_seconds"], 2 * 60 * 60)
        self.assertEqual(share["max_total_bytes"], 1024 * 1024 * 1024)
        self.assertEqual(share["url"], "/file-share/" + token)
        self.assertEqual(share["files"], [])

        h1, captured1, result1, job1, fid1 = self._queue_and_commit(
            token, "notes.txt", "text/plain", b"hello file share")
        self.assertEqual(h1.sent["code"], 202)
        self.assertEqual(captured1["filename"], "notes.txt")
        self.assertEqual(captured1["mime"], "text/plain")
        self.assertEqual(result1["file"]["name"], "notes.txt")
        self.assertEqual(result1["file"]["size"], 16)
        self.assertEqual(result1["file"]["mime"], "text/plain")
        self.assertEqual(result1["used_bytes"], 16)
        self.assertNotIn("download_url", result1["file"])
        self.assertEqual(len(fid1), 32)

        # Public upload status route returns the ETA worker result.
        with mock.patch("eta.submit.get_job", return_value=job1):
            hst = _FakeHandler(f"/api/public/file-share/{token}/uploads/{job1.id}")
            self.assertTrue(feature_file_share.handle_pre_auth_get(
                hst, f"/api/public/file-share/{token}/uploads/{job1.id}"))
        self.assertEqual(hst.sent["code"], 200)
        self.assertTrue(hst.sent["body"]["ok"])
        self.assertEqual(hst.sent["body"]["status"], "succeeded")
        self.assertEqual(hst.sent["body"]["file"]["name"], "notes.txt")
        self.assertEqual(hst.sent["body"]["file"]["download_url"],
                         f"/file-share/{token}/download/{fid1}")

        h2, captured2, result2, _, _ = self._queue_and_commit(
            token, "empty.bin", "application/octet-stream", b"")
        self.assertEqual(h2.sent["code"], 202)
        self.assertEqual(result2["file"]["size"], 0)
        self.assertEqual(result2["used_bytes"], 16)

        hs = _FakeHandler(f"/api/public/file-share/{token}")
        self.assertTrue(feature_file_share.handle_pre_auth_get(hs, f"/api/public/file-share/{token}"))
        self.assertEqual(hs.sent["code"], 200)
        status = hs.sent["body"]["share"]
        self.assertEqual(status["used_bytes"], 16)
        self.assertEqual(status["remaining_bytes"], 1024 * 1024 * 1024 - 16)
        self.assertEqual([f["name"] for f in status["files"]], ["notes.txt", "empty.bin"])
        self.assertEqual(status["files"][0]["download_url"], f"/file-share/{token}/download/{fid1}")

        hd = _FakeHandler(f"/file-share/{token}/download/{fid1}")
        self.assertTrue(feature_file_share.handle_pre_auth_get(
            hd, f"/file-share/{token}/download/{fid1}"))
        self.assertEqual(hd.status, 200)
        self.assertEqual(hd.wfile.getvalue(), b"hello file share")
        self.assertEqual(hd.out_headers["Content-Length"], "16")
        self.assertEqual(hd.out_headers["Content-Type"], "text/plain")
        self.assertIn("notes.txt", hd.out_headers["Content-Disposition"])
        self.assertEqual(hd.out_headers["Cache-Control"], "no-store")
        self.assertEqual(hd.out_headers["X-Robots-Tag"], file_share_surface.X_ROBOTS_TAG)

    def test_upload_status_route_states_and_share_ownership(self):
        share_a = self._create()
        share_b = self._create()
        token = share_a["token"]
        job_id = str(uuid.uuid4())
        payload = {
            "share_hash": file_share.token_hash(token),
            "upload_id": "1" * 32,
            "filename": "a.txt",
            "mime": "text/plain",
            "size": 3,
        }
        queued = SimpleNamespace(
            id=job_id, name="zivo.file_share.upload",
            status=SimpleNamespace(value="running"), payload=payload,
            result=None, error=None, progress=40, stage="copying",
        )
        with mock.patch("eta.submit.get_job", return_value=queued):
            hq = _FakeHandler(f"/api/public/file-share/{token}/uploads/{job_id}")
            self.assertTrue(feature_file_share.handle_pre_auth_get(
                hq, f"/api/public/file-share/{token}/uploads/{job_id}"))
        self.assertEqual(hq.sent["code"], 202)
        self.assertEqual(hq.sent["body"]["status"], "running")
        self.assertEqual(hq.sent["body"]["progress"], 40)

        failed = SimpleNamespace(
            id=job_id, name="zivo.file_share.upload",
            status=SimpleNamespace(value="failed"), payload=payload,
            result=None, error="This share link has expired and its files were deleted.",
            progress=0, stage="",
        )
        with mock.patch("eta.submit.get_job", return_value=failed):
            hf = _FakeHandler(f"/api/public/file-share/{token}/uploads/{job_id}")
            self.assertTrue(feature_file_share.handle_pre_auth_get(
                hf, f"/api/public/file-share/{token}/uploads/{job_id}"))
        self.assertEqual(hf.sent["code"], 200)
        self.assertFalse(hf.sent["body"]["ok"])
        self.assertEqual(hf.sent["body"]["error_code"], "expired")

        # Another share token cannot read this job.
        with mock.patch("eta.submit.get_job", return_value=queued):
            hx = _FakeHandler(f"/api/public/file-share/{share_b['token']}/uploads/{job_id}")
            self.assertTrue(feature_file_share.handle_pre_auth_get(
                hx, f"/api/public/file-share/{share_b['token']}/uploads/{job_id}"))
        self.assertEqual(hx.sent["code"], 404)

        # Submit failure cleans up the staged object and returns 503.
        staged_before = object_store.list_keys("file-share/")
        with mock.patch.object(feature_file_share, "_submit_upload_job", side_effect=RuntimeError("eta down")):
            h_down = self._upload_handler(token, "y.txt", "text/plain", b"xyz")
        self.assertEqual(h_down.sent["code"], 503)
        self.assertEqual(len(object_store.list_keys("file-share/")), len(staged_before))

    def test_upload_rejects_unsafe_and_invalid_requests(self):
        share = self._create()
        token = share["token"]
        # Invalid token format.
        h_bad = _FakeHandler(f"/api/public/file-share/bad/files?filename=x.txt", body=b"abc")
        self.assertTrue(feature_file_share.handle_pre_auth_post(h_bad, "/api/public/file-share/bad/files"))
        self.assertEqual(h_bad.sent["code"], 404)
        # Filename is reduced to a safe basename and control characters removed.
        h, captured, result, _, _ = self._queue_and_commit(
            token, "..%2F..%2F..%2Fetc%2Fpasswd%0A.txt", "text/plain", b"ok")
        self.assertEqual(h.sent["code"], 202)
        self.assertEqual(result["file"]["name"], "passwd.txt")
        # Missing Content-Length.
        h_nolen = _FakeHandler(f"/api/public/file-share/{token}/files?filename=x.txt")
        self.assertTrue(feature_file_share.handle_pre_auth_post(
            h_nolen, f"/api/public/file-share/{token}/files"))
        self.assertEqual(h_nolen.sent["code"], 400)
        # Interrupted body.
        h_short = _FakeHandler(
            f"/api/public/file-share/{token}/files?filename=cut.txt",
            headers={"Content-Length": "10"},
            body=b"abc",
        )
        self.assertTrue(feature_file_share.handle_pre_auth_post(
            h_short, f"/api/public/file-share/{token}/files"))
        self.assertEqual(h_short.sent["code"], 400)
        # MIME is normalised.
        h_mime, _, result_mime, _, _ = self._queue_and_commit(
            token, "page.html", "text/html; charset=utf-8", b"<b>x</b>")
        self.assertEqual(h_mime.sent["code"], 202)
        self.assertEqual(result_mime["file"]["mime"], "text/html")
        h_bad_mime, _, result_bad_mime, _, _ = self._queue_and_commit(
            token, "weird.dat", "bad mime", b"z")
        self.assertEqual(h_bad_mime.sent["code"], 202)
        self.assertEqual(result_bad_mime["file"]["mime"], "application/octet-stream")

    def test_submit_job_payload_is_sanitized_and_public_schema(self):
        share = self._create()
        th = file_share.token_hash(share["token"])
        job = SimpleNamespace(id=str(uuid.uuid4()))
        with mock.patch.object(file_share_upload, "submit_job", return_value=job) as submit:
            out = file_share_upload.submit_file_share_upload_job(
                share_hash=th,
                upload_id="5" * 32,
                filename="../../etc/passwd\n.txt",
                mime="text/plain; charset=utf-8",
                size=12,
            )
        self.assertEqual(out.id, job.id)
        kwargs = submit.call_args.kwargs
        self.assertEqual(kwargs["name"], "zivo.file_share.upload")
        self.assertEqual(kwargs["schema_name"], "public")
        self.assertEqual(kwargs["workload"].value, "io")
        self.assertEqual(kwargs["max_attempts"], 2)
        self.assertEqual(kwargs["payload"], {
            "share_hash": th,
            "upload_id": "5" * 32,
            "filename": "passwd.txt",
            "mime": "text/plain",
            "size": 12,
        })
        self.assertIn("file-share:%s:%s" % (th, "5" * 32), kwargs["dedupe_key"])
        with self.assertRaises(ValueError):
            file_share_upload.submit_file_share_upload_job(
                share_hash="not-a-hash", upload_id="5" * 32,
                filename="x", mime="", size=1,
            )

    def test_total_size_cap_enforced_before_reading_and_on_worker(self):
        share = self._create()
        token = share["token"]
        with mock.patch.object(file_share, "MAX_TOTAL_BYTES", 10):
            first, _, result1, _, _ = self._queue_and_commit(
                token, "a.bin", "application/octet-stream", b"123456")
            self.assertEqual(first.sent["code"], 202)
            self.assertEqual(result1["remaining_bytes"], 4)

            h = _FakeHandler(
                f"/api/public/file-share/{token}/files?filename=b.bin&mime=application%2Foctet-stream",
                body=b"12345",
            )
            with mock.patch.object(feature_file_share, "_submit_upload_job") as submit:
                handled = feature_file_share.handle_pre_auth_post(h, h.path.split("?", 1)[0])
            self.assertTrue(handled)
            self.assertEqual(h.sent["code"], 413)
            self.assertEqual(h.sent["body"]["error_code"], "too_large")
            self.assertEqual(h.sent["body"]["remaining_bytes"], 4)
            self.assertTrue(h.close_connection)
            self.assertEqual(h.rfile.tell(), 0)
            submit.assert_not_called()
            # Existing file still intact and cap holds.
            share_now = file_share.get_share(token)
            self.assertEqual(share_now["used_bytes"], 6)
            self.assertEqual(len(share_now["files"]), 1)

            # Worker re-validates capacity before committing a staged object.
            th = file_share.token_hash(token)
            uid = "2" * 32
            staged = Path(self._tmp.name) / "race.bin"
            staged.write_bytes(b"12345")
            file_share.stage_upload_file(th, uid, staged, "application/octet-stream")
            with self.assertRaises(file_share.ShareTooLarge):
                file_share.commit_staged_upload(th, uid, "b.bin", "application/octet-stream", 5)
            self.assertFalse(object_store.exists(file_share._file_key(th, uid)))
            self.assertFalse(object_store.exists(file_share._meta_key(th, uid)))
        # Direct over-1GB rejection.
        with self.assertRaises(file_share.ShareTooLarge):
            file_share.validate_upload(token, 1024 * 1024 * 1024 + 1)

    def test_two_hour_expiry_deletes_files_lazily(self):
        share = file_share.create_share(now=1000.0)
        token = share["token"]
        th = file_share.token_hash(token)
        src = Path(self._tmp.name) / "staged.bin"
        src.write_bytes(b"temporary bytes")
        file_share.store_upload(token, "temp.txt", "text/plain", src, 15, now=1000.0)
        prefix = file_share._share_prefix(th)
        self.assertTrue(object_store.list_keys(prefix))

        with mock.patch.object(file_share, "_now", return_value=1000.0 + 7201.0):
            # Download access reports expired and removes every stored object.
            meta = file_share.get_share(token, now=1000.0)["files"][0]
            hd = _FakeHandler(f"/file-share/{token}/download/{meta['id']}")
            self.assertTrue(feature_file_share.handle_pre_auth_get(
                hd, f"/file-share/{token}/download/{meta['id']}"))
            self.assertEqual(hd.sent["code"], 410)
            self.assertEqual(hd.sent["body"]["error_code"], "expired")
            self.assertEqual(object_store.list_keys(prefix), [])

            # Expired share pages return 410 and clean up too.
            share2 = file_share.create_share(now=1000.0)
            token2 = share2["token"]
            src2 = Path(self._tmp.name) / "staged2.bin"
            src2.write_bytes(b"more bytes")
            file_share.store_upload(token2, "two.txt", "text/plain", src2, 10, now=1000.0)
            hp = _FakeHandler(f"/file-share/{token2}")
            self.assertTrue(feature_file_share.handle_pre_auth_get(hp, f"/file-share/{token2}"))
            self.assertEqual(hp.sent["code"], 410)
            html_body = hp.sent["body"]
            text = html_body.decode("utf-8") if isinstance(html_body, bytes) else str(html_body)
            self.assertIn("Link expired", text)
            self.assertIn("deleted automatically", text)
            self.assertEqual(object_store.list_keys(file_share._share_prefix(
                file_share.token_hash(token2))), [])

    def test_cleanup_expired_sweeps_only_expired_and_orphaned(self):
        src = Path(self._tmp.name) / "staged.bin"
        src.write_bytes(b"active")
        a = file_share.create_share(now=1000.0)
        file_share.store_upload(a["token"], "old.txt", "text/plain", src, 6, now=1000.0)
        b = file_share.create_share(now=5000.0)
        file_share.store_upload(b["token"], "new.txt", "text/plain", src, 6, now=5000.0)
        # Staged upload for an expired share is cleaned with the share prefix.
        th_a = file_share.token_hash(a["token"])
        object_store.put_bytes(file_share.staging_key(th_a, "3" * 32), b"staged")
        orphan_th = "a" * 64
        object_store.put_bytes(f"file-share/{orphan_th}/share.json", b"not-json")
        object_store.put_bytes(f"file-share/{orphan_th}/files/orphan.bin", b"x")

        result = file_share.cleanup_expired(now=1000.0 + 7201.0)
        self.assertEqual(result["shares"], 2)
        self.assertGreaterEqual(result["keys"], 5)
        self.assertEqual(object_store.list_keys(file_share._share_prefix(th_a)), [])
        self.assertEqual(object_store.list_keys(f"file-share/{orphan_th}/"), [])
        kept = file_share.get_share(b["token"], now=5000.0 + 100.0)
        self.assertEqual(kept["files"][0]["name"], "new.txt")

    def test_public_pages_headers_escaping_and_links(self):
        # /file-share redirects to the canonical landing at /file-share/.
        h_root = _FakeHandler("/file-share")
        self.assertTrue(feature_file_share.handle_pre_auth_get(h_root, "/file-share"))
        self.assertEqual(h_root.status, 302)
        self.assertEqual(h_root.out_headers["Location"], "/file-share/")

        # The public landing is indexable: no noindex header or CSP lockout.
        h_land = _FakeHandler("/file-share/")
        self.assertTrue(feature_file_share.handle_pre_auth_get(h_land, "/file-share/"))
        self.assertEqual(h_land.web["ctype"], "text/html; charset=utf-8")
        land = h_land.web["raw"].decode("utf-8")
        self.assertIn('<link rel="canonical"', land)
        self.assertIn("<title>Zivo File share | Send files with a link that expires</title>", land)
        self.assertIn("1 GB", land)
        self.assertIn("2 hours", land)
        self.assertIn("/file-share/app/", land)
        self.assertNotIn('content="noindex', land)
        self.assertNotIn("X-Robots-Tag", h_land.web["headers"])
        self.assertNotIn("Content-Security-Policy", h_land.web["headers"])

        # The standalone uploader app shell carries the upload widget and privacy headers.
        h_app = _FakeHandler("/file-share/app/")
        self.assertTrue(feature_file_share.handle_pre_auth_get(h_app, "/file-share/app/"))
        self.assertEqual(h_app.web["ctype"], "text/html; charset=utf-8")
        up = h_app.web["raw"].decode("utf-8")
        self.assertIn('data-zivo-file-share="upload"', up)
        self.assertIn('data-max-total-bytes="1073741824"', up)
        self.assertIn("/features/file_share.js", up)
        self.assertIn("/features/file_share.css", up)
        self.assertIn("noindex, nofollow, noarchive", h_app.web["headers"]["X-Robots-Tag"])
        self.assertIn("script-src 'self'", h_app.web["headers"]["Content-Security-Policy"])
        self.assertIn("frame-ancestors 'none'", h_app.web["headers"]["Content-Security-Policy"])

        # /file-share/app without a slash redirects to the canonical app shell.
        h_app_noslash = _FakeHandler("/file-share/app")
        self.assertTrue(feature_file_share.handle_pre_auth_get(h_app_noslash, "/file-share/app"))
        self.assertEqual(h_app_noslash.status, 302)
        self.assertEqual(h_app_noslash.out_headers["Location"], "/file-share/app/")

        # Static product assets resolve, and traversal is rejected.
        for asset_path, (_, ctype) in file_share_surface.FILE_SHARE_ASSETS.items():
            ha = _FakeHandler(asset_path)
            self.assertTrue(feature_file_share.handle_pre_auth_get(ha, asset_path))
            self.assertIsNotNone(ha.web, asset_path)
            self.assertEqual(ha.web["ctype"], ctype, asset_path)
            self.assertTrue(ha.web["raw"], asset_path)
        h_trav = _FakeHandler("/file-share/assets/../app.html")
        self.assertTrue(feature_file_share.handle_pre_auth_get(h_trav, "/file-share/assets/../app.html"))
        self.assertEqual(h_trav.sent["code"], 404)

        share = self._create()
        token = share["token"]
        evil_name = '<img src=x onerror="alert(1)">.html'
        hu, _, result, _, fid = self._queue_and_commit(
            token, "%3Cimg%20src%3Dx%20onerror%3D%22alert%281%29%22%3E.html",
            "text/html", b"<h1>hi</h1>")
        self.assertEqual(hu.sent["code"], 202)
        self.assertEqual(result["file"]["name"], evil_name)
        hp = _FakeHandler(f"/file-share/{token}")
        self.assertTrue(feature_file_share.handle_pre_auth_get(hp, f"/file-share/{token}"))
        self.assertEqual(hp.web["headers"]["Content-Security-Policy"], file_share_surface.PUBLIC_PAGE_CSP)
        page = hp.web["raw"].decode("utf-8")
        self.assertIn("&lt;img src=x onerror=&quot;alert(1)&quot;&gt;.html", page)
        self.assertNotIn(evil_name, page)
        self.assertIn(f"/file-share/{token}/download/{fid}", page)
        self.assertIn(f'data-expires-at="{share["expires_at_ms"]}"', page)

        # Missing and malformed tokens render flat HTML error pages.
        h404 = _FakeHandler("/file-share/nope")
        self.assertTrue(feature_file_share.handle_pre_auth_get(h404, "/file-share/nope"))
        self.assertEqual(h404.sent["code"], 404)
        text404 = (h404.sent["body"].decode("utf-8") if isinstance(h404.sent["body"], bytes)
                   else str(h404.sent["body"]))
        self.assertIn("Link not found", text404)
        self.assertIn("frame-ancestors 'none'", h404.sent["headers"]["Content-Security-Policy"])

    def test_rate_limits_and_bucket_configuration(self):
        # Create route rate limit returns 429 with Retry-After.
        with mock.patch.dict(file_share.RATE_RULES, {"create": (1, 3600.0)}):
            first = _FakeHandler("/api/public/file-share", client_address=("203.0.113.9", 1))
            self.assertTrue(feature_file_share.handle_public_post(first, "/api/public/file-share", {}))
            self.assertEqual(first.sent["code"], 200)
            second = _FakeHandler("/api/public/file-share", client_address=("203.0.113.9", 1))
            self.assertTrue(feature_file_share.handle_public_post(second, "/api/public/file-share", {}))
            self.assertEqual(second.sent["code"], 429)
            self.assertGreaterEqual(int(second.sent["headers"]["Retry-After"]), 1)
            other = _FakeHandler("/api/public/file-share", client_address=("203.0.113.10", 1))
            self.assertTrue(feature_file_share.handle_public_post(other, "/api/public/file-share", {}))
            self.assertEqual(other.sent["code"], 200)

        # Production S3 config stages and commits objects in the tools bucket.
        fake = _FakeS3Client()
        os.environ["ZIVO_S3_BUCKET"] = "zivo-app"
        os.environ["ZIVO_FILE_SHARE_BUCKET"] = "tools"
        object_store.reset_client_for_tests(fake)
        self.assertEqual(file_share.storage_bucket(), "tools")
        share = file_share.create_share()
        th = file_share.token_hash(share["token"])
        upload_id = "4" * 32
        src = Path(self._tmp.name) / "bucket-input.bin"
        src.write_bytes(b"bucket payload")
        file_share.stage_upload_file(th, upload_id, src, "text/plain")
        self.assertIn(("tools", file_share.staging_key(th, upload_id)), fake.objects)
        result = file_share.commit_staged_upload(th, upload_id, "bucket.txt", "text/plain", 14)
        self.assertEqual(result["file"]["name"], "bucket.txt")
        tool_keys = [k for (b, k) in fake.objects if b == "tools"]
        self.assertTrue(tool_keys)
        self.assertTrue(all(k.startswith("file-share/") for k in tool_keys))
        self.assertFalse(any(b == "zivo-app" for (b, _k) in fake.objects))
        self.assertNotIn(("tools", file_share.staging_key(th, upload_id)), fake.objects)
        created_share = file_share.get_share(share["token"])
        meta = file_share.get_file(share["token"], created_share["files"][0]["id"])
        downloaded = b"".join(file_share.iter_file_chunks(share["token"], meta))
        self.assertEqual(downloaded, b"bucket payload")

        # When no explicit bucket is set, S3 falls back to ZIVO_S3_BUCKET.
        os.environ.pop("ZIVO_FILE_SHARE_BUCKET", None)
        self.assertEqual(file_share.storage_bucket(), "zivo-app")

    def test_tool_gallery_and_eta_static_wiring(self):
        root = Path(__file__).resolve().parent
        html = (root / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn('data-page-link="fileshare" data-href="/file-share/"', html)
        self.assertIn("action-file-share", html)
        self.assertIn("{ id: 'account', label: 'Utilities & account', pages: ['fileshare', 'jobs', 'profile', 'account', 'settings', 'help', 'shortcuts'] }", html)
        self.assertIn("fileshare: 'Anonymous file sharing, 1 GB, 2-hour links'", html)
        self.assertIn("fileshare: '/site/assets/tools/fileshare.svg'", html)
        self.assertIn("title: 'File share'", html)
        for rel in ("web/features/file_share.js", "web/features/file_share.css",
                    "web/file-share/landing.html", "web/file-share/app.html",
                    "web/file-share/assets/file-share-landing.css",
                    "web/file-share/assets/file-share-app.css",
                    "web/file-share/assets/file-share-surface.js",
                    "site/assets/tools/fileshare.svg", "file_share.py",
                    "feature_file_share.py", "file_share_surface.py",
                    "eta/workflows/file_share_upload.py"):
            self.assertTrue((root / rel).is_file(), rel)
        fx = (root / "web" / "features" / "file_share.js").read_text(encoding="utf-8")
        self.assertIn("data-zivo-file-share", fx)
        self.assertIn("navigator.clipboard", fx)
        self.assertIn("upload.onprogress", fx)
        self.assertIn("pollUploadJob", fx)
        self.assertIn("/uploads/", fx)
        io_src = (root / "eta" / "handlers" / "io.py").read_text(encoding="utf-8")
        self.assertIn("NODE_FILE_SHARE_UPLOAD", io_src)
        self.assertIn("commit_staged_upload", (root / "file_share.py").read_text(encoding="utf-8"))
        k8s = (root / "k8s" / "environments" / "prod" / "common-values.yaml").read_text(encoding="utf-8")
        self.assertIn('ZIVO_FILE_SHARE_BUCKET: "tools"', k8s)
        seaweed = (root / "k8s" / "platform" / "seaweedfs" / "seaweedfs.yaml").read_text(encoding="utf-8")
        self.assertIn("s3 mb s3://tools", seaweed)


def json_text(value):
    import json

    return json.dumps(value, default=str)


if __name__ == "__main__":
    unittest.main(verbosity=2)
