# Anonymous file sharing

Zivo File share is a standalone product at **`/file-share/`**.

## What it does

- No sign-in, account or session is needed to create or receive a share.
- Add any file type and any number of files, up to **1 GB total per share**.
- Each share gets one unguessable link (32 random bytes, base64url) that is valid for **2 hours**.
- When the two hours end every file and metadata object is deleted. Expired links return HTTP 410 and cannot be downloaded.
- Files are served as attachments with streamed responses and strict CSP/noindex headers.
- Recipient pages, the uploader app shell and error pages send `noindex`, `X-Robots-Tag: noindex, nofollow, noarchive` and the strict public-page CSP. Only the product landing at `/file-share/` is indexable.

## Standalone product at `/file-share/`

| Route | Purpose |
| --- | --- |
| `GET /file-share` | 302 redirect to `/file-share/` |
| `GET /file-share/` | Public editorial landing: anonymous 1 GB / 2-hour links, how it works, privacy and FAQ. Indexable, canonical `{{APP_BASE}}/file-share/` |
| `GET /file-share/app` | 302 redirect to `/file-share/app/` |
| `GET /file-share/app/` | Standalone uploader shell (noindex) mounting `web/features/file_share.js` / `.css` without workspace chrome |
| `GET /file-share/assets/<file>` | Landing CSS, app shell CSS and shared surface JS (`file_share_surface.FILE_SHARE_ASSETS`) |
| `GET /file-share/<token>` | Recipient download page (noindex, no-store, strict CSP) |
| `GET /file-share/<token>/download/<file_id>` | Streamed download |
| `POST /api/public/file-share` | Create a share, returns `{ok, share:{token,url,expires_at,expires_at_ms,max_total_bytes,...}}` |
| `POST /api/public/file-share/<token>/files?filename=&mime=` | Raw streamed upload (Content-Length required); stages the object and queues an ETA job, returns `202 {job_id, upload_id}` |
| `GET /api/public/file-share/<token>/uploads/<job_id>` | Public upload job status: `202` while queued/running, `200` with the committed file result when succeeded, or `200 {ok:false,error}` when failed |
| `GET /api/public/file-share/<token>` | Public share status and file list |

All routes are dispatched pre-auth through `feature_routes.py` (`handle_pre_auth_get`,
`handle_pre_auth_post`, `handle_public_post`), so anonymous sending and receiving work even
when Google sign-in gates the rest of the app.

Files for the standalone surface:

- `file_share_surface.py`: landing/app/recipient/error renderers, asset map and the
  `file_share` header constants. `file_share.py` stays pure domain/storage.
- `web/file-share/landing.html`: public landing with SEO head, JSON-LD graph
  (`Organization`, `Person`, `WebSite`, `WebApplication`, `WebPage`, `BreadcrumbList`,
  `FAQPage`) and the 6 visible FAQ entries.
- `web/file-share/app.html`: standalone uploader shell with product topbar, mobile menu,
  appearance toggle and footer.
- `web/file-share/assets/file-share-landing.css`, `file-share-app.css`,
  `file-share-surface.js`: local-only product assets (`zivo-theme` appearance key).

## Discovery and cross-links

- Public site: the landing page links File share from the mobile menu, primary pill nav,
  pricing product cards, FAQ links/answers, footer, `llms.txt`, `llms-full.txt` and
  `sitemap.xml`; every public page, blog and MCQ footer links it. `robots.txt` allows
  `/file-share/` while recipient token pages keep noindex headers.
- Workspace: the sidebar File share item, command palette page and action entries, the
  Tools primary tile and gallery card, the PWA manifest shortcut, and the login footer all
  link to `/file-share/`.
- Product family: Zivo Notes and Zivo MCQ landing and app shells link to File share, and
  File share links back to `/notes/`, `/mcq/`, the workspace and the public site.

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
configuration it uses the normal `object_store` local directory fallback. No PostgreSQL
row is created. Only hashed share tokens appear in storage keys.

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

- `test_file_share.py` covers creation, the web staging plus ETA queued job contract, mock
  worker commits, public job status polling, downloads, the 1 GB cap (web pre-check and worker
  re-check), 2-hour lazy expiry, background cleanup, landing/app/recipient/error headers and
  escaping, asset resolution and traversal rejection, rate limits, the tools bucket
  configuration and workspace wiring.
- `test_file_share_surface.py` covers the standalone landing render, JSON-LD graph and FAQ,
  uploader shell tokens/noindex/asset order, assets, discovery files, live routes, redirects
  and anonymous access when auth is enabled.
- `qa_file_share_standalone.js` checks the live landing, app shell, theme toggle, mobile fit
  and upload/recipient flow in headless Chrome (requires the local app stack).
- Browser flow was also checked with headless Chrome (multi-file selection, progress, done
  card, copy link, recipient page and download, 390 px layout, Tools gallery card).
