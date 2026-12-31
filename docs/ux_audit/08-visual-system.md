# UX Audit 08: Visual Design System, Typography, Hierarchy, Color, Themes, Motion, Loading

Read-only trace of `web/index.html` inline style blocks, `web/features/studio_theme.css`, `simple_study.css` / `.js`, `loader.js` and feature CSS, plus live headless Chrome 159 captures at 1440x900 and 390x844 in Light and Dark, computed styles, and CDP reduced-motion emulation against the local app. The `docs/screenshots/clarity-*.png` images are stale (Dec 23 cobalt UI); all measurements below come from the running app.

## Verdict

Home and chat look calm and contemporary, and the warm studio palette (clay, forest ink, cream canvas, orange/teal orb) is worth keeping. Underneath it, five design systems are still loaded at once and the shipped look is the accidental winner of a specificity contest. Faint text fails AA in both themes, the answer action rail does not read as buttons, reduced-motion does not stop most transitions, and loading/empty/error states follow four different patterns.

## 1. What is actually shipping

- Cascade (in order): inline base (index.html:150-5187, 865 `!important`), upload/notes/audiobooks/diagrams/numbers/mcq CSS, `#zivoClarity` (5194-5844, 1,406), `#zivoPremium` (5845-6483, 1,400), `#zivoPremiumPolish` (6484-8992, 3,619), `simple_study.css` (1,774), `studio_theme.css` (604), then at parse end `loader.js:29-70` appends 9 feature sheets and re-appends `simple_study.css` and `studio_theme.css`. That is 9,668 `!important` occurrences before feature CSS.
- Seven `:root` / theme blocks exist: index.html:151, 1548-1566, 2239, 4723-4737, 5201-5246, 5852-5899, and the winner `studio_theme.css:35-137`. Final computed tokens: Light `--bg #f6f5f0`, `--surface #ffffff`, `--soft #ecebe6`, `--ink #172317`, `--muted #5d625a`, `--faint #7b8077`, `--clay #c75f38`, `--radius 24px`; Dark `#111310`, `#1a1d18`, `#252922`, `#f2f1ea`, `#a6a79d`, `#84867c`, `#e07a4f`.
- Because both layers use `!important`, specificity and source order decide: composer radius is 24px not studio's 30px (simple_study.css:738 beats studio_theme.css:706); answer text is 15.5px/1.68 not 16.5/1.72 (simple_study.css:440-444 beats studio_theme.css:638-643); user bubble is `#f7f6f2` because studio_theme.css:646 overrides its own ink bubble at studio_theme.css:474; sidebar rows are 999px pills (studio:287) not 9px (simple:134).
- `simple_study.css` still carries stale clarity fallbacks (`#e4e7ec` x53, `#8a93a6` x23, `#fcfcfa` x2) and 24 hardcoded neutral-grey dark values inherited from the retired premium layer (`#2f2f2f` x8, `#363636` x6, `#3a3a3a` x5, `#212121` x4, `#262626` x1). They only look right when `var()` resolves.
- `docs/clarity_refresh.md:18,21,54` still specifies cobalt `#2463eb`, canvas `#f6f7f9` and the "What should we work on?" headline; the matching screenshots show that retired UI. `meta[name=theme-color]` still writes `#f3f3f3` for Light (index.html:6, 147, 9813) against a `#f6f5f0` canvas.

## 2. Findings (P0 blocks comfort or access, P1 confuses or looks unfinished, P2 polish)

### P0-1. Faint text fails contrast in both themes
Measured WCAG ratios for `--faint` (`#7b8077` Light, `#84867c` Dark, studio_theme.css:59, 111):

| Pair | Ratio | AA (4.5) |
|---|---|---|
| Light faint on white | 4.04 | fail |
| Light faint on canvas `#f6f5f0` | 3.70 | fail |
| Light faint on soft `#ecebe6` | 3.39 | fail |
| Dark faint on surface `#1a1d18` | 4.61 | pass |
| Dark faint on surface-2 `#22261f` | 4.16 | fail |
| Dark faint on soft `#252922` | 4.00 | fail |

Affected: `#input::placeholder` (studio_theme.css:906-908, 15.5px), `.zs-block-label` "MAKE IT STICK / WHAT NEXT?" (simple_study.css:510-518, 10.5px mono per studio:1483-1487), `.replay` Copy/Regenerate (484-494, 12px), `.zs-next-more` (712-724, 12px), `.user-edit-btn` (24px, 42% opacity, studio:659-664), `.zs-fc-hint` / `.zs-deck-progress` (954, 935), Settings nav labels `.zs-set-nav-label` (2034-2041, 10px), `.zpr-tz-label` (2194), `.zs-panel-kicker` (837-844). Muted text passes (5.73 Light, 7.0 Dark). Clay is safe as decoration and large display type but not small text (4.10 white, 3.76 canvas, 3.48 cream); `--clay-ink` passes (5.97 on soft).

### P0-2. "Make it stick" reads as text, not controls
- Screenshot and computed style: `.zs-action` is 32px tall (34px mobile, simple_study.css:529, 1040), `background: var(--surface-2)` `#f7f6f2` on a `#f6f5f0` canvas with `border: 1px solid transparent` (studio_theme.css:676-691). Pill-to-canvas contrast is 1.01:1, so Quick check / Flashcards / Diagram / More look like a plain word row with no icons, while the topbar on the same screen uses real bordered pills.
- Tools "Quick access" chips suffer the same (`#pageTools .zs-tools-extra-btn`, studio_theme.css:761-773; simple_study.css:985-999): Saved excerpts, Files & uploads, Check the AI, Signed proofs, Dictation speed log appear as bare text under a heading.
- Hit areas: rail 32-34px, Copy/Regenerate 28px, More questions 24px, Edit 24px, overlay Close 32px, composer controls 34px (simple_study.css:748-801). All below the 44px touch baseline.

### P0-3. Reduced motion is defeated by the layer's own `!important`
- studio_theme.css:1578-1584 has the right universal reset, but component rules declare `transition ... !important`: studio:437 (`.suggestion`), 684 (`.zs-action`), 913 (`#sendBtn`); simple_study.css:542, 1209, 1286, 1316, 1327, 2577. An `!important` rule on `.suggestion` beats `* { transition: none !important }` on specificity.
- CDP with `prefers-reduced-motion: reduce`: computed `transition-duration` is still `0.16s` on `.zs-action` and `0.3s` on `#welcome .suggestion`; `.zs-speak-knob`, `.zs-speak-switch`, `.zs-next-item` and sidebar rows behave the same, and hover still lifts cards `-4px` and scales the photo `1.04` (studio:439-444, 464-466).
- The orb itself is correct: it freezes at a fixed frame under reduce (index.html:16527) and stops when offscreen (16525). Keep that.

### P1-1. Competing accents and a red-on-clay recording state
- Cobalt leftovers survive in `simple_study.css`: 456 (`rgba(36,99,235,.12)` glow on the read-along highlight), 558-559 (`#7ea3ff`), 612 (`rgba(44,101,233,.10)` ring on the diagram pending dot next to a clay dot), 1131-1135 (full cobalt orb halo, currently losing to studio:392-403 only because studio loads later). One cascade reorder turns the orb blue.
- Recording signal contradicts itself: studio:935-944 paints the active mic clay `#c75f38`, while simple_study.css:1364-1372 pulses a red `rgba(220,38,38)` ring around it and `.zs-mic-dot` (1399-1402) is `#dc2626`. Two colors for one state.

### P1-2. Motion has too many channels and infinite loops
- Suggestion hover runs four channels at once: lift `-4px` (300ms), `--studio-shadow-md`, background to cream, image zoom to 1.04 (600ms) (studio:437-466). The simple layer adds a second zoom value 1.06 at 380ms (simple_study.css:2603-2605).
- Infinite loops on one answer screen: orb idle, `.work-title` think pulse (index.html:7490-7493, 1.7s), `.zs-mic-dot` (1.4s) and `#zsMicBtn` pulse (1.6s) while recording, `.zs-diagram-dot` (1.2s) plus two shimmer bars (1.9s) while drawing, orb listen ring (1.8s). The streaming caret is restrained (`1s steps(1,end)`, index.html:2459) and is the one to keep.

### P1-3. Hierarchy: two titles, a loud MCQ pill, five selected states, 21 font sizes
- Tools and Settings show the page name twice (topbar "Tools" and H1 "Tools"; topbar "Settings" and H1 "Settings") because `updateTopbarTitle` (index.html:14188-14196) mirrors `PAGE_META`; Tools adds a "ZIVO WORKSPACE" kicker above the H1.
- The loudest topbar item is the MCQ pill: a 20px saturated clay tile `.zs-mcq-ico` (simple_study.css:1248-1257) inside a 34px white pill, heavier than the quiet "Speak replies" toggle. The theme control is hidden from the learner topbar (simple_study.css:23), so switching Light/Dark takes drawer > Settings > Appearance.
- Selected-state language varies: sidebar row accent-soft (studio:352-357), history item cream (371-375), Settings nav soft (simple:2062), Appearance choice 2px inset ink ring (simple:2119-2124, reads as a heavy double border in the capture), style chips ink fill (2358-2364), Speak replies ink toggle.
- Type: 21 distinct sizes in simple_study.css (10 to 27px, mostly half-pixels: 10.5, 11.5, 12.5, 13.5, 14.5, 15.5) plus 13 in studio_theme.css plus display clamps; `.zs-block-label` is a third typeface (mono) at 10.5px. The answer column is 716px wide at 15.5px, about 82 characters per line (target 60-70). Radii: 22 distinct single values from 5px to 30px plus two asymmetric bubble radii.

### P1-4. Four loading, empty and error patterns
- Quick check / Flashcards pending: `panelLoading` (simple_study.js:1937-1939) opens a modal titled "Study tool / One moment" with one plain line of text, no skeleton, no progress, no matching dimensions. Next questions pending is one faint line "Finding next questions..." (1412) and its failure is a dead-end line "Open More questions for fresh ideas." (1590).
- Errors are terminal: "Could not start a check" (1955) and "Could not make flashcards" (2034) render shells with no retry action. Only the inline diagram has the good pattern: shimmer box reserved at 240px min-height, verb label, and an inline error row with "Try again" (simple_study.css:570-671, JS 1660-1684).
- Review empty/complete use text glyphs via `::before` (`content: '✦'`, `content: '✓'`, simple_study.css:1938-1952) while every other icon is inline SVG or CSS mask; deck progress is text "Card N of 4" (JS 2049) while Review uses a progress bar (CSS 1574-1587).

## 3. Hardened visual contract

**Tokens** - one `:root` and one `html[data-theme="dark"]` block, only in `studio_theme.css`; no hex outside it; `simple_study.css` uses tokens only.

| Token | Light | Dark | Use |
|---|---|---|---|
| `--bg` | `#f6f5f0` | `#111310` | canvas |
| `--surface` | `#ffffff` | `#1a1d18` | cards, composer, sidebar, secondary buttons |
| `--surface-2` | `#f7f6f2` | `#22261f` | tonal fills inside cards, card hover |
| `--ink` / `--ink-strong` | `#172317` / `#111111` | `#f2f1ea` / `#f6f5ef` | primary text (14.9:1) |
| `--muted` | `#5d625a` | `#a6a79d` | secondary text (5.7 / 7.0) |
| `--faint` | `#676c62` | `#9a9c91` | labels, meta, placeholder (>=4.5 on white, canvas, surface-2, soft in both themes) |
| `--line` / `--line-strong` | `rgba(23,35,23,.10)` / `.22` | `rgba(255,255,255,.10)` / `.20` | hairlines / control borders |
| `--accent` | `#c75f38` | `#e07a4f` | focus ring, display italic word, dots; never small text |
| `--accent-ink` | `#8d3f1f` | `#f5b99b` | accent text and selected labels (6.3 to 10.0 on light soft / dark surfaces) |
| `--accent-soft` | `#fbe3d9` | `rgba(224,122,79,.16)` | selected tonal fill, listening/recording state |
| `--ok-ink` / `--ok-soft`, `--bad-ink` / `--bad-soft` | `#2c5627` / `#eaf1e4`, `#991b1b` / `#fbe4e4` | `#c1dfa8` / `rgba(138,184,106,.15)`, `#fecaca` / `rgba(220,38,38,.16)` | correct / wrong only; no raw Tailwind `#16a34a`, `#dc2626`, `#b91c1c`, `#166534` |

**Type** - Inter for all UI, Instrument Serif italic for one display word only, mono only for timers and code. Steps: meta 12/550 (sentence case, no 10px labels), secondary 13/450, UI 14/500, answer 16.5/1.65 at `max-width: 68ch`, card or question title 18/600, page H1 28-32/600, display `clamp(32px, 4.4vw, 56px)`/500. Weights 450, 500, 600, 650 only; no half-pixel sizes.

**Shape and depth** - radii: 10 controls, 14 inputs and rows, 22 cards, composer and modals, 999 pills. Shadows: hairline border plus one `--shadow-pop: 0 24px 60px -24px rgba(23,35,23,.28)` (black in dark); no other elevations. Controls 36px desktop, 44px touch at `<=720px` for every tap target. Focus: 2px `--accent` outline, 2px offset.

**Hierarchy** - one filled primary action per view (Home and Chat: Send and the orb; overlay: forward action "Another check" / "Got it"; Settings: that card's Save; Tools: none, "Back to Tutor" stays quiet). Topbar shows the chat title on Tutor and is empty on app pages; it holds only neutral bordered pills, with MCQ demoted to a neutral ghost icon or moved into Tools. One selected state everywhere: `--accent-soft` fill, `--accent-ink` text, accent border; hover `--soft`; never a 2px ink inset ring. Rail buttons are bordered pills with sentence-case 12px muted labels, not uppercase mono kickers.

**Motion** - tokens `--dur-fast: 140ms`, `--dur-base: 220ms`, `--ease: cubic-bezier(.22,1,.36,1)`. Hover changes one channel only (border or background, or translateY(-2px)); delete the photo zoom. Infinite animation is allowed only for the orb (paused offscreen, frozen under reduce), one recording indicator in accent color, and the 1s step streaming caret. Everything else is finite and <=240ms. Remove `!important` from component transitions so the universal reduced-motion reset wins, and cancel hover transforms inside it.

**State pattern** - Pending: reserve final geometry (Quick check: title plus four 48px option bars; next questions: three 32px rows; diagram keeps its skeleton box) and one 13px muted verb line; never a bare "One moment" screen. Error: same frame, one sentence, one "Try again" text button (reuse `.zs-diagram-error`). Empty or complete: 40px icon disc (SVG), 17px title, 13.5px muted line, at most one primary button. Streaming: keep the existing caret and auto-follow.

## 4. Quick wins

1. **Raise `--faint` once** at studio_theme.css:59 to `#676c62` and :111 to `#9a9c91`. This single edit clears AA failures on `.zs-block-label`, `.replay`, `.zs-next-more`, the placeholder, Settings nav labels, flashcard hints and deck progress.
2. **Make rail and quick-access chips look tappable**: studio_theme.css:676-691 (`.zs-action`) and simple_study.css:985-999 (`.zs-tools-extra-btn`) to `background: var(--surface); border: 1px solid var(--line-strong)`; raise `.zs-action` to 36px desktop and 44px at `<=720px` (simple_study.css:529, 1040), `.replay` to 32px with a 44px mobile hit area (484-494), `.zs-next-item` padding 10px (686-703).
3. **Delete leftover accents**: simple_study.css:456, 558-559, 612 (ring to `var(--accent-soft)`), 1131-1135 (dead cobalt halo), 1364-1372 (red `zsMicPulse`; studio:935-944 already owns the clay mic), 1399-1402 (`.zs-mic-dot` to `var(--accent)`).
4. **Make reduced motion real**: drop `!important` from transitions at studio_theme.css:437, 684, 913, 1519 and simple_study.css:542, 1209, 1286, 1316, 1327, 2577; add `.suggestion:hover { transform: none !important }` in the reduce block (studio_theme.css:1578-1584). Verify with CDP emulation, not by eye.
5. **One selected state and no duplicate titles**: replace the inset ink ring at simple_study.css:2119-2124 with `background: var(--accent-soft); border-color: var(--accent); color: var(--accent-ink)`; leave the topbar title empty on non-tutor pages in `updateTopbarTitle` (index.html:14188-14196); drop the "ZIVO WORKSPACE" kicker above Tools.
6. **One pending and error pattern in study tools**: rework `panelLoading` (simple_study.js:1937-1939) into a skeleton using the final Quick check / Flashcard geometry; add a shared `panelError` with "Try again" for lines 1955 and 2034, and give next-question failures a retry (1590). Replace the `✦` / `✓` pseudo-glyphs at simple_study.css:1938-1952 with the existing inline SVG icon set.
7. **Calm the suggestion hover**: studio_theme.css:437-466 to 180ms border/background plus `translateY(-2px)`; remove the image zoom block (464-466) and the 600ms transition (462).
8. **Fix theme plumbing and stale docs**: Light `theme-color` to `#f6f5f0` at index.html:6, 147, 9813; update docs/clarity_refresh.md:18, 21, 54 and recapture docs/screenshots/clarity-home-light.png, clarity-home-dark.png, clarity-chat-light.png, clarity-mobile-light.png, which still show the cobalt build.

## 5. Verification

- **Themes and viewports**: Light and Dark at 1440x900, 1280x800, 768x1024, 390x844, 320x568, 844x390 on Home, Chat (answer and rail), Review quick check and flashcard, Quick check overlay (pending, ready, error), Tools, Settings. Assert `documentElement.scrollWidth === innerWidth`, no clipped topbar pills, no overlap between rail and composer, and no card text wrapping differently between themes.
- **Computed contract test**: assert final tokens, composer radius, user bubble = `--surface-2`, answer = 16.5px/1.65 with max 68ch, `.zs-action` filled with `--surface` and `--line-strong`, no topbar/page H1 duplicate, `theme-color` equals `--bg`. Add a static guard like test_text_policy.py: one `:root` palette, no hex outside studio_theme.css, and a ratcheting cap on `!important` counts (9,668 today in the six visual sheets).
- **Contrast**: walk visible text nodes under 24px and compare computed color against the effective background; require >=4.5 (>=3.0 for large text and icons). Known failures today: `.zs-block-label`, `.replay`, `.zs-next-more`, `.user-edit-btn`, `.zs-fc-hint`, `.zs-deck-progress`, `.zs-set-nav-label`, `.zpr-tz-label`, `#input::placeholder`.
- **Reduced motion**: emulate `prefers-reduced-motion: reduce`; assert `transitionDuration` is `0s` and `animationName` is `none` on `.zs-action`, `#welcome .suggestion`, `#sendBtn`, `.zs-speak-btn`, `.zs-speak-knob`, `.zs-next-item`, `.zs-slide-thumb`, `#zsMicBtn[aria-pressed]`; hover a suggestion and assert no transform; screenshot the orb twice 1.5s apart and require identical pixels.
- **No layout shift or legacy flash**: with cache disabled, 4x CPU throttle and Slow 3G, record `layout-shift` entries on Home load and on Chat open; CLS < 0.02. Capture frames at first paint and after feature CSS loads and assert tokens and geometry match (no `#f6f7f9` canvas or cobalt halo in any frame). For Quick check pending to ready, assert the panel keeps the same width and its height moves less than 8px (skeleton rows already matching the four 48px option rows plus gaps).
