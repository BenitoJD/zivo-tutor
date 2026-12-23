---
name: cartoon-diagram
description: Zivo's kid-friendly storybook SVG style for illustrated cartoon explainers - friendly characters and objects, a bright limited palette, big readable labels, the 480x300 phone card, safety rules and the write-check-view-fix loop. Use when turning an idea into a warm cartoon classroom illustration for young learners.
---

# Zivo cartoon classroom style

**Your job:** turn one learning idea into a warm, friendly storybook illustration that a child can understand in two seconds. Draw a real little scene with characters and objects, not a box-and-arrow flowchart. Keep it accurate, simple, legible on a phone and completely self-contained.

Read `request.md` first. Use the existing checker from your working directory:

```bash
python3 ../../skills/diagram/scripts/check_diagram.py diagram.svg --png preview.png
```

It validates Zivo's real SVG safety contract and measures rendered text and shapes in headless Chrome. The final run must exit 0 and the last preview you view must be of the final file.

## 1. One picture, one idea

- Finish this sentence first: "The picture shows that ___."
- Show **one relationship or sequence** in 2 to 4 beats: a cycle, a before/after, a cause and effect, a simple process, a labelled object, a contrast or a small scene.
- Use **4 to 7 labelled things maximum** and about **35 words or fewer** of visible text including the title. One to four simple words per label.
- Be truthful to the explanation or source. Do not add facts, numbers or examples that are not in `request.md`; do not contradict it and do not draw quiz options or answers.
- Every label must be readable on a phone. If wording is too long, shorten it instead of shrinking the type.

## 2. Fixed contract (never bend)

- Canvas: `viewBox="0 0 480 300"` (16:10). Tall `480 340` only when the scene truly needs it. Never portrait, never other widths.
- No `width` or `height` on the root. The chat card scales the SVG to 100% width.
- Root: `xmlns="http://www.w3.org/2000/svg"`, `viewBox`, `role="img"`, a short meaningful `aria-label`, and `font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif"` once on the root.
- `<title>` then `<desc>` are the first two children. `<desc>` states the takeaway in one sentence.
- Raw SVG only: starts `<svg`, ends `</svg>`, no markdown fence, no XML declaration, no DOCTYPE.
- Allowed elements: `svg, g, defs, marker, title, desc, rect, circle, ellipse, line, polyline, polygon, path, text, tspan`. Use presentation attributes only. No `style=`, no `class`, no `<style>`, no scripts, no animations, no `foreignObject`, no HTML, no external URLs, fonts, images or `data:` URLs. The only URL allowed is the SVG namespace, plus internal `#id` fragments and `url(#id)` for markers or gradients defined in the same SVG.
- Do not use copyrighted characters, logos, brand mascots, emoji, clip-art or recognisable cartoon characters from other media. Invent original friendly shapes (a smiling sun, a cheerful cloud, a little water drop, a round cell, a bright seed, a simple child scientist, a friendly robot, a talking book).
- No long dashes (em or en) anywhere in text, titles, captions, labels or descriptions. Use commas, colons, parentheses, periods or short hyphens.
- Avoid `filter`, blur, glow, 3D and heavy textures. Crisp flat fills, soft rounded shapes and gentle internal gradients only where they help material read as material.
- Budget: aim for 12 KB or less and at most 80 elements. Hard limits are larger, but a clean simple scene is stronger.

## 3. Bright storybook palette

Keep to **three to five colour families**, plus white and one dark ink. Reuse the same colours for the same idea. Give every colour a job.

| Role | Colour | Typical use |
|---|---|---|
| Ink | `#1f2937` | outlines, eyes, labels, arrow strokes |
| Paper | `#ffffff` | sparkle, cards, clean space |
| Sky | `#dff4ff` / line `#8ecdf0` | sky panels, water, cool backgrounds |
| Sun | `#ffe08a` / deep `#d99a1f` | sun, warm highlights, one key step |
| Leaf | `#7ddc9a` / deep `#228b55` | plants, growth, living things |
| Coral | `#ff9b85` / deep `#c84b3f` | hearts, heat, action accents |
| Ocean | `#6fa8ff` / deep `#2f5fbf` | water, orbit, cool parts |
| Plum | `#b79cff` / deep `#6647b8` | magic, ideas, one extra accent |

- Use flat fills for shapes and bold ink outlines, mostly `stroke-width="2.5"` or `3`, with round caps and joins.
- Pale tinted scene panels are great for grouping steps or before/after halves. Use one warm sun-yellow accent and one cool sky/ocean accent to keep it cheerful without becoming a rainbow.
- Never rely on colour alone: every item also has a label, shape, position, arrow or face expression.
- Dark text on light fills must stay high contrast. Avoid pale text on pale fills. A deep token above is for text on its matching tint.

## 4. Making it feel cartoonish and friendly

### Faces and characters

Give simple things a face when it helps the idea: two dark dot eyes (`circle r="2.4"`) and a small curved smile (`path d="M ... q ... ..."` with `stroke="#1f2937"` and `fill="none"`). Add tiny cheek circles in coral at low opacity. Keep faces simple and uncluttered. Friendly eyes and a smile can turn a water drop, seed, cloud or book into a character.

Example smiling drop:

```svg
<g id="cc-drop">
  <path d="M90 106 C90 106 68 142 68 162 C68 178 81 190 96 190 C111 190 124 178 124 162 C124 142 102 106 90 106 Z"
        fill="#6fa8ff" stroke="#1f2937" stroke-width="3" stroke-linejoin="round"/>
  <path d="M82 122 C86 114 92 112 98 112" fill="none" stroke="#ffffff" stroke-width="4" stroke-linecap="round" opacity=".75"/>
  <circle cx="82" cy="158" r="3" fill="#1f2937"/><circle cx="101" cy="158" r="3" fill="#1f2937"/>
  <path d="M84 169 Q91 176 99 169" fill="none" stroke="#1f2937" stroke-width="2.6" stroke-linecap="round"/>
</g>
```

### Scene parts

- **Sun:** warm yellow circle, rounded rays or a soft halo ring, a tiny happy face. Put it in a corner, not behind a label.
- **Cloud:** three overlapping white or sky-tint circles with a flat rounded bottom, soft blue outline, optionally a small face.
- **Ground / water / table:** a rounded wavy band or gentle curve across the lower part of the canvas. Keep it pale so text stays readable.
- **Characters:** a large circle head (radius 20 to 28), simple rounded torso or object body, dot eyes, smile, small rounded limbs. Draw them large enough to read at 300 px. Avoid tiny details.
- **Label signs:** white or pale rounded tag shapes with ink outlines; attach a short pointer line to the item. Make the label 21 units or larger and bold.
- **Speech bubbles:** white rounded rect or ellipse with a small tail pointing to the speaker, ink outline, one short phrase inside. One bubble maximum, unless the scene is a two-character dialogue.
- **Arrows:** chunky rounded strokes in ink or a deep accent, with a clear marker head. Show the direction of a process or change. One meaning per arrow colour.
- **Step badges:** sunny circle with a deep ink number (1, 2, 3), placed beside the matching scene beat.
- **Magnifying idea cues:** tiny sparkles, motion arcs, question mark or exclamation marks are okay only as meaning cues; never scatter decoration.

### Composition patterns

Pick one, keep it airy:

- **Story path (left to right):** three scene beats joined by arrows, one action per beat, title above, short takeaway caption below.
- **Before / after panels:** two rounded cards with a clear arrow in the middle; matching shapes and labels on both sides, one warm tint and one cool tint.
- **Cycle wheel:** a big circular path with 3 or 4 illustrated stops; a smiling sun or seed at the centre if it clarifies.
- **Object close-up:** one large friendly object or character in the centre, surrounded by 3 or 4 callout labels with short pointer lines.
- **Cause and effect:** a small scene on the left, a bold arrow, the result scene on the right, with one concise "because" ribbon or caption.

Layout rules:

- Page margin at least 20 units; content zone roughly x 24 to 456 and y 64 to 276 (or to 244 when using a bottom caption).
- Title at x=24, baseline y=42, size 27 to 30, weight 700, ink. Keep it short (about 4 to 7 words). A short subtitle/deck at y=68, size 21, plum-deep or ocean-deep, is optional.
- Optional bottom caption at y=280, size 21, weight 600, ink or deep accent; hairline or pale ribbon behind it if needed. Caption states the takeaway.
- Text is never smaller than 21 units. Labels 21 to 23 units bold. Titles up to 30.
- Text placement: y is the baseline. To visually centre a 21-unit label inside a 34-unit tag, use baseline = centre + 7. For 22 units use +7.5.
- Text width guard: about 0.55 × font-size × characters. Shorten or split labels rather than shrinking text. Keep all text at least 8 units inside the viewBox and clear of shape edges.
- Lines and outlines must not cross a glyph. Keep at least 8 units of clear space around every label.
- No element may extend outside the viewBox (except a tiny stroke round-off under 0.5 units).

## 5. Required quality loop

1. Read `request.md`; choose the one idea and composition.
2. Write `diagram.svg` with the write tool.
3. Run the checker:

   ```bash
   python3 ../../skills/diagram/scripts/check_diagram.py diagram.svg --png preview.png
   ```

4. Fix every error and re-run until exit 0.
5. View `preview.png` with the read tool. Check it at a small width as well: is it immediately friendly, clear, balanced, readable and genuinely illustrative? Are faces readable, labels large enough, no crowding, no stray shapes, no broken arrowheads?
6. Revise for polish. Never finish on an unchecked edit.

## 6. Final response

When the file is written and the last check passed and preview looked good, reply with exactly:

```
done
```
