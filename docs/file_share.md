# Anonymous file sharing

Public temporary file sharing under **All tools > Tools and coaches > File share**.

## What it does

- No sign-in, account or session is needed to create or receive a share.
- Add any file type and any number of files, up to **1 GB total per share**.
- Each share gets one unguessable link (32 random bytes, base64url) that is valid for **2 hours**.
- When the two hours end every file and metadata object is deleted. Expired links return HTTP 410 and cannot be downloaded.
- Files are served as attachments with streamed responses and strict CSP/noindex headers.

## Pages and public API

| Route | Purpose |
| --- | --- |
| `GET /file-share` | Anonymous uploader page |
| `GET /file-share/<token>` | Recipient download page |
| `GET /file-share/<token>/download/<file_id>` | Streamed download |
| `POST /api/public/file-share` | Create a share, returns `{ok, share:{token,url,expires_at,expires_at_ms,max_total_bytes,...}}` |
| `POST /api/public/file-share/<token>/files?filename=&mime=` | Raw streamed upload (Content-Length required); stages the object and queues an ETA job, returns `202 {job_id, upload_id}` |
| `GET /api/public/file-share/<token>/uploads/<job_id>` | Public upload job status: `202` while queued/running, `200` with the committed file result when succeeded, or `200 {ok:false,error}` when failed |
| `GET /api/public/file-share/<token>` | Public share status and file list |

All routes are dispatched pre-auth through `feature_routes.py` (`handle_pre_auth_get`,
`handle_pre_auth_post`, `handle_public_post`). The workspace All tools gallery has a
File share card under the Tools section, and the command palette includes it.

## ETA upload path

File uploads are handled by the native ETA IO worker (`eta/workflows/file_share_upload.py`,
handler `zivo.file_share.upload`):

1. The web process validates the share, size and rate limit, streams the request body in
   1 MB chunks to a temporary file, and stages it under
   `file-share/<token_hash>/staging/<upload_id>`.
2. The web process submits an ETA IO job with a deduplicated payload containing only the
   share hash, upload id, filename, MIME and size, and returns HTTP 202 plus `job_id`.
3. `zivo-worker-io` re-validates expiry and the 1 GB remaining capacity, copies the staged
   object server-side to `files/<upload_id>`, writes `meta/<upload_id>.json`, and deletes
   the staging object. Failures are retried once; expiry/cap errors fail terminally and
   clean the staged object.
4. The uploader page polls `GET /api/public/file-share/<token>/uploads/<job_id>` and
   advances to the next file after the worker reports success.

## Storage layout and bucket

Objects live in the object store's **tools** bucket in production
(`ZIVO_FILE_SHARE_BUCKET=tools`, created by the SeaweedFS bucket-init job) under a
SHA-256 hashed token prefix:

```
file-share/<token_hash>/share.json
file-share/<token_hash>/staging/<upload_id>   (web -> ETA, removed after commit)
file-share/<token_hash>/meta/<file_id>.json
file-share/<token_hash>/files/<file_id>
```

When only `ZIVO_S3_BUCKET` is set, sharing falls back to that bucket. With no S3
configuration it uses the normal `object_store` local directory fallback.

## Expiry and cleanup

- The share record stores `created_at` and `expires_at = created_at + 7200`.
- Any access after expiry deletes the whole token prefix immediately and returns 410/404.
- `file_share.cleanup_expired()` lists `file-share/` and removes every expired or orphaned prefix.
- It runs automatically in the ETA scheduler (`zivo.file_share_cleanup`, every 5 minutes)
  and in a daemon thread started by `tutor_app.py` (`ZIVO_FILE_SHARE_SWEEP_SEC`, default 300;
  set `ZIVO_FILE_SHARE_SWEEP=0` to disable).

## Limits and safety

- `file_share.MAX_TOTAL_BYTES` is `1024 * 1024 * 1024`; uploads check the remaining bytes
  before reading the request body and reject over-limit uploads with HTTP 413 without
  buffering them.
- Raw uploads stream in 1 MB chunks to a temporary file, verify `Content-Length`, stage the
  object, and queue the ETA IO commit job. A disk preflight returns 507 when temporary space is low.
- `feature_file_share.py` returns `202` with `job_id` and a public status route reports queued,
  running, succeeded or failed states without exposing job payloads or other shares' jobs.
- Filenames are reduced to safe basenames, control characters and path segments removed,
  HTML-escaped in pages, and sent with RFC 5987 `Content-Disposition`.
- In-memory token buckets rate limit share creation (10/hour/IP), uploads (600/min/IP)
  and reads/downloads (600/min/IP); 429 responses include `Retry-After`.
- `H.log_message` redacts `/file-share/<token>` and `/api/public/file-share/<token>` tokens.

## Tests

`test_file_share.py` covers creation, the web staging plus ETA queued job contract, mock
worker commits, public job status polling, downloads, the 1 GB cap (web pre-check and worker
re-check), 2-hour lazy expiry, background cleanup, HTML escaping and CSP headers, rate limits,
the tools bucket configuration and the All tools gallery wiring. The browser flow was verified
with headless Chrome (multi-file selection, progress, done card, copy link, recipient page and
download, 390 px layout, Tools gallery card).
