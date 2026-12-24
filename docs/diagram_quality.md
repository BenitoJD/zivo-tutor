# Diagram output quality (2026-12-24)

The inline diagram pipeline now produces more consistent, readable figures in every theme and enforces its geometry gate on the server instead of trusting the illustrator to self-check.

![House-style Stack vs queue diagram on white paper in Light](screenshots/diagram-paper-light.png)
![The same diagram in Dark, still on white paper with readable ink](screenshots/diagram-paper-dark.png)
![390 px Dark mobile keeps the white paper and full 480x300 geometry](screenshots/diagram-paper-mobile-dark.png)

## What changed

### Dark mode diagram paper
The clean and cartoon house palettes assume a white canvas with dark ink `#0f172a`, cobalt `#2456e6` and soft tint panels. In Dark mode the card previously turned `#2a2a2a`, so transparent-canvas polished SVGs put dark text on a dark card. `.diagram-card:not(.diagram-pending)` now keeps `background:#ffffff` in every theme and in its SVG, with a quiet neutral border in Dark. The visible `Read as text` disclosure was removed from diagram, flowchart and mindmap cards and diagram replies hide the image `Download` action while keeping `Copy`; `<title>`, `<desc>`, `aria-labelledby` and `aria-describedby` remain for screen readers.

### Server-side quality gate with bounded repair
`diagram_harness.generate_diagram()` now runs `harness/skills/diagram/scripts/check_diagram.py` on the generated SVG after safety validation. The Pi illustrator still runs the checker itself, but if it skipped or missed a blocking issue the harness:
1. Saves the failed SVG as `previous.svg`, clears `diagram.svg` and `preview.png`, and appends the exact checker errors to `request.md`.
2. Re-runs Pi for a repair pass, up to `ZIVO_DIAGRAM_REPAIR_ROUNDS` (default 2, range 0 to 4).
3. Re-checks and accepts only when exit code 0 passes; if blocking errors remain after repair, generation fails instead of shipping a broken polished SVG, and the rough draft stays as fallback.
4. Aggregates usage, agent seconds and events across runs, and returns the quality status and repair count.
5. Treats a missing or broken Chrome/checker environment as `unavailable` so unit runners without Chrome still pass, while production Docker enforces the checker with its bundled Chromium.
6. The cache key moved to version 3 so pre-gate cached illustrations are regenerated under the stronger checker and prompt contract. `ZIVO_DIAGRAM_CHECK=0` can explicitly disable the gate for offline work.

### Checker now catches lines through labels
`check_diagram.py` v1.1 measures stroked `<line>`, `<polyline>` and `<path>` centerlines in viewBox units through the real CTM, then reports `text_line_overlap` when an arrow, connector, curve or callout leader crosses a text glyph box. This complements the existing checks for tiny text, text outside margins, overlapping labels, text straddling rect edges and shapes outside the viewBox.

### Portable checker command
The clean prompt and `diagram/SKILL.md` previously hardcoded `/Users/benito/Desktop/zivo-tutor/...`, which does not exist in the production container. Both now use `python3 ../../skills/diagram/scripts/check_diagram.py diagram.svg --png preview.png` from the stable working directory, matching the cartoon prompts. The prompt also states that the harness re-runs the checker after the agent finishes.

### Tutor draft quality contract
The tutor-emitted `[[DIAGRAM]]` block is no longer described as a rough 320x200 sketch with 16-unit labels. `learning_blocks.py` now tells the tutor to draw a finished house-style figure:
- `viewBox="0 0 480 300"` (480x340 only for a height-hungry graph), white canvas with no colored page background, `role="img"`, meaningful `aria-label`, `<title>` then `<desc>`, and the system font stack on the root.
- 28-unit bold ink title at x=24 y=44, 21-22 unit labels (never below 21), ink `#0f172a`, slate `#475569`, cobalt `#2456e6`, tint `#e9f0ff`, line `#bfd2ff`, neutral `#f8fafc`, hairline `#dbe3ee`, plus at most one optional amber comparison hue or a semantic green/red pair where meaning truly calls for it.
- One idea, 4-7 labelled elements, at most 35 visible words, 24-unit side margins, rounded cards, proven house layouts (comparison panels, process row or cycle, cause-to-effect chain, anatomy callouts, timeline, if/else branch, small graph) and no full-bleed panels, gradients, shadows, filters, emoji or rainbow colours.
- Arrows start and end on clear edges, one direction per meaning, and never cross a word. The example block itself is a valid, arrowed cause-to-effect figure with a marker definition.

The goal is that even before the Pi illustrator upgrades the reply, and for tenants where the illustrator job is unavailable, the draft already looks like Zivo rather than an arbitrary colored flowchart.

## Files

- `web/index.html`: white diagram paper in all themes, diagram replies keep `Copy` but omit `Download`, and `Read as text` styling is removed.
- `web/features/personalization.js`, `web/features/reading_comfort.js`: removed the injected `Read as text` disclosure and its styles while keeping SVG title and description accessibility.
- `diagram_harness.py`: `check_svg_quality`, repair loop, `previous.svg` staging, feedback writer, usage aggregation, v3 cache key, `ZIVO_DIAGRAM_CHECK`, `ZIVO_DIAGRAM_REPAIR_ROUNDS`.
- `learning_blocks.py`, `tutor_app.py`: finished house-style tutor diagram instructions and valid arrowed example.
- `harness/prompts/diagram_artist.md`, `harness/skills/diagram/SKILL.md`: portable checker command and server-side gate note.
- `harness/skills/diagram/scripts/check_diagram.py`: v1.1 line/path sampling and `text_line_overlap` check.
- `test_diagram_quality.py`: 8 unit tests for repair rounds, rejection, unavailable checker, env flags, prompt contract, SVG example and geometry collision logic.
- `harness/skills/diagram/scripts/test_check_diagram.py`: 15 Chrome-backed checker tests, including line-crossing failure and clear-connector pass.
- `qa_diagram_quality.js`: 9 browser checks for white paper in Light, Dark and 390 px mobile, transparent-canvas SVG fit, high-contrast ink labels, and the absence of the `Read as text` disclosure and image `Download` action.
- `.github/workflows/ci-cd.yml`: runs `qa_diagram_quality.js` and the checker test suite in the browser job.

## Verification

- `test_diagram_quality.py`: 8/8.
- `harness/skills/diagram/scripts/test_check_diagram.py`: 15/15.
- `qa_diagram_quality.js`: 9/9.
- `qa_chat_diagrams.js`: 10/10.
- `qa_visual_guard.js`: 6/6.
- Full unit suite: 1015 tests OK.
- `qa_text_policy.py`: PASS.
