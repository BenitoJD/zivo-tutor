# Worked examples — two diagrams at the bar

Both files below are verbatim `diagram.svg` outputs in the house system. Each passed `learning_blocks.validate_diagram()` and the final `check_diagram.py diagram.svg --png preview.png` (exit 0, geometry clean). Treat them as calibration for tone, spacing and decision-making — not as clip art to paste. The content must always come from Maya's explanation.

What to copy from both: a white canvas, one left-aligned 28 u title, ink labels at 21–22 u, soft tinted cards with 2 u borders and 18–20 u radii, one cobalt accent, an obvious reading path, and nothing decorative. Note how much of the canvas is empty — the whitespace is the design.

---

## Example 1 — Comparison: "Stack vs queue"

**Idea sentence:** A stack removes the newest item first; a queue removes the oldest item first.  
**Archetype:** Comparison — two equal panels.  
**Canvas:** 480 × 300. 15 text nodes, 35 elements, 3.7 KB. Text margins: L 24 / T 17 / R 50 / B 37 u.

**Design decisions worth reusing**

- **Same input, one difference.** Both panels hold the same A, B, C. Only the cell that leaves first is filled with the panel accent and has the arrow + "out" label. The comparison happens before you read a word.
- **Two named panels, one idea.** Left is cobalt (LIFO), right is amber (FIFO). Amber is acting as "the other category" here, never as a warning — and both sides are named in 68 × 30 pills, so colour is not the only cue.
- **Equal weight.** Both panels are 208 × 216 at y=62, same radius, same padding, same heading baseline 98, same footer baseline 259. The eye trusts the comparison because nothing is privileged.
- **Reading path.** Title top-left → panel heading → highlighted cell and "out" arrow → footer takeaway. Vertical stack on the left, horizontal row on the right: the different geometry itself signals "different rule".
- **Type.** Title 28/700, headings 22/700 in each hue's deep token, cells 22, footers 21/600. Nothing under 21 u. Pill letter-spacing 0.5; no other tracking.
- **No caption.** The two footers are the captions. Adding another line at the bottom would repeat them and crowd the 16 u gutter.

```svg
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 480 300" role="img" aria-label="A stack removes the newest item first; a queue removes the oldest item first" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif">
  <title>Stack vs queue: which item leaves first?</title>
  <desc>A stack removes the newest item first (LIFO). A queue removes the oldest item first (FIFO).</desc>
  <defs>
    <marker id="sq-arr-cobalt" viewBox="0 0 12 12" refX="9.5" refY="6" markerWidth="12" markerHeight="12" markerUnits="userSpaceOnUse" orient="auto"><path d="M2.5 2 L9.5 6 L2.5 10" fill="none" stroke="#2456e6" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></marker>
    <marker id="sq-arr-amber" viewBox="0 0 12 12" refX="9.5" refY="6" markerWidth="12" markerHeight="12" markerUnits="userSpaceOnUse" orient="auto"><path d="M2.5 2 L9.5 6 L2.5 10" fill="none" stroke="#b45309" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></marker>
  </defs>

  <text x="24" y="44" font-size="28" font-weight="700" fill="#0f172a">Stack vs queue</text>

  <rect x="24" y="62" width="208" height="216" rx="20" fill="#e9f0ff" stroke="#bfd2ff" stroke-width="2"/>
  <rect x="248" y="62" width="208" height="216" rx="20" fill="#fff4da" stroke="#efd39b" stroke-width="2"/>
  <text x="42" y="98" font-size="22" font-weight="700" fill="#1e40af">Stack</text>
  <text x="266" y="98" font-size="22" font-weight="700" fill="#92400e">Queue</text>
  <rect x="148" y="75" width="68" height="30" rx="15" fill="#2456e6"/>
  <text x="182" y="97" font-size="21" font-weight="700" fill="#ffffff" text-anchor="middle" letter-spacing="0.5">LIFO</text>
  <rect x="372" y="75" width="68" height="30" rx="15" fill="#b45309"/>
  <text x="406" y="97" font-size="21" font-weight="700" fill="#ffffff" text-anchor="middle" letter-spacing="0.5">FIFO</text>
  <rect x="78" y="206" width="100" height="30" rx="10" fill="#ffffff" stroke="#2456e6" stroke-width="2.2"/>
  <text x="128" y="228.5" font-size="22" font-weight="600" fill="#0f172a" text-anchor="middle">A</text>
  <rect x="78" y="172" width="100" height="30" rx="10" fill="#ffffff" stroke="#2456e6" stroke-width="2.2"/>
  <text x="128" y="194.5" font-size="22" font-weight="600" fill="#0f172a" text-anchor="middle">B</text>
  <rect x="78" y="138" width="100" height="30" rx="10" fill="#2456e6"/>
  <text x="128" y="160.5" font-size="22" font-weight="700" fill="#ffffff" text-anchor="middle">C</text>
  <line x1="128" y1="135" x2="128" y2="121" stroke="#2456e6" stroke-width="2.5" stroke-linecap="round" marker-end="url(#sq-arr-cobalt)"/>
  <text x="140" y="130" font-size="21" font-weight="600" fill="#1e40af">out</text>
  <rect x="266" y="170" width="52" height="36" rx="10" fill="#b45309"/>
  <text x="292" y="195" font-size="22" font-weight="700" fill="#ffffff" text-anchor="middle">A</text>
  <rect x="324" y="170" width="52" height="36" rx="10" fill="#ffffff" stroke="#b45309" stroke-width="2.2"/>
  <text x="350" y="195" font-size="22" font-weight="600" fill="#0f172a" text-anchor="middle">B</text>
  <rect x="382" y="170" width="52" height="36" rx="10" fill="#ffffff" stroke="#b45309" stroke-width="2.2"/>
  <text x="408" y="195" font-size="22" font-weight="600" fill="#0f172a" text-anchor="middle">C</text>
  <line x1="292" y1="167" x2="292" y2="153" stroke="#b45309" stroke-width="2.5" stroke-linecap="round" marker-end="url(#sq-arr-amber)"/>
  <text x="304" y="162" font-size="21" font-weight="600" fill="#92400e">out</text>
  <text x="42" y="259" font-size="21" font-weight="600" fill="#0f172a">Newest out first</text>
  <text x="266" y="259" font-size="21" font-weight="600" fill="#0f172a">Oldest out first</text>
</svg>
```

**Checker:** PASS — 15 texts, 21–28 u, 0 overlaps, 0 box crossings, 0 shapes outside the viewBox.

---

## Example 2 — Cause → effect chain: "Why ice floats"

**Idea sentence:** An open hydrogen-bond lattice makes ice less dense than water, so ice floats.  
**Archetype:** Cause → effect chain — three links, arrows mean "so".  
**Canvas:** 480 × 300. 10 text nodes, 22 elements, 2.4 KB. Text margins: L 24 / T 17 / R 55 / B 15 u.

**Design decisions worth reusing**

- **Three links, each one concept.** "Open lattice" → "Lower density" → "Ice floats". Two short lines per card, centre-aligned, baselines identical across cards (153 / 179), so the middle of the chain reads as a single rhythm.
- **The chain lands on an accent.** Cards 1–2 are quiet neutral #f8fafc with a #dbe3ee border; the outcome card is the only tinted shape — cobalt tint + cobalt line and 22/700 cobalt-deep words. There is exactly one accent shape on the page.
- **"so" is the only decoration, and it carries meaning.** The 21/600 cobalt-deep "so" sits in the 36 u gap above each 2.5 u arrow, centred at x=162 and x=318, baseline 143 — clear of both cards and both arrows. If the arrows already read as consequence, these words could be dropped; they are not ornament.
- **Caption completes the mechanism.** "An open lattice makes ice less dense." is the one fact the three labels compress. A hairline at y=254 separates it from the diagram; 21/500 slate. The first draft was 49 characters and the checker sent it back (only 5.3 u right margin) — the fix was to shorten the sentence, never to shrink the font.
- **Labels fit their cards.** The first draft used "Less dense / than water" and "Ice floats" on one line; at 21–22 u with weight 600 those phrases nearly touched the card borders (less than 8 u padding). Rewording to "Lower / density" and breaking "Ice / floats" restored real internal air without changing type size.
- **Alignment.** Three 120 × 108 cards at x=24 / 180 / 336, y=100, 36 u gaps; arrows on the shared centre line y=158, tips at 177 and 333, 3 u before the next card.

```svg
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 480 300" role="img" aria-label="An open hydrogen-bond lattice makes ice less dense than water, so ice floats" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif">
  <title>Why ice floats</title>
  <desc>Hydrogen bonds hold water molecules in an open lattice, so ice is less dense than liquid water and floats.</desc>
  <defs>
    <marker id="ice-arrow" viewBox="0 0 12 12" refX="9.5" refY="6" markerWidth="12" markerHeight="12" markerUnits="userSpaceOnUse" orient="auto"><path d="M2.5 2 L9.5 6 L2.5 10" fill="none" stroke="#2456e6" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></marker>
  </defs>
  <text x="24" y="44" font-size="28" font-weight="700" fill="#0f172a">Why ice floats</text>
  <rect x="24" y="92" width="120" height="132" rx="18" fill="#f8fafc" stroke="#dbe3ee" stroke-width="2"/>
  <rect x="180" y="92" width="120" height="132" rx="18" fill="#f8fafc" stroke="#dbe3ee" stroke-width="2"/>
  <rect x="336" y="92" width="120" height="132" rx="18" fill="#e9f0ff" stroke="#bfd2ff" stroke-width="2"/>
  <text x="84" y="153" font-size="21" font-weight="600" fill="#0f172a" text-anchor="middle">Open</text>
  <text x="84" y="179" font-size="21" font-weight="600" fill="#0f172a" text-anchor="middle">lattice</text>
  <text x="240" y="153" font-size="21" font-weight="600" fill="#0f172a" text-anchor="middle">Lower</text>
  <text x="240" y="179" font-size="21" font-weight="600" fill="#0f172a" text-anchor="middle">density</text>
  <text x="396" y="153" font-size="22" font-weight="700" fill="#1e40af" text-anchor="middle">Ice</text>
  <text x="396" y="179" font-size="22" font-weight="700" fill="#1e40af" text-anchor="middle">floats</text>
  <line x1="148" y1="158" x2="177" y2="158" stroke="#2456e6" stroke-width="2.5" stroke-linecap="round" marker-end="url(#ice-arrow)"/>
  <line x1="304" y1="158" x2="333" y2="158" stroke="#2456e6" stroke-width="2.5" stroke-linecap="round" marker-end="url(#ice-arrow)"/>
  <text x="162" y="143" font-size="21" font-weight="600" fill="#1e40af" text-anchor="middle">so</text>
  <text x="318" y="143" font-size="21" font-weight="600" fill="#1e40af" text-anchor="middle">so</text>
  <line x1="24" y1="254" x2="456" y2="254" stroke="#dbe3ee" stroke-width="1.5"/>
  <text x="24" y="281" font-size="21" font-weight="500" fill="#475569">An open lattice makes ice less dense.</text>
</svg>
```

**Checker:** PASS — 10 texts, 21–28 u, 0 overlaps, 0 box crossings, 0 shapes outside the viewBox.

---

## Reuse checklist for a new diagram

1. Write the idea sentence first; if it needs an "and", cut one half.
2. Pick the archetype; start from its coordinate blueprint in `archetypes.md`, then adapt.
3. Assign labels from Maya's explanation, shortest honest wording, two lines maximum.
4. Draw in this order: tint panels → connectors → cards/shapes → text.
5. Budget: 4–7 labelled elements, ≤ ~35 words, ≤ 8 KB, every text ≥ 21 u.
6. Run the checker; read every issue as a geometry fix. Then view the PNG at phone scale and delete anything that is not helping.
