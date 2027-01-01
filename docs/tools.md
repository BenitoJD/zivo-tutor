# Standalone Zivo tools

Every suggested workspace feature now has its own standalone product surface in
the Zivo tool family. The shared directory is **`/tools/`**; each product has
one canonical address **`/<slug>/`** with a public landing for signed-out
visitors and a standalone app shell for signed-in learners and guests (same
surface rule as `/notes/` and `/mcq/`; `?preview=landing` forces the landing).

## Products

| URL | Product | App implementation |
| --- | --- | --- |
| `/diagrams/` | Zivo Diagrams | Existing `web/diagrams.js` + `diagrams.css` module in the standalone shell |
| `/numbers/` | Zivo Number memory | Existing `web/numbers.js` + `numbers.css` module, auto-loaded by the tool shell |
| `/code-sense/` | Zivo Code Sense | Existing `web/features/agi_verify.js` + CSS in embedded mode (no modal overlay) |
| `/whiteboard/` | Zivo Whiteboard | Existing `web/features/whiteboard.js` + CSS embedded as a full standalone paper; Check my work exports the PNG, extracts the working text with local OCR and runs the isolated `whiteboard_check` ETA task (`whiteboard_coach.py`), showing Zivo's what-is-right, first-slip and one-hint feedback in the board's feedback panel |
| `/writing/` | Zivo Writing coach | Workspace `writing` page embedded through `/?page=writing&tool_embed=1` |
| `/speaking/` | Zivo Speaking lab | Workspace `speaking` page embedded |
| `/review/` | Zivo Review | Workspace `review` page embedded |
| `/practice/` | Zivo Practice | Workspace `practice` page embedded |
| `/vocabulary/` | Zivo Vocabulary | Workspace `vocabulary` page embedded |
| `/plan/` | Zivo Plan | Workspace `plan` page embedded |
| `/library/` | Zivo Library | Workspace `library` page embedded |
| `/sources/` | Zivo Sources | Workspace `sources` page embedded |
| `/audio-lessons/` | Zivo Audio lessons | Shared standalone mini-app script (`tool-apps.js`) using `/api/audio_lessons/*` |
| `/sql/` | Zivo SQL playground | Shared standalone mini-app script using `/api/sql/datasets` and `/api/sql/run` |
| `/sharing/` | Zivo Sharing | Shared standalone mini-app script using `/api/shares`, `/api/share`, `/api/report/shares`, `/api/proofs/<id>/share` and revoke routes |

The `/tools/` directory also links the existing standalone products `/notes/`,
`/mcq/`, `/audiobooks/` and `/file-share/`.

## Files

- `tool_surfaces.py` owns the product catalog, landing page builder with SEO
  metadata and JSON-LD (`Organization`, `Person`, `WebSite`, `WebApplication`,
  `WebPage`, `BreadcrumbList`, `FAQPage`), app shell builder, `/tools/`
  directory and the `/tools/assets/*` map.
- `web/tools/assets/tool-landing.css` styles every product landing.
- `web/tools/assets/tool-app.css` is the shared app shell and workspace
  primitive layer (topbar, mobile menu, theme, account chip, `.pg-btn`,
  `.page-card` and friends) used by the standalone modules.
- `web/tools/assets/tool-surface.js` owns the shared `zivo-theme` appearance
  toggle, mobile menu, account chip, toast and `pageHeader` helper, plus module
  boot hooks for Numbers and Whiteboard.
- `web/tools/assets/tool-apps.css` and `tool-apps.js` implement the Audio
  lessons, SQL playground and Sharing apps and the embedded overrides for Code
  Sense and Whiteboard.
- `web/tools/assets/tool-embed.css` is loaded by `web/index.html`; when a
  workspace page loads with `tool_embed=1`, `html[data-tool-embed="1"]` hides
  the sidebar, topbar, chat composer and other workspace chrome so only the
  selected app page is shown inside the standalone iframe. The shell forwards
  appearance changes into the iframe, and cross-page actions inside an
  embedded workspace page open the matching standalone route at the top level
  instead of replacing the iframe page or going blank. Source-to-chat attachments,
  plan-to-practice tab intent and library quiz requests are handed to the
  workspace through `sessionStorage`.

## Routes and auth

- `/tools` redirects to `/tools/`; `/tools/` serves the public product
  directory (indexable, in the sitemap).
- `/<slug>` redirects to `/<slug>/`; `/<slug>/` chooses landing or app through
  `tool_surfaces.surface_for` with the same guest/auth/`?preview=landing` rules
  as Notes/MCQ/Audiobooks. Signed-out hosted visitors get the login or guest
  start URL for that product.
- `/tools/assets/*` serves the shared tool assets with path traversal checks.
- The workspace sidebar entries, command palette page entries, simple-shell
  Tools tiles and the All tools gallery route the moved features to their
  standalone URLs; the original workspace pages still exist inside the embed
  shell (and at `/?page=<id>`).

## Discovery

- Public site footers (all static pages, blog and MCQ generated pages) and the
  home footer link `/tools/`; `site/llms.txt` lists every standalone product.
- `/tools/` is listed in `site/sitemap.xml`; new product routes are noindex app
  shells with indexable landings like the rest of the product family.
- `web/login.html` and the PWA manifest include the tools directory.

## Tests

- `test_tool_surfaces.py` covers every product landing (SEO, JSON-LD, FAQ,
  unique metadata, no long dashes), every app shell, the directory, shared
  assets, workspace embed mode and sidebar/tile links, live redirects/assets,
  signed-out landing gating with auth enabled, and the share list endpoint.
- `test_sharing.py` covers the existing share creation and revoke behavior;
  `/api/shares` lists artifact and report shares for the Sharing app.
- `qa_tools_standalone.js` is the headless Chrome smoke suite for `/tools/`,
  every landing and app shell, embedded workspace tools, appearance sync,
  cross-page redirects, SQL, Whiteboard, Code Sense, Number memory, Diagrams,
  Audio lessons, Sharing and mobile fit.
