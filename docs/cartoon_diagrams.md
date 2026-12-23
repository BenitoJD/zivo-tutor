# Cartoon diagrams and kid-friendly explainers (2026-12-24)

Zivo now offers a warm, friendly storybook look for learners who understand ideas faster with characters and pictures. It reaches both learner surfaces without changing the existing clean editorial diagrams or any IDs, controls, routes, themes or QA hooks.

![Cartoon explainer Light](screenshots/diagrams-cartoon-light.png)
![Cartoon explainer Dark](screenshots/diagrams-cartoon-dark.png)

## Two ways to learn with cartoons

### 1. Tutor inline diagrams with a saved style

- **Settings > How I learn > Diagram style** adds a persistent **Clean** (default) / **Cartoon** choice. It saves through the existing `/api/profile` preference flow in `learner_style.py` and `history_db.py` (`diagram_style`, empty or `clean` for default, `cartoon` for the illustrated style).
- `learner_style.diagram_style_note()` adds one cache-safe line inside the per-turn Learner context only when Cartoon is chosen. The static Pi tutor prefix stays untouched, so prompt caching is unchanged for default users.
- When a Tutor reply includes a `[[DIAGRAM]]` block, `tutor_app.api_chat()` resolves the profile style with `_resolve_diagram_style()` and passes it to `start_diagram_job()`, `studio_jobs.submit_diagram_job()` and `diagram_harness.generate_diagram(style=...)`. The listenable job payload stores `style` (`clean` or `cartoon`), so durable retries keep the chosen style.
- The default `Clean` path and all existing cached SVGs remain unchanged. The cache key now includes `style` and an optional refinement `instruction`, so a cartoon brief never collides with a clean one.

### 2. Diagrams studio Cartoon explainer

- The Diagrams studio **Visual style** picker now has **9 presets**: Classic, Signal flow, Blueprint, Editorial, Sketch, Pastel, Playbook, Notebook and **Cartoon**. Selecting Cartoon shows a short note and updates the empty state to the explainer path.
- Cartoon bypasses the Archify JSON schema and Node renderer. Instead, `api_diagrams_generate` and `api_diagram_refine` route the job to the cartoon Pi illustrator (`studio_jobs._diagram_cartoon_call`), which calls the same `diagram_harness.generate_diagram` pipeline with `style="cartoon"`.
- Prompts, saved notes and shelf documents all work. With a saved source, `diagrams_studio.build_cartoon_brief()` gives the illustrator the source label and untrusted study material and asks for one accurate picture for a young learner.
- The returned SVG is validated by `learning_blocks.validate_diagram()` and stored as a small spec in the existing `diagrams` JSONB columns: `{kind: "cartoon", svg, meta: {title, visual_preset: "cartoon", description, locale, output}, prompt}`. The database row keeps `preset="cartoon"` and the selected diagram type as metadata.
- `POST /api/diagrams/<id>/refine` sends the previous cartoon SVG as the content guide plus the learner instruction back to the illustrator. The existing saved record is updated in place, keeping the original request in the spec and the latest instruction on the record.
- View, theme and export work through the existing routes:
  - `/api/diagrams/<id>/view?theme=light|dark` returns a calm standalone card page (`render_cartoon_html`) with the validated SVG inline inside a rounded paper card, no scripts and the same `X-Frame-Options: SAMEORIGIN` and strict CSP headers as the Archify viewer.
  - Download HTML returns that standalone card; Download JSON returns the stored spec with the SVG.
  - Study handoff creates the same deduped `(diagram).txt` shelf source, with a cartoon explainer header, the idea description, visible labels and request context.
  - Renaming applies through `PATCH /api/diagrams/<id>`; changing a cartoon diagram to a non-cartoon preset through that route is rejected so the stored `svg` and `preset` cannot drift apart.
- The outer Light/Dark theme switch updates the iframe query to `?theme=...` and the card follows without reloading the workspace. Saved library cards, two-step delete, mobile layout and the toolbar stay on the existing components.

## Art direction and safety

The cartoon look lives in two dedicated harness assets, selected by `diagram_harness._style_paths(style)`:

- `harness/prompts/cartoon_diagram_artist.md` is the Pi operating brief for the cartoon illustrator.
- `harness/skills/cartoon-diagram/SKILL.md` is the **Zivo Cartoon Classroom** skill. It builds on the existing `harness/skills/diagram/scripts/check_diagram.py` checker from `harness/work/current` (`../../skills/diagram/scripts/check_diagram.py`).

Key constraints:

- **One idea per picture:** 2 to 4 scene beats, 4 to 7 labelled things and about 35 words or fewer of visible text including the title. Short everyday labels, 21 units or larger, title up to 30 units.
- **Phone first:** `viewBox="0 0 480 300"` (16:10); `480 340` only when the scene truly needs it. Nothing outside the viewBox, no overlapping labels or shape edges, at least 8 units of clear space around labels.
- **Genuinely illustrated:** original smiling characters and objects (a smiling sun, a cheerful cloud, a friendly water drop, a round cell, a bright seed, a simple child scientist, a friendly robot, a talking book), rounded ink outlines, flat storybook palette `#1f2937`, `#ffffff`, `#dff4ff`, `#ffe08a`, `#7ddc9a`, `#ff9b85`, `#6fa8ff`, `#b79cff`, speech bubbles, label signs and step badges. Not a recolored box-and-arrow flowchart.
- **Accurate and inclusive:** facts and order come from the explanation or source; no invented facts or quiz answers. Colour is never the only cue. No copyrighted characters, logos, mascots, emoji, clip-art, external images, fonts or scripts.
- **Same safety gate:** raw SVG only, `xmlns`, `viewBox`, `role="img"`, `aria-label`, system `font-family`; `<title>` then `<desc>` first; allowed SVG elements and presentation attributes only; no `style=`, classes, `<style>`, scripts, animation, HTML, `foreignObject`, external URLs, `data:` URLs, DOCTYPE or XML declaration.
- **No long dashes:** the skill and prompt forbid em and en dashes in labels, titles, captions, descriptions and attributes; server-side sanitizers and the text policy keep the same rule.
- **Quality loop:** write `diagram.svg`, run `check_diagram.py diagram.svg --png preview.png`, fix every error, view the preview and revise until the final unchecked edit is gone. `generate_diagram` validates the final SVG again with the app's real parser before saving or returning it.

## Files

- `learner_style.py`, `history_db.py`, `web/index.html`: persistent `diagram_style` preference, cleaner/public shape, learner context note and Settings chips.
- `diagram_harness.py`, `tutor_app.py`, `studio_jobs.py`: style normalization, cache key, request brief, Pi skill/prompt routing, profile resolution and job payload propagation.
- `harness/prompts/cartoon_diagram_artist.md`, `harness/skills/cartoon-diagram/SKILL.md`: cartoon Pi brief, palette, character recipes, layout patterns and safety contract.
- `diagrams_studio.py`, `web/diagrams.js`, `web/diagrams.css`: Cartoon preset, cartoon briefs, spec/renderer/study helpers, picker note, empty state and dark/high-contrast styling.
- `test_cartoon_diagrams.py`, `test_diagrams_studio.py`, `test_studio_jobs.py`, `test_visual_guard.py`, `test_learner_style.py`, `test_history_db.py`: unit coverage for the style path, prompts, safety, API routes and profile persistence.
- `qa_diagrams_studio.js`, `qa_btn_settings.js`: browser coverage for Cartoon selection, generation, viewer, real endpoints, refinement, dark theme sync and the profile chip.

## Verification

- Unit tests: `test_cartoon_diagrams` **5/5**, `test_diagrams_studio` **13/13**, `test_studio_jobs`, `test_visual_guard`, `test_learner_style` and `test_history_db` profile tests green; full unit suite **985 tests** green.
- Browser QA: `qa_diagrams_studio.js` **22/22** (desktop Light/Dark, 390 px Dark, sandboxed Archify viewer, 10 types, 9 presets, three sources, prompt/refine payloads, real view/download/study endpoints, saved library, Tutor handoff, Cartoon picker and empty state, cartoon SVG frame inspection at 480x300 with 4 labels and 21+ unit type, real cartoon endpoints, refinement, theme sync and zero console errors).
- `qa_text_policy.py` pass across all text files.
- Checker preview: the sample water-cycle SVG used in tests passes `check_diagram.py` exit 0 in headless Chrome.
