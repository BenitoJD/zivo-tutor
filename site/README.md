# Zivo public site (SEO + GEO)

This folder is a crawlable, server-rendered public site for Zivo - separate from the tutor app in `web/index.html`. It is plain HTML and CSS with structured data, answer-first content and AI-crawler files, so search engines and generative answer engines can read it without executing JavaScript. Zivo itself is a voice-first AI tutor hosted at https://zivo.fyi behind Google OAuth sign-in.

## Pages

| Path | Search / answer intent | Structured data |
|---|---|---|
| `index.html` | What is Zivo? Voice-first AI tutor hosted at zivo.fyi, on-device speech (browser TinyASR + browser NeuTTS Mini 1, local server models for uploads/narration) and Pi model plans | Organization, Person, WebSite, WebApplication + SoftwareApplication, WebPage, FAQPage, SpeakableSpecification |
| `how-it-works/index.html` | How Zivo teaches: loop, study blocks, spaced review, in-browser TinyASR WebAssembly + browser NeuTTS Mini 1 speech, server narration, documents-first retrieval | WebPage, BreadcrumbList, HowTo |
| `compare/index.html` | Zivo vs AI chatbots / flashcard apps / when not to use it | WebPage, BreadcrumbList |
| `pricing/index.html` | Free early-access hosted workspace, daily quotas and no-subscription commitment | WebPage, BreadcrumbList |
| `faq/index.html` | 20 direct Q&As on setup, Google sign-in, privacy, connectivity, speech and spaced review | WebPage, BreadcrumbList, FAQPage |
| `privacy/index.html` | What stays in your PostgreSQL workspace, what leaves it for Pi model calls, browser/server on-device speech details, controls and honest limits | WebPage, BreadcrumbList |
| `terms/index.html` | Plain-language terms for hosted early access: as-is study aid, acceptable use, content, quotas and providers | WebPage, BreadcrumbList |
| `about/index.html` | Why Zivo exists, design principles, 17 workspace pages, architecture and honest early-access status | AboutPage, BreadcrumbList |
| `contact/index.html` | GitHub issue support route, usage guides and how to report sensitive privacy or security concerns safely | ContactPage, BreadcrumbList |
| `blog/index.html` | Zivo Blog index: latest guide, category sections for learning science, study systems, exam prep, AI learning, education technology and Zivo guides | Organization, WebSite, Blog, WebPage, BreadcrumbList, ItemList |
| `blog/category/<slug>/index.html` | Category hub: canonical, category intro, every guide in that category and cross-category links | Organization, WebSite, Blog, CollectionPage, BreadcrumbList, ItemList |
| `blog/<slug>/index.html` | Individual guide: direct answer, key takeaways, structured blocks, FAQ, sources, citation line, updated dates, related guides, cover art and Zivo CTA | Organization, WebSite, Blog, WebPage, BreadcrumbList, BlogPosting, FAQPage, HowTo, Speakable |
| `mcq/index.html` | MCQ explainer hub: every exam-style MCQ with answers, grouped by subject and topic | Organization, Person, WebSite, WebApplication, CollectionPage, BreadcrumbList, ItemList |
| `mcq/topic/<slug>/index.html` | Topic hub: topic-scoped MCQ list, short scope summary and links to every question page | Organization, Person, WebSite, WebApplication, CollectionPage, BreadcrumbList, ItemList |
| `mcq/<slug>/index.html` | Individual MCQ explainer: direct answer, interactive self-check, option-by-option notes, "how this question works" study note, memory takeaway, related MCQs and Zivo MCQ prep CTA | Organization, Person, WebSite, WebApplication, WebPage, BreadcrumbList, BlogPosting, Quiz, Question, Answer |

Supporting files: `robots.txt` (explicitly allows search + AI crawlers, including `Content-Signal: search=yes, ai-input=yes, ai-train=yes`, and disallows private/app-only paths such as `/api/`, `/auth/`, `/login`, `/share/`, `/file-share/`, `/calendar.ics` and `/vendor/neutts/models/` for every crawler group), `sitemap.xml` (includes category hubs and `image:image` metadata for covers, hero photos and inline photos), `llms.txt` (category hubs plus quick answers, updated dates and stable entity identifiers per guide), `llms-full.txt` (generated plain-text guide with `Canonical URL:` lines, source links and clean article text, including the blog index and every guide), `404.html`, `blog/feed.xml` (RSS with `content:encoded` summaries), `blog/posts.json`, `blog/<slug>/cover.svg`, `blog/<slug>/<hero-or-inline-photo>.jpg|png|webp` from the free keyless image search, and `assets/` (`site.css`, `landing.css`, `clarity.css` loaded last on every page for the shared Zivo Clarity design system, `blog.css`, `mcq.css`, `landing.js`, `mcq.js`, `landing-*.webp`, `favicon.svg`, `favicon.ico`, `og-image.png`, `apple-touch-icon.png`, `logo-512.png`).

The blog is generated and maintained by the editorial agent in `blog_agent.py` + `blog_site.py` from structured JSON in `blog_content/posts/`; see `docs/blog.md` for the pipeline, schema, CLI, GitHub Actions workflow and editorial rules. `sitemap.xml` and `llms.txt` carry managed blog blocks (`zivo-blog:sitemap` and `zivo-blog:llms` markers) updated by `blog_site.render_all()`. The MCQ explainer pages are generated from `catalog_seed.json` by `mcq_site.py` + `mcq_public.py` (every published MCQ gets a curated `slug` in the seed JSON and a static page at `mcq/<slug>/index.html`), with managed `zivo-mcq:sitemap` and `zivo-mcq:llms` blocks; the in-app MCQ prep API exposes `slug` and `public_url` on each question so the question card links to its explainer, and the question page has its own interactive self-check, explanation and Zivo MCQ prep CTA. Re-run `python3 mcq_site.py` after changing the MCQ seed, then refresh `llms-full.txt` with `scripts/build_site.py --refresh-llms-full`. Header and footer navigation on every page links to `blog/`, the footer adds `mcq/`, and the landing page header, mobile menu, FAQ links and footer link to `./blog/` and `./mcq/`.

## Routes and static build

In hosted mode (Google auth enabled), signed-out visits to `/` redirect to `/site/` so the landing page is the front door; root requests with app intent (`?q=`, `?page=`, `?capture=`) go to `/login?next=...` instead so the study prompt, page or capture survives sign-in. Signed-in visitors to `/` still open the workspace, and local single-user mode keeps `/` on the app for development. The hosted app server serves the public site under `/site/` and mirrors the crawler and identity files at the root: `/robots.txt`, `/sitemap.xml`, `/llms.txt`, `/llms-full.txt`, `/favicon.svg`, `/favicon.ico`, `/og-image.png`, `/apple-touch-icon.png` and `/logo-512.png`. The static build mirrors the same files at the root of `site-dist/`. `/site` redirects to `/site/`; directories get trailing-slash redirects; unknown `/site/...` paths return the flat 404 page (HTTP 404); path traversal is rejected.

The source pages use `{{SITE_BASE}}` tokens for canonical URLs, Open Graph, JSON-LD, sitemap, robots and llms files, and `{{APP_BASE}}` tokens for hosted-app CTA links that carry study intent (`?q=...` or `?page=...`). Build a static folder with the tokens resolved to the hosted origins:

```bash
python3 scripts/build_site.py --base-url https://zivo.fyi/site --app-base https://zivo.fyi --refresh-llms-full --out site-dist
```

`--app-base` defaults to `ZIVO_APP_URL` when set, otherwise to `--base-url` with a trailing `/site` removed. Outputs `site-dist/` with `index.html` at the root, `how-it-works/index.html`, etc. Hosted-app CTAs open the app with a useful prompt (for example `/?q=Explain%20one%20topic%20I%20am%20studying%20clearly`, `/?q=Quiz%20me%20on%20one%20topic%20I%20am%20studying` on How it works, or `/?page=help` on Contact) instead of a bare origin.

The hosted zivo.fyi site is served under `/site/` with `ZIVO_PUBLIC_URL=https://zivo.fyi/site`. `site-dist/` is git-ignored.

### Environment variables on the app server

| Variable | Purpose | Default |
|---|---|---|
| `ZIVO_PUBLIC_URL` | Public origin of this site. Used for `{{SITE_BASE}}` in canonical/OG/JSON-LD/sitemap/robots/llms files. Production uses `https://zivo.fyi/site`. | `http://<request host>/site` |
| `ZIVO_APP_URL` | Public origin of the app page (`/`). Used for `{{APP_BASE}}` in the app head's canonical, Open Graph and JSON-LD tags, and for hosted-app CTA links on the public site. Production uses `https://zivo.fyi`. | `http://<request host>` |

`X-Forwarded-Proto: https` is honoured when deriving the request origin behind a TLS-terminating proxy. Host headers are sanitized before being inserted into any page, and only loopback/configured allowed hosts pass the API Host guard.

## SEO checklist

- Unique title + meta description + one H1 per page; canonical URL on every page.
- Semantic landmarks (`header`, `nav`, `main`, `footer`), skip link, breadcrumb navigation, descriptive internal links and a 404 page that returns HTTP 404.
- Open Graph + Twitter card tags with a 1200×630 PNG (`assets/og-image.png`); favicon SVG and 180×180 Apple touch icon.
- `robots.txt` allows all crawlers, explicitly welcomes major search and AI crawlers (Googlebot, Bingbot, GPTBot, OAI-SearchBot, ChatGPT-User, ClaudeBot, Claude-User, Claude-SearchBot, PerplexityBot, Perplexity-User, Applebot, DuckDuckBot, cohere-ai, CCBot and more), declares permissive content signals, and repeats crawl-hygiene disallows (`/api/`, `/auth/`, `/login`, `/share/`, `/file-share/`, `/calendar.ics`, `/vendor/neutts/models/`) in the wildcard group and every named crawler group; `sitemap.xml` lists all nine pages plus the blog index, category hubs and every guide with image metadata.
- All public pages expose RSS and `llms.txt` alternate links, Open Graph/Twitter large cards with width/height/alt metadata, `og:locale`, and an author entity; the shared footer links the crawler files.
- Internal linking between Home, How it works, Compare, Pricing, FAQ, Privacy, Terms, About and Contact; external `rel`-safe links to the GitHub source.
- Accuracy and E-E-A-T: author/person entity, source link, labeled illustrative session card, honest early-access status, comparison caveats and privacy limits.
- No client-side JS required for content, no own analytics or tracking scripts, fast static HTML/CSS with system fonts (print styles included). Neither the public site nor the signed-in study workspace loads ad scripts.

## GEO checklist (generative engine optimization)

- **Answer-first blocks:** each page opens with a direct 40-70 word definition/summary inside `.answer`; FAQ answers are self-contained and quotable.
- **Consistent entity facts:** name (Zivo / Zivo Tutor), category (voice-first AI tutor web app hosted at zivo.fyi), platform (modern web browser), runtime (Pi 1.10.0 with selectable Command Code or OpenCode Go plans), speech (fully on-device: browser TinyASR WebAssembly for live/recorded recognition and local server TinyASR for uploads/lessons; browser NeuTTS Mini 1 WebAssembly for live synthesis and local server NeuTTS for audiobook/lesson narration and fallback), storage (PostgreSQL per-account tenant schemas), sign-in (Google OAuth sign-in), limitations and status are repeated consistently across pages, JSON-LD, `llms.txt` and `llms-full.txt`.
- **Structured data:** every public page, the app head and every blog page use one shared entity namespace anchored to the app origin: `Organization` (`#organization`, 512×512 `logo-512.png`, GitHub `sameAs`, GitHub-issues `contactPoint`, founder `#author`), `Person` (`#author`), `WebSite` (`#website`, publisher `#organization`) and `WebApplication` + `SoftwareApplication` (`#app`, free `Offer`, student `EducationalAudience`) with identical node facts across all three surfaces. Each page adds its own page-level `WebPage`/`AboutPage`/`ContactPage`, `BreadcrumbList`, `FAQPage`/`HowTo` and `SpeakableSpecification` as applicable, with matching `@id` anchors in a single `@graph`; the landing page marks up its eight visible FAQ answers as `FAQPage` (`#faq`) plus `speakable` selectors, every MCQ explainer page adds `BlogPosting` (`#article`) and `Quiz` (`#quiz` with a `Question`, `acceptedAnswer` and three `suggestedAnswer` distractors), and blog pages reuse the same entity IDs and add `Blog`, `CollectionPage`, `BlogPosting`, `SpeakableSpecification`, with FAQPage/HowTo text matching the visible answers and steps. Every rendered MCQ page is covered by the crawler simulation, sitemap image metadata and `llms.txt` question list.
- **Citable specifics:** concrete format list, 1 GB upload limit, review intervals (Again 10 min; Good 1 → 3 → ×ease; ease 1.3-2.8), data-flow table, on-device browser/server speech stack (browser TinyASR WebAssembly and browser NeuTTS Mini 1; local server TinyASR/NeuTTS for uploads, narration and fallback), selectable Pi plans, and explicit “when Zivo is not a fit” guidance.
- **Crawler guidance:** `llms.txt` (curated summary, crawl and citation policy, category hubs and per-guide quick answers with canonical links), `llms-full.txt` (generated full text with canonical URLs and source links), permissive `robots.txt` with content signals, sitemap with image metadata, RSS with `content:encoded` summaries, visible blog published/updated dates and cite-this-guide lines, RSS/`llms.txt` alternate links on public pages, and `<link rel="alternate" type="text/plain" href="/llms.txt">` plus RSS alternate in the app head.
- **App head:** `web/index.html` carries description, canonical, Open Graph/Twitter tags with image dimensions/alt, `Organization` + `Person` + `WebSite` + `WebApplication`/`SoftwareApplication` JSON-LD sharing the same `#organization`, `#author`, `#website` and `#app` anchors as the public site and blog (including a free `Offer`, `logo-512.png`, `contactPoint` and `EducationalAudience`), RSS and `llms.txt` alternates, icon links and a `<noscript>` summary pointing to the public pages. `{{APP_BASE}}` is resolved by `tutor_app.py` at serve time.
- **Copy consistency:** privacy, terms, about, `llms.txt` and `llms-full.txt` all state that neither the public site nor the signed-in workspace loads ad or tracking scripts; tests fail if stale AdSense copy returns.

## Validation

- `test_public_site.py` checks titles, descriptions, canonicals, H1s, JSON-LD, internal links, assets, sitemap/robots/llms files (including the managed blog and MCQ entries, blog manifest and 39 MCQ explainer pages), hosted-app CTA intent URLs (`?q=` prompts and `?page=help`), token resolution with `--app-base`, the static build output (including `blog/index.html`, `blog.css`, `blog/feed.xml`, `blog/posts.json`, `mcq/index.html`, topic hubs and question pages), live HTTP routes (token replacement, redirects, traversal rejection, 404s, env-driven canonical URLs), and a crawler simulation that requests every sitemap URL as OAI-SearchBot and checks Googlebot/Bingbot/GPTBot/ChatGPT-User/ClaudeBot/PerplexityBot/DuckDuckBot responses. `test_blog_agent.py` (40 tests) covers the blog schema, SEO/GEO JSON-LD and category hubs, renderer, agent pipeline, seed library, category pages, sitemap image metadata, RSS and llms outputs, build output and `/site/blog/` routes. `test_mcq_site.py` (5 tests) covers slugs/public URL mapping, prep payload links, HTML escaping, long-dash-free output, shell/browser rendering markup, stale cleanup, sitemap/llms marker idempotence and seed integrity.
- `python3 scripts/build_site.py --base-url https://your-domain.example --out /tmp/zivo-site-check` should exit 0 with no unresolved `{{SITE_BASE}}` or `{{APP_BASE}}` tokens.

## Notes

- Do not add `{{SITE_BASE}}`-relative absolute links inside site HTML; use relative links so pages work both under `/site/` and at the domain root after building. Only canonical/OG/JSON-LD/sitemap/robots/llms files use the SITE token. Hosted-app CTA anchors use `{{APP_BASE}}` with an encoded `?q=` study prompt or `?page=` route, never a bare origin; inline `https://zivo.fyi` mentions in FAQ answers and entity metadata stay literal.
- The `Person` author entity points to the GitHub account listed in the repository remote. Update it if the site moves to an organisation or a different author.
- Content describes the current hosted product. Update the status, providers, plan names, counts and review-schedule rules here and in the FAQs whenever the product changes, and regenerate `llms-full.txt` with `scripts/build_site.py --refresh-llms-full`.
