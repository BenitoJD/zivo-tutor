---
name: diagram-design
description: Zivo's house style for premium inline SVG explainer diagrams - 480x300 canvas, palette, typography, seven layout archetypes, marker/rounded-card/title/caption snippets, phone-legibility rules, and the write-check-view-fix loop. Use when turning a rough sketch or brief into Zivo's final diagram.svg.
---

# Zivo diagram design system

**The job in one line:** turn one rough idea into a small, beautiful explainer that makes a single relationship obvious at a glance - then prove it is safe and readable at 300 px.

This is the art direction for Zivo's inline chat-card diagrams: the composure and clarity of the best Stripe / Linear / Apple documentation illustrations, at the scale of a phone card - not a whiteboard sketch, a slide deck, or a flowchart template.

Read this file before the first write. Use [references/archetypes.md](references/archetypes.md) for coordinate blueprints and [references/worked-examples.md](references/worked-examples.md) for finished diagrams at the bar.

---

## 1. The idea before the pixels

- **One idea.** Write it as a sentence before drawing: "___ because ___", or "___ differs from ___ in ___". If you cannot write that sentence in one line, the diagram is trying to do too much - cut until you can.
- **4-7 labelled elements maximum.** A repeated row of three identical queue cells is one element. If the draft has more than 7, merge, drop, or use two lines of text instead of extra boxes.
- **Truth first.** Directions, relative lengths, order, signs, units and topology must be correct. Simplified schematics are fine; add "Not to scale" (21 u) when relative size would otherwise mislead. Never add a fact the explanation does not support.
- **The explanation already teaches.** Your diagram is the picture that makes Zivo's key relation immediate. It must not contradict her, correct her, summarise her whole lesson, or introduce new claims. If the quiz context is present, do not draw the quiz options.
- **No long dashes.** Never use em dashes or en dashes in titles, labels, captions or descriptions; use commas, colons, parentheses, periods or short hyphens instead.
- **Words are labels, not paragraphs.** Target ≤ 35 words of visible text in the whole SVG including title. One to four words per label; a label may run to two short lines. The full idea lives in the prose and in <desc>.
- **Structure, not furniture.** No decorative arrows, sparkles, emoji, icons-for-vibes, badges or frames. Every shape, line and word earns its place by carrying meaning.

---

## 2. The fixed contract (never bend these)

### Canvas and root

- Standard canvas: **viewBox="0 0 480 300"** (16:10). Tall variant only when truly needed: **480 340**. Always 480 wide - never 640 or 360.
- No width or height attributes on the root; the card CSS scales the SVG to 100% of the chat width.
- Root attributes: xmlns, viewBox, role="img", aria-label, and one root font-family.
- The file must start with <svg and end with </svg>. No XML declaration, no DOCTYPE, no markdown fence, no prose.
- **<title> then <desc> are the first two children.** The visible headline must match the idea in <title>. <desc> is one sentence stating the takeaway and relation ("A stack removes the newest item first; a queue removes the oldest first"), not just "a diagram of…".
- aria-label is a short version of the takeaway (about 50-110 characters); do not start it with "Diagram of".

### Text

- **21 units is the absolute floor for every rendered <text>.** No exceptions - not for footnotes, descriptors, axes, tags or captions. 21 u ≈ 13.1 CSS px at a 300 px card.
- House type scale (sizes in viewBox units):
  | Role | Size | Weight | Fill |
  |---|---|---|---|
  | Visible title | 28 | 700 | ink #0f172a |
  | Panel heading / primary label | 22 | 700 (headings) / 600 (labels) | ink or accent-deep |
  | Secondary label, caption, tag | 21 | 500-700 | slate #475569, ink, or accent-deep |
  | Step number / chip text | 21 | 700 | white on accent, or accent-deep |
- Font family - write it once on the root and inherit: `-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif`. No web fonts, no font files, no italic, no text stretching (`textLength` is forbidden).
- Sentence case for labels and captions. UPPERCASE is only for a short chip or eyebrow (≤ 10 characters) with letter-spacing 0.6-1.4. Letter-spacing 0 elsewhere.
- Digits and units are fine and preferred: `1953`, `3 m/s`, `θ`, `×`, `→` are fine inside the SVG. Escape `&` as `&amp;`, `<` as `&lt;`, `>` as `&gt;`.
- One font family (the system stack) for everything. (Optional: a mono token such as `O(n)` may use `ui-monospace, SFMono-Regular, Menlo, Consolas, monospace`, max one or two tokens.)

### Safety allow-list

- Use only: svg, g, defs, marker, title, desc, rect, circle, ellipse, line, polyline, polygon, path, text, tspan. Internal gradient defs and internal `<use href="#id">` fragments are permitted by the parser but are not part of the default flat look.
- Presentation attributes only: geometry (x, y, x1, y1, x2, y2, cx, cy, r, rx, ry, width, height, points, d), fill, stroke, stroke-width, stroke-dasharray, stroke-linecap, stroke-linejoin, opacity, transform, font-family, font-size, font-weight, text-anchor, letter-spacing, marker-start, marker-mid, marker-end, markerWidth, markerHeight, markerUnits, refX, refY, orient, viewBox, role, aria-label, xmlns, id. **Never** `style=""`, class, or a <style> element.
- **Forbidden:** script, <style>, foreignObject, HTML, iframe/image/audio/video, animation (animate, set, SMIL), event attributes (on*), any external URL/href/image/font, `data:` URLs, DOCTYPE/ENTITY, processing instructions, CSS `url()` or `style` with a URL. The only URL allowed is the SVG namespace `http://www.w3.org/2000/svg`. `href` may only be an internal fragment (`#id`) on `<use>`. `url(#id)` may only point at a marker or gradient defined in this same SVG.
- IDs must be unique and prefixed by topic (e.g. `sq-arr-cobalt`, not `arrow`). Define markers in `<defs>` before use.
- Budget: aim for **≤ 8 KB and ≤ 45 elements**; simplify if bigger. Hard parser limits (30 000 chars, 200 elements) are not a design target.

---

## 3. Look and feel: Zivo's visual system

**Calm, bright, editorial.** A white canvas, confident ink typography, one cobalt accent, soft tinted rounded cards, hairline rules, and lots of air. Flat fills only: no drop shadows, glows, 3D, filters, textures, hand-drawn wobble, clip-art, emoji, watermarks or gradients-as-decoration. Compose like a magazine page: a clear title, an obvious reading path, and one focal point.

### Palette (use these tokens; do not invent new hues)

| Token | Hex | Use |
|---|---|---|
| Canvas | #ffffff | diagram background (no full-bleed colored background) |
| Ink | #0f172a | titles, primary labels, key values |
| Slate | #475569 | secondary labels, captions, quiet leaders |
| Hairline | #dbe3ee | optional rules and quiet dividers only (no meaning) |
| Cobalt | #2456e6 | default accent: connector strokes, focal fill, highlighted item |
| Cobalt deep | #1e40af | accent text on tint / light backgrounds |
| Cobalt tint / line | #e9f0ff / #bfd2ff | primary panel fill / its 2 u border |
| Amber | #b45309 | contrast partner in a neutral comparison, "watch this" |
| Amber deep | #92400e | amber text |
| Amber tint / line | #fff4da / #efd39b | second panel fill / border |
| Green | #0f8a62 | positive / success (use sparingly) |
| Green deep | #0b6e4f | green text and filled chips (white on it passes contrast) |
| Green tint / line | #e7f7ef / #b9e6d3 | positive panel |
| Red | #b42318 | error, limit, "cannot" - sparingly, at most one element |
| Red deep | #8f1c13 | red text |
| Red tint / line | #fdeceb / #f2c4c0 | negative panel |
| Neutral tint | #f8fafc | optional quiet card when no accent is earned |

**Colour is a role, not decoration.**

- Default to **ink + cobalt + one tint**, plus a neutral tint. Cobalt is the idea: arrows, the focal item, the key word.
- At most **two accent families** per diagram (e.g. cobalt + amber). A single accent is usually stronger.
- For an equal, neutral comparison use **cobalt for A and amber for B** (both labels named - amber here means "the other one", not "warning"). Never use green/red for a neutral A-vs-B comparison, because green reads as "right".
- Reserve green for genuinely positive/success outcomes and red for genuinely negative/limit outcomes. Red is rare: one small element, never a whole panel.
- **Never rely on colour alone.** Every colour-coded item also has its word, letter, position, arrow or shape. Dashes vs solid, circle vs square, up vs down must also differ.
- Contrast rules: ink on any tint is 15-18:1; slate on white is 7.6:1. Accent-family text uses the **deep** token on tints. White text only on saturated fills: cobalt #2456e6 (5.9:1), amber #b45309 (5.0:1), red #b42318 (6.6:1), green-deep #0b6e4f (6.2:1) - never white on green #0f8a62. Never use pale tint text on white.
- Tint panels group things; the important shape must still carry a 2-2.5 u accent or ink stroke (never a pale fill alone).

### Typography hierarchy and placement

- Title left-aligned at **x=24, baseline y=44**, size 28 / 700 / ink. Keep it ≤ 24 characters; if longer, shorten the wording - do not shrink below 28 unless you drop to 26 (still ≥ 21).
- Optional **deck** (one short question) at x=24, baseline y=73, 21 / 500 / slate. Content then starts at about y=92. **Or** an optional uppercase eyebrow at y=32, 21 / 700, letter-spacing 1.2, cobalt-deep, then title at y=63. Use at most one of eyebrow/deck, never both; skip both when the content is busy.
- Optional **caption** at the bottom: hairline rule from x=24 to 456 at y=256 (stroke #dbe3ee, 1.5), caption text at x=24 baseline **y=282**, 21 / 500 / slate, ≤ ~36 characters. The caption states the takeaway, not a repeat of the title. If you use a caption, content must end by y=244. If not, content may run to y=276.
- Text placement math: `y` is the baseline, never the top. A 21 u line's rendered box runs from baseline − 20 to baseline + 4; for 28 u it is −27 to +6. To visually centre text in a 30-36 u row, set `baseline = centre + 0.34 × font-size` (≈ +7 for 21, +7.5 for 22, +9.5 for 28).
- **Width guard - SVG text never wraps and never shrinks.** Approximate width ≈ `0.55 × font-size × characters` (true for sentence-case 500-700; use 0.6 as a safety factor). At 21 u that is ~11.5 u per character; a 28 u title is ~15.5 u per character. Keep every line inside its container minus 2 × padding. If a line is too wide, shorten it, split it by hand into two lines (baseline gap 1.25 × font-size: 26 for 21, 28 for 22), or widen the container. Never solve overflow with smaller type. Approximate per-100 u limits: 21 u → 8-9 chars, 22 u → 8 chars, 28 u → 6 chars.
- For centred text set `text-anchor="middle"` and x = the true centre of the share (e.g. 240 for the page, the panel's centre for a panel). For left labels use the default start anchor; for labels right-aligned to a column edge use `text-anchor="end"`. text-anchor does not wrap; re-measure after every edit.
- At most two lines per label; line spacing 1.25 × size. Do not rotate text except at most one y-axis title on a graph.

### Space, shape and line

- Page margin 24 u; content width 432 u (x 24-456); on 480×300 the usable content zone is y 64-276 (or 64-244 when a caption is present). Nothing crosses the margin. Keep text bboxes ≥ 12 u inside the edge (the checker requires ≥ 8 u).
- 8 u rhythm: gaps 12 / 16 / 24; panel inner padding 18-22; radius 20 for panels, 12 for cells, pill = height / 2. Stroke: 2 for card borders, 2-2.5 for meaningful shapes, 2.5 for connectors; round linecaps on connectors, none on rules. No stroke below 2 except 1.5 decorative hairlines.
- Reading path: top-to-bottom or left-to-right, one direction only. Put the focal point on the path, not in a corner. Left-align labels; centre only inside symmetric cards.
- Layering: tint panels → connectors → cards/shapes → text last. A line may never pass through a text glyph or an arrowhead through a label. Keep ≥ 8 u clear space around a label; cross only when unavoidable.
- Arrows: one direction, one meaning per diagram. Horizontal and vertical connectors read best; rounded elbows (Q curves, 8 u radius) are nicer than sharp joints. Arrows leave from the middle of a card edge and stop 6-10 u short of the target. Never use arrowheads on both ends unless the relation is genuinely bidirectional, then use marker-start and marker-end.

---

## 4. House components: exact snippets

Change the ids to your topic prefix; keep the geometry rules.

### Root skeleton

```svg
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 480 300" role="img"
     aria-label="A stack removes the newest item first; a queue removes the oldest item first"
     font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif">
  <title>Stack vs queue: which item leaves first?</title>
  <desc>A stack removes the newest item first (LIFO). A queue removes the oldest item first (FIFO).</desc>
  ...
</svg>
```

### Arrow marker defs (one per stroke colour)

```svg
<defs>
  <marker id="sq-arrow-cobalt" viewBox="0 0 12 12" refX="9.5" refY="6"
          markerWidth="12" markerHeight="12" markerUnits="userSpaceOnUse" orient="auto">
    <path d="M2.5 2 L9.5 6 L2.5 10" fill="none" stroke="#2456e6" stroke-width="2.4"
          stroke-linecap="round" stroke-linejoin="round"/>
  </marker>
  <marker id="sq-arrow-slate" viewBox="0 0 12 12" refX="9.5" refY="6"
          markerWidth="12" markerHeight="12" markerUnits="userSpaceOnUse" orient="auto">
    <path d="M2.5 2 L9.5 6 L2.5 10" fill="none" stroke="#475569" stroke-width="2.4"
          stroke-linecap="round" stroke-linejoin="round"/>
  </marker>
</defs>
```

Use it on a line: the **line endpoint is the arrow tip** (refX anchors the chevron there), so end the line where the tip should land.

```svg
<line x1="152" y1="160" x2="174" y2="160" stroke="#2456e6" stroke-width="2.5"
      stroke-linecap="round" marker-end="url(#sq-arrow-cobalt)"/>
```

- `markerUnits="userSpaceOnUse"` keeps the head a fixed ~12 u (≈ 7.5 CSS px at 300 px) regardless of stroke width. Do not omit it.
- Markers do not reliably inherit the line's stroke - define one marker per colour.
- A heavier filled arrow for an axis: `<path d="M1 1 L11 6 L1 11 Z" fill="#2456e6"/>` with refX 10.5. Keep arrowheads 10-12 u.
- Do not use an arrowhead with `orient="auto-start-reverse"` unless you truly need a reversed start head; for bidirectional relations define both `marker-start` and `marker-end`.

### Rounded card / tint panel

```svg
<rect x="24" y="62" width="208" height="216" rx="20" fill="#e9f0ff" stroke="#bfd2ff" stroke-width="2"/>
```

- White cell inside a tint panel: `<rect x="78" y="138" width="100" height="30" rx="10" fill="#ffffff" stroke="#2456e6" stroke-width="2.2"/>`.
- Focal item (the one that leaves / the key term): fill the accent, white text: `fill="#2456e6"` with no border; text `fill="#ffffff"`, weight 700.
- Pill tag: height 30, rx 15, 68 wide for four letters, text 21 / 700, letter-spacing 0.5, white, centred at x = left + width/2, baseline = top + 22. Fits for LIFO/FIFO. For longer tags, use plain accent-deep text instead of a pill.

### Visible title, deck, caption

```svg
<text x="24" y="44" font-size="28" font-weight="700" fill="#0f172a">Stack vs queue</text>
<text x="24" y="73" font-size="21" font-weight="500" fill="#475569">Which item leaves first?</text>
<!-- caption (only if no deck; content must end by y=244) -->
<line x1="24" y1="256" x2="456" y2="256" stroke="#dbe3ee" stroke-width="1.5"/>
<text x="24" y="282" font-size="21" font-weight="500" fill="#475569">Newest in, newest out.</text>
```

Optional eyebrow instead of deck: `<text x="24" y="32" font-size="21" font-weight="700" letter-spacing="1.2" fill="#1e40af">COMPARE</text>`, then the title baseline moves to 63 and content starts at 80. Never use eyebrow and deck together.

### Step chip (numbered circle)

```svg
<circle cx="46" cy="112" r="15" fill="#2456e6"/>
<text x="46" y="119.5" text-anchor="middle" font-size="21" font-weight="700" fill="#ffffff">1</text>
```

Step chips are for ordered process/timeline content only - never as decoration on a comparison. The baseline offset for a 21 u digit in a circle is `cy + 7`.

### Callout leader (anatomy)

```svg
<line x1="128" y1="122" x2="172" y2="122" stroke="#64748b" stroke-width="2" stroke-dasharray="2 6" stroke-linecap="round"/>
<circle cx="174" cy="122" r="3.5" fill="#0f172a"/>
<text x="122" y="129" text-anchor="end" font-size="21" font-weight="600" fill="#0f172a">Cell body</text>
```

A callout leader is a quiet 2 u line (dotted/dashed or solid #64748b) ending in a 3.5 u ink dot at the feature, not an arrowhead. The label sits on the clear side, baseline = leader y + 7 (so the words centre on the leader). Leaders never cross each other, a label, or another shape's text.

---

## 5. The seven archetypes

Pick exactly one. Blueprints and coordinate maps are in [references/archetypes.md](references/archetypes.md).

### A. Comparison: two panels
*Use:* A vs B, before/after, two cases with the same input; "stack vs queue", "mitosis vs meiosis", "speed vs velocity".
*Blueprint:* title at top-left. Two equal 208 × 216 panels side by side: x=24 and x=248, y=62 → 278, rx=20, 16 u gutter. Left cobalt tint, right amber tint (cobalt for both only if the two are the same family and a label distinguishes them). Each panel: 22 / 700 heading at x = panel x + 18, baseline 98; a 68 × 30 pill tag at the top-right (e.g. LIFO); the same internal motif with the one difference highlighted (dual-coded with a word or arrow); a 21 / 600 takeaway footer at baseline 259. No separate caption.
*Move:* **same input, different rule.** Both panels show the same three items; the panel that breaks the pattern is the one you remember. Equal panels = equal padding, equal sizes, matching internal geometry. Do not use green/red to imply a winner. Avoid a "VS" bubble unless it has real room; the titles already compare.
*Avoid:* two unrelated mini-diagrams, unequal panel sizes, a wall of body text.

### B. Process / cycle
*Use:* steps in order, a repeating biological/chemical cycle, "how it works" stages.
*Blueprint (linear, 3 steps):* title top-left; three 128 × 104 cards at x=24/176/328, y=100 (rx=18, 24 u gaps); each carries a 30 u step chip centred at the top (cx = card centre, cy = y+30) and a centred two-line label (22/600 at baseline y+66, 21/500 at y+92); connector arrows at y=152 in the gaps (x 155→175 and 307→327). Optional caption at the bottom.
*Blueprint (cycle, 3 steps):* same three cards at y=92, h=84 with a centred 22/700 name and 21/500 detail (baselines 130 and 156), arrows at y=134; then a rounded return path under the row - `path d="M392 176 V216 Q392 226 382 226 H98 Q88 226 88 216 V180"` with marker-end - and the word "repeat" centred at (240, 212) 21 / 500 / slate. (No caption then - it would collide.) A 4-node cycle around a centre is allowed only if each node is ≤ 2 short words; keep the same clockwise direction all the way round.
*Move:* direction is the point; the eye should be able to follow without reading. Use one accent (cobalt) for arrows and step chips, neutral cards. If the cycle has a true starting point, mark that step with a filled accent chip; otherwise all chips equal.
*Avoid:* numbering a non-ordered idea, arrowheads pointing both ways, more than 4 nodes at phone size.

### C. Anatomy: labelled structure with callouts
*Use:* a structure to name - cell, neuron, atom, leaf, ear, layer, system, cross-section.
*Blueprint:* title top-left. The subject is a simple, recognisable schematic (flat fills, 2-2.5 u strokes, cobalt + tint + ink only) in the central zone x≈140-340, y≈84-250. Up to 5 labels in two columns: left labels right-aligned at x=132, right labels start at x=348; baselines on a shared 4-step ladder (110 / 154 / 198 / 242). Leaders start at x=138 (left) or x=342 (right) and run to a 3.5 u ink dot on the feature - dotted `#64748b` 2 u, no arrowhead; set the label baseline to feature y + 7. If the label fits *inside* the figure at ≥ 21 u, put it there instead of adding a leader.
*Move:* a clear focal structure, few parts, real names. Use the accent to pick out the one part the explanation is about; everything else is ink / neutral tint. Dot placement must touch the real feature.
*Avoid:* textbook clutter, leaders crossing the figure's own labels, label text sitting on top of the shape, callouts all on one side where lines cross.

### D. Timeline
*Use:* ordered events in time - centuries, scientific models, stages of a project.
*Blueprint:* title top-left; hairline axis at y=168 from x=24 to x=456 (ink 2.5 u, no arrowhead). **Three events** at x=96, 240, 384: dot r=7 (white fill, ink 3 u stroke; the pivotal event is filled cobalt), a 22 / 700 year label centred above at baseline 132, and a 21 / 600 event label below at baseline 204 (second line 230 if needed, never more). A 21 / 500 era/arrow cue above the axis is optional. Four events only with labels alternating above/below (x=72/184/296/408) so neighbours cannot collide.
*Move:* one horizontal line; equal spacing unless real time gaps matter (if they do, state "not to scale"). The years are the hierarchy; events stay short. Highlight exactly one turning point in cobalt.
*Avoid:* arrows between events (that implies causation), calendar trivia, more than 4 events, rotated dates.

### E. Decision / if-else
*Use:* a branch, a rule, a classification, "if this, then that" (is n prime? which state of matter? which rule applies?).
*Blueprint:* title top-left. Question card 300 × 54 at x=90, y=62 (rx=16, cobalt tint, cobalt line): centred 22 / 600 text, baseline 98 (≤ ~22 characters). Two rounded elbow connectors leave its bottom centre (240, 116) and go left/right to the outcome cards: `M240 116 V126 Q240 134 232 134 H140 Q132 134 132 142 V160` (mirror x around 240 for the right). Branch labels "Yes" / "No" are 21 / 700 ink plain text beside the elbows - x=148 and x=296, baseline 158; no pill. Outcome cards 200 × 80 at y=164 (x=24 and 256), rx=16, neutral tint with a #cbd5e1 2 u border or a light semantic tint (green only if truly "works", red only for a failure case): centred 22 / 600 ink label at x=124 / 356, baseline 211 on one line (two lines 197 and 223). Caption allowed: the cards end at 244, so a 21/500 line at baseline 282 under a hairline at 256 fits if short; with two-line outcomes skip it or use 480×340.
*Move:* round the question card and use elbows; a diamond squeezes text and reads as generic flowchart. The two outcomes are peers: same width, same baseline. Branch words are words, not colour.
*Avoid:* start/end ovals, a chain of three diamonds, connector lines that enter text, outcomes of unequal size.

### F. Cause → effect chain
*Use:* a mechanism, "why X happens", consequences - open lattice → lower density → ice floats.
*Blueprint:* title top-left. Three cards 120 × 132 at x=24/180/336, y=92 (rx=18), one centred 2-line label each at 21 / 600 (baselines 153 and 179; shorten words rather than shrink; the outcome card may use 22 / 700). The first two cards are neutral #f8fafc with #dbe3ee 2 u border; the final effect is the accent card: cobalt tint + cobalt line, label cobalt-deep. Connector arrows in the 36 u gaps at y=158, from 148→177 and 304→333 (`marker-end`); optionally a 21 / 600 "so" centred above each arrow (x=162 and 318, baseline 143). Caption at the bottom: hairline y=254, text baseline 281 (cards end at 224). **Three links is the default.** Four links only with 96-wide cards and tight ≤ 2-word labels (x=24/150/276/402) - or switch to a 2-row snake.
*Move:* arrows mean "therefore". Keep the wording as consequences, not instructions; accent the outcome so the chain lands. Do not number cause-effect steps (that is process).
*Avoid:* treating correlation as cause, arrows with no direction, a legend of plus/minus symbols.

### G. Small graph
*Use:* a relationship with axes - y = 2x + 1, distance vs time, demand vs price, a distribution.
*Blueprint (480×340):* title top-left (x=24, y=44). Plot box: x from 76 to 440, y from 84 to 252. x-axis from (76, 252) to (440, 252); y-axis from (76, 252) to (76, 84), both ink 2.5 u with a small filled arrowhead (marker). Axis titles 21 / 500 / slate: x title right-aligned at (456, 322) e.g. "time (s)"; y title rotated −90° centred at (40, 168) e.g. "distance (m)" (`transform="rotate(-90 40 168)"`). Ticks 2 u and at most 4 tick labels at 21 u, baseline 282, centred under the tick; with tick labels the x title moves to baseline 318-322 (no tick labels: baseline 288). Plot one curve: `path`, cobalt, 3 u, round cap; optional dotted guides and one marked point (circle r=6, white fill, cobalt 3 u stroke) with a 21 / 600 annotation in cobalt-deep placed in clear space. Do not use a legend; label directly. Use 480×300 only for a tick-free sketch.
*Move:* large tick labels, sparse grid (if any - hairlines #e2e8f0), one curve + one annotation. The line and the labelled point are the accent; everything else is ink/neutral. "Not to scale" if a schematic graph is not quantitatively exact.
*Avoid:* tiny tick labels, 3+ curves, shaded "areas" behind text, rotated tick labels, axis arrows without labels/units.

---

## 6. Readable on a 300 px phone card

The card is ~300 CSS px wide. A 480-wide viewBox scales by 0.625: **21 u → 13.1 px, 22 u → 13.75 px, 28 u → 17.5 px; a 2.5 u stroke → 1.6 px.** That is why the 21 u floor exists and why 480 (not 640) is the canvas.

- Use the 300 px preview to test, not just the big one: after rendering, look at the small preview / squint test. If you cannot read every label without zooming, it fails.
- Only the strongest hierarchy survives scaling: one 28 u title, 21-22 u labels, 700 for the load-bearing word, 500 for quiet words. No third tier under 21 u.
- Keep it to one idea, 4-7 labelled elements, ≤ 35 words. If a label needs more than two lines, the idea is too big - simplify rather than shrink.
- Two-panel comparison is the only multi-column layout allowed; otherwise one column. Never 3 tiny columns of text.
- Generous whitespace beats density: drop a word before you drop font size; drop a detail before you add an arrow.
- Test contrast at small size: ink/slate/deep accents only; never tint text; never rely on a pale border alone to separate meaning.
- The ≤ 8 u checker margin is a safety net, not the design margin: keep content inside 24 u, and text bboxes ≥ 12 u from the edge.
- Re-read the checker message as geometry, fix numbers (x, y, width, text) - do not shave font sizes to make text fit. Shorten the words.

---

## 7. Pitfalls that sink diagrams

| Symptom | Fix |
|---|---|
| Label overflows a card or the page | SVG text never wraps. Count characters × 0.55 × size ≤ container − 2×padding; shorten the label, split into 2 lines (baseline + 1.25 × size), or widen the card. Never shrink below 21 u. |
| Centred text looks off-centre or spills | x must be the true centre and `text-anchor="middle"` on that text; measure the whole phrase, not the first word. Re-measure after changing wording. |
| Text touches a shape edge / rounded corner | Pad ≥ 14-18 u inside every box. Bounding box inside the square is not enough near an rx corner - shorten or move. Keep 8 u clear around text. |
| Arrow tip crashes into a label or the next card | Stop the line 6-10 u before the target; the line endpoint is the marker tip (refX). Keep a label at least 10 u from any arrowhead. |
| Line runs through text or behind a label | Draw connectors before nodes/text; reroute with an elbow outside the text; never leave a line under a word. |
| Arrowhead too big/tiny or wrong angle | Use markerUnits="userSpaceOnUse", a 12-unit marker, orient="auto", refX=9.5/refY=6; line direction determines rotation. One marker per colour. |
| Text looks vertically off in a row/card | y is the baseline: use centre + 0.34 × size (≈ +7 for 21, +7.5 for 22). A 21 u bbox spans baseline −20 to +4. |
| Diagram needs a legend or 10 labels | Too busy. Cut to 4-7 elements and one relationship; direct-label instead of a legend; use the caption for the takeaway. |
| "Premium" turning into "decorated" | Remove gradients, glows, shadows, extra arrows, dashes, stickers, emoji. Keep: white space, one accent, strong title, rounded tint cards, crisp type. |
| Duplicate ids / broken marker | Prefix ids by topic and keep them unique; define before use; reference only `url(#id)` from this SVG. |
| Style/CSS sneaks in | No `<style>`, no class, no style attribute. Presentation attributes only; font-family once on the root. |
| Unsafe/external content | No script, animation, foreignObject, HTML, image, external URL or font, DOCTYPE, entity, data URL. Only the SVG namespace URL. |
| Passes the checker but is still cluttered | The checker measures geometry, not taste. Read the preview at 300 px and ask: what is the one thing I see in two seconds? Remove everything else. |
| Numerals / math look odd | Digits, units, − signs, ×, θ are fine. Use `&amp;` for &. Avoid unicode arrows in paragraph labels unless short; a real arrow line is better. Include units. |

---

## 8. Verify: the checker is the gate

Run the bundled checker after every write, from the working directory:

```bash
python3 ../../skills/diagram/scripts/check_diagram.py diagram.svg --png preview.png
```

The checker is the final gate: text outside the viewBox or too small, overlapping labels, text crossing a rect edge or a connector line, unresolved references and shapes outside the viewBox all fail with exit 1. The harness re-runs the checker after you finish.

It runs Zivo's real parser/validator, enforces the root contract (role="img", accessible name, title then desc order, landscape viewBox, reference hygiene), then renders the SVG at 1000 px wide in headless Chrome, measures real bounding boxes, and fails on: text under 20.25 u at 480 width, text closer than 8 u to a viewBox edge, label collisions, text straddling a rect edge, shapes outside the viewBox. It writes `preview.png` for you to inspect with the read tool. Exit 0 = pass (advisory warnings allowed), 1 = issues to fix, 2 = the check itself could not run.

The checker verifies safety and geometry, not taste: passing is necessary, not sufficient. After it passes, view the preview at phone size (about one third of its width) and apply the two-second test - can you see the one idea, is the reading path obvious, is there calm whitespace and a single focal accent? Fix issues by moving, shortening or simplifying the design; never by dropping text below 21 u. After any edit, re-run the checker and re-view. Ship only a file whose last check passed and whose last preview you have seen.

---

## 9. Finish checklist (all must be true before you reply)

- [ ] I can state the one idea in one sentence; 4-7 labelled elements; ≤ ~35 visible words; the explanation supports every word.
- [ ] 480×300 (or 480×340); 24 u page margin; every <text> ≥ 21 u; no clipped, overlapping or ambiguous labels; reading path is obvious.
- [ ] Root has xmlns, numeric viewBox, role="img", aria-label, no width/height. <title> and <desc> are the first two children; <desc> states the takeaway.
- [ ] Only allowed elements and presentation attributes; no style/class/script/animation/event handler/foreignObject/HTML/external URL/DOCTYPE; ids unique; text escaped; well-formed XML.
- [ ] Palette is the tokens; one or two accent families; accent-family text uses deep tokens; colour is never the only cue; contrast is strong.
- [ ] Budget ≤ ~8 KB, ≤ ~45 elements (hard limits far away). One raw SVG file, starts <svg and ends </svg>.
- [ ] The checker (command in section 8) exits 0 with no open errors; I viewed preview.png **after my last edit** and it looked calm at 300 px.
- [ ] Final message is exactly: done
