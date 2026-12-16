# The Tide Lens — Zivo's always-visible orb

![The Tide Lens — Zivo's sapphire-glass ocean orb](screenshots/hero-orb.png)

**Thesis.** Stop drawing a glowing AI blob. Light one small sapphire-glass lens containing a deep ocean — one fixed soft key, one neutral reflection, one slow internal tide, a thin directional rim and a deep cobalt shadow mass. Glow is earned by voice, never painted on at rest.

The user pointed at the composer orb and asked for Apple-grade craft on the thing people see always. The harness caps live sub-agents at 8 concurrent, so the design ran as **8 specialist sub-agents plus 100 independent design-agent calls** in a parallel council; all 100 returned. The full 108-voice record is in [orb_design_council.md](orb_design_council.md). This is the resulting design and its implementation.

## What changed, and why it reads as an object

| Before | Tide Lens |
|---|---|
| 3-octave fbm cloud + radius shimmer + hue drift; a soft blurry blue marble, worse at 52 px | Analytic sphere, no fbm/hash noise. One fixed upper-left key `L=(-0.46, 0.58, 0.67)` shapes a five-stop ink→deep→cobalt→brand-blue ramp. Roughly 55% of the face is saturated deep-cobalt shadow, not pastel fog. |
| World-space highlight blob plus a separate pin dot; milky cyan wash | **One** curved, pearl-neutral softbox reflection folded into a tight glint, no second pinpoint. Sheen is minimal. |
| Broad S-ribbon + filament + a second arc = logo swirl / generic glass marble | **One** slow, asymmetric, windowed internal tide arc. Dim, soft, deeply blue — internal light, not a second surface reflection. It still reads at 26 px radius; large sizes reveal only a faint swell, no extra decoration. |
| Soft `smoothstep(.965,1)` silhouette, uniform fresnel halo, white moat + stacked blue rings around the composer orb | Crisp analytic alpha edge (supersampled), one thin **directional** lower-right rim (lights the edge and dies to an ink seat upper-left), no bright double ring. Composer orb is full-bleed glass; no white ring, no idle halo. |
| Same shader scaled from 52 to 420 full-screen; soft/pixel-ish at 1×; hidden canvases drawn every frame | Size-aware shading and backing. Small beads get a lifted saturated cobalt shadow floor so they never turn dark candy; detail is absent at 52 px and restrained at hero sizes. Visible orbs only; caches/handles context loss. |
| Candy-blue headline competed with the orb; the brand period was a plain dot | **The orb owns the blue.** Headline and hint bullet are ink/muted; the blue is the orb, its voice halo, focus glow and the wordmark's 9 px micro-lens. |

![Composer — full-bleed glass bead, no white ring, ink headline system](screenshots/composer.png)

## The system at a glance

- **One light, one blue family.** Key light upper-left; lit region only in the top-left third. Shadow: deep cobalt/navy (`#031A5C` family); mid: cobalt; lit: brand `#2C65E9` family; ice/periwinkle only in the tide, rim and reflection. No cyan body fill, no hue cycling, no purple/pink.
- **One material, rendered honestly.** Opaque glass bead; softbox reflection is neutral pearl; tide is a deep blue internal caustic; lower-right transmitted light is cobalt. No sparkles, no particles, no nebula, no drawn wave glyph.
- **One edge.** A clean circular silhouette in device pixels: `alpha = 1 - smoothstep(1 - aa, 1, r)` with `aa = 1.25 / uSize` in viewBox units and supersampled backing. On paper the outside edge is a dark ink-cobalt hairline with a thin ice-blue directional rim that fades out upper-left. No uniform fresnel ring, no second inner ring.

### Optical sizes (not one texture stretched)

| Context | CSS size | Backing (DPR 1 / 2 / 3) | Design |
|---|---|---|---|
| Composer bead — always there | 48 px lens in a 52 px hit target (46/50 on ≤640 px mobile) | 320 / 320 / 320 (4× minimum) | Single glint, deep cobalt floor, restrained internal tide; no halo at rest; hairline + tight blue-tinted contact shadow. On tap it becomes the inline recorder: aura blooms with mic energy, placeholder/hint say Listening…, tap again to finish. |
| Speaking dock | 92 px | 368 / 368 / 368 | Same light figure; one soft aura that trails voice; no ring stacks. |
| Welcome hero | 170–240 px responsive | 340–480 / 340–480 / 510–720 | Gallery object: quiet ambient spill + natural blue contact shadow; deep shadow mass, softbox, visible clean tide arc. |

Backing formula (`orbPixelSize`): `min(1400, max(320, round(css * (css <= 120 ? max(4, dpr) : maximum(2, dpr)))))`; all orbs are supersampled at 1× and match the physical grid on Retina. The composer lens is 48/46 px so the 52 px target stays comfortable; the canvas is never stretched past a usable LOD.

### Inline voice — the composer is the stage

There is **no full-screen listening/thinking overlay**. The old `#voiceStage`, its 420 px orb and its copy were removed at the user's request. Recording happens in place:

- Tap the composer orb → `listening`; the same 48 px bead becomes the recorder. `--orb-energy` follows mic RMS, `.wave::before` opens a soft cobalt aura, the composer takes its active ring, `placeholder` becomes `Listening…`, the hint becomes `Listening… tap the orb when you’re done` with an active blue dot, and the button's aria-label becomes `Finish recording`. Tap the same orb again to stop. The welcome hero orb, if still visible, shares the same energy; the page never locks or moves.
- `thinking` stays inline: the orb remains present and fully lit (disabled, not dimmed), placeholder/hint say `Zivo is thinking…`, the button reads `Zivo is thinking`, and the normal “Thinking deeply…” row appears in the thread. No page overflow change.
- Only `speaking` hands the orb off: the composer slot hides and the 92 px dock orb appears bottom-centre above the composer; placeholder/hint say `Zivo is speaking…`. On idle the composer bead returns and aria-label resets to `Tap to speak`.

![Inline listening](screenshots/listening.png)

![Inline thinking](screenshots/listening-thinking.png)

### Motion & state — stillness is default, motion is earned

- **One clock.** One rAF writes `--orb-energy` (surface, 80 ms attack / 320 ms release), `--orb-aura` (halo, 160 ms lag) and `--orb-breath` (9 s sine) for the hero aura, inline composer aura and dock glow. The old independent CSS aura/halo keyframes are disabled; the shader's tide runs from the same time base.
- **Energy table:** idle `.14`; listening `.38 + .62 × smoothstep(.012,.12, micRMS)`; thinking `.27`; speaking `.82 + .05 sin(2πt/3.6)`. Energy mainly feeds motion/pool/tide/rim, not a global brightness multiply. Inline listening energy opens the composer orb/pill aura and softly lifts the lit pool; the cobalt shadow stays deep. Thinking keeps the bead present but calm.
- **Hover/press:** hover lifts 1 px + scale 1.028 with a 160 ms ease; press compresses to .945 in 90 ms; focus adds a 2 px cobalt outline at 3 px offset. No hover glow, no jitter.
- **Handoff:** during `speaking` the composer voice button is removed from the slot (no ghost orb beside the dock) and the docked orb appears at bottom-centre above the composer. On idle the composer bead returns. No duplicate orb is rendered. During listening/thinking the composer bead is the only orb besides the welcome hero.
- **Reduced motion:** `prefers-reduced-motion` freezes shader time at a composed frame, fixes breath to .5 and caps energy (.14/.72/.30/.82 per state); animations are disabled. In QA, two frames 650 ms apart are byte-identical. 
- **Accessibility:** ARIA labels stay on the real buttons (`Tap to speak`, `Finish recording`, `Stop Zivo's voice`); orb canvases are decorative; state is text + topbar status, never hue alone. Hint/placeholder contrast was raised (#6f7584 on paper, #787e8b placeholder).

### The mark itself

The period in **zivo.** is a 9 px Tide Lens drawn with layered radial gradients: dark ink-cobalt body, tiny upper-left pearl glint, tight contact shadow and a 6 px blue halo. It uses the same fixed-light figure as the 48 px inline bead, the 92 px speaking dock and the hero, so the smallest thing people see is already the orb. The headline is ink; the orb is the only chromatic hero. A hint bullet and focus glow stay quiet in neutral/blue.

## What the council and critics changed

These reviews were made while a 420 px full-screen listening stage still existed; the user later removed that screen and moved listening/thinking inline into the composer. The material lessons below carried over to the inline bead, hero and dock.

The first implementation (v4) added a much cleaner analytic glass body, but the second-round critique was sharp and correct: it still read as a *glossy 3D ball*, with a bright cyan fill, a condensed S-ribbon that looked like a logo/eye, a stray pin glint, a double edge and an exposure that bleached the orb on the black stage. The final build responds directly:

- **Apple material director:** “Stop drawing a nebula in a circle… one lit glass body.” → fixed key, single material, deep shadow, one edge; dark-stage energy must not lift the body. Later verdict on the white/paper v5: *“Yes on the white paper — home, dock and the 52px bead now read as a machined cobalt-glass lens.”* Last note: black-stage exposure; v5e removes the body lift and keeps energy in the thin rim, tide and aura.
- **Brand/icon designer:** “Candy cyan, no calm… enlarge the single tide into one clean arc that still reads at 26px; halve the light.” → tide redesigned as one windowed internal arc, cyan/pearl pulled toward blue, highlight neutralised, 9 px period made a real micro-lens. Verdict: *“Yes… for the first time it reads as one authored object.”*
- **Red-team critic:** “Two swooshes… make the tide interior light, cut its cyan, lift the small-size shadow floor; recolor the headline ink so the orb owns all the blue.” → v5e dims/softens the tide into internal light, lifts the 52 px shadow floor, folds the single neutral glint, and recolors the headline/hint. (Remaining judgement call: it is still a glossy jewel at heart — intentionally.)
- **Shader artist / WebGL engineer / motion / micro-interaction / ambient voice leads:** analytic sphere normals, no fbm, directional rim, no white moat; `uSize` LOD; 320/840 supersampling; one rAF; visible-only draws; context-loss handlers; reduced-motion freeze; calm touchable states. Their full briefs are summarised in the council document.

## Verification

```bash
.venv/bin/python -m unittest test_learning_blocks test_file_ingest      # 88/88
.venv/bin/python harness/skills/diagram/scripts/test_check_diagram.py # 13/13
node cdp_blocks_test.js --ui-only / --api-only        # quiz + diagram + live pipeline (10/10 UI + 10/10 API; async Pi variant UI 10/10)
node qa_live_full.js                                 # 24/24 inline voice, orb halo, dock, reveal, topbar, upload
node qa_orb_lens.js                                  # 11/11 DPR1/2/3, mobile 390, backing, reduced-motion stillness
node qa_scroll_guard.js                              # 8/8 welcome/short chat never scroll; long chat does
```

Live evidence at 1440×900, 1440×757 and 390×844:

- **24/24** full live QA after the inline-voice refactor (WebGL hero live; no `#voiceStage`, inline listening placeholder `Listening…`, aria `Finish recording`, halo opacity .919 at energy .968; inline thinking aria `Zivo is thinking` with the orb disabled but lit; speaking hides the composer bead for the dock orb and returns it on idle; dock centred at x=720, orb bottom 646 above composer top 654; all 193/193 words revealed; no gated leftovers; upload answer; zero console errors).
- **11/11** Tide Lens visual QA: DPR1 hero 480 / wave 320, DPR2 480/320, DPR3 720/320; composer sits inside the pill; mobile 390 has no horizontal overflow, 46 px lens at 320 backing; reduced-motion frames 650 ms apart hash-identical, frozen clock `breath=0.500`.
- **8/8** scroll guard: welcome is exactly one viewport at 1440×900 (doc 900 px), 1440×757 (757 px) and 390×844 (844 px); a two-message exchange also fits; 18 injected messages overflow naturally (doc 1795 px, maxScroll 895); new chat returns to a non-scrolling welcome. The empty thread is hidden (`:empty{display:none}`), so its 225 px composer reserve is not added until a real message exists.
- **DPR 1/2/3** screenshots and crops are in [screenshots](screenshots/). Piper diagram/caching tests remain green (88 unit + 13 checker).

### Files

- [web/index.html](../web/index.html) — `orb.frag` shader, `orbPixelSize` / WebGL context, `orbFrame` clock and state loop, inline voice recording/thinking, orb/wordmark/composer/dock CSS.
- [qa_orb_lens.js](../qa_orb_lens.js) — DPR, mobile, backing-resolution and reduced-motion visual QA.
- [qa_scroll_guard.js](../qa_scroll_guard.js) — no-phantom-scroll regression: welcome/short chat fit, long chat scrolls.
- [docs/orb_design_council.md](orb_design_council.md) — all 100 council personas plus the 8 live specialists' synthesis.
- [README.md](../README.md) — user-facing overview, screenshots, tests and run instructions.

> Earlier orb iterations (the “more globe”, fbm and halo passes) are preserved in git history. This Tide Lens document is the current design record.
