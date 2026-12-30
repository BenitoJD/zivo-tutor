> **Current orb material (2026-12-30):** the orb is now the Scribe v3-style **ink-cloud orb**: soft-focus rose, magenta, cream and lavender watercolor clouds in a clean circle (Light) and luminous magenta-rose clouds on obsidian plum (Dark), switching to the teal-blue cloud palette while thinking. All sizes, layout, Auto / Light / Dark behaviour, supersampled backing, reduced-motion freezing, the 2D canvas fallback and the orb-only non-flat exception described below are unchanged; only the shader, 2D fallback and aura/shadow colours changed. See [orb_tide_lens.md](orb_tide_lens.md) for the current material and the historical Tide Lens record.
>
> **Historical note (2026-12-23):** the flat-only rules below describe an earlier visual era. The current product uses the **Zivo Clarity** system documented in [clarity_refresh.md](clarity_refresh.md): calm surfaces, crisp 1 px rules, restrained soft shadows, readable 13-16 px labels, grouped navigation and the same Tide Lens / Moon-tide orbs. Where this file conflicts with the live UI (shadows, blur, radii, sidebar density, type sizes), clarity_refresh.md and the live `web/index.html` win.

# Zivo flat UI system

Zivo's editor interface is flat: **solid fills, crisp 1 px borders, clear type and color, and zero layered depth**. There are no gradients, glass blur, glows, drop shadows, text shadows, inner highlights, conic rings, shimmer sweeps or filters anywhere in the editor. This applies equally to Light, Dark and Auto, from a 280 px folded phone to an ultrawide display, and to voice mode, study blocks, menus, the dictation log, uploads, history, the six workspace sub-pages, the command palette, keyboard shortcut hints and the exported HTML study note. **The one deliberate exception is the orb**: every orb renders the restored Tide Lens (Light) / Moon-tide (Dark) WebGL glass material and its aura layers, scoped to `.orb-canvas`, `.hero-orb-wrap`, `.wave` and `.voice-dock-orb` only.

The flat system lives in the final sections of the inline stylesheet in [web/index.html](../web/index.html), plus the flat upload rules in [web/upload.css](../web/upload.css) and flat CSS in `buildReplyExportHtml()`.

## Refresh: Cobalt Notebook

A final editorial layer keeps the flat contract and raises the visual craft:

- **Typography:** `Avenir Next` (with system sans fallbacks) drives the interface; a display serif stack (`New York`, `Iowan Old Style`, Palatino, ui-serif, Georgia) carries the home headline. "What do you want to *understand?*" sets the final word in cobalt italic, with a short supporting subline and four solid `+` starter chips (two-column grid at <= 900 px, hidden at <= 340 px and short heights).
- **Topbar and sidebar:** flat icon controls are 38 px on desktop (34 px <= 640 px, 30 px short landscape, 28 px <= 340 px) with heavier 1.95 stroke icons, crisp 1.5 px rules and blue-tinted hover/expanded states. New chat is a solid ink pill in Light and solid cobalt in Dark. The sidebar New chat button is taller with a blue tile, the search field is a clean bordered field and active rows keep the solid pale-blue fill plus 3 px cobalt bar.
- **Reasoning and Appearance menus:** solid panels with stronger 1.5 px ink borders and 20-22 px radii, a kicker with solid cobalt dot plus bold panel title, 38 px icon tiles, and an inverted high-contrast selected row: solid ink with white text in Light, solid warm ivory with ink text in Dark (still solid fills only). Selection uses a solid cobalt circle with a white check; the Reasoning panel adds a ruled footer of flat keycaps (`↑ ↓ Navigate`, `Enter Select`, `Esc Close`). Reasoning panel widths are 366 px desktop / 348 px mobile / fluid at the 280 px fold with full descriptions kept, and collapse to 201 px height with descriptions hidden at 568x320 landscape.
- **Chat and composer:** roomier reading rhythm (16.5 px / 1.68 answers), subtle solid borders on regular user bubbles (the live listening bubble keeps its own untouched blue border treatment), pill kickers for quiz and study card labels, and a larger solid composer on desktop with a strong 1.5 px border, 42 px attach/send controls, and an ink or cobalt New chat anchor. Mid-height laptop and tablet viewports (701-840 px) compress the hero orb and spacing so the welcome never scrolls.
- **Orb material restored:** the orb returns to its earlier Tide Lens / Moon-tide design (see [orb_tide_lens.md](orb_tide_lens.md)): one analytic WebGL glass sphere with a fixed upper-left key, sapphire five-stop ramp in Light, luminous periwinkle and pearl Moon-tide in Dark, a single softbox reflection, one slow internal tide arc, a directional lower-right rim, a styled 2D canvas fallback, and soft radial aura + drop-shadow layers behind the canvas. The hard flat guard exempts only orb canvases and the `::before`/`::after` aura pseudo-elements of orb hosts; every other element, pseudo-element, menu, page, bubble, avatar and export stays flat.
- **What did not change:** the flat guard still removes every gradient, shadow, text-shadow, filter and backdrop blur on every non-orb element; no em/en dashes were introduced; all 27 browser QA suites pass after refreshing exact expectations for the new menu widths, selected-row colors and orb material (`qa_flat.js` 19/19, `qa_reasoning.js` 24/24, `qa_responsive.js` 151/151, `qa_workspace_pages.js` 30/30, `qa_orb_lens.js` 11/11, `qa_orb_motion.js` 13/13).

## Workspace pages, navigation and shortcuts

- **Sidebar workspace nav:** a seven-item flat nav (`Tutor`, `Writing coach`, `Speaking lab`, `Study library`, `Progress`, `Settings`, `Shortcuts`) sits above the chat history list. Items use a solid icon tile (soft blue tile and cobalt glyph when active), label, and a bordered keycap (`H W D L P S ?`; hidden on narrow drawers and short landscape). The active page uses the same solid pale-blue row and 3 px cobalt bar as the active chat (`aria-current="page"`); hover is a solid tint, never a shadow. On mobile the same 7 items live inside the drawer (single column to 280 px; a single horizontally scrolling row at 568×320 with keycaps hidden).
- **Sub-pages:** each page is a solid canvas with a cobalt-dot kicker, display-serif title and supporting line: solid stat tiles (soft blue highlight or dark solid variant, standard card surfaces otherwise), solid cards with 1 px rules, inverted ink/ivory selected option tiles in Settings, solid icon tiles and solid pill filter chips (active chip is solid ink in Light or ivory in Dark). The Speaking lab chart uses solid rectangular bars (latest in brand blue, earlier in soft blue) with a thin dashed average line and flat axis rules, and the pace-zone meter uses three solid segments (amber slow, green natural, blue fast) with a solid ink marker, plus a thin solid slider track/thumb in Settings. Empty states are solid cards with a soft-blue icon tile. Nothing uses gradients, blur, glows, shadows or filters.
- **Command palette:** overlay with a plain dim backdrop (no blur), solid panel (`#ffffff` Light, `#14161d` Dark, 1.5 px ink or crisp border, 20 px radius), solid grouped list with flat rows; the active row is inverted (solid ink with white text and soft blue icon tile in Light, solid warm ivory with ink text in Dark), uppercase group labels, keycap hints and a solid 1 px-ruled footer. No elevation shadow.
- **Chord hint toast:** solid ink pill with white text and solid keycaps in Light, solid warm ivory pill with ink text in Dark; one line on desktop (wraps at <= 900 px) and centered above the composer dock; no blur or shadow.

## Flat guard and materials

A single guard enforces the visual contract on every element and pseudo-element outside the orb material:

```css
:not(.orb-canvas):not(.hero-orb):not(.hero-orb-wrap):not(.wave):not(.voice-dock-orb),
:not(.hero-orb-wrap):not(.wave):not(.voice-dock-orb)::before,
:not(.hero-orb-wrap):not(.wave):not(.voice-dock-orb)::after {
  background-image: none !important;
  box-shadow: none !important;
  text-shadow: none !important;
  -webkit-backdrop-filter: none !important;
  backdrop-filter: none !important;
  filter: none !important;
}
```

The exempt orb hosts use that freedom only for the Tide Lens / Moon-tide material: `.orb-canvas` renders the WebGL glass sphere (or styled 2D fallback), `.hero-orb-wrap::before` carries the soft radial aura + blur, `.wave::before` carries the listening/speaking aura, and `.voice-dock-orb::before` / `::after` plus `.voice-orb-slot .wave::before` carry the dock halo and glow; orb canvases and buttons take `drop-shadow` filters. Everything else (menus, composer pill, sidebar, cards, workspace pages, toasts, assistant avatar, wordmark dot, exported note) is defined only by solid fills, borders, outlines, opacity and flat SVG marks. Focus is an accessible 2 px outline (`--focus`), not a glow. Popovers and fixed chrome (menus, dictation panel, toast) stay legible on busy content through solid fills and stronger borders rather than elevation.

| Surface | Light | Dark |
|---|---|---|
| Page / topbar / composer dock | `#fcfcfa` | `#050508` |
| Sidebar | `#f6f6f3` | `#0a0b10` |
| Cards, composer, menus, panel | `#ffffff` | `#14161d` (`#12151d` for standard surfaces) |
| Standard border | `#e2e2dd` | `rgba(255,255,255,.13)` |
| Strong border | `#c9c9c3` | `rgba(255,255,255,.27)` |
| User bubble | `#ecf2fc` | `#1a3f7d` |
| Live bubble | `#eaf2ff` + `#2c65e9` border | `#1c3b73` + `#6f9bff` border |
| Primary accent fill | `#2c65e9` | `#2c65e9` (brand) / `#3d76f2` (controls) |
| Accent soft fill | `#edf3ff` | `#17233b` |
| Active send | `#121212` with white arrow | `#eef1f8` with ink arrow |
| Focus outline | `#2c65e9` | `#8fb4ff` |

## Orb and avatar

The orb is the one non-flat material in Zivo; the assistant avatar seal, account profile avatars and wordmark dot stay flat with solid fills and crisp initial marks.

- **Avatar:** a flat 32 px solid brand-blue circle (`#2c65e9`) with a crisp white inline SVG Z (`28 px` seal and `17 px` Z at `<= 640 px`). No gradient, gloss, ring, shadow or filter.
- **Hero, composer, dock and voice orb:** rendered by one WebGL fragment shader (restored from the Tide Lens era) with supersampled backing at DPR 1/2/3 and a styled 2D canvas fallback. In **Light** (and light voice) it paints the deep **Tide Lens**: a fixed upper-left studio key, five-stop ink to deep cobalt to brand-blue sapphire body, one curved neutral pearl softbox reflection, one slow windowed internal tide arc, a thin directional lower-right ice rim, a crisp analytic alpha edge and a lifted cobalt floor on small composer/dock beads. In **Dark** (and dark voice) the same geometry switches to **Moon-tide**: luminous periwinkle and pearl body, soft violet-blue shadows, a white tide arc with a violet trough, a pearl softbox reflection, an ice-white lower-right rim and a blue-white outer aura. State energy brightens the glass, aura and ripple when listening, speaking or thinking.
- **Aura layers:** `.hero-orb-wrap::before` (soft radial blue spill, `blur(12px)`), `.voice-dock-orb::before` (halo, `blur(18px)`) and `::after` (soft cobalt seat), `.wave::before` (listening/speaking aura, `blur(13px)`), `.voice-orb-slot .wave::before` (floating Moon-tide aura, `blur(20px)`), plus `drop-shadow` filters on the orb canvases (deep navy on Light paper, blue glow on Dark obsidian). No backdrop blur or glass on any panel.
- **Brand dot:** the period in `zivo.` is a flat 6 px solid brand-blue circle.
- **Motion:** the hero enters with a 0.9 s rise and scale and levitates on an 8.6 s asymmetric drift; the aura breathes on the same 9 s cycle; pointer movement tilts the glint, tide arc and aura with a 0.19 s spring; pressing scales the disc and sends one fading luminous ripple (`uPulse`). Composer/dock orbs breathe by 0.9 px. Reduced motion freezes the shader clock, pointer, ripple and compositor animations.

The full Tide Lens / Moon-tide design record, including the original 108-voice council, is in [orb_tide_lens.md](orb_tide_lens.md) and [orb_design_council.md](orb_design_council.md).

## Components

- **Topbar:** solid page fill, 1 px bottom rule, flat round icon buttons (38/34/30/28 px across desktop, mobile, short landscape and fold) with crisp 1.5 px borders and heavier stroke icons, solid blue brand dot, and a solid ink (Light) or cobalt (Dark) New chat pill. The orb and its aura layers are the only non-flat pixels in the app.
- **Composer:** a solid bottom dock with a 1 px top rule and a single solid pill (`34 px` radius desktop, existing compact mobile radii). Focus and active voice states use a blue border plus a flat soft outline. Attach button, reasoning pill and send button are solid fills with no shadows; the orb bead is the glass Tide Lens or Moon-tide canvas with its drop-shadow. Desktop upsizes the attach, reasoning and send controls and gives the pill a stronger 1.5 px rule. A quiet meta row under the pill holds the hint and the flat voice speed pill (solid surface, 1 px border, brand-blue tint and border when expanded, hidden in quiet mode).
- **User bubbles and live dictation:** solid user bubble fills. The live bubble stays hidden until spoken words arrive, then shows only the live transcript and a solid-color caret; muted or degraded recording states show a quiet status line. It has a solid pale-blue or deep-blue fill and a crisp brand-blue border (neutral border when muted/degraded), with no Listening placeholder, waveform, conic ring, aura or shimmer. Settling fades back to the normal user bubble fill.
- **Reply actions:** flat pill buttons with solid fills and 1 px borders (`Copy`, `Download`, `Play answer`, `Edit`), success as a solid green-tinted pill, focus as an outline.
- **Thinking disclosure:** a compact collapsed row matching ChatGPT with a muted shimmering Thinking label, no avatar, dot, timer or collapsed chevron; opening it reveals a solid `#f9f9f9` / `#2a2a2a` reasoning panel with a 1 px rule, selectable text and a flat solid Latest button, with no shadow, mask or progress beam. The finished turn shows a plain muted Thought for Xs line with a chevron and the same flat panel.
- **Quiz, diagram and study blocks:** solid cards with 1 px rules. Quiz feedback is a solid soft-blue panel; correct/incorrect options use solid tinted fills and solid markers. Timeline rails and step numbers are solid brand blue; flashcard fronts/backs and buttons are solid fills. Skeleton placeholders are solid blocks that pulse opacity instead of sweeping a gradient.
- **Code review ("Spot the bug"):** a solid card with a flat code reader: monospace lines as full-width buttons with line numbers, solid syntax colors, flat amber marked rows with a flag, solid green solved/answer rows with a check, a solid flat textarea, solid verdict panels and solid reference blocks for the explanation and fix. No gradients, shadows, glows or translucent glass. The learner taps the exact buggy line(s), explains what goes wrong, gets hint feedback on retries and can reveal the reference fix; Light, Dark, 390 px and 280 px layouts stay flat and fit without page overflow.
- **Sources:** a collapsed solid `Sources N` toggle pill (globe icon, soft-blue count badge, rotating chevron, 1 px rule) reveals the solid numbered source chips on click; chips keep a crisp border, soft-blue numbered badge and inline arrow, hover flips to soft blue and a blue border without transform, and the chip list is hidden (`hidden`) until expanded.
- **Uploads:** solid chips with crisp borders in uploading, ready and error states. The upload button and notice are flat; the upload spinner remains a simple rotating ring border.
- **Inline edit:** a solid card with a blue border, flat textarea, solid blue primary action and outlined Cancel.
- **Menus and panels:** Appearance, Reasoning, Voice speed and Dictation popovers are solid fills with strong borders and flat selected-option fills. Appearance and Reasoning use the inverted selected row (ink in Light, ivory in Dark), solid cobalt icon tiles, a solid cobalt check circle and ruled keyboard-hint footer; Voice speed and Dictation keep their established solid palettes. No blur or shadow.
- **Voice speed popover:** a solid flat panel above the composer with a solid readout, five solid preset pills (active preset in solid brand blue with white text, Light and Dark palettes), a solid slider track and solid circular thumb with tabular readout text and outline focus. No gradient, glass or shadow; a 280 px fold keeps the compact panel on screen and a 568×320 landscape scrolls inside the panel.
- **Writing coach popover:** a solid flat panel under the topbar (Light white / Dark obsidian) opened by the flat pen button; header, toolbar with outline pill button, overall feedback card, message cards with solid tinted status badges (amber fixes, green clean, neutral not reviewed), solid wrong/right pills with why text, solid Corrected and blue-tinted Better version blocks, blue-dot tips, and a fixed footer rule. The body scrolls internally; no gradient, blur, shadow or filter anywhere. Mobile 390 px, 280 px fold and 568×320 landscape keep the panel inside the viewport with compact header and internal scroll.
- **Workspace sub-pages:** Writing coach, Speaking lab, Study library, Progress, Settings and Keyboard shortcuts render as solid cards with 1 px rules, solid stat tiles, solid pill chips/buttons, a dashed chart average line, solid bars and a solid three-segment pace zone; Settings option tiles reuse the inverted ink (Light) or ivory (Dark) selected state with a solid cobalt check. All six pages were audited flat in Dark by `qa_workspace_pages.js` and captured in Light and Dark.
- **Command palette and chord hint:** the `⌘K` dialog is a solid panel with an inverted active row, solid keycaps and a 1 px-ruled footer; the `G` chord hint is a solid ink (Light) or solid ivory (Dark) pill. Neither uses shadow, blur, gradient or filter.
- **Profile prompt, About you dialog and memory card:** the sidebar invite is a solid white or obsidian card with a crisp 1 px rule, soft-blue icon tile and type-only arrow. The profile dialog uses a plain dim backdrop (no blur), a solid white or `#14161d` panel with a 1.5 px ink or crisp border, 22 px radius and a 1.5 px ruled header/footer; inputs and textarea are solid white (Light) or `#12151d` (Dark) with 1 px rules and an outline focus ring. The Settings **About you & memory** card spans both columns with solid `.set-input` fields, a solid ink or cobalt primary button, solid soft-fill memory rows with a blue-tinted kind pill and a crisp Remove button. No gradient, shadow, filter, blur or translucency anywhere.
- **Speech-synced reply reveal:** unchanged flat text and gates; words get `.is-revealed` exactly at their scheduled `audio.currentTime` onset with only a short solid opacity/transform transition (disabled under reduced motion). No glow, karaoke gradient or shimmer.
- **Sidebar:** solid paper or obsidian fill, crisp right rule, solid active row tint plus a 3 px solid accent bar, solid hover action tray, solid flat blue-tile empty emblem, solid rename input and solid Delete confirm state. The mobile backdrop is a plain dim layer with no blur.
- **Voice workspace:** the voice orb is the flat blue Z disc; mic and End controls are solid circles. Light voice uses a white mic on paper; Dark voice uses a dark mic and solid blue stop on obsidian.
- **Toast:** a solid ink pill with a 1 px border.
- **Exported study note:** flat paper card with a solid border, solid timeline rail and dots, solid quiz/block fills, flat code review sections with solid bug-line highlight, answer and fix panels, and no shadows, gradients, filters or print-only elevation changes.

## Verification

`qa_flat.js` verifies the system end to end in headless Chrome:

1. Computes `background-image`, `mask-image`, `box-shadow`, `text-shadow`, `filter`, `backdrop-filter` and `-webkit-backdrop-filter` for every visible element and `::before`/`::after` across home, chat, menus, the open voice speed panel and Writing coach panel in Light and Dark, live bubble, working trace, voice workspace, drawer and responsive states; every value must be `none`, except the intentionally exempt orb canvases and the `::before`/`::after` aura layers of `.hero-orb-wrap`, `.wave` and `.voice-dock-orb`.
2. Checks exact solid surfaces in Light and Dark: page, topbar, sidebar, composer dock/pill, bubbles, cards, quiz, study blocks, sources, upload chips, Appearance/Reasoning menus (including the ink and ivory selected rows and cobalt icon tiles), voice speed pill/panel, Writing coach panel/cards/badges/wrong-right pills/rewrites/actions, dictation panel, live bubble states, voice controls, toast and drawer backdrop.
3. Analyzes orb pixels from screenshots to confirm the hero and composer orbs are the Tide Lens / Moon-tide glass material: rich sapphire/Moon-tide gradient variety (no dominant flat fill), deep mean luminance on Light paper, luminous pale mean luminance and highlight pixels in Dark, plus present radial aura, blur and drop-shadow layers. Non-orb surfaces and controls remain exactly flat.
4. Verifies the exported study note CSS contains no gradients, shadows, filters or backdrop blur.
5. Verifies zero console errors and includes screenshots in `/tmp/zivo_flat_qa`.

In addition, `qa_workspace_pages.js` runs the same computed audit (background-image, box-shadow, text-shadow, filter, backdrop-filter and -webkit-backdrop-filter) over every visible element and pseudo-element on all six workspace sub-pages in Dark, and checks the solid palette of cards, pills, active nav rows, pace-zone segments, the command palette panel/selected row and the chord hint in Light and Dark. `qa_profile_memory.js` repeats the audit on the sidebar profile prompt, open profile dialog and Settings memory card in Light, Dark, 390 px mobile and 280 px fold.

Run it alongside the existing suites:

```bash
ZIVO_URL=http://127.0.0.1:8788 ZIVO_DATABASE_URL=postgresql:///zivo_tutor_test node qa_flat.js
```

`qa_verify.js` covers the flat Check-the-AI card in every state (verdict-first check, sound, buggy explain, fix stage, revealed, Light, Dark, 390 px and 280 px) alongside its full interaction and persistence checks.
