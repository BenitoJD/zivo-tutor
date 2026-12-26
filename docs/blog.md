# Zivo Blog and editorial content agent

Zivo Blog is a static study-and-learning blog inside the public site at `/blog/` and `/site/blog/`. It ships with **16 researched seed guides** across five categories and a **135-idea editorial backlog**, plus an automated content agent that mirrors the Gracewood Industry blog agent: search the live web, plan a topic, write a human-toned guide grounded in the sources, validate it, render the static pages and update the crawler files. The agent runs on **Pi**, Zivo's only LLM runtime, twice a day through GitHub Actions.

Live pages:

| Path | What it is |
|---|---|
| `/site/blog/` | Editorial index: latest guide, category sections, topic chips, RSS link and a Zivo call to action |
| `/site/blog/<slug>/` | Individual guide with cover art, direct answer, key takeaways, structured blocks, FAQ, sources, related guides, sidebar table of contents and a Zivo CTA |
| `/site/blog/feed.xml` | RSS 2.0 feed for all published guides |
| `/site/blog/posts.json` | Machine-readable manifest: slug, title, direct answer, takeaways, category, tags, dates, word count, sources and optional agent metadata |
| `/site/sitemap.xml` | Base pages plus a managed `zivo-blog:sitemap` block for the blog index and every post |
| `/site/llms.txt` | Base guide plus a managed `zivo-blog:llms` Blog section listing every guide |
| `/site/llms-full.txt` | Regenerated plain-text guide that now includes the blog index and every guide after the main pages |

## What ships

Sixteen published seed guides in `blog_content/posts/`:

- **Learning Science**: how to learn faster; active recall vs rereading; the Feynman technique; interleaving; remembering what you read; the forgetting curve; studying out loud.
- **Study Systems**: a spaced repetition schedule; making flashcards that work; study notes that help memory; how to focus while studying.
- **Exam Prep**: how to study for exams without cramming; how to make a study plan you will follow.
- **AI & Learning**: AI tutor vs chatbot and how to use AI so you actually learn.
- **Zivo Guides**: turning notes into a study system with Zivo; the 00 to 99 number peg system.

Every guide has its own deterministic 1200x630 SVG cover (`site/blog/<slug>/cover.svg`), a direct-answer box, key takeaways, structured content blocks (paragraphs, headings, lists, callouts, tables, steps, quotes and FAQ), sources, `BlogPosting` + `BreadcrumbList` + `FAQPage` JSON-LD when applicable, Open Graph and Twitter cards, the AdSense script used by the rest of the public site, and relative navigation shared with the wider site.

The blog is linked from the primary header and footer of every public page (`Blog` in the header; `Blog` and `Blog RSS` in the footer) and from the landing page header, mobile menu and footer.

## Files

| File | Role |
|---|---|
| `blog_content/posts/<slug>.json` | Source of truth for each article. Structured, human-editable JSON; the renderer validates it on every run. |
| `blog_content/state.json` | Created on the first real agent run: slot records (`YYYY-MM-DD:morning`) and a trimmed run log (success, skipped, failed) used for dedupe and audit. |
| `blog_content/drafts/<slug>.json` | Drafts from `--draft` or `--mock`; not rendered into `site/blog/` until published. |
| `blog_site.py` | Schema validation and normalisation, block renderer, post/index HTML, SVG cover art, RSS, manifest, sitemap and `llms.txt` updaters, and `render_all()`. Also runnable as a small renderer CLI. |
| `blog_agent.py` | Editorial agent: backlog, slot resolution, keyless web research via `web_research.py`, planner/writer prompts, strict JSON parsing and repair retries, source approval, drafts, CLI and state. Calls Pi through `tutor_harness.run_blog_writer`. |
| `harness/prompts/blog_system.md` | Static editorial system prompt passed to Pi (rules, Zivo facts, voice and accuracy constraints). |
| `tutor_harness.py` | Adds `BLOG_SYSTEM_FILE`, `set_blog_system_prompt()`, `pi_blog_available()` and `run_blog_writer()`, an isolated Pi turn with no built-in tools, skills, MCP or tutor session. |
| `site/assets/blog.css` | Blog-only styles loaded after `site.css` and `clarity.css`; uses the existing Clarity tokens, dark-mode variables and responsive breakpoints. |
| `.github/workflows/blog-agent.yml` | Twice-daily and manual workflow: installs dependencies, runs the agent, refreshes `llms-full.txt`, runs the text policy check and commits the published content to `main`. |
| `test_blog_agent.py` | Unit, pipeline, renderer, seed-library, build and HTTP route tests. |

## How the agent pipeline works

1. **Pick the next idea.** The backlog has 135 unique ideas with a slug, category, angle, search-style queries and keywords. `next_backlog_idea()` skips ideas already written (matched by backlog slug, title similarity or agent metadata) so posts are not duplicated. `--list-backlog` shows the remaining queue.
2. **Research the live web.** `collect_research()` calls Zivo's existing keyless `web_research.search_web()` across the idea's queries in parallel, filters social/video/app domains, scores education relevance, dedupes URLs and reads up to four pages through `web_research.research()` (safe public URL checks, timeouts, BM25 excerpts into a 24,000 character evidence brief). If pages cannot be read, search snippets become a clearly labelled fallback brief. If nothing usable returns, the run fails and is logged for retry.
3. **Plan.** Pi receives the research signals, the current idea, up to 24 unused backlog ideas, existing titles, category slugs and today's date, and returns a strict JSON plan: topic, angle, why now, category, keywords, follow-up queries and source URLs.
4. **Follow up if needed.** Any fresh follow-up queries from the plan trigger up to two more searches and merge new sources into the brief (capped at ten sources and the context budget).
5. **Write.** Pi receives the plan, approved source list, evidence brief, existing titles and slugs, the category list and the exact article schema. The prompt asks for 1,100 to 1,600 words of body content, four to seven H2 sections, one FAQ block, a table, a list and a callout or steps, plus SEO fields, an app CTA prompt and two to five approved source URLs.
6. **Validate and repair.** `parse_json_object()` handles fenced JSON or surrounding prose. `article_to_post()` approves only URLs that came from the research source list, fills deterministic metadata and calls `blog_site.validate_post()`. Invalid replies get up to three attempts with the exact validation errors appended to the prompt; a failed run records the error in `state.json` and exits non-zero.
7. **Store and render.** A published post is written to `blog_content/posts/<slug>.json`, then `blog_site.render_all()` writes every post page and cover, the index, RSS, manifest and managed sitemap and `llms.txt` blocks. `scripts/build_site.py --refresh-llms-full` regenerates `site/llms-full.txt`.

Slot resolution uses the local `ZIVO_BLOG_TIMEZONE` (default `Asia/Kolkata`): morning at 06:00, evening at 18:00. A morning run before 06:00 resolves to the previous day's evening occurrence; an explicit `--slot` resolves to the most recent occurrence at or before now. One successful run per `YYYY-MM-DD:slot` is enforced by `state.json`; a deleted post's slot remains a tombstone (it is not regenerated automatically). `--force` writes another post for the slot, and `--count N` writes a batch using distinct `:batch:<n>` keys.

## Article JSON schema

Posts are plain JSON objects. `blog_site.validate_post()` accepts these fields and normalises whitespace, smart quotes and long dashes:

```json
{
  "slug": "kebab-case-slug",
  "title": "Article H1 title, up to 120 characters",
  "excerpt": "Card and search summary, 30 to 240 characters",
  "quick_answer": "40 to 700 character direct answer for answer engines",
  "key_takeaways": ["3 to 6 short factual takeaways"],
  "category": "one of learning-science, study-systems, exam-prep, ai-learning, zivo-guides",
  "tags": ["1 to 6 lowercase tags"],
  "seo_title": "20 to 70 characters",
  "seo_description": "60 to 170 characters",
  "published_at": "2026-12-26T09:00:00+05:30",
  "updated_at": "2026-12-26T09:00:00+05:30",
  "cover_caption": "Optional short line under the cover art",
  "cta": {
    "heading": "Short invitation",
    "body": "One or two sentences",
    "button_label": "Up to 80 characters",
    "prompt": "Natural study prompt used as ?q= in the app link"
  },
  "blocks": ["4 to 80 blocks, see below"],
  "sources": [{"title": "Source title", "url": "https://...", "publisher": "Optional"}],
  "published": true,
  "agent": {"generated": true, "slot_key": "2026-12-26:morning", "model": "pi:opencode-go/deepseek-v4.1-flash"}
}
```

Validation requires at least 600 and at most 2,800 body words, a valid kebab-case slug (normalised), a known category, at least one tag, valid dates (missing or naive dates use Asia/Kolkata; `updated_at` never precedes `published_at`) and public `http(s)` source URLs. When the agent supplies `source_urls` or `sources`, every URL must appear in the approved research list (trailing slash ignored). CTA defaults come from the category if omitted. `published: false` posts stay editable in `blog_content/posts/` but are not rendered.

Block types (unknown types fail validation):

| Type | Shape | Rendering |
|---|---|---|
| `paragraph` | `{"type":"paragraph","text":"..."}` | `<p>` |
| `heading` | `{"type":"heading","level":2,"text":"..."}` (`level` 2 or 3) | `<h2>`/`<h3>` with a unique anchor; H2s enter the sidebar table of contents |
| `list` | `{"type":"list","style":"bullet","items":["..."]}` (`style`: `bullet` or `number`) | `<ul>`/`<ol>` |
| `callout` | `{"type":"callout","tone":"tip","heading":"...","body":"..."}` (`tone`: `note`, `tip` or `warning`) | Tinted callout card |
| `table` | `{"type":"table","caption":"...","headers":["..."],"rows":[["..."]]}` (2 to 6 headers, every row matches) | Scrollable `.table-wrap` table |
| `steps` | `{"type":"steps","title":"...","items":[{"title":"...","text":"..."}]}` (3 to 10 items) | Numbered step card |
| `quote` | `{"type":"quote","quote":"...","attribution":"..."}` | Blockquote with optional caption |
| `faq` | `{"type":"faq","items":[{"q":"...","a":"..."}]}` (2 to 8 items) | FAQ cards plus matching `FAQPage` JSON-LD |

All text is HTML-escaped. Inline markdown, raw HTML and unapproved URLs are not rendered as links. The renderer also strips em dashes, en dashes, horizontal bars and figure dashes everywhere before writing files, and `qa_text_policy.py` enforces the same rule across the repository.

## Editorial rules and Zivo facts

`harness/prompts/blog_system.md` is the static system prompt. It asks for a single JSON object, no markdown or commentary, plain text strings, no fabricated statistics, percentages, prices, quotes, named people or studies, and URLs copied only from the approved source list. It forbids AI filler phrases and long dashes, requires concrete study scenes and actions, and limits Zivo mentions to a natural fit plus the CTA field.

The product facts in the prompt mirror `site/` and `README.md`: voice-first AI tutor at zivo.fyi, Google sign-in, free early access with daily quotas, Pi via Command Code or OpenCode Go, DeepInfra Nemotron ASR and Xiaomi MiMo TTS, file types and 1 GB upload limit, documents-first retrieval, study blocks, Notes studio, flashcards and quiz output, the Learning Ledger SM-2-lite scheduling (Again about 10 minutes; Hard, Good and Easy grow intervals), Number memory pegs, audiobooks, no offline mode and no clinical or grade guarantees. Update both the prompt and the site pages together whenever a product fact changes.

Generated guides are marked in their JSON `agent` metadata (`generated`, `slot_key`, `model`, `researched_at`, `idea`). The article's editorial note discloses when a guide was drafted with the content agent using public research sources and checked before publishing.

## CLI

Run from the repository root with the project virtualenv or any environment with `requirements.txt` installed. Real runs need a Pi provider key (see below); `--mock` needs neither network nor a key.

```bash
# One post for the current/latest due slot (auto-published by default)
python3 blog_agent.py

# Target a specific slot occurrence
python3 blog_agent.py --slot morning

# Another post for the same slot even if it already succeeded
python3 blog_agent.py --slot morning --force

# Write a batch of fresh ideas (editorial catch-up or seeding)
python3 blog_agent.py --count 4

# Hermetic dry run: no network or LLM; saves a draft under blog_content/drafts/
python3 blog_agent.py --mock --slot morning

# Save as a draft instead of publishing
python3 blog_agent.py --draft

# Publish one saved draft by slug and re-render
python3 blog_agent.py --publish-draft how-to-learn-faster

# Re-render site/blog/ from existing blog_content/posts/ (no LLM or network)
python3 blog_agent.py --render-only

# List unused backlog ideas
python3 blog_agent.py --list-backlog
```

`--date 2026-12-26T09:00:00+05:30` overrides the clock for local testing; `--content-dir` and `--site-dir` point the agent at another content/site directory (used by tests); `--no-render` stores content without touching the static site. `python3 blog_site.py` renders directly from `blog_content/posts` into `site/`.

Environment variables:

| Variable | Default | Purpose |
|---|---|---|
| `ZIVO_BLOG_TIMEZONE` | `Asia/Kolkata` | Day and 06:00/18:00 slot boundary |
| `ZIVO_BLOG_THINKING` | `medium` | Pi thinking level for planner/writer turns |
| `ZIVO_BLOG_TURN_TIMEOUT` | `300` | Per-turn timeout in seconds passed to `run_blog_writer` |
| `ZIVO_BLOG_RESEARCH_PAGES` | `4` | Pages read per research brief |
| `ZIVO_BLOG_RESEARCH_CHARS` | `24000` | Evidence brief character budget |
| `ZIVO_BLOG_AUTO_PUBLISH` | `1` | Set `0`/`false` to save drafts instead of publishing |
| `ZIVO_LLM_PROVIDER` / `ZIVO_LLM_MODEL` | OpenCode Go / `deepseek-v4.1-flash` | Standard Zivo LLM selection used by Pi; `command-code` with `deepseek/deepseek-v4.1-flash` is also valid |
| `OPENCODE_API_KEY` or `CMD_API_KEY` | unset | Provider credential read by `llm_models.provider_env()` (the local OpenCode auth file also works) |

The agent uses `tutor_harness.run_blog_writer()`, which checks `pi_blog_available()` (Pi binary, the written `blog_system.md` prompt and a provider key) and runs Pi with `--no-builtin-tools --no-skills --no-mcp --no-extensions --offline`. Research is done separately by `web_research.py`, so Pi never needs a browser tool during the blog turn.

## GitHub Actions automation

`.github/workflows/blog-agent.yml` runs at **00:47 UTC (06:17 IST)** and **12:47 UTC (18:17 IST)** and on manual dispatch. It installs Python dependencies and the Pi harness (`npm ci` in `harness/`), chooses the slot from the schedule or inputs, runs `python blog_agent.py`, refreshes `site/llms-full.txt` with `scripts/build_site.py --refresh-llms-full`, runs `qa_text_policy.py`, then commits `blog_content/`, `site/blog/`, `site/sitemap.xml`, `site/llms.txt` and `site/llms-full.txt` to `main`.

Repository secrets to add under **Settings -> Secrets and variables -> Actions**:

- `OPENCODE_API_KEY` (OpenCode Go plan) **or** `CMD_API_KEY` (Command Code plan) - required for real runs. If only `CMD_API_KEY` is set, the workflow sets `ZIVO_LLM_PROVIDER=command-code` and `ZIVO_LLM_MODEL=deepseek/deepseek-v4.1-flash` automatically.
- `BLOG_PUSH_TOKEN` (optional, recommended) - a fine-grained personal access token with `contents: write` on this repository. Commits pushed with the default `GITHUB_TOKEN` do not trigger other workflows because of GitHub's recursion guard, so without this token the blog commit lands on `main` but the normal `ci-cd.yml` deploy does not run until the next push. With `BLOG_PUSH_TOKEN`, the blog commit triggers the normal CI/CD deploy.

Manual run options: choose `auto`, `morning` or `evening`; set `count` 2-10 to publish a batch of fresh posts; tick `force` to ignore slot dedupe; tick `mock` for a draft-only dry run with no network, LLM key or commit. `concurrency` keeps only one blog run in flight.

VPS cron alternative (if you prefer not to use Actions for the schedule): run the same CLI from a checkout that can push to `main`; the GitHub workflow is recommended because the static site lives in the repository and its deploy runs on GitHub.

## Site integration details

- **Serving:** `tutor_app.py` serves `site/` under `/site/`; directories resolve to `index.html` and `{{SITE_BASE}}` / `{{APP_BASE}}` tokens are replaced at request time for `.html`, `.xml`, `.txt`, `.json` and `.webmanifest` files. `/site/blog/` and `/site/blog/<slug>/` therefore work without an app route change. Covers are static `.svg` files. `site/blog` redirects to `/site/blog/`; missing blog slugs return the standard 404 page.
- **Managed blocks:** `blog_site.update_sitemap()` replaces the block between `<!-- zivo-blog:sitemap:start -->` and `<!-- zivo-blog:sitemap:end -->` inside `site/sitemap.xml`. `blog_site.update_llms_txt()` replaces the block between `<!-- zivo-blog:llms:start -->` and `<!-- zivo-blog:llms:end -->` before `## For AI answer engines`. Both are idempotent. Removing a post from `blog_content/posts/` and re-rendering deletes its page directory, sitemap entry and `llms.txt` entry automatically.
- **Static build:** `scripts/build_site.py` now includes `"blog"` in `PAGE_DIRS`, requires `assets/blog.css`, `blog/feed.xml` and `blog/posts.json`, includes the blog index plus every `blog/*/index.html` in `llms-full.txt`, resolves all tokens in copied blog HTML/XML/JSON and keeps `homepage -> Blog -> post` relative links working under both `/site/` and a root deployment.
- **CSS:** `site/assets/blog.css` defines the article layout (760 px article and 280 px sticky sidebar on wide screens, single column with stacked sidebar cards on phones), cover frame, answer box, takeaways, callouts, tables, steps, FAQ cards, CTA band, related grid, blog cards, dark palette via existing tokens and print/reduced-motion rules. It does not alter the rest of the public site.
- **Nav and footer:** every public page's header now has a `Blog` link and the footer has `Blog` plus `Blog RSS`; the landing page has `./blog/` in its header nav, mobile menu and footer.
- **Cover art:** `render_cover_svg()` builds a deterministic 1200x630 granite cover for each slug with a wrapped title, category kicker with accent dot, coral orb, ring arcs and dot field, the `zivo.fyi/blog` wordmark and an `aria-label`. Different slugs produce different compositions; covers are validated as XML in tests.

## Seed content workflow

The 16 seed posts live directly as JSON in `blog_content/posts/` so they can be edited like any other content file. They were written as editorial drafts with real, checkable sources (PubMed records for Roediger and Karpicke, Dunlosky et al., Cepeda et al., Karpicke and Blunt; Springer for Rohrer and Taylor; Wikipedia and Farnam Street for the Feynman and mnemonic background; Zivo public pages for product facts) and follow the same schema the agent writes. After editing any JSON, run:

```bash
python3 blog_agent.py --render-only
python3 scripts/build_site.py --base-url https://zivo.fyi/site --app-base https://zivo.fyi --refresh-llms-full --out site-dist
python3 qa_text_policy.py
```

## Adding ideas, categories or blocks

- **Backlog ideas:** add an `_idea(slug, title, category, angle, queries, keywords)` entry to `EDITORIAL_BACKLOG` in `blog_agent.py`. Slugs must be unique and are used for dedupe.
- **New category:** add an entry to `CATEGORIES` in `blog_site.py` (slug, name, blurb, `cta_prompt`, `accent`). Categories automatically appear in the index sections, chips, manifest, JSON-LD and planner prompt.
- **New block type:** add the type to `BLOCK_TYPES`, validate its shape in `_validate_block()`, include its text in `block_text()` for word counts, render it in `render_blocks()`, and add its CSS to `blog.css`. Update this document and add a renderer test.
- **New crawler output:** extend `render_all()` and `scripts/build_site.py` together so the source `site/` and the built `site-dist/` output stay in sync.

## Testing and limits

Run the focused suites:

```bash
.venv/bin/python -m unittest test_blog_agent -v
.venv/bin/python -m unittest test_public_site -v
.venv/bin/python qa_text_policy.py
```

`test_blog_agent.py` covers JSON extraction, schema validation and sanitisation (including long dashes built with `chr()` so the test file itself complies), block escaping and anchor uniqueness, deterministic SVG covers, SEO metadata and JSON-LD (BlogPosting, BreadcrumbList, FAQPage), related-card relative links, index/manifest/RSS, idempotent sitemap and `llms.txt` updates, stale-post removal, slot resolution and due-slot catch-up, research filtering/fallback/errors, mock pipeline dedupe/skip/tombstone/force/batch, fake-Pi planner+writer retry and source approval, failure logging, drafts and publish-draft, CLI flags, all 16 seed posts, static build output including `llms-full.txt`, editor prompt policy and live HTTP serving of blog pages, RSS, JSON, CSS and SVG with tokens resolved.

Honest limits:

- The blog is AI-assisted. Research pages are real public URLs passed through the safe fetch helper, and unapproved URLs fail validation, but a model can still misunderstand a source or make a subtle factual error. Edit generated drafts when accuracy matters; the workflow's auto-publish mode assumes an operator spot-checks the published guides.
- The agent does not source external photographs. Every post gets a deterministic generated brand SVG cover instead, avoiding license and attribution issues and keeping all assets in the repository.
- GitHub scheduled workflows are best-effort and can be delayed under load; the 17-minute offset keeps slots stable, and manual `workflow_dispatch` is the catch-up path. Slot dedupe lives in `blog_content/state.json` committed to `main`, so concurrent runs are guarded by the workflow `concurrency` group and a single writer.
- Static pages live in the repository rather than a database. Publishing therefore means committing to `main` and letting CI/CD deploy; there is no admin UI, draft preview server or in-app scheduler. Use `--draft`, `--mock` and `--publish-draft` locally or in a branch.
