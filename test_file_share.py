#!/usr/bin/env python3
"""Tests for anonymous temporary file sharing (2-hour links, 1 GB total cap)."""
from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import feature_file_share
import file_share
import object_store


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

    def test_create_upload_multiple_files_status_and_download(self):
        share = self._create()
        token = share["token"]
        self.assertTrue(file_share.validate_token_format(token))
        self.assertEqual(share["ttl_seconds"], 2 * 60 * 60)
        self.assertEqual(share["max_total_bytes"], 1024 * 1024 * 1024)
        self.assertEqual(share["url"], "/file-share/" + token)
        self.assertEqual(share["files"], [])

        h1 = self._upload_handler(token, "notes.txt", "text/plain", b"hello file share")
        self.assertEqual(h1.sent["code"], 200)
        body1 = h1.sent["body"]
        self.assertTrue(body1["ok"])
        self.assertEqual(body1["file"]["name"], "notes.txt")
        self.assertEqual(body1["file"]["size"], 16)
        self.assertEqual(body1["file"]["mime"], "text/plain")
        self.assertEqual(body1["used_bytes"], 16)
        fid1 = body1["file"]["id"]

        h2 = self._upload_handler(token, "empty.bin", "application/octet-stream", b"")
        self.assertEqual(h2.sent["code"], 200)
        self.assertEqual(h2.sent["body"]["file"]["size"], 0)
        self.assertEqual(h2.sent["body"]["used_bytes"], 16)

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
        self.assertEqual(hd.out_headers["X-Robots-Tag"], file_share.X_ROBOTS_TAG)

    def test_upload_rejects_unsafe_and_invalid_requests(self):
        share = self._create()
        token = share["token"]
        # Invalid token format.
        h_bad = _FakeHandler(f"/api/public/file-share/bad/files?filename=x.txt", body=b"abc")
        self.assertTrue(feature_file_share.handle_pre_auth_post(h_bad, "/api/public/file-share/bad/files"))
        self.assertEqual(h_bad.sent["code"], 404)
        # Filename is reduced to a safe basename and control characters removed.
        h = self._upload_handler(token, "..%2F..%2F..%2Fetc%2Fpasswd%0A.txt", "text/plain", b"ok")
        self.assertEqual(h.sent["code"], 200)
        self.assertEqual(h.sent["body"]["file"]["name"], "passwd.txt")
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
        h_mime = self._upload_handler(token, "page.html", "text/html; charset=utf-8", b"<b>x</b>")
        self.assertEqual(h_mime.sent["code"], 200)
        self.assertEqual(h_mime.sent["body"]["file"]["mime"], "text/html")
        h_bad_mime = self._upload_handler(token, "weird.dat", "bad mime", b"z")
        self.assertEqual(h_bad_mime.sent["code"], 200)
        self.assertEqual(h_bad_mime.sent["body"]["file"]["mime"], "application/octet-stream")

    def test_total_size_cap_enforced_before_reading(self):
        share = self._create()
        token = share["token"]
        with mock.patch.object(file_share, "MAX_TOTAL_BYTES", 10):
            first = self._upload_handler(token, "a.bin", "application/octet-stream", b"123456")
            self.assertEqual(first.sent["code"], 200)
            self.assertEqual(first.sent["body"]["remaining_bytes"], 4)

            h = _FakeHandler(
                f"/api/public/file-share/{token}/files?filename=b.bin&mime=application%2Foctet-stream",
                body=b"12345",
            )
            handled = feature_file_share.handle_pre_auth_post(h, h.path.split("?", 1)[0])
            self.assertTrue(handled)
            self.assertEqual(h.sent["code"], 413)
            self.assertEqual(h.sent["body"]["error_code"], "too_large")
            self.assertEqual(h.sent["body"]["remaining_bytes"], 4)
            self.assertTrue(h.close_connection)
            self.assertEqual(h.rfile.tell(), 0)
            # Existing file still intact and cap holds.
            share_now = file_share.get_share(token)
            self.assertEqual(share_now["used_bytes"], 6)
            self.assertEqual(len(share_now["files"]), 1)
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
        orphan_th = "a" * 64
        object_store.put_bytes(f"file-share/{orphan_th}/share.json", b"not-json")
        object_store.put_bytes(f"file-share/{orphan_th}/files/orphan.bin", b"x")

        result = file_share.cleanup_expired(now=1000.0 + 7201.0)
        self.assertEqual(result["shares"], 2)
        self.assertGreaterEqual(result["keys"], 4)
        self.assertEqual(object_store.list_keys(file_share._share_prefix(file_share.token_hash(a["token"]))), [])
        self.assertEqual(object_store.list_keys(f"file-share/{orphan_th}/"), [])
        kept = file_share.get_share(b["token"], now=5000.0 + 100.0)
        self.assertEqual(kept["files"][0]["name"], "new.txt")

    def test_public_pages_headers_escaping_and_links(self):
        h = _FakeHandler("/file-share")
        self.assertTrue(feature_file_share.handle_pre_auth_get(h, "/file-share"))
        self.assertEqual(h.web["ctype"], "text/html; charset=utf-8")
        up = h.web["raw"].decode("utf-8")
        self.assertIn('data-zivo-file-share="upload"', up)
        self.assertIn('data-max-total-bytes="1073741824"', up)
        self.assertIn("/features/file_share.js", up)
        self.assertIn("/features/file_share.css", up)
        self.assertIn("noindex, nofollow, noarchive", h.web["headers"]["X-Robots-Tag"])
        self.assertIn("script-src 'self'", h.web["headers"]["Content-Security-Policy"])
        self.assertIn("frame-ancestors 'none'", h.web["headers"]["Content-Security-Policy"])

        share = self._create()
        token = share["token"]
        evil_name = '<img src=x onerror="alert(1)">.html'
        hu = self._upload_handler(token, "%3Cimg%20src%3Dx%20onerror%3D%22alert%281%29%22%3E.html",
                                  "text/html", b"<h1>hi</h1>")
        self.assertEqual(hu.sent["code"], 200)
        self.assertEqual(hu.sent["body"]["file"]["name"], evil_name)
        fid = hu.sent["body"]["file"]["id"]
        hp = _FakeHandler(f"/file-share/{token}")
        self.assertTrue(feature_file_share.handle_pre_auth_get(hp, f"/file-share/{token}"))
        self.assertEqual(hp.web["headers"]["Content-Security-Policy"], file_share.PUBLIC_PAGE_CSP)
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

        # Production S3 config stores objects in the tools bucket.
        fake = _FakeS3Client()
        os.environ["ZIVO_S3_BUCKET"] = "zivo-app"
        os.environ["ZIVO_FILE_SHARE_BUCKET"] = "tools"
        object_store.reset_client_for_tests(fake)
        self.assertEqual(file_share.storage_bucket(), "tools")
        share = file_share.create_share()
        src = Path(self._tmp.name) / "bucket-input.bin"
        src.write_bytes(b"bucket payload")
        file_share.store_upload(share["token"], "bucket.txt", "text/plain", src, 14)
        tool_keys = [k for (b, k) in fake.objects if b == "tools"]
        self.assertTrue(tool_keys)
        self.assertTrue(all(k.startswith("file-share/") for k in tool_keys))
        self.assertFalse(any(b == "zivo-app" for (b, _k) in fake.objects))
        created_share = file_share.get_share(share["token"])
        meta = file_share.get_file(share["token"], created_share["files"][0]["id"])
        downloaded = b"".join(file_share.iter_file_chunks(share["token"], meta))
        self.assertEqual(downloaded, b"bucket payload")

        # When no explicit bucket is set, S3 falls back to ZIVO_S3_BUCKET.
        os.environ.pop("ZIVO_FILE_SHARE_BUCKET", None)
        self.assertEqual(file_share.storage_bucket(), "zivo-app")

    def test_tool_gallery_card_static_wiring(self):
        root = Path(__file__).resolve().parent
        html = (root / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn('data-page-link="fileshare" data-href="/file-share"', html)
        self.assertIn("{ id: 'tools', label: 'Tools', pages: ['fileshare'] }", html)
        self.assertIn("fileshare: 'Anonymous file sharing, 1 GB, 2-hour links'", html)
        self.assertIn("fileshare: '/site/assets/tools/fileshare.svg'", html)
        self.assertIn("title: 'File share'", html)
        for rel in ("web/features/file_share.js", "web/features/file_share.css",
                    "site/assets/tools/fileshare.svg", "file_share.py",
                    "feature_file_share.py"):
            self.assertTrue((root / rel).is_file(), rel)
        fx = (root / "web" / "features" / "file_share.js").read_text(encoding="utf-8")
        self.assertIn("data-zivo-file-share", fx)
        self.assertIn("navigator.clipboard", fx)
        self.assertIn("upload.onprogress", fx)
        k8s = (root / "k8s" / "environments" / "prod" / "common-values.yaml").read_text(encoding="utf-8")
        self.assertIn('ZIVO_FILE_SHARE_BUCKET: "tools"', k8s)
        seaweed = (root / "k8s" / "platform" / "seaweedfs" / "seaweedfs.yaml").read_text(encoding="utf-8")
        self.assertIn("s3 mb s3://tools", seaweed)


if __name__ == "__main__":
    unittest.main(verbosity=2)
