# check_diagram.py: geometry checker for Zivo's inline SVG diagrams

Structural + rendered-geometry QA for the SVG a Pi diagram illustrator writes.
It is the gate behind Zivo's 480-wide diagram card: run it after every edit,
read the errors, fix coordinates/words, repeat until it exits **0**, and view
the \`--png\` preview before you finish.

## Quick start

\`\`\`bash
python3 check_diagram.py diagram.svg
python3 check_diagram.py diagram.svg --png preview.png
python3 check_diagram.py diagram.svg --json
\`\`\`

From the skill directory the paths are:

\`\`\`bash
python3 harness/skills/diagram/scripts/check_diagram.py diagram.svg --png preview.png
\`\`\`

\`--png preview.png\` renders the SVG on a **1000 px-wide white page** (960 px SVG
plus 20 px padding, page height = \`40 + 960 * viewBoxHeight / viewBoxWidth\`) so
the illustrator can open it with the read tool and inspect it visually. The PNG
is written even when the checker finds errors, so you can look at the problem.

Exit codes: **0 = pass** (warnings allowed), **1 = diagram issues**,
**2 = could not check** (bad path, missing Chrome, timeout, validator import).

Requires only Python 3 stdlib and headless Chrome (macOS default
\`/Applications/Google Chrome.app/Contents/MacOS/Google Chrome\`; override with
\`--chrome PATH\` or \`ZIVO_CHROME\`). No pip packages.

## Options

| option | meaning |
| --- | --- |
| \`--png OUT.png\` | also screenshot a 1000 px-wide white page to this path |
| \`--json\` | print one JSON report on stdout instead of the human report |
| \`--min-font UNITS\` | override the minimum effective font size (viewBox units). Default: \`13.5 * viewBoxWidth / 320\` → **20.25u at 480 wide** |
| \`--margin UNITS\` | minimum text distance from every viewBox edge (default **8**) |
| \`--timeout SECONDS\` | total headless-Chrome budget for measure + screenshot (default **25**) |
| \`--chrome PATH\` | Chrome binary, or set \`ZIVO_CHROME\` |
| \`--version\` | print version |

\`ZIVO_TUTOR_ROOT\` can point at the zivo-tutor checkout if the script cannot
find \`learning_blocks.py\` by walking up from its own path.

## What it checks

### 1. Structure (before any browser work)

The first gate is the app's own \`learning_blocks.validate_diagram()\` (imported
from the repo's \`learning_blocks.py\` - scripts/config/scripts, DOCTYPE, external
URLs, etc. are rejected exactly as the app rejects them). **If validation fails
the checker exits 1 with one \`[invalid_svg]\` issue and does not run Chrome.**

On top of that it enforces Zivo's root contract:

- root \`<svg>\` has \`role="img"\` and a non-empty \`aria-label\` (or an
  \`aria-labelledby\` that resolves to an existing id)
- the first element child is \`<title>\` and the second is \`<desc>\` (both
  non-empty, both direct children of root - put \`<defs>\` after them)
- viewBox is numeric and positive (validated) and landscape (portrait is a
  warning)
- SVG namespace is right: missing \`xmlns\` is a warning; a wrong namespace is
  an error (the frontend sanitizer would drop the SVG)

Warnings (do not fail the run): \`root_fixed_size\` (width/height attrs),
\`viewbox_not_landscape\`, \`missing_xmlns\`, \`duplicate_id\`,
\`unresolved_reference\` (a \`url(#x)\` / \`href="#x"\` target does not exist),
\`use_text_unmeasured\`, \`empty_text\`, \`no_rendered_text\`.

### 2. Rendered geometry (headless Chrome, real layout)

The validated SVG is loaded in a 1000 px-wide white HTML page and measured with
\`getBoundingClientRect()\` → mapped back to **viewBox units through the root
getScreenCTM() inverse**. That means groups, \`transform\`, nested coordinates,
defs, gradients and markers are handled correctly, and font size is effective
(computed \`font-size\` × element CTM scale ÷ root CTM scale).

Non-rendered content is ignored: everything inside \`defs\`, \`clipPath\`,
\`mask\`, \`pattern\`, \`marker\`, \`symbol\`, \`filter\`; \`display:none\`,
\`visibility:hidden\`, \`opacity:0\`; \`<title>\`/\`<desc>\` are not text. Text
inside a \`<use>\` shadow cannot be measured and produces a
\`use_text_unmeasured\` warning instead.

| error code | rule |
| --- | --- |
| \`text_too_small\` | effective font size < \`min-font\` (default **20.25u at 480 wide**, scaled from 13.5u at the 320-wide reference: \`13.5 * viewBoxWidth / 320\`). At 480 this equals 12.66 CSS px on a 300 px card. |
| \`text_outside_margin\` | a text bbox comes closer than \`--margin\` (default 8u) to any viewBox edge (negative = outside the viewBox). Suggests the exact move. |
| \`text_text_overlap\` | two text elements' glyph boxes intersect by > 0.5u and > 1 sq u. Per-line rects from \`Range.getClientRects()\` are used for multi-line text, so an L-shaped multi-line block doesn't create false positives. |
| \`text_crosses_rect_edge\` | a text bbox intersects a rendered \`<rect>\` but is not fully inside it (0.5u overhang tolerance). A label fully inside its box is fine; touching/adjacent is fine. |
| \`text_line_overlap\` | a rendered text glyph box is crossed by a stroked \`<line>\`, \`<polyline>\` or \`<path>\` (arrow, connector, curve or callout leader), with the stroke centerline sampled in viewBox units through the real CTM. Move the label or reroute the line so it never passes through glyphs. |
| \`shape_outside_viewbox\` | a rendered shape's bbox (\`rect, circle, ellipse, line, polyline, polygon, path, use, image\`) extends past the viewBox by > 0.5u. Tolerance absorbs sub-pixel rounding. |

These are **errors** (exit 1). \`--json\` also exposes per-element numbers:
\`metrics\`, \`elements.texts[]\` (bbox, lines, font size, raw attrs),
\`elements.shapes[]\`, \`elements.rects[]\`, \`thresholds\`, \`png\`.

### Reading the report

\`\`\`
PASS  /…/fixtures/good.svg
  viewBox 0 0 480 300  |  aspect 1.6:1  |  8 text, 15 shapes (4 rect)
  text size: 21-26u  (min allowed 20.25u; smallest = 13.12 CSS px at a 300px card)
  text margins: L 24 / T 18 / R 37.9 / B 13u  (min allowed 8u)
  geometry: 0 text/text overlaps · 0 text/rect edge crossings · 0 text/line crossings · 0 shapes outside viewBox
  preview PNG: /…/fixtures/good_preview.png (1000x640, 66471 bytes)

OK - structure and geometry pass.
\`\`\`

Sample error lines (these are the exact message shapes):

\`\`\`
[text_too_small] text #1 "tiny label" is too small: effective font-size 12u < 20.25u minimum for a 480-wide viewBox (=7.5 CSS px at 300px card width). Raise font-size to at least 20.25u.
[text_outside_margin] text #1 "edge label" is outside the safe text margin: left edge is 2u from the edge (min 8u). Move it right by 6u.
[text_text_overlap] text #1 "Alpha label" and text #2 "Beta label" overlap 82.02x17.5u (area 1435.4 sq u) at x 220..302.02, y 88..105.5. Move or shorten one so their glyph boxes do not intersect.
[text_crosses_rect_edge] text #1 "This label is much too wide for its box" straddles the edge of rect #1 (x 90..270, y 80..140): its bbox (x 100..439.73, y 100..125.5) overlaps the rect by 170x25.5u but extends right by 169.73u. Move the text fully inside, widen the rect, or shorten the label.
[shape_outside_viewbox] shape <rect> #1 (bbox x 400..500, y 270..310) extends outside the viewBox (0 0 480 300): right by 20u, bottom by 10u. Move or shrink it so its bbox stays inside.
\`\`\`

\`#1\` indexes are 1-based in document order among rendered text / rendered
rects / all rendered shapes; an \`id\` is shown when the element has one.

## Font-size rule (why 20.25u at 480 wide)

Zivo's card is roughly 300 CSS px wide, whatever the viewBox width. **13.5
viewBox units at a 320-wide reference** is the smallest readable label (12.7 CSS
px at 300 px); the same physical size in a 480-wide viewBox is
\`13.5 * 480 / 320 = 20.25\` units. The checker therefore scales the floor with
viewBox width. For the art-direction default (480×300, all text ≥ 21u) this
always passes on type size. Use \`--min-font 13.5\` if you explicitly want a raw
13.5-unit floor instead.

The text margin is a raw **8u** safety net (not scaled); the art direction asks
for text bboxes at least ~12u inside the edge, which is comfortably stricter.

## Limits / known simplifications

- Text inside \`<use>\` shadows is not measured (warning \`use_text_unmeasured\`);
  markers, arrows and gradients in \`<defs>\` are correctly ignored.
- Shape bounds use the element's layout bbox: stroke width and marker overflow
  are not added. Keep arrowheads and strokes inside the viewBox. Line, polyline
  and path centerlines are sampled in viewBox units for text crossing detection;
  marker arrowheads themselves are not measured.
- Rotated text is measured by its axis-aligned screen bbox (conservative).
- Only \`<rect>\` is treated as a label container for the edge-crossing check
  (circles, paths, etc. are not). Fully-inside labels are always fine.
- No contrast/aesthetic/readability-taste check; no check of text against
  non-rect shapes. The designer still looks at the 1000 px PNG.
- Fonts are the system's (no external fonts are allowed in the SVG anyway);
  widths can vary slightly between machines. Use Helvetica/Arial/sans-serif.
- The checker cannot judge whether the diagram is correct or tutorial-grade -
  only structure + geometry.

## Files

- \`check_diagram.py\` - the checker (single file; measurement JS is embedded).
- \`test_check_diagram.py\` - 15 unittest cases against real Chrome:
  good fixture, PNG, overflow, overlap, tiny text, margin, line crossing, clear
  connector, shape outside, transforms/defs/markers, root contract, invalid
  markup, warnings, missing
  file, help. Run: \`python3 test_check_diagram.py -v\` (~7 s).
- \`fixtures/good.svg\` - clean 480×300 example (\"Three states of matter\"), and
  \`fixtures/good_preview.png\` - its 1000×640 preview.
- \`fixtures/bad_*.svg\` - one deliberately broken case per geometry error.
- \`measure.js\` - pre-existing standalone measurement snippet; **unused** now
  (the working measurement JS is embedded in \`check_diagram.py\`).
