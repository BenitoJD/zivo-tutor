# Zivo Blog and editorial content agent

Zivo Blog is a static study-and-learning blog inside the public site at `/blog/` and `/site/blog/`. It ships with **22 published guides** (16 researched seed guides plus 6 live agent-written guides) across six categories and a **160-idea editorial backlog** (138 unused), plus an automated content agent that mirrors the Gracewood Industry blog agent: search the live web, source free licensed photos, plan a topic, write a human-toned guide grounded in the sources, validate it, render the static pages and update the crawler files. The editorial scope covers learning science, study methods, exam prep, AI tutors, classrooms and education technology, online learning and Zivo workflows. The agent runs on **Pi**, Zivo's only LLM runtime, twice a day through GitHub Actions.

Live pages:

| Path | What it is |
|---|---|
| `/site/blog/` | Editorial index: latest guide, category sections, topic chips, RSS link and a Zivo call to action |
| `/site/blog/<slug>/` | Individual guide with cover art, direct answer, key takeaways, structured blocks, FAQ, sources, citation line, related guides, sidebar table of contents and a Zivo CTA |
| `/site/blog/category/<slug>/` | Category hub for each of the six topic categories with its own canonical, `CollectionPage` + `BreadcrumbList` + `ItemList` JSON-LD, category intro, every guide in that category and cross-category links |
| `/site/blog/feed.xml` | RSS 2.0 feed for all published guides with `dc:creator`, `dc:date` and HTML `content:encoded` summaries |
| `/site/blog/posts.json` | Machine-readable manifest: slug, title, direct answer, takeaways, category, tags, dates, word count, sources and optional agent metadata |
| `/site/sitemap.xml` | Base pages plus a managed `zivo-blog:sitemap` block for the blog index, category hubs and every post, with `image:image` metadata (`image:loc`, `image:title`, `image:caption`) for covers, hero photos and inline photos |
| `/site/llms.txt` | Base guide plus a managed `zivo-blog:llms` Blog section with category hub links and every guide with excerpt, quick answer and updated date |
| `/site/llms-full.txt` | Regenerated plain-text guide that includes the blog index and every guide after the main pages, with a `Canonical URL:` line per page, external source links kept in citations and repeated blog chrome removed |

## What ships

Twenty-two published guides in `blog_content/posts/`: **16 researched seed guides** below plus **6 live agent-written guides** added on Command Code DeepSeek V4.1 Flash (`pi:command-code/deepseek/deepseek-v4.1-flash`): How to Study With an AI Tutor Without Letting It Do the Thinking; How to Learn a Language Faster: A Routine That Fits Your Day; How to Use an AI Tutor for Exam Prep Without Over-Reliance; How to Study With Audiobooks: Active Listening That Actually Sticks; What Is an AI Tutor? A Plain-Language Guide for Students and Teachers; and Zivo vs Anki: Where Spaced Review Fits Best. The live runs left 138 backlog ideas unused.

Seed guides:

- **Learning Science**: how to learn faster; active recall vs rereading; the Feynman technique; interleaving; remembering what you read; the forgetting curve; studying out loud.
- **Study Systems**: a spaced repetition schedule; making flashcards that work; study notes that help memory; how to focus while studying.
- **Exam Prep**: how to study for exams without cramming; how to make a study plan you will follow.
- **AI & Learning**: AI tutor vs chatbot and how to use AI so you actually learn.
- **Zivo Guides**: turning notes into a study system with Zivo; the 00 to 99 number peg system.
- **Education Technology**: the live guide What Is an AI Tutor?, plus 25 Education Technology backlog ideas covering AI tutors, adaptive learning, classroom tools, learning analytics, privacy, accessibility, online courses and edtech evaluation.

Every guide has its own deterministic 1200x630 SVG cover (`site/blog/<slug>/cover.svg`), a direct-answer box, key takeaways, structured content blocks (paragraphs, headings, lists, callouts, tables, steps, quotes and FAQ), sources, a visible published date, updated date and cite-this-guide line, linked author and category breadcrumb, `Organization` + `WebSite` + `Blog` + `WebPage` + `BreadcrumbList` + `BlogPosting` + `FAQPage` + `HowTo` JSON-LD (with `speakable` selectors) when applicable, Open Graph and Twitter cards, no ad or tracking scripts, and relative navigation shared with the wider site. Each category has a hub page at `/site/blog/category/<slug>/`; the index links to those hubs, and every guide links to its category hub, author page and canonical citation.

The blog is linked from the primary header and footer of every public page (`Blog` in the header; `Blog` and `Blog RSS` in the footer) and from the landing page header, mobile menu and footer.

## Files

| File | Role |
|---|---|
| `blog_content/posts/<slug>.json` | Source of truth for each article. Structured, human-editable JSON; the renderer validates it on every run. |
| `blog_content/state.json` | Created on the first real agent run: slot records (`YYYY-MM-DD:morning`) and a trimmed run log (success, skipped, failed) used for dedupe and audit. |
| `blog_content/drafts/<slug>.json` | Drafts from `--draft` or `--mock`; not rendered into `site/blog/` until published. |
| `blog_site.py` | Schema validation and normalisation, block renderer, post/index/category HTML, SEO and GEO structured data, SVG cover art, RSS, manifest, sitemap with image metadata and `llms.txt` updaters, and `render_all()`. Also runnable as a small renderer CLI. |
| `blog_agent.py` | Editorial agent: backlog, slot resolution, keyless web research via `web_research.py`, planner/writer prompts, strict JSON parsing and repair retries, source approval, free image sourcing orchestration, drafts, backfill, CLI and state. Calls Pi through `tutor_harness.run_blog_writer`. |
| `blog_images.py` | Free keyless image search: Openverse (CC0/PDM) then Wikimedia Commons (CC0/public domain), safe download validation, license/MIME/size filtering, SHA-256 and URL uniqueness, dimensions and credit metadata, query expansion. Fully offline/mockable for tests. |
| `harness/prompts/blog_system.md` | Static editorial system prompt passed to Pi (rules, Zivo facts, voice and accuracy constraints). |
| `tutor_harness.py` | Adds `BLOG_SYSTEM_FILE`, `set_blog_system_prompt()`, `pi_blog_available()` and `run_blog_writer()`, an isolated Pi turn with no built-in tools, skills, MCP or tutor session. |
| `site/assets/blog.css` | Blog-only editorial styles loaded after `site.css` and `clarity.css`; Instrument Serif display headings, Inter body text, a centered reading column with a quiet contents rail, borderless story cards and the existing Clarity tokens, dark-mode variables and responsive breakpoints. |
| `.github/workflows/blog-agent.yml` | Twice-daily and manual workflow: installs dependencies, runs the agent, refreshes `llms-full.txt`, runs the text policy check and commits the published content to `main`. |
| `test_blog_agent.py` | Unit, pipeline, renderer, SEO/GEO schema and category hub, image integration, seed-library, build and HTTP route tests. |
| `test_blog_images.py` | Mocked Openverse/Wikimedia API and download tests for license filtering, duplicate exclusion, redirect/size/MIME safety, rate-limit fallback and provider selection. |

## How the agent pipeline works

1. **Pick the next idea.** The backlog has 160 unique ideas with a slug, category, angle, search-style queries and keywords across Learning Science, Study Systems, Exam Prep, AI & Learning, Education Technology and Zivo Guides. `next_backlog_idea()` skips ideas already written (matched by backlog slug, title similarity or agent metadata) so posts are not duplicated. `--topic "..."` writes about any explicit learning or education technology topic now, and `--open` lets the planner choose a timely topic from live learning and edtech research instead of the backlog. `--list-backlog` shows the remaining queue.
2. **Research the live web.** `collect_research()` calls Zivo's existing keyless `web_research.search_web()` across the idea's queries in parallel, filters social/video/app and blocked domains, keeps only trusted source families (`TRUSTED_SOURCE_DOMAINS`: `.edu`, `.gov`, `.int` and academic suffixes; PubMed/NCBI/NIH, Wikipedia/Wikimedia, SAGE/Springer/Nature/Science, established learning publications such as The Learning Scientists, Retrieval Practice, Farnam Street, Ness Labs, Fluent in 3 Months, Derek Sivers, plus education publications such as EdSurge, Inside Higher Ed, EdWeek, The Hechinger Report, Chalkbeat, UNESCO, OECD, ISTE, arXiv and Zivo's own pages), scores education relevance and dedupes URLs. It then fetches approved direct URLs only through `web_research.research(query="", urls=...)` (safe public URL checks, timeouts and a 24,000 character evidence brief), so extra search results from unknown domains cannot slip in. If trusted pages cannot be read, their search snippets become a clearly labelled fallback brief. If search returns no trusted source at all, `collect_research()` returns an empty approved brief and the writer produces a source-free guide from well-established general study advice. Unknown blogs, content farms, AI tool landing pages and affiliate URLs are never approved as sources. If the web search itself returns nothing, the run fails and is logged for retry.
3. **Plan.** Pi receives the research signals, the current idea, up to 24 unused backlog ideas, existing titles, category slugs and today's date, and returns a strict JSON plan: topic, angle, why now, category, keywords, follow-up queries and source URLs.
4. **Follow up if needed.** Any fresh follow-up queries from the plan trigger up to two more searches and merge new sources into the brief (capped at ten sources and the context budget).
5. **Write.** Pi receives the plan, approved source list, evidence brief, existing titles and slugs, the category list and the exact article schema. The prompt asks for 1,100 to 1,600 words of body content, four to seven H2 sections, question-style H2s for GEO, one FAQ block, a table, a list, a callout or steps, plus standalone quick-answer and key-takeaway fields, SEO/GEO fields, an app CTA prompt and two to five approved source URLs. The prompt forbids duplicate headings, including a manual heading block right before the FAQ block, and asks for a numbered steps procedure that can feed `HowTo` schema.
6. **Validate and repair.** `parse_json_object()` handles fenced JSON or surrounding prose. `article_to_post()` approves only URLs that came from the research source list, fills deterministic metadata and calls `blog_site.validate_post()`. Invalid replies get up to three attempts with the exact validation errors appended to the prompt; a failed run records the error in `state.json` and exits non-zero.
7. **Store and render.** A published post is written to `blog_content/posts/<slug>.json`, then `blog_site.render_all()` writes every post page and cover, category hub pages, the index, RSS, manifest and managed sitemap and `llms.txt` blocks. `scripts/build_site.py --refresh-llms-full` regenerates `site/llms-full.txt`.

Slot resolution uses the local `ZIVO_BLOG_TIMEZONE` (default `Asia/Kolkata`): morning at 06:00, evening at 18:00. A morning run before 06:00 resolves to the previous day's evening occurrence; an explicit `--slot` resolves to the most recent occurrence at or before now. One successful run per `YYYY-MM-DD:slot` is enforced by `state.json`; a deleted post's slot remains a tombstone (it is not regenerated automatically). `--force` writes another post for the slot, and `--count N` writes a batch using distinct `:batch:<n>` keys.

## Free image search (keyless, like Gracewood)

Every new post automatically searches for two free, attribution-free photos through `blog_images.py`:

1. **Openverse** (`https://api.openverse.org/v1/images/`, no API key): requests CC0 and Public Domain Mark (`cc0,pdm`) wide images, ranks results by query-term overlap and landscape/area preference, rejects stickers, illustrations, clipart, charts, maps, screenshots, prints and other non-photo results, strips excluded/used URLs and downloads validated candidates.
2. **Wikimedia Commons** (`https://commons.wikimedia.org/w/api.php`, no API key): searches `filetype:bitmap`, accepts only CC0, Public Domain, PD, no-restrictions and copyrighted-free-use licences, rejects CC BY/SA/NC/ND and artwork/print/caricature categories, skips archive scans dated before 1970, prefers modern photos by date and landscape size, and downloads the 1600 px thumbnail first.
3. **Fallback**: if both services fail or return nothing unique, the post keeps its deterministic 1200x630 `cover.svg` instead of failing. A partial result (hero only or inline only) is allowed.

Safeguards:

- URLs are checked with `web_research.validate_public_url` (SSRF guard: public http/https only, private/local hosts rejected), redirects are re-validated on every hop up to 4 hops, responses must be `image/jpeg`, `image/png` or `image/webp`, content length and streamed bytes are capped (default 8 MB), and tiny/empty payloads are rejected.
- Every download gets a SHA-256 `content_hash`; each candidate's source URL and hash are checked against every existing post and draft, and must be unique across all posts. `blog_content` stores the source URL, credit, licence, provider, dimensions and hash in the post JSON (and in `site/blog/posts.json`), while public pages show the photo and caption without credit lines, matching Gracewood's attribution-free policy. Only CC0/PDM/public-domain images are accepted, so no visible attribution is required.
- The article prompt asks the writer for two distinct concrete photograph queries (`hero_image_query`, `inline_image_query`) and `inline_image_caption`, with explicit rules to avoid text, signage, screenshots, charts, diagrams, infographics, maps, logos, stickers or illustrations. If the model omits them, category-specific fallback queries and generic study-desk/classroom queries are used.
- Rendered posts use the hero photo in `.blog-cover.blog-cover-photo`, the inline photo as a `.blog-figure` inserted before the second `<h2>` in the prose, the photo URL for `og:image`/Twitter image and `BlogPosting.image`/`primaryImageOfPage` JSON-LD (with dimensions), and hero photos on blog index cards. Posts without photos keep the SVG cover and card image. The SVG cover is always generated as a fallback.
- Existing posts without images can be backfilled with `python3 blog_agent.py --backfill-images` (optional `--backfill-limit N`), which searches, downloads, validates uniqueness, updates post JSON and re-renders the site. `--no-images` or `ZIVO_BLOG_IMAGES=0` skips photos for one run; `ZIVO_BLOG_IMAGE_PROVIDER` can force `openverse`, `wikimedia` or `none`; `ZIVO_BLOG_IMAGE_LICENSES` defaults to `cc0,pdm`; `ZIVO_BLOG_IMAGE_MAX_BYTES` defaults to 8,000,000.

The first live test run on this environment verified:
- `blog_images.search_wikimedia` downloaded modern CC0 photos (for example `File:Half-closed laptop (Unsplash).jpg` by Luca Bravo and `File:Laptop_and_books_(Unsplash).jpg` by Kari Shea) and wrote them as hero and inline files for `zivo-vs-anki-where-spaced-review-fits`, with credits, licences, dimensions and verified hashes.
- Openverse was temporarily rate-limited on the local IP after early probes (HTTP 429), so the automatic Wikimedia fallback and modern-photo filtering carried the first image runs; later backfill calls reached Openverse too and added stock-snap CC0 photos alongside Wikimedia public-domain and CC0 photos. On a fresh GitHub Actions runner the Openverse path is tried first as designed.
- `--backfill-images` searched all 21 older posts across repeated passes and added attribution-free hero and/or inline photos to 17 of the 22 published posts (16 with both hero and inline; 33 unique photos in total, 23 from Wikimedia and 10 from Openverse stock photos); the remaining posts keep the deterministic SVG covers where no suitable unused photo could be found. All stored image source URLs and SHA-256 hashes are unique and every downloaded file passed MIME, size and public-URL validation.

## SEO and GEO

The blog is built to be readable by search engines and by generative answer engines as plain static HTML with no JavaScript required.

On-page and structured data:

- Every article has a unique meta title and description, canonical URL, one H1, Open Graph and Twitter card, `article:published_time`, `article:modified_time`, `article:author`, `article:section` and `article:tag` meta, and `max-image-preview:large`, `max-snippet:-1` and `max-video-preview:-1` robots directives.
- The JSON-LD `@graph` on every article defines its own `Organization` (Zivo with logo and GitHub `sameAs`), `WebSite`, `Blog`, `WebPage`, `BreadcrumbList` (Home > Blog > Category > Article), `BlogPosting` (author team, publisher, dates, image, `isAccessibleForFree`, copyright, `about` topics, `keywords`, `wordCount`, `timeRequired`, `citation`, `speakable` selectors) and `FAQPage`. Posts with a steps block also get a `HowTo` node whose steps match the visible procedure. All `@id` references resolve inside the same graph.
- FAQ blocks render a single question heading even when the source JSON also contains a heading block directly before the FAQ. The heading text from that preceding block is used as the FAQ section heading, avoiding duplicate H2s and duplicate table-of-contents entries.
- Visible byline, author link, category chip link, `Published` and `Updated` time elements, and a `Cite this guide` line with the author, linked title and updated date make the page easy to cite and date.
- Related guides rank shared tags first, then same category, then recency; category hub pages link across all six categories and back to the blog index.
- The index has `Blog`, `WebPage`, `BreadcrumbList`, article `ItemList` and category `ItemList` JSON-LD. Category hubs have `CollectionPage`, `BreadcrumbList`, `ItemList` and shared Organization/WebSite/Blog nodes with unique titles, descriptions and canonicals.
- Every guide links to its category hub from the breadcrumb and category chip, and the index links each category section to its hub. Category hub pages link every guide in that category and all other category hubs.

Crawler and answer-engine files:

- `site/sitemap.xml` lists the blog index, category hubs and every post with `lastmod`; it also declares the image sitemap namespace and adds `image:image` entries for each post cover plus inline image with title and caption.
- `site/blog/feed.xml` is RSS 2.0 with `atom:link`, `dc:creator`, `dc:date`, category and HTML `content:encoded` (quick answer, key takeaways and link).
- `site/llms.txt` lists the blog, RSS, manifest, all category hubs and every guide with excerpt, quick answer and updated date.
- `site/llms-full.txt` keeps a `Canonical URL:` line per page, preserves external source URLs in citations, skips the repeated blog sidebar, related-card grid and CTA band, and includes every article after the main site pages.
- `site/blog/posts.json` adds `category_path`, `category_url`, category `post_count` and every post's image metadata.
- `robots.txt` explicitly allows Googlebot, Bingbot, GPTBot, OAI-SearchBot, ChatGPT-User, ClaudeBot, Claude-SearchBot, PerplexityBot, Google-Extended, Applebot-Extended, CCBot and generic crawlers, with the sitemap URL.

Content and prompt:

- The editorial prompt asks for an answer-first `quick_answer` that stands alone, self-contained `key_takeaways`, exact topic wording in the title, first paragraph and at least one H2, question-style H2 headings, explicit method and tool names, direct FAQ answers and a numbered steps block for `HowTo`.
- Quick answers, key takeaways, FAQ answers, steps, source links, category blurbs and the site-promotion CTA stay visible in the static HTML, so answer engines can quote them without running scripts.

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
  "hero_image_query": "optional concrete photograph search phrase",
  "inline_image_query": "optional second photograph search phrase",
  "inline_image_caption": "optional short caption for the inline photo",
  "hero_image": {"file": "hero-slug-ab12cd34.jpg", "alt": "...", "caption": "...", "credit": "...", "license": "CC0 1.0", "source_url": "https://...", "content_hash": "sha256...", "width": 1600, "height": 1067, "provider": "openverse"},
  "inline_image": {"file": "inline-slug-ab12cd34.jpg", "alt": "...", "caption": "...", "credit": "...", "license": "Public domain", "source_url": "https://...", "content_hash": "sha256...", "width": 1600, "height": 1067, "provider": "wikimedia"},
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

# Write about a specific learning or education technology topic now
# (uses its own :topic: slot key so the normal scheduled slot stays free)
python3 blog_agent.py --topic "How teachers can use AI lesson planning tools"

# Let the planner pick a timely topic from live learning and edtech research
python3 blog_agent.py --open

# Search free photos for existing posts that have no hero/inline photos yet
python3 blog_agent.py --backfill-images
python3 blog_agent.py --backfill-images --backfill-limit 3

# Generate without photos for one run (SVG covers stay)
python3 blog_agent.py --no-images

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
| `ZIVO_BLOG_IMAGES` | `1` | Set `0`/`false` to disable free photo search for a run |
| `ZIVO_BLOG_IMAGE_PROVIDER` | `internet` | `internet` (Openverse then Wikimedia), `openverse`, `wikimedia` or `none` |
| `ZIVO_BLOG_IMAGE_LICENSES` | `cc0,pdm` | Openverse licence codes to accept |
| `ZIVO_BLOG_IMAGE_MAX_BYTES` | `8000000` | Per-image download cap |
| `ZIVO_LLM_PROVIDER` / `ZIVO_LLM_MODEL` | `amr-link` / `deepseek-v4.1-flash-eco-1214` | AMR Link DeepSeek V4.1 Flash Eco; all LLM calls resolve to this model |
| `AMR_LINK_API_KEY` | unset | AMR Link credential read by `llm_models.provider_env()` (`AMR_API_KEY` / `ZIVO_AMR_API_KEY` aliases also work) |

The agent uses `tutor_harness.run_blog_writer()`, which checks `pi_blog_available()` (Pi binary, the written `blog_system.md` prompt and a provider key) and runs Pi with `--no-builtin-tools --no-skills --no-mcp --no-extensions --offline`. Research is done separately by `web_research.py`, so Pi never needs a browser tool during the blog turn.

## GitHub Actions automation

`.github/workflows/blog-agent.yml` runs at **00:47 UTC (06:17 IST)** and **12:47 UTC (18:17 IST)** and on manual dispatch. It installs Python dependencies and the Pi harness (`npm ci` in `harness/`), chooses the slot from the schedule or inputs, runs `python blog_agent.py`, refreshes `site/llms-full.txt` with `scripts/build_site.py --refresh-llms-full`, runs `qa_text_policy.py`, then commits `blog_content/`, `site/blog/`, `site/sitemap.xml`, `site/llms.txt` and `site/llms-full.txt` to `main`.

Repository secrets to add under **Settings -> Secrets and variables -> Actions**:

- `AMR_LINK_API_KEY` - required for real runs (aliases `AMR_API_KEY` / `ZIVO_AMR_API_KEY`). Every LLM call uses AMR Link `amr-link` / `deepseek-v4.1-flash-eco-1214`.
- `BLOG_PUSH_TOKEN` (optional, recommended) - a fine-grained personal access token with `contents: write` on this repository. Commits pushed with the default `GITHUB_TOKEN` do not trigger other workflows because of GitHub's recursion guard, so without this token the blog commit lands on `main` but the normal `ci-cd.yml` deploy does not run until the next push. With `BLOG_PUSH_TOKEN`, the blog commit triggers the normal CI/CD deploy.

Manual run options: choose `auto`, `morning` or `evening`; set `count` 2-10 to publish a batch of fresh posts; fill `topic` with any learning or education technology subject (overrides the backlog and uses a manual `:topic:` slot key); tick `open_discovery` to let the planner choose a timely topic from live learning and edtech research; tick `force` to ignore slot dedupe; tick `mock` for a draft-only dry run with no network, LLM key or commit. `concurrency` keeps only one blog run in flight.

VPS cron alternative (if you prefer not to use Actions for the schedule): run the same CLI from a checkout that can push to `main`; the GitHub workflow is recommended because the static site lives in the repository and its deploy runs on GitHub.

## Site integration details

- **Promotion at the end of every article:** the final CTA band inside every article and the blog index ends with `.blog-cta-site`: "Open Zivo free at zivo.fyi. Google sign-in, daily quotas and no subscription during early access. Zivo is a study aid and can be wrong; verify what matters." The CTA buttons carry study-intent `?q=` links into the hosted app (`{{APP_BASE}}`) while the site link points to `https://zivo.fyi`.
- **Serving:** `tutor_app.py` serves `site/` under `/site/`; directories resolve to `index.html` and `{{SITE_BASE}}` / `{{APP_BASE}}` tokens are replaced at request time for `.html`, `.xml`, `.txt`, `.json` and `.webmanifest` files. `/site/blog/`, `/site/blog/<slug>/` and `/site/blog/category/<slug>/` therefore work without an app route change. Covers and photos are static files. `site/blog` redirects to `/site/blog/`; missing blog slugs return the standard 404 page.
- **Managed blocks:** `blog_site.update_sitemap()` replaces the block between `<!-- zivo-blog:sitemap:start -->` and `<!-- zivo-blog:sitemap:end -->` inside `site/sitemap.xml`, adds the `xmlns:image` namespace once, and emits category hubs, posts and image metadata. `blog_site.update_llms_txt()` replaces the block between `<!-- zivo-blog:llms:start -->` and `<!-- zivo-blog:llms:end -->` before `## For AI answer engines` and includes category hubs, excerpts, quick answers and updated dates. Both are idempotent. Removing a post from `blog_content/posts/` and re-rendering deletes its page directory, sitemap entry and `llms.txt` entry automatically; empty categories lose their hub directory and sitemap entry.
- **Static build:** `scripts/build_site.py` includes `"blog"` in `PAGE_DIRS`, requires `assets/blog.css`, `blog/feed.xml` and `blog/posts.json`, copies category hub pages automatically, includes the blog index plus every `blog/*/index.html` in `llms-full.txt` with canonical URLs, skips repeated blog sidebar, related-card grid and CTA chrome in the plain-text guide, resolves all tokens in copied blog HTML/XML/JSON and keeps relative links working under both `/site/` and a root deployment.
- **CSS and editorial layout:** `site/assets/blog.css` defines a premium magazine-style system inspired by Medium and modern editorial products: Instrument Serif display headlines with Inter body text, a 690 px article column with a quiet sticky contents rail and editorial note on wide screens (contents moves below the article on phones), borderless story cards, a featured split story, clean answer panel, takeaways, callouts, tables, steps, FAQ, dark-granite CTA band, related grid, dark palette via existing tokens and print/reduced-motion rules. It does not alter the rest of the public site.
- **Nav and footer:** every public page's header now has a `Blog` link and the footer has `Blog` plus `Blog RSS`; the landing page has `./blog/` in its header nav, mobile menu and footer.
- **Cover art:** `render_cover_svg()` builds a deterministic 1200x630 granite cover for each slug with a wrapped title, category kicker with accent dot, coral orb, ring arcs and dot field, the `zivo.fyi/blog` wordmark and an `aria-label`. Different slugs produce different compositions; covers are validated as XML in tests.
- **Photos:** when `hero_image` / `inline_image` metadata is present, the hero photo replaces the SVG cover in `.blog-cover.blog-cover-photo`, the inline photo is inserted into the prose as `.blog-figure`, `og:image`/Twitter and JSON-LD use the photo URL and dimensions, index and category cards use the hero photo, and the sitemap lists the cover plus inline image with title and caption. The original file sits under `site/blog/<slug>/`; `render_all()` preserves it and the static build copies it into `site-dist/`. Test coverage asserts the HTTP route serves the binary with an image content type.

## Seed content workflow

The 16 seed posts and the live agent guides live directly as JSON in `blog_content/posts/` so they can be edited like any other content file. Seed guides cite real, checkable sources (PubMed records for Roediger and Karpicke, Dunlosky et al., Cepeda et al., Karpicke and Blunt; Springer for Rohrer and Taylor; Wikipedia and Farnam Street for the Feynman and mnemonic background; Zivo public pages for product facts). The six live guides were drafted by the agent on Command Code DeepSeek V4.1 Flash, then editorially checked to keep only trusted sources (PubMed, PubMed Central, Wikipedia, Ness Labs, Fluent in 3 Months, Derek Sivers, Nature-linked PubMed records and Zivo pages) and remove source-farm or affiliate references. All 22 follow the same schema the agent writes, and live posts with photos store the photo metadata described above. After editing any JSON, run:

```bash
python3 blog_agent.py --render-only
python3 scripts/build_site.py --base-url https://zivo.fyi/site --app-base https://zivo.fyi --refresh-llms-full --out site-dist
python3 qa_text_policy.py
```

## Adding ideas, categories or blocks

- **Backlog ideas:** add an `_idea(slug, title, category, angle, queries, keywords)` entry to `EDITORIAL_BACKLOG` in `blog_agent.py`. Slugs must be unique and are used for dedupe.
- **New category:** add an entry to `CATEGORIES` in `blog_site.py` (slug, name, blurb, `cta_prompt`, `accent`). Categories automatically appear in the index sections, category hub pages, sitemap, chips, manifest, JSON-LD, `llms.txt` and planner prompt.
- **New block type:** add the type to `BLOCK_TYPES`, validate its shape in `_validate_block()`, include its text in `block_text()` for word counts, render it in `render_blocks()`, and add its CSS to `blog.css`. Update this document and add a renderer test.
- **New crawler output:** extend `render_all()` and `scripts/build_site.py` together so the source `site/` and the built `site-dist/` output stay in sync.

## Testing and limits

Run the focused suites:

```bash
.venv/bin/python -m unittest test_blog_agent -v
.venv/bin/python -m unittest test_public_site -v
.venv/bin/python qa_text_policy.py
```

`test_blog_images.py` covers Openverse and Wikimedia license/MIME/URL filtering, non-photo and historical-print rejection, thumbnail downloads, rate-limit fallback, duplicate hash/source exclusion, redirect/SSRF/size validation, query expansion and provider/disable env selection. `test_blog_agent.py` (40 tests) covers JSON extraction, schema validation and sanitisation (including long dashes built with `chr()` so the test file itself complies), image metadata validation and photo hero/inline rendering, block escaping and anchor uniqueness, duplicate FAQ heading handling, deterministic SVG covers, SEO and GEO metadata and JSON-LD (Organization, WebSite, Blog, CollectionPage, BlogPosting, BreadcrumbList, FAQPage, HowTo, Speakable, resolved local @id references), visible byline and updated dates, cite-this-guide line, category hub rendering and links, image sitemap metadata, RSS `content:encoded` and `dc:creator`, index/manifest/RSS, idempotent sitemap and `llms.txt` updates with quick answers, stale-post and category cleanup, slot resolution and due-slot catch-up, research filtering, trusted domain checks, snippet fallback, no-source fallback and errors, mock pipeline dedupe/skip/tombstone/force/batch, fake-Pi planner+writer retry and source approval, topic override and open discovery modes with manual slot keys, guess-category helpers, edtech backlog coverage, pipeline image fetch/fallback/backfill/draft-publish integration, CLI flags, all 22 published posts, static build output including category pages and `llms-full.txt` canonical URLs, editor prompt policy and live HTTP serving of blog pages, category hubs, images, RSS, JSON, CSS and SVG with tokens resolved. `test_public_site.py` (18 tests) covers the site pages, sitemap with category hubs and image metadata, `llms.txt` category links and quick answers, and cleaned `llms-full.txt`. The focused blog and public-site suites total 94 tests.

Honest limits:

- The blog is AI-assisted. Research pages are real public URLs passed through the safe fetch helper, and unapproved URLs fail validation, but a model can still misunderstand a source or make a subtle factual error. Edit generated drafts when accuracy matters; the workflow's auto-publish mode assumes an operator spot-checks the published guides.
- Free image search is keyless and license-filtered (Openverse CC0/PDM plus Wikimedia CC0/public domain), so every photo is safe to show without a visible credit line while source, credit, licence and hash metadata stay in post JSON and the manifest. Openverse has an anonymous per-IP rate limit; the automatic Wikimedia fallback and modern-photo ranking keep the pipeline working on a throttled IP, and the SVG cover fallback ensures a photo failure never fails a post. The backfill CLI is the way to add photos to older posts; some specialised queries may find no suitable attribution-free photo, in which case the cover remains.
- GitHub scheduled workflows are best-effort and can be delayed under load; the 17-minute offset keeps slots stable, and manual `workflow_dispatch` is the catch-up path. Slot dedupe lives in `blog_content/state.json` committed to `main`, so concurrent runs are guarded by the workflow `concurrency` group and a single writer.
- Structured data, canonical URLs, sitemaps, RSS and `llms.txt` improve crawlability and answer-engine understanding, but rich results and AI citations are never guaranteed. The JSON-LD stays tied to visible page content and source evidence; review it when search-engine policies change.
- Static pages live in the repository rather than a database. Publishing therefore means committing to `main` and letting CI/CD deploy; there is no admin UI, draft preview server or in-app scheduler. Use `--draft`, `--mock` and `--publish-draft` locally or in a branch.
