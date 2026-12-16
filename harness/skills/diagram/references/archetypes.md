# Archetype blueprints — 480×300 coordinate maps

Read `SKILL.md` first. This is the coordinate cookbook for its archetype section: one layout family per idea, in the house system (24 u page margin, title x=24 y=44, 28/700 ink, 21 u text floor, content inside x=24..456, y≤276 — y≤244 if you also use a bottom caption).

Blueprints are starting plans, not laws. Adjust them for the content, then let `check_diagram.py` and your own eye judge the result. Every map assumes the title is already written and the accent is cobalt unless the notes say otherwise. One archetype per diagram.

---

## 1. Comparison — two panels

**Pick it when** two things share an input but differ in a rule or outcome: stack vs queue, mitosis vs meiosis, speed vs velocity, before vs after.

**The move:** *same input, one difference, highlighted.* Both panels repeat the same three-item motif; only the highlighted item and its arrow differ. The eye compares before it reads.

```text
x=24                 x=232 x=248               x=456
  Stack vs queue                                 title y=44
┌────────────────────┐ ┌────────────────────┐   y=62
│ Stack         [LIFO]│ │ Queue        [FIFO]│   heading y=98
│        ↑ out        │ │        ↑ out        │
│     ┌─────────┐     │ │  ┌───┐ ┌───┐ ┌───┐  │
│     │    C    │     │ │  │ A │ │ B │ │ C │  │
│     ├─────────┤     │ │  └───┘ └───┘ └───┘  │
│     │    B    │     │ │                     │
│     ├─────────┤     │ │                     │
│     │    A    │     │ │                     │
│     └─────────┘     │ │                     │
│ Newest out first    │ │ Oldest out first    │   footer y=259
└────────────────────┘ └────────────────────┘   y=278
```

- Panels: `x=24` and `x=248`, `y=62`, `width=208`, `height=216`, `rx=20`, 2 u border. Left cobalt tint + cobalt line; right amber tint + amber line. No caption (the two footers are the caption).
- Headings: 22/700 at `x=42` / `x=266`, baseline 98, use the panel hue's **deep** token. Tag pill: 68×30 rx=15 at `x=148` / `x=372`, `y=75`; 21/700 white, `text-anchor="middle"` at 182 / 406, baseline 97. For tags > 4 letters use plain 21/700 accent-deep text instead of a pill.
- Contents: the left column centre is x=128, the right is x=356. The example uses a 3-cell vertical stack (cells 100×30 rx=10, x=78, tops 138/172/206) and a 3-cell horizontal row (52×36 rx=10, x=266/324/382, y=170). You may swap in any same motif — e.g. two water molecules vs two ice molecules — as long as both sides use the same shapes and sizes.
- The item that leaves / differs is filled with the accent and its letter is white 22/700; all other cells are white with a 2.2 u accent border and ink text. The arrow rises from the highlighted cell: left `x=128, y1=135 → y2=121`; right `x=292, y1=167 → y2=153`; 2.5 u stroke + marker. "out" labels: 21/600 accent-deep at (140, 130) and (304, 162).
- Footers: 21/600 ink at x=42 / 266, baseline 259. Six words total is plenty.

**Don't** use green/red for a neutral comparison (use cobalt + amber, and name both sides). Don't use a "VS" bubble — the gutter is only 16 u. Keep both panels exactly equal in width, height, padding and internal geometry.

---

## 2. Process / cycle

**Pick it when** an order matters: stages of a method, a cycle, "what happens next". If causes are the point, use the cause→effect chain instead.

### 2a. Linear process — three steps

```text
  How a bill becomes law                      title y=44
  ┌──────────┐     ┌──────────┐     ┌──────────┐   y=100
  │    (1)   │     │    (2)   │     │    (3)   │
  │  Introduced   │  →  │  Committee   │  →  │   Signed  │
  │    in House   │     │  reviews it  │     │  or vetoed│
  └──────────┘     └──────────┘     └──────────┘
                                                      y=204
  (optional caption, rule y=256, text y=282)
```

- Cards: 128 × 104, rx=18, `x=24 / 176 / 328`, `y=100`; neutral tint #f8fafc with #dbe3ee border, or cobalt tint with cobalt line if every step is one idea. 24 u gaps.
- Step chip: 15 u circle at `cx = card x + 64`, `cy = y + 30`; fill #2456e6; 21/700 white digit, baseline `cy + 7` = `y + 37`; `text-anchor="middle"`. Below it, two centred lines: 22/600 ink baseline `y + 66` (=166), then 21/500 slate baseline `y + 92` (=192). Keep each line ≤ 9–10 characters at 22 u (see the width guard in SKILL.md).
- Arrows: `line x1=155 y1=152 x2=175 y2=152` and `x1=307 → 327`, 2.5 u cobalt, `marker-end`. Round elbows only if you must reroute.
- Optional caption at the bottom (content ends at 204, so there is room); if you add one, remember the y≤244 rule for anything else.

### 2b. Cycle — three steps + return

```text
  The cell cycle                               title y=44
  ┌──────────┐     ┌──────────┐     ┌──────────┐   y=92
  │   Grow   │  →  │   Copy   │  →  │  Divide  │
  │   (G1)   │     │   (S)    │     │   (M)    │   ends y=176
  └──────────┘     └──────────┘     └──────────┘
        ↑──────────── repeat ─────────────┘        return path y=226
```

- Same three cards, but `y=92`, `height=84`: centred 22/700 title at baseline 130, second line 21/500 at 156. Arrows at y=134 (155→175, 307→327).
- Return path (draw before the cards, or after — it does not touch them): `<path d="M392 176 V216 Q392 226 382 226 H98 Q88 226 88 216 V180" fill="none" stroke="#2456e6" stroke-width="2.5" stroke-linecap="round" marker-end="url(#topic-arrow-cobalt)"/>`. Arrow tip at (88, 180), 4 u under the first card. Put "repeat" centred at x=240, baseline 212, 21/500 slate.
- No caption: the return path owns the bottom band. A 4-step cycle needs 90-wide cards at x=24/138/252/366 — only if every label is ≤ 2 short words — or a 2×2 loop; 3 is the sweet spot.

**Don't** number unordered material, and never let arrows point both ways. Use one accent (cobalt) for arrows/chips; cards stay neutral or tint.

---

## 3. Anatomy — labelled structure with callouts

**Pick it when** the learner must name parts of a structure: neuron, cell, atom, leaf, ear, layer, system.

```text
  The neuron                                    title y=44
   Dendrites ───●                            ●─── Axon
                ┌─────────────────────────┐
   Cell body ───●  │    [ simple figure ]    │  ●─── Myelin
                │     x 140–340, y 84–250 │
   Nucleus   ───●  │     cobalt focal part  │  ●─── Terminal
                └─────────────────────────┘
  left labels end x=132                    right labels start x=348
```

- Labels: up to 5, in two columns. Left column is `text-anchor="end"` at `x=132`; right column starts at `x=348`. Put them on a shared 4-step ladder of baselines: **110, 154, 198, 242** (a fifth only if the figure leaves an obvious free spot; otherwise stop at 4). One- or two-word labels, ≤ ~10 characters at 21/600 ink. Use accent-deep for the one part the explanation is about.
- Leader: from the label's inner edge to a feature point. Left labels: start at `x=138`; right: start at `x=342`. `<line ... stroke="#64748b" stroke-width="2" stroke-dasharray="2 6" stroke-linecap="round"/>` and a 3.5 u ink dot at the feature end. The leader is typically horizontal or a shallow diagonal; `y1` = the feature's y, and set the label's baseline to y+7 so the words sit optically on the leader. Prefer horizontal runs to diagonal ones; never cross two leaders.
- Central figure: stay inside x 140–340, y 84–250 (a little wider is fine if no leader needs the space). Flat fills, 2–2.5 u ink strokes, cobalt tint for one focal structure, everything else white / neutral #f8fafc. Build it from a few honest primitives: `ellipse`, `circle`, `path` (simple curves), `rect rx` for layers. It must be recognisable without the labels — if you cannot draw the subject accurately, prefer another archetype or a simpler symbol.
- If a label fits **inside** the figure at ≥ 21 u (e.g. "Nucleus" in a big cell), put it there and skip the leader. Callouts are for what cannot sit inside.
- Captions are optional; with labels down to 242 you usually skip one (or use 480×340 for more height).

**Don't** write a textbook plate. Five callouts is the ceiling; leaders must not cross each other, the figure's own labels, or the figure's text. Dots must touch the actual feature, not float near it. A label may never sit on top of the shape.

---

## 4. Timeline

**Pick it when** the sequence is in time: discoveries, eras, the evolution of an idea, project milestones.

```text
  The race to the double helix                  title y=44
        1953             1928             2012
          ●────────────────●────────────────●    axis y=168
      Watson & Crick   Fleming finds     CRISPR
      publish DNA      penicillin        editing
```

- Axis: one line from (24, 168) to (456, 168), 2.5 u ink, **no arrowhead**, no ticks. A 21/500 slate era cue can sit just above the left end if it helps ("Time →").
- **Three events** at x=96, 240, 384: dot r=7 at `cy=168` (white fill, ink 3 u stroke; the pivotal event is filled cobalt and gets a 22/700 cobalt-deep year). Year label: 22/700 centred at the event x, baseline 132. Event label: 21/600 centred, baseline 204; a second line at 230 if needed, never a third.
- **Four events** only: x=72, 184, 296, 408, labels alternating above/below the axis (1 and 3 above; 2 and 4 below) so neighbours cannot collide. Keep blocks within 100 u of their dot.
- Optional caption when content ends by 244 (pair with the 3-event layout); the year is the type hierarchy — events stay short and parallel. Highlight exactly one turning point.
- If true time gaps matter, say "Not to scale" (21 u) or turn it into a small graph with real axis values; otherwise even spacing is fine and clearer.

**Don't** use arrows between events — they imply causation — and don't put 5+ events on a phone card. No rotated dates.

---

## 5. Decision — if / else

**Pick it when** one rule branches two ways: is a number even? which state of matter? which grammar rule applies?

```text
  Is n even?                                    title y=44
             ┌──────────────────────┐
             │      Is n even?      │  condition 90..390 × 62..116
             └──────────┬───────────┘
                 Yes ───┘ └─── No
            ┌─────────────┐     ┌─────────────┐  y=164
            │   Divide    │     │  Leave a    │
            │   by 2      │     │  remainder  │
            └─────────────┘     └─────────────┘  y=244
                   x=24..224            x=256..456
```

- Condition card: `x=90`, `y=62`, `width=300`, `height=54`, `rx=16`, cobalt tint + cobalt line. Question text 22/600 ink, centred at x=240, baseline 98; keep it ≤ ~22 characters or split into two lines with a taller card (then use 480×340). A rounded card, not a diamond — diamonds squeeze text.
- Elbows from its bottom centre (240, 116): left `d="M240 116 V126 Q240 134 232 134 H140 Q132 134 132 142 V160"`; right mirror: `d="M240 116 V126 Q240 134 248 134 H340 Q348 134 348 142 V160"`. 2.5 u cobalt, `fill="none"`, `stroke-linecap="round"`, `marker-end`. Tips land at x=132 and 348, 10 u above the outcome cards.
- Branch labels: 21/700 ink as plain text, baseline 158 — "Yes" left-aligned at x=148, "No" left-aligned at x=296 (or right-aligned to x=218 and start at 262 if you prefer). They sit beside the elbows, not on the line. Don't add pills.
- Outcome cards: `x=24` and `x=256`, `width=200`, `y=164`, `height=80`, `rx=16`, neutral tint #f8fafc + #cbd5e1 2 u border (a light green tint only for a true "works", red only for a failure case). 22/600 ink centred at x=124 / 356: one line at baseline 211, or two lines at 197 and 223. Same width and baseline for both outcomes. No start/end ovals.
- Caption optional: cards end at 244, so a 21/500 caption at baseline 282 with a hairline at 256 is allowed (keep it short, ≤ 30 characters). With two-line outcomes, skip it or go 480×340.

**Don't** chain three diamonds, add connector lines that enter text, or make the two outcomes unequal — they are peers.

---

## 6. Cause → effect chain

**Pick it when** the question is *why*: a mechanism, a consequence, "what happens because of this". Arrows read as "therefore".

```text
  Why ice floats                               title y=44
  ┌────────────┐   so   ┌────────────┐   so   ┌────────────┐  y=92
  │    Open    │  ───→  │   Lower    │  ───→  │    Ice     │
  │   lattice  │        │  density   │        │   floats   │
  └────────────┘        └────────────┘        └────────────┘
    x=24..144             x=180..300            x=336..456   y=224
```

- Three cards, 120 × 132, rx=18, at `x=24 / 180 / 336`, `y=92`. Cards 1–2: neutral #f8fafc, border #dbe3ee 2 u. Card 3 (the outcome): cobalt tint + cobalt line, label in cobalt-deep (22/700). This makes the chain "land" on the effect.
- Labels centred at x=84 / 240 / 396: 21/600 ink, baselines 153 and 179 (two lines max; use words of ≤ ~10 characters). Keep the wording as consequences, not instructions. If the label is short you may use one line at baseline 165.
- Arrows in the 36 u gaps, `y=158`: `x1=148 → x2=177` and `x1=304 → x2=333`, 2.5 u cobalt + marker. Optional 21/600 "so" labels centred at x=162 / 318, baseline 143, cobalt-deep — they sit above the arrows, clear of both cards. Drop the words if the arrows already say it.
- Caption: hairline at y=254, text baseline 281, 21/500 slate (cards end at 224, so there is room). Keep it ≤ ~40 characters or shorten it. A "therefore" chain takes no step numbers — numbers mean process, not consequence.
- **Four links only** with 96-wide cards at x=24 / 150 / 276 / 402 and ≤ 2-word labels (or a 2-row snake for longer wording; if it gets complicated, go back to 3 links).

**Don't** present correlation as cause, or draw an arrow with no direction. Never use a legend of plus/minus signs.

---

## 7. Small graph

**Pick it when** the relationship is quantitative: y = 2x + 1, distance vs time, demand vs price, a distribution. Use 480×340 — graph text needs the height.

```text
  Distance vs time                              title y=44
                                     ● (3, 3)  annotated point
                                  ╱
                              ╱   ← plot line: cobalt 3 u
                          ╱
                    ╱
      ─────────────●───────────────→ time (s)     axis y=252, x=76..440
      0                 2               4
```

- Title: x=24 y=44. Plot box: x 76 → 440, y 84 → 252. Axes: `(76,252)→(440,252)` and `(76,252)→(76,84)`, 2.5 u ink (or #475569), each with a 12 u arrowhead via a marker. No full grid; optional horizontal dotted guides in #e2e8f0 1.5–2 u.
- Axis titles are 21/500 slate and are the **only** rotated text allowed: x title right-aligned at (456, 282) e.g. "time (s)"; y title `<text x="40" y="168" transform="rotate(-90 40 168)" text-anchor="middle" font-size="21" font-weight="500" fill="#475569">distance (m)</text>`. Include units.
- Ticks: small 2 u marks and ≤ 4 tick labels at 21 u, baseline 282 (centred under the tick), e.g. 0, 2, 4 at x=76, 258, 440. With tick labels, put the x-axis title at baseline 318 instead. Omit numbers nobody needs; don't rotate tick labels.
- The data: one curve, 3 u cobalt, round cap (`<path d="M76 224 L440 104" fill="none" ... stroke-linecap="round"/>`). Optional dotted guides at the point; one marked point: circle r=6, white fill, cobalt 3 u stroke, plus a 21/600 cobalt-deep annotation in clear space nearby, e.g. "slope = 2" or "(3, 3)". Direct-label; no legend.
- One annotation, one curve, 0–4 tick labels is the whole graph. If you need two series, direct-label them in ink/slate and cobalt, and still no legend box. A schematic graph that is not quantitatively exact needs "Not to scale" (21 u).

**Don't** use tiny tick labels, three curves, shaded areas behind text, rotated tick labels, or axes without names or units.

---

## Choosing fast

| The learner needs to see… | Archetype |
|---|---|
| how two things differ | 1 Comparison |
| what happens in what order / a loop | 2 Process or cycle |
| what the parts are called | 3 Anatomy |
| when things happened | 4 Timeline |
| which path a rule takes | 5 Decision |
| why something happens | 6 Cause → effect chain |
| how two quantities relate | 7 Small graph |

If none fits cleanly, pick the nearest and reduce to one relationship; never invent decoration instead of structure.
