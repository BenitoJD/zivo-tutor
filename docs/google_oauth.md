# Google OAuth sign-in (zivo.fyi)

Zivo uses a server-side Google OAuth 2.0 authorization-code flow and signed
HMAC-SHA256 session cookies (`zivo_session`, HttpOnly, SameSite=Lax, Secure on
HTTPS).
The hosted app is multi-tenant: verified Google accounts are admitted (open
sign-up with `ZIVO_ALLOW_ANY_GOOGLE=1`, optionally restricted by allowlist/domain
controls), and each account receives its own PostgreSQL tenant workspace.

## Google Cloud console configuration (Zivo Web)

- Client ID: `210561455656-uajltsee79tlu0rg82masul4687sbn8b.apps.googleusercontent.com`
- Authorized JavaScript origins: `http://localhost:3000`, `https://zivo.fyi`
- Authorized redirect URIs: `https://zivo.fyi/api/auth/google/callback`
  (local development may also register `http://localhost:3000/api/auth/google/callback`)
- Production callback: `https://zivo.fyi/api/auth/google/callback`
- Scopes requested: `openid email profile`
- Make sure the intended signing-in Google accounts are admitted (see admission
  rules below) and, if the OAuth consent screen is in Testing mode, add test
  users or publish the app.

## Server environment (`/opt/zivo/.env`, mode 600)

```env
GOOGLE_OAUTH_CLIENT_ID=...
GOOGLE_OAUTH_CLIENT_SECRET=...
GOOGLE_OAUTH_REDIRECT_URI=https://zivo.fyi/api/auth/google/callback
ZIVO_SESSION_SECRET=<random 64-hex>
ZIVO_ALLOWED_EMAILS=benito.josede@gmail.com
ZIVO_OWNER_EMAILS=benito.josede@gmail.com
ZIVO_AUTH_OWNER_FILE=/data/auth_owner.json
ZIVO_ALLOW_ANY_GOOGLE=1
ZIVO_MAX_USERS=0
ZIVO_DAILY_API_CALLS=1500
ZIVO_DAILY_CHAT_TURNS=150
ZIVO_DAILY_TTS_CHARS=60000
ZIVO_DAILY_DIAGRAM_JOBS=20
ZIVO_DAILY_ASR_CALLS=300
ZIVO_GUEST_ACCESS=1
ZIVO_GUEST_MINUTES=20
ZIVO_GUEST_CHAT_TURNS=6
ZIVO_GUEST_API_CALLS=120
ZIVO_GUEST_TTS_CHARS=4000
ZIVO_GUEST_DIAGRAM_JOBS=1
ZIVO_GUEST_ASR_CALLS=20
ZIVO_GUEST_MCQ_CALLS=2
ZIVO_GUEST_COOKIE_DAYS=7
ZIVO_GUEST_STARTS_PER_DAY=20
```

Optional admission controls:

- `ZIVO_ALLOWED_EMAILS` (comma-separated, case-insensitive) and/or
  `ZIVO_ALLOWED_EMAIL_DOMAINS` (comma-separated domains, with or without `@`)
  restrict sign-in to verified Google accounts with matching emails/domains.
  Add more addresses/domains to admit more accounts.
- `ZIVO_ALLOW_ANY_GOOGLE=1` bypasses allowlists and admits any verified Google
  account. Production uses `1` for public sign-ups together with per-account
  schemas and daily quotas; set it to `0` (and configure `ZIVO_ALLOWED_EMAILS`
  or `ZIVO_ALLOWED_EMAIL_DOMAINS`) to restrict access again.
- If neither allowlist is set (and `ZIVO_ALLOW_ANY_GOOGLE` is off), the first
  verified Google account to complete sign-in claims ownership in
  `ZIVO_AUTH_OWNER_FILE` (default `~/.config/zivo/auth_owner.json`, mode 600);
  only that account is then admitted. This is the owner-bootstrap fallback, not
  the production configuration.
- `ZIVO_OWNER_EMAILS` (comma-separated, lowercase) maps owner accounts to the
  existing `public` PostgreSQL schema so original single-learner data stays in
  place. The production owner is `benito.josede@gmail.com`. When
  `ZIVO_ALLOWED_EMAILS` contains a single address, `ZIVO_OWNER_EMAILS` has a
  single-allowlist fallback so that sole account maps to `public`; explicit
  `ZIVO_OWNER_EMAILS` is still the documented, recommended setting. Every other
  admitted account maps deterministically to `u_<sha256(sub or email)[:16]>`.
- `ZIVO_MAX_USERS` caps the number of accounts in `public.auth_users` (`0` or
  unset = no explicit cap; set e.g. `5`). When a new account would exceed the cap,
  `upsert_auth_user` raises and sign-in redirects to `/login?error=full`.
- `ZIVO_SESSION_SECRET` must be at least 32 random characters; sessions are
  30-day HMAC-SHA256 signed cookies carrying `sub`, `email`, `name` and `picture`.
- The original client-secret JSON is stored privately at
  `/opt/zivo/google-oauth.json` (mode 600), outside the repo.
- Google Cloud shows two enabled client secrets for this client; disable the
  old unused one after confirming the new one signs in successfully.

## Admission and multi-account workspaces (`google_auth.py`, `tenant.py`, `history_db.py`)

1. `/api/auth/google/callback` verifies CSRF `state`, exchanges the code at
   Google's token endpoint, fetches userinfo, and requires a verified email
   (`email_verified`).
2. `google_auth.admit(identity)` admits the account if it matches
   `ZIVO_ALLOWED_EMAILS` / `ZIVO_ALLOWED_EMAIL_DOMAINS` (or if
   `ZIVO_ALLOW_ANY_GOOGLE` is enabled, or the owner-bootstrap file fallback
   applies). Denied accounts redirect to `/login?error=not_allowed`.
3. `tenant.schema_for_identity(identity)` maps emails in `ZIVO_OWNER_EMAILS` to
   `public`; other accounts get `u_<sha256(sub or email)[:16]>` (stable across
   email changes once `sub` exists).
4. `history_db.upsert_auth_user(identity, schema)` stores the Google account row
   in `public.auth_users` and enforces `ZIVO_MAX_USERS` for new accounts (failure
   redirects to `/login?error=full`). `history_db.ensure_user_schema(schema)`
   creates/migrates all Zivo tables in that tenant schema.
5. Daily quotas are stored in `public.auth_usage` per `(user_schema, day)` and
   configured by `ZIVO_DAILY_API_CALLS` (default 1500),
   `ZIVO_DAILY_CHAT_TURNS` (150), `ZIVO_DAILY_TTS_CHARS` (60000),
   `ZIVO_DAILY_DIAGRAM_JOBS` (20) and `ZIVO_DAILY_ASR_CALLS` (300); `0` disables
   a quota. Over-limit calls return HTTP 429; a quota-table error while OAuth is
   enabled fails closed with HTTP 503. Sessions are re-checked against admission
   rules on every request so removing an account from the allowlist revokes its
   existing cookie, and logout revokes the presented session ID in-process and
   clears the browser's offline cache on the login/logout pages.
6. When `ZIVO_HOST` is not loopback, missing Google OAuth configuration fails
   closed (API 503 / `/login?error=config`); `ZIVO_ALLOW_NO_AUTH=1` is an explicit
   opt-out for deployments behind another auth layer.
7. PATCH/DELETE routes require a valid session when OAuth is enabled and
   activate the account's tenant schema, matching GET/POST. Tenant-directory
   caches (LLM selection, TTS/diagram caches, quotas and ICS calendar tokens) are
   scoped per schema. Pi's shell-capable diagram illustrator is limited to the
   trusted public/owner workspace for untrusted tenants (`ZIVO_PI_DIAGRAM_ANY_TENANT=1`
   opts in only after sandboxing); other tenants keep tutor-authored rough SVGs.

## Guest preview access (signed out)

Signed-out visitors can try the workspace before signing in, while extended
use requires a Google account:

1. App-intent links (`/?q=...`, `/?page=...`, `/?capture=...`, `/?guest=1`)
   open the app in a short guest preview and set a signed HttpOnly
   `zivo_guest` cookie (HMAC-SHA256 with `ZIVO_SESSION_SECRET`, 7-day cookie
   lifetime by default). Bare `/` without a guest cookie still redirects to the
   public landing at `/site/`. The login page adds **Continue without signing
   in** linking to `/auth/guest`, which starts or reuses a guest cookie and
   honours a safe `next` path.
2. Each guest gets a random id and an isolated PostgreSQL schema
   `g_<sha256("guest:" + id)[:16]>`, never `public` and never shared with a
   Google account. Guest schemas are registered in `public.guest_sessions` and
   expired schemas (cookie lifetime plus a 24-hour grace) are pruned
   automatically with their `public.auth_usage` rows.
3. Guest preview limits are tighter and configurable with `ZIVO_GUEST_*`
   environment variables: `ZIVO_GUEST_MINUTES` (default 20 minutes),
   `ZIVO_GUEST_CHAT_TURNS` (6 messages, also counted for other tutor-generated
   work such as quiz packs, notes, diagrams, reading/writing coaches and
   follow-ups), `ZIVO_GUEST_API_CALLS` (120), `ZIVO_GUEST_TTS_CHARS` (4000),
   `ZIVO_GUEST_DIAGRAM_JOBS` (1), `ZIVO_GUEST_ASR_CALLS` (20) and
   `ZIVO_GUEST_MCQ_CALLS` (2). `ZIVO_GUEST_STARTS_PER_DAY` (default 20 per IP)
   limits how many fresh previews one address can start in a day.
4. During the preview, normal app reads/writes work against the guest schema.
   Account-only or server-fetch surfaces stay behind sign-in: `/api/data/*`,
   `/api/tokens*`, `/api/hooks*`, `/api/hook_deliveries*`, `/api/lms*`,
   `/api/ingest*`, `/api/upload`, `/api/documents/from_url`,
   `/api/llm/select`, `/api/calendar/busy` and `/api/account/sign-out-all`
   return HTTP 401 with `guest_limit: true`.
5. When the trial time is up, message turns are exhausted, or a capped
   operation is reached, state-changing requests return HTTP 401
   `{"ok":false,"auth_required":true,"guest_limit":true,"error_code":"guest_limit","guest":{...}}`
   instead of the normal signed-in 429 or redirect. The app shows a neutral
   **Sign in to continue** dialog with a direct Google sign-in link in the
   message text and a **Continue with Google** button (both carry the current
   `next` path), and keeps the expired preview readable. The same sign-in link
   appears in every in-app prompt that asks the learner to sign in: guest and
   session toasts, chat tool-action cards such as Notes, Diagrams or Practice
   blocked for guests (`requires_sign_in` on the action), Account, Settings and
   Help copy, upload errors and account-security status messages. A global
   fetch/XHR 401 watcher opens the sign-in dialog for `guest_limit` responses
   from any feature module (including raw-fetch surfaces and XHR uploads) and
   redirects expired sessions to `/login?next=...`. `/api/auth/me` returns `{authenticated:false,
   guest_access:true, guest:{active, reason, remaining_seconds, trial_minutes,
   chat_turns:{used, limit, remaining}}}` so the sidebar, Account page and
   composer can show remaining guest time and messages. Google sign-in clears
   the guest cookie; guest data is temporary and is not migrated into a new
   account. `ZIVO_GUEST_ACCESS=0` restores the previous login-only gate.
6. `/api/health` and `/api/ready` keep returning minimal unauthenticated payloads
   for guests; `/features/*.js|css` are public static assets alongside the
   existing `/upload.*`, `/notes.*` and `/diagrams.*` assets so the shell can
   load in guest mode.

## Routes (`google_auth.py` + `tutor_app.py`)

| Route | Behaviour |
|---|---|
| `GET /login` | Neutral Zivo sign-in page with **Continue with Google**, **Continue without signing in**, a Request access disclosure and Light/Dark/Auto themes; redirects to `/` if already signed in |
| `GET /auth/google` | Generates CSRF `state` (HttpOnly cookie, 10 min) and redirects to Google's authorization endpoint |
| `GET /auth/guest` | Starts or reuses a signed guest preview, sets `zivo_guest` and redirects to a safe `next` path or `/` |
| `GET /api/auth/google/callback` | Verifies state, exchanges code at Google token endpoint, fetches userinfo, requires `email_verified`, applies admission controls (`ZIVO_ALLOW_ANY_GOOGLE` / allowlist / owner), records account + tenant schema (`ZIVO_MAX_USERS`), clears any guest cookie, sets 30-day signed session cookie, redirects to `/` |
| `GET /api/auth/logout` | Revokes the presented session cookie ID and clears the session and guest cookies, then redirects to `/login` |
| `GET /api/auth/me` | `{ok, authenticated, user:{sub,email,name,picture}, workspace, auth_enabled, provider, guest_access, guest:{...}}` |

When OAuth is configured, signed-out visitors to bare `/` still see the public
landing, while app-intent links and `/auth/guest` start a short isolated guest
preview with tighter `ZIVO_GUEST_*` caps and a sign-in prompt when the preview
ends. Without a guest cookie, app pages redirect to `/login` and `/api/*`
returns `401 {"ok":false,"auth_required":true}` (except `/login`, `/auth/*`,
`/api/auth/*`, `/api/health`, `/api/ready`, `/calendar.ics` and public
static/site assets). Settings > Account shows the signed-in Google account and
a Sign out link. The public marketing pages under `/site/` and crawler files
remain readable without sign-in.

## Verification (2026-12-21)

- `test_google_auth.py` **6/6** (mocked HTTP): auth URL, token exchange,
  userinfo verification, allow-any and allowlist/domain/owner admission, session
  signing, tamper/expiry rejection, state matching, login/UI hooks.
- `qa_login_ui.js` **16/16** (headless Chrome): login page structure and
  contrast in Light, Dark and Auto themes, keyboard focus rings, access request
  validation/submit states, error and `next` preservation, 390 px mobile and
  280 px fold fit with no console or network errors.
- `test_guest_access.py`: guest cookie signing, isolated `g_<hash>` workspace
  mapping, trial turn/time caps, read-only expired previews, 401 guest sign-in
  contract, `/auth/guest` safe redirects, blocked account/data surfaces and
  per-IP guest start rate limiting. Full `unittest discover` (**976 tests**)
  and `qa_text_policy.py` passed after the guest preview change.
- `test_tenant_isolation.py` **11/11** and `test_security_hardening.py`
  **20/20**: owner/public vs `u_<hash>` mapping and owner-bootstrap file mapping,
  same-id chats/messages/profile/settings/documents isolated across two schemas,
  `auth_users` + per-user daily API/chat/TTS/ASR quota counters and fail-closed
  503 gate, PATCH/DELETE auth + tenant activation, health/readiness minimal
  unauthenticated payloads, allowlist revocation and logout cookie revocation,
  Pi session list/backup/delete/restore scoping, temp work-residue and cache
  cleanup scoping, per-tenant LLM selection, calendar-token lookup, child-Pi
  env sanitising, warm-pool busy safety, bounded live-listening windows and
  pinned web-research fetches. Full `unittest discover` (**597 tests**) passed
  on 2026-12-21.
- Live server post-deploy: `/api/ready` 200 and ready, `/login` 200, `/` → 302
  `/login`, `/api/sessions` 401 without session, `/api/auth/me` reports
  `auth_enabled: true`, `https://www.zivo.fyi` → 301 apex, `/auth/google` → 302
  to `accounts.google.com` with the exact production callback URI, invalid
  callback state → `/login?error=state`. Public sign-up is open:
  `google_auth.admit()` admits an arbitrary verified Google account while
  `benito.josede@gmail.com` maps to `public`.
- Live simulated second account: starts with 0 sessions/empty profile, profile
  save stays in its `u_<hash>` schema, owner profile/sessions are untouched,
  cross-account session fetch returns 404 (own session 200), `/api/diagram_job`
  returns 403 for non-owner, `public.auth_usage` counts API calls for that user,
  and cleanup dropped the test schema/rows leaving owner history (2 sessions, 6
  messages) and Pi session files intact.
- `curl` to Google's token endpoint with the configured client credentials and
  a dummy code returns `invalid_grant` (confirms client id/secret pair is valid)
  rather than `invalid_client`.
