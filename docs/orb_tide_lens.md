# The orb: Scribe-style ink clouds (current) and the Tide Lens record

> **Current orb material (Ink-cloud orb, 2026-12-30):** after the ElevenLabs *Introducing Scribe v3* film, every orb (hero, composer, speaking dock and floating voice slot) renders a soft-focus watercolor cloud clipped to a clean circle instead of the earlier sapphire glass sphere. The WebGL fragment shader (`ORB_FRAG_SRC`) and the styled 2D canvas fallback (`drawOrb2D`) share one palette system:
>
> - **Light - "Rose ink":** warm cream and blush paper with rose, lavender and orchid washes, a wine-magenta brush stroke entering from the left rim, a magenta bloom hugging the upper-right rim, a hot pink streak low on the left, and a soft satin light veil drifting through the centre. Clean antialiased circle; no glossy highlight, no hard rim, no bezel.
> - **Dark - "Midnight rose":** the same cloud field on an obsidian-plum base, with plum-mulberry wash, magenta and hot-rose plumes and blush-cream pearl highlights, lifted by a rose aura and a soft dark seat.
> - **States:** idle drifts slowly; listening opens a warm cream bloom from the heart driven by microphone RMS; thinking swirls the field into the cooler teal-blue cloud palette of the film's opening and swaps the aura to mist blue; speaking ripples rosy density waves and light through the clouds; muted desaturates to smoky mauve. Pointer movement parallaxes the cloud field; pressing sends one soft pressure ripple.
> - **Auras and shadows:** rose/magenta radial auras (blurred) behind the hero, composer, dock and voice orbs and plum/rose drop-shadow seats on Light; black seats with rose glows on Dark. The wordmark dot, buttons and panels stay neutral.
> - **Architecture unchanged:** `data-orb="tide" / "moon-tide"` naming, Auto / Light / Dark behaviour, sizes, supersampled backing, reduced-motion freeze, orb-only scope of the non-flat exception and the `drawOrb2D` fallback all remain as described below. The sections after this note are the earlier Tide Lens / Moon-tide design record; where they describe the glass material, this note wins.

![The ink-cloud orb across states in Light and Dark: idle, listening, thinking, speaking and muted](screenshots/orb-ink-clouds.png)

> **Earlier orb material (Tide Lens / Moon-tide, restored):** Zivo's editor UI is flat, with one deliberate material exception: every orb (hero, composer, speaking dock and floating voice slot) renders the Tide Lens on Light paper and Moon-tide on Dark obsidian through the WebGL glass shader, styled 2D canvas fallback and scoped aura/drop-shadow layers described below. The assistant avatar seal, wordmark dot and every other surface stay flat. See [flat_ui.md](flat_ui.md) for the flat editor system and the orb exception scope.

![The Tide Lens - Zivo's sapphire-glass ocean orb](screenshots/hero-orb.png)

**Thesis.** Stop drawing a glowing AI blob. On light paper, the orb is a deep sapphire-glass Tide Lens: one fixed soft key, one neutral reflection, one slow internal tide, a thin directional rim and a deep cobalt shadow mass. On obsidian, the same fixed-light geometry becomes the **Moon-tide** orb: luminous periwinkle and pearl white with a soft blue-white aura. Glow is earned by voice, never painted on at rest. The two appearances are both first-class: **Light** is warm paper with the deep Tide Lens everywhere; **Dark** is obsidian with Moon-tide orbs and dark chat, quiz, diagram, upload and voice surfaces; **Auto** follows the system everywhere. The theme is independent of voice: tapping the orb, recording, stopping or typing never flips it.

The user first pointed at the tiny composer orb and asked for Apple-grade craft on the thing people see always. The harness caps live sub-agents at 8 concurrent, so that design ran as **8 specialist sub-agents plus 100 independent design-agent calls** in a parallel council; all 100 returned. The full 108-voice record is in [orb_design_council.md](orb_design_council.md). Later the user shared ChatGPT's dark voice mode as their inspiration and chose: **dark transcript-visible voice mode + luminous light orb; normal chat stays white.** Later still the user asked for **both dark and light modes**, then found that tapping the orb could flip appearance and rejected that. Auto now follows the system everywhere; Light and Dark apply a complete appearance everywhere; voice always matches the active theme, and only the appearance control (or a system change in Auto) changes it. This is the resulting design and implementation.

## Appearance: Auto, Light and Dark

The topbar sun/moon button opens a three-choice appearance menu (ARIA menu with radio items, roving focus, arrow keys, Escape and outside-click close):

| Preference | Home and chat | Voice room | Orb material | Persistence |
|---|---|---|---|---|
| **Auto** (default) | Follows live system appearance | Same resolved theme (paper in light, obsidian in dark) | Deep Tide Lens on light paper; Moon-tide on obsidian | Clears `zivo-theme` |
| **Light** | Always warm paper (#fcfcfa) | Light paper voice room with white glass pill and white mic | Deep Tide Lens in hero, composer, dock and voice | Saves `zivo-theme=light` |
| **Dark** | Always obsidian (#050508) | Obsidian voice room with dark pill | Moon-tide in hero, composer, dock and voice | Saves `zivo-theme=dark` |

![Light home and dark home - same layout, deep Tide Lens on paper and Moon-tide on obsidian](screenshots/theme-home-light-dark.png)

The resolved appearance is written to `data-theme` and `data-orb` before first paint by a tiny head bootstrap, then kept in sync by the main theme controller. It updates browser `theme-color` (#fcfcfa / #050508), `color-scheme`, the sun/moon icon, the button label, menu checks and radio state. Choosing a theme applies instantly, persists across reloads and works live while listening. Auto responds to `prefers-color-scheme` changes without reload. Entering or exiting voice, tapping the hero orb, pressing the blue stop, sending a message or changing voice state never writes `data-theme` or `data-orb`; voice simply renders in the active theme.

Under **Dark**, every surface is tuned, not just the page background: obsidian body and topbar, pale headline and brand, deep-blue user bubble, dark transcript text, dark quiz options with green/red answer states and a navy feedback panel, dark diagram card and skeleton, dark upload chips and notices, obsidian composer with a pearl active send button and Moon-tide bead, and Moon-tide orbs inside every glass target. Light voice mode keeps the base light palette and swaps the floating orb to the deep Tide Lens with a cobalt aura, a white glass pill and a white mic control.

![Light voice and dark voice - paper voice room with deep Tide Lens; obsidian voice room with Moon-tide](screenshots/theme-voice-light-dark.png)

![Dark chat - obsidian transcript, diagram card, quiz feedback and pearl active send](screenshots/theme-dark-chat.png)

![Appearance menu at 280 px - Auto, Light and Dark fit inside the fold with no overflow](screenshots/theme-menu-280.png)

- **QA:** `qa_themes.js` - **15/15** checks: Auto light home baseline; menu roles/roving focus/keys/Escape; Auto light tap-to-speak stays light Tide Lens with white mic and never changes theme; Auto voice then returns light with no flip; Auto live system following; Dark immediate + persisted + Moon-tide; Dark orb click stays dark Moon-tide and blue stop returns dark home; dark upload chips; dark transcript/quiz/diagram/bubble; dark feedback + active send contrast; Light persists into light voice with deep Tide Lens, white mic and paper composer; live theme switch inside voice stays listening; blue-stop handoff; Auto clears storage; 280 px menu fit; zero console errors.
## Light chat: the Tide Lens

| Before | Tide Lens |
|---|---|
| 3-octave fbm cloud + radius shimmer + hue drift; a soft blurry blue marble, worse at 52 px | Analytic sphere, no fbm/hash noise. One fixed upper-left key L = (-0.46, 0.58, 0.67) shapes a five-stop ink → deep → cobalt → brand-blue ramp. Roughly 55% of the face is saturated deep-cobalt shadow, not pastel fog. |
| World-space highlight blob plus a separate pin dot; milky cyan wash | **One** curved, pearl-neutral softbox reflection folded into a tight glint, no second pinpoint. Sheen is minimal. |
| Broad S-ribbon + filament + a second arc = logo swirl / generic glass marble | **One** slow, asymmetric, windowed internal tide arc. Dim, soft, deeply blue - internal light, not a second surface reflection. Still reads at 26 px radius; large sizes reveal only a faint swell. |
| Soft 0.965-1 silhouette, uniform fresnel halo, white moat + stacked blue rings around the composer orb | Crisp analytic alpha edge (supersampled), one thin **directional** lower-right rim that dies to an ink seat upper-left, no bright double ring. The composer orb is full-bleed glass; no white ring, no idle halo. |
| Same shader scaled from 52 to 420 full-screen; soft/pixel-ish at 1×; hidden canvases drawn every frame | Size-aware shading and backing. Small beads get a lifted saturated cobalt shadow floor so they never turn dark candy; detail is absent at 52 px and restrained at hero sizes. Visible orbs only; caches/handles context loss. |
| Candy-blue headline competed with the orb; the brand period was a plain dot | **The orb owns the blue.** Headline and hint chrome are ink/muted; the blue is the orb, its earned glow and the wordmark's 6 px micro-lens. |

![Composer - full-bleed glass bead, no white ring, ink headline system](screenshots/composer.png)

- **One light, one blue family.** Shadow: deep cobalt/navy (#031A5C family); mid: cobalt; lit: brand #2C65E9 family; ice/periwinkle only in the tide, rim and reflection. No cyan body fill, no hue cycling, no purple/pink.
- **One material, rendered honestly.** Opaque glass bead; neutral pearl softbox; deep blue internal caustic; lower-right cobalt transmission. No sparkles, particles, nebula or drawn wave glyph.
- **One edge.** Clean circular silhouette in device pixels: alpha = 1 - smoothstep(1 - aa, 1, r), aa = 1.25 / uSize in viewBox units, supersampled backing. On paper the outside edge is an ink-cobalt hairline with a thin ice-blue directional rim fading out upper-left. No uniform fresnel ring, no second inner ring.

## Voice mode: transcript-visible, inspired by ChatGPT voice

The user's reference: a dark conversation with the messages still visible, a luminous pale orb floating above a dark action pill, and voice controls in the pill. The old detached Listening screen was removed; voice now opens a complete workspace. It is obsidian in **Dark** and in Auto on a dark system; in **Light** and in Auto on a light system it is the same transcript-visible room on warm paper with the deep Tide Lens and a white glass pill. Voice always inherits the active appearance and never changes it.

![Voice mode listening - dark welcome, Moon-tide orb above the dark pill](screenshots/voice-mode-listening.png)

- **Enter.** Tap the ocean orb from idle (welcome or chat). In Dark the page is already obsidian #050508; existing transcript stays visible, or the welcome headline is white when no messages exist yet. A luminous **Moon-tide** orb floats bottom-centre above a dark pill. In Light the page stays warm paper, the headline stays ink, and the deep **Tide Lens** floats above a white glass pill with a white mic control. Opening voice never calls `applyTheme` or changes `data-theme`, so light stays light and dark stays dark. There is no detached Listening screen and no page lock; the composer pill takes the reference's layout: **+**, **Type**, **mic**, and a bright blue **stop (×)**.

- **Orb placement:** 96 px at desktop (86 px on ≤640 px), 14 px above the pill (12 px mobile), perfectly centred. In voice mode there is one orb: the same button carries listening, thinking, speaking and voice-idle. The transcript renders beneath it with 322 px bottom clearance; the normal dock is not used here.
- **Listening:** the floating orb's aura opens with mic RMS; hint reads “Listening… tap the orb when you're done”; aria “Finish recording”; mic button is live and can be muted/unmuted (tracks disabled; aura dims; icon slash + aria-pressed); input is disabled; the orb itself stops recording on tap.
- **Thinking:** orb stays exactly put, fully lit, disabled; the thinking row becomes a live working trace with the Z avatar, rotating cobalt glyph, “Working through your question”, phase (Reading your question → Thinking it through → Writing the answer → Finishing up), running clock, “Max thinking”, and the real streamed reasoning text auto-following the newest lines inside an inert glass panel; hint “Zivo is thinking…”; mic disabled; blue stop remains enabled and cancels/aborts quietly. The final answer replaces the trace row.
- **Speaking:** orb stays floating; the transcript reveals word by word; hint “Zivo is speaking…”; blue stop interrupts speech and closes voice mode; there is no ghost orb in the composer and no dock swap.
- **Voice idle after the reply:** the workspace stays open in the resolved appearance, ready for a follow-up - orb enabled, mic enabled (tap to start a new recording), orb tap starts listening; placeholder “Type”; hint “Tap the orb to speak”. The conversation remains visible in matching light or dark styling.
- **Exit to normal chat:** blue stop (×), Escape, clicking **Type** / focusing the input, typing, or using + attachment all close voice mode; the page returns to the normal chat in the same appearance (warm paper in Light, obsidian in Dark) with the orb back in the composer pill; the transcript is intact. If no conversation happened (listening cancelled, or thinking aborted before a reply), the welcome restores in the same appearance. Standard typed messages whose TTS speaks in normal chat may still use the 92 px speaking dock; voice-mode turns use the floating voice orb.

![Voice mode thinking](screenshots/voice-mode-thinking.png)

![Voice mode speaking - transcript visible, Moon-tide orb floating above the dark pill](screenshots/voice-mode-speaking.png)

![Voice mode idle after the reply - dark workspace waits for the next spoken turn](screenshots/voice-mode-idle.png)

![Exited to dark chat - transcript intact, Tide Lens back in the composer and the obsidian appearance unchanged](screenshots/voice-mode-exited.png)

<img src="screenshots/voice-mode-mobile.png" width="320" alt="Zivo voice mode at 390 px, 3× Retina: Moon-tide orb floating above the dark pill with +, Type, mic and blue stop">

### The Moon-tide material

The same analytic sphere, fixed upper-left key, softbox position and one tide arc are shared. A **uLight** uniform switches the palette in-shader (deep branch unchanged when 0; luminous branch early-returns when 1). The orb material follows the resolved appearance: Light uses the deep branch in every orb, including Light voice; Dark uses the luminous branch in every orb, including Dark home, composer, dock and voice; Auto uses whichever theme the system resolves. There is no path by which tapping the orb or entering voice changes the orb material without an explicit appearance change.

- Body: deep periwinkle #3347D6 → luminous periwinkle/cobalt → pale sky #C7DBFF; most of the face is light, shadow is saturated periwinkle rather than grey or black.
- Tide: the same curved arc becomes a pearl-white luminous ribbon with a soft periwinkle trough just below it for depth; a second light swell adds silk. No new noise/hash.
- Reflection: neutral-white curved softbox tip; no second pinpoint.
- Rim/edge: luminous pearl-white lower-right rim, periwinkle edge upper-left; on obsidian, glow is carried by a soft blue-white CSS aura (opacity rises with voice energy) plus drop-shadow bloom. There is no dark hairline in voice mode.
- The 228 px beauty study in the light-orb lab confirmed the material; shipping size is 96 px desktop / 86 px mobile, where it reads as a glowing moon-pearl rather than a shrunken 420 px texture.
- The clock is the same single rAF: uTime, uEnergy (0.14 idle; listening 0.38 + 0.62 × smoothstep(0.012, 0.12, micRMS); thinking 0.27; speaking 0.82 ± 0.05), aura lag, breath; voice-mode CSS energy goes into aura/rim; reduced-motion freezes shader time and breath.

### Optical sizes (not one texture stretched)

| Context | CSS size | Backing (DPR 1 / 2 / 3) | Design |
|---|---|---|---|
| Light composer bead | 48 px lens in 52 px hit target (46/50 mobile) | 320 / 320 / 320 | Deep cobalt Tide Lens, single glint, tide arc; no halo at rest; hairline + contact shadow. |
| Voice-mode floating orb | 96 px desktop, 86 px mobile | 384 / 384 / 384 (344 mobile) | Follows the active theme: Moon-tide in dark rooms, deep Tide Lens in light rooms; same geometry; 96 px target; aura + drop-shadow; stays put through listening → thinking → speaking → voice idle. |
| Typed-TTS speaking dock (normal chat) | 92 px | 368 / 368 / 368 | Tide Lens on light, Moon-tide on dark; one soft aura; appears only when a typed reply speaks outside voice mode. |
| Welcome hero | 170-240 px responsive | 340-480 / 340-480 / 510-720 | Gallery Tide Lens on light, Moon-tide on dark; quiet ambient spill + contact shadow. Hidden in voice mode (the floating orb is the single voice orb). |

Backing formula (orbPixelSize): min(1400, max(320, round(css × (css ≤ 120 ? max(4, dpr) : max(2, dpr))))). All orbs are supersampled at 1× and match the physical pixel grid on Retina.

### Living Tide Lens motion

![Living Tide Lens motion: rest, liquid drift, pointer-driven glint, press ripple](screenshots/orb-motion-strip.png)

The animation language is heavy, slow and liquid: the orb should feel like a lit glass object settling under gravity, not a looping illustration. It uses the same single rAF and WebGL material; there is no extra animation loop, no JS tween library and no layout animation.

- **Hero choreography:** the gallery orb enters with a 0.9 s soft scale/rise/opacity focus, then levitates on an 8.6 s asymmetric vertical path (max 4 px, 1 px lateral drift). The aura breathes on a 9 s cycle and drifts opposite the pointer for parallax. Hover wakes the aura and sharpens the glass reflection; press dims the glass slightly and sends the ripple.
- **Shader motion (all at idle, amplified by energy):** a caustic pool drifts around the fixed key light; one internal tide arc breathes and flows; the softbox glint shifts, rotates and breathes; a faint diagonal refraction sweep crosses the glass approximately every 16 s; the directional rim carries a low shimmer. All frequencies are slow, analytic and seam-free; no noise or texture is added. Pointer/touch adds spring-lagged parallax: the glint and caustic shift toward the pointer (about ±0.06 UV) while the aura tilts the opposite way.
- **Press ripple:** `orbRipple()` decays from 1 to 0 over about 0.7 s; the shader sends one wide soft luminous ring from the lower interior to the rim, with a brief wake. It is deliberately low-contrast and wide (not a hard bubble rim). Pointerdown on the hero orb or any composer orb triggers it; tapping the hero orb is a real **Tap to speak** button that starts dark voice listening, where the floating Moon-tide orb wakes with its own ripple.
- **Voice state choreography:** listening maps microphone RMS to orb energy (0.38-1.00) and tempo; speaking uses an organic multi-sine energy wave (about 0.68-0.88); thinking slows to a low 0.27 shimmer; every transition into listening or speaking emits a 0.72-0.90 wake ripple. Composer, dock and voice orbs breathe gently (max 0.9 px / 0.8% scale); the floating voice orb's aura tilts with pointer/touch.
- **Reduced motion:** all CSS entrance/levitation/breath animations are disabled, shader time is frozen at 8.3 s, breath is fixed at 0.5, pointer and ripple inertia are zeroed and `orbRipple()` is a no-op. View Transitions are skipped entirely. The full-page `qa_orb_lens` frames 650 ms apart remain byte-identical; the tighter orb clip allows at most 2-level raster noise with zero changed pixels above that.
- **QA:** `qa_orb_motion.js` - **13/13** checks: real hero button + live WebGL; active entrance/float/breath animation names; continuous transform levitation; pointer spring tracking changes sign top-left to bottom-right with aura tilt; real pointerdown starts a ripple (orbPulse > 0.25) and releasing starts voice listening in the current light theme (96 px voice orb in slot, hero hidden, hint Listening, no theme flip), blue stop restores the light hero; ripple decays < 0.08; screenshot pixel diffs confirm idle drift (mean RGB delta 2.22, 30.6% pixels), pointer change (1.76, 13.9%) and press ripple (3.34, 33.4%); reduced-motion clip stays still (zero changed pixels above 3 levels) and pointer/ripple are inert; zero console errors.

### Smooth appearance and voice transitions

![Theme crossfade Dark to Light at 0, 90, 190, 310, 440 and 580 ms](screenshots/transition-theme-strip.png)

Theme switches and voice-room changes use one View Transition choreography (shared-element names: `zivo-orb`, `zivo-hero`, `zivo-composer`, `zivo-title`, `zivo-menu`). A menu or Auto system change starts a `vt-kind-theme` transition: the root crossfades paper to obsidian (or back) while root colors interpolate over 440 ms, the orb material crossfades over 520 ms, the hero/composer/title crossfade, and the open appearance menu fades and scales out over 200 ms instead of lingering as a ghost. Rapid Auto system changes overlap safely; the last transition wins and the cleanup only clears `vt-active` when no transition remains.

![Voice enter choreography at 0, 90, 190, 310, 440 and 580 ms](screenshots/transition-voice-strip.png)

Voice entry starts a `vt-kind-voice` transition: the root old/new crossfade is hidden (the new page sits still, so transcript text never flashes or ghosts); the exact same `#waveBtn` moves from the composer bead to the floating slot and scales along a 520 ms `cubic-bezier(.2,.78,.2,1)` path; the hero orb retreats with a 240 ms fade/scale from 1 to .72 (and returns with a 360 ms fade/scale from .88 to 1); the headline glides between welcome layouts over 480 ms; composer controls hand over sequentially (old controls fade out in 160 ms, new controls rise/fade in after 80 ms) so Ask/send and Type/mic/stop never double-expose. Voice exit runs the same morph in reverse and keeps the active theme unchanged. Supported browsers use `View Transitions`; unsupported browsers keep the CSS `voiceOrbIn` fallback and color transitions. Under `prefers-reduced-motion` both theme and voice updates bypass View Transitions completely and apply synchronously.

- **QA:** `qa_smooth_transitions.js` - **8/8** checks: shared names/API/keyframes wired; theme switch runs `vt-kind-theme`, lands Dark persisted with menu closed and focus returned; voice entry runs `vt-kind-voice` and lands listening with the 96 px orb in the floating slot in light theme; voice exit returns the 52 px orb to the composer; theme switch inside listening keeps voice open and swaps Moon-tide to Tide Lens live; rapid Auto dark/light changes settle light with no stale overlay; reduced motion skips all View Transitions (zero `__vtCalls`) while applying theme, voice and exit states immediately; zero console errors.

### Live working trace while Pi thinks

![Live working trace on dark desktop - orbiting cobalt glyph, Working through your question, clock, phase, and auto-scrolling real reasoning text](screenshots/working-trace-dark.png)

The old "Thinking deeply..." wait is replaced by a live instrument panel built from Pi's own reasoning stream. `tutor_harness.run_tutor_turn(..., on_progress=...)` forwards `thinking_delta`, `text_start/text_delta` and phase events; `tutor_app` collects a tail-capped (9,000 chars), long-dash-stripped trace per client `turn_id` and serves `GET /api/progress?id=<turn_id>`; the browser polls every 150 ms while `POST /api/chat` runs.

- **What the learner sees:** a small orbiting Tide Lens glyph, "Working through your question", an elapsed clock updating every 250 ms, "Max thinking", and a phase line: Reading your question → Thinking it through → Writing the answer → Finishing up. The glass trace card streams actual reasoning text, then footer "Live thinking" (or "Drafting the answer") with animated bars. Before the first reasoning token, or if a turn emits none, a calm pulsing placeholder holds the state.
- **Auto-scrolling, inert, honest:** the trace viewport has fixed height and hidden overflow with no scrollbar; each update scrolls to the newest lines, rAF smooths follow-up, and a top mask fades old lines. There are no buttons or links; `pointer-events:none`, `user-select:none`, and the trace is `aria-hidden` so it can only be watched, not investigated or manipulated. The answer replaces the row when ready. Reduced motion removes decorative animations; the trace still updates.
- **Measured real typed turn:** "Explain in a few clear sentences why the sky is blue, then give me a quick check." 197 real reasoning chars at 2.6 s (Thinking it through), 1,005 at 5.5 s, 2,000 at 9 s, scrollTop 169 → 501 with atBottom true, Writing the answer at 14 s, final reply + quiz at ~22 s; 0 buttons, pointer-events none, user-select none.
- **QA:** `qa_live_trace.js` - **7/7** checks: immediate calm state, reasoning stream + running clock, auto-follow (scrollTop 54 → 157, scrollHeight 184 → 287, trace 130, at bottom, mask active), Writing phase with retained trace, final answer swap + polling stops, light 390 px fit, zero console errors. `test_visual_guard.py` adds 4 progress-trace tests (lifecycle, tail cap/prune, dash stripping, API snapshot/404), bringing unit tests to **101**.
### Responsive system

- **Fluid 280 → 3440 px** with four deliberate tiers: ≤700 px height compacts the welcome/hero (short browser windows + laptops); ≤560 px height compacts topbar, hero, headings, pill, hint, transcript rhythm and the floating voice orb (64 px, 66 px slot, 36 px controls, 176 px voice thread reserve); ≤300 px height drops the hero and, in voice mode, hides the welcome headline so the orb never collides with text at 400% zoom; ≤340 px width tightens the pill to a 44 px orb, 32 px attach, 34 px send and one-line placeholder for folded phones (280 px).
- **Landscape is a first-class voice layout:** 568×320 / 667×375 / 844×390 / 932×430 keep the transcript above the 64 px Moon-tide orb, with the compact dark pill, hint and at most one scroll reserve. Light home in landscape is exactly one viewport (no scroll, no overlap with the composer); portrait keeps the large 170 px hero and 86 px mobile voice orb.
- **Device integration:** viewport-fit=cover with env(safe-area-inset-*) on topbar/welcome/pill/thread/toast, 100dvh with 100vh fallback, interactive-widget=resizes-content, a visualViewport keyboard offset that lifts the fixed composer above the on-screen keyboard (verified 320 px lift), live portrait↔landscape rotation without reload, dynamic theme-color (#050508 in voice mode, #fcfcfa in light), 16 px mobile inputs (no iOS focus zoom), 36-40 px touch controls, wrapping upload chips (long names ellipsized in chip, full viewport width) and long multi-line textarea growth.
- **QA:** qa_responsive.js - **151/151** checks: 41 viewports × {light home, dark listening} + 25 viewport transcript stress × {light, dark voice idle} with long replies, two MCQs, a validated diagram and a 180-char unbroken token + long input at 6 sizes + 320 px toast + keyboard lift + live rotation 390×844→844×390→back + long-filename upload chip at 5 sizes; zero scroll/overflow/overlap, zero console errors.

### Motion, state and accessibility

- **Hover/press:** light-mode orb hover lifts 1 px + scale 1.028, press .945 in 90 ms; dark voice orb hover lifts 1 px + scale 1.028, mic/stop press .94. No hover glow.
- **Controls:** + upload remains the upload.js button (using it leaves voice mode); Type field is the real textarea (enabled in voice idle; focus/pointerdown/input exits); mic button toggles mute while listening or starts listening in voice idle; blue stop cancels/aborts/stops/exits. All have aria-labels/pressed state updated per state; Escape exits.
- **Reduced motion:** prefers-reduced-motion freezes shader time at a composed frame, fixes breath to 0.5 and caps energy; animations disabled. Verified two frames 650 ms apart hash-identical on home.
- **Contrast:** dark voice body text #eef1f8 on #050508; user bubble #1a3f7d with #eef4ff; avatars #1b1d24 with Z; inactive mic icon dims to .45; placeholder #8d95a7. Light hint/placeholder were raised to #6f7584/#787e8b. In Light voice mode the room keeps the paper palette: ink type on #fcfcfa, white mic with dark icon, deep Tide Lens.
- **No phantom scroll:** the empty thread is hidden on welcome; light welcome is exactly one viewport; dark listening from welcome is also 900/900 both in QA. Voice mode thread has 322 px bottom clearance for the floating orb + pill; scrolling only when content overflows.
- **Persistence and handoff:** voice mode keeps the resolved appearance after a reply (obsidian in Dark or Auto dark, warm paper in Light or Auto light) until Type / Escape / X; the orb never teleports; there is no duplicate orb. Normal chat returns in the same appearance with the matching orb in the composer - deep Tide Lens on paper, Moon-tide on obsidian. Theme changes only through explicit appearance selection or a system change while Auto is active.

### The mark itself

The period in **zivo.** is a 6 px Tide Lens drawn with layered radial gradients: ink-cobalt body, tiny upper-left pearl glint, tight contact shadow and a 4 px blue halo. It uses the same fixed-light figure as the 48 px light bead, the 96 px voice orb, the 92 px dock, the hero and the 32 px assistant monogram seal below.

### Assistant monogram: the transcript seal

![Assistant avatar in light and dark - deep Tide Lens seal with pearl Z; luminous Moon-tide seal with ink-navy Z](screenshots/avatar-marks.png)

Every Zivo reply and thinking row now opens with the product's own glass material instead of a generic black disc with a font letter.

- **Material follows the theme:** Light wears a 32 px deep-sapphire **Tide Lens** seal with a pearl-white Z, top-left softbox glint, periwinkle lower glow, hairline rim and contact shadow. Dark wears a luminous **Moon-tide** pearl seal with an ink-navy Z and a soft periwinkle halo. It reads as the same object as the orb, not a separate icon.
- **Handcrafted glyph:** the Z is an inline SVG path (`M6.7 7.6h10.6l-10.8 8.8h10.9`) with round caps and joins, 2.25 stroke, 19 px box on desktop. No system-font uppercase letter, no image, no external asset.
- **Header composition:** the seal sits in a 14 px gutter with the name label aligned 1 px below its top; the label is 12.5 px at weight 650 with 0.02em tracking and 6 px above the body copy. Body text starts on a clean line under the label instead of wrapping beside the avatar.
- **Compact layout:** at ≤640 px the seal is 28 px, the Z is 17 px and the gutter tightens to 10 px; mobile stays overflow-free.
- **Thinking rows** reuse the same seal and run the same light or dark material.
- **QA:** `qa_avatar.js` - **7/7** checks: bespoke SVG path (no direct text, no font letter), light sapphire seal colors and pearl Z, dark Moon-tide pearl seal and ink-navy Z, header alignment metrics, dark thinking-row reuse, 28 px mobile seal and 17 px mark without overflow, zero console errors.

### Account avatars: flat monochrome badges

Account avatars are part of the flat editor chrome, not the orb material. The signed-in 30 px sidebar avatar and 48 px Account page avatar render a solid `var(--ink)` disc with the learner's initial in `var(--bg)` (Light) or `#171717` (Dark). There is no canvas, gradient, glow, shadow, text-shadow or filter; `.is-flat-avatar` marks the signed-in badge and `.is-flat-avatar` is 13 px text in the sidebar and 20 px in the Account identity card.

- **Light:** solid ink (`#0d0d0d`) disc with a white initial.
- **Dark:** solid light ink (`#ececec`) disc with a dark `#171717` initial.
- **Accessibility:** the badge is `aria-hidden`; the accessible account name and email remain in the sidebar row and Account identity fields.
- **Neutral guest/local avatars:** guest preview `G` in the sidebar and guest/local Account placeholders keep their existing flat neutral badges; signed-in badges use the monochrome disc.
- **QA:** `qa_orb_avatar.js` **9/9** checks cover the flat sidebar and Account page badges in both themes, 30 px and 48 px sizes, 13 px and 20 px initials, solid fills with no gradients or canvases, neutral guest badge, mobile no-overflow and zero console errors; `test_orb_avatar.py` adds static contract coverage.

## What the council and critics changed

The design reviews were made while the old 420 px full-screen listening stage existed; the user later removed that screen, then chose a dark transcript-visible voice mode with the luminous Moon-tide orb. The material lessons carried over to both light and voice variants.

The first implementation (v4) added a cleaner analytic glass body, but the second-round critique was sharp: it read as a glossy 3D ball, with bright cyan fill, a condensed S-ribbon like a logo/eye, a stray pin glint, a double edge and an exposure that bleached the orb on the black stage. The final light build responds directly:

- **Apple material director:** “Stop drawing a nebula in a circle… one lit glass body.” → fixed key, single material, deep shadow, one edge. Later verdict on white: “Yes on the white paper - home, dock and the 52px bead now read as a machined cobalt-glass lens.”
- **Brand/icon designer:** “Candy cyan, no calm… enlarge the single tide into one clean arc that still reads at 26px; halve the light.” → one windowed internal arc, cyan/pearl pulled toward blue, neutralised highlight, real 9 px period micro-lens. Verdict: “Yes… for the first time it reads as one authored object.”
- **Red-team critic:** “Two swooshes… make the tide interior light, cut its cyan, lift the small-size shadow floor; recolor the headline ink so the orb owns all the blue.” → v5e dims/softens the tide, lifts 52 px shadow floor, folds the single glint, recolours headline/hint. Remaining judgement: still a glossy jewel at heart - intentionally.
- **Shader artist / WebGL engineer / motion / micro-interaction / ambient voice leads:** analytic normals, no fbm, directional rim, no white moat; uSize LOD; 320/840 supersampling; one rAF; visible-only draws; context-loss handlers; reduced-motion freeze; calm touchable states.
- **Voice mode iteration (ChatGPT reference chosen by the user):** dark transcript workspace, light Moon-tide orb, floating above the pill, + / Type / mic / blue stop; one orb across listening, thinking, speaking and voice idle; clean cancellation, abort and welcome restore. Built and independently verified by qa_live_full.js and qa_voice_controls.js.

## Verification

Commands (Chrome CDP on 9222, server on 8787; fake mic sample for voice):

- .venv/bin/python -m unittest test_learning_blocks test_file_ingest test_visual_guard - 101/101 unit tests
- .venv/bin/python harness/skills/diagram/scripts/test_check_diagram.py - 13/13 checker tests
- node qa_live_full.js - 27/27 full live Dark-theme voice + reveal + upload QA
- node qa_voice_controls.js - 10/10 explicit Dark voice controls / cancel / abort / mobile QA
- node qa_orb_lens.js - 11/11 DPR1/2/3, mobile, backing, reduced-motion QA
- node qa_orb_motion.js - 13/13 living orb motion, pointer, press ripple, hero tap-to-speak with stable Auto light theme and reduced-motion QA
- node qa_themes.js - 15/15 Auto/Light/Dark appearance, theme stability across orb/stop, persistence, system following, menu keyboard, dark chat/upload/quiz, light voice and 280 px menu QA
- node qa_smooth_transitions.js - 8/8 View Transition lifecycle: theme dissolve, shared-orb voice glide, live switching, rapid Auto changes and reduced-motion bypass QA
- node qa_visual_guard.js - 6/6 visual coherence UI QA: reply rewrite, sketch placeholder above quiz, quiz usable while pending, SVG swap and clean failure
- node qa_live_trace.js - 7/7 live working trace QA: real reasoning stream, auto-follow, inert panel, phases and light mobile fit
- node qa_avatar.js - 7/7 assistant monogram seal QA: Tide Lens / Moon-tide materials, vector Z, header alignment, thinking reuse and mobile sizing
- node qa_scroll_guard.js - 8/8 no-phantom-scroll QA
- node qa_responsive.js - 151/151 all-device responsive QA (41 viewports with light home + explicit Dark voice, 25 transcript sizes light + explicit Dark, long input, toast, keyboard lift, rotation, upload chips)
- node cdp_blocks_test.js - 10/10 UI + 10/10 API for quiz/diagram blocks (async Pi pipeline; earlier pass)

Live evidence (1440×900 and 390×844):

- **15/15 appearance QA**: Auto with light system gives light home (#fcfcfa), deep Tide Lens and Auto checked; menu has 3 radio options, roving focus (Auto → Light → Dark by ArrowDown), Escape closes and returns focus; **tapping the hero opens a light voice room with deep Tide Lens, white mic and Auto label, stays light (#fcfcfa, orb tide), and blue stop restores light home; no theme switch**; Auto follows live system dark ↔ light; choosing Dark persists in localStorage, flips icon/meta and swaps all orbs to Moon-tide; **tapping hero in Dark stays dark Moon-tide (#050508) and blue stop returns dark home**; dark upload chip is #151821 with #f1f4fa name; dark quiz #0f1117 / #151821, user bubble #1a3f7d, diagram card #0f1117; dark feedback #101a2e with green/red answer states and pearl active send; Light persists to phone, starts a light paper voice room with deep Tide Lens, white mic and field “Type”; choosing Dark then Light live inside listening keeps voice open and swaps Moon-tide ↔ Tide Lens; stop returns light home; Auto clears storage; 280 px fold menu fits both themes with no scroll; zero console errors.
- **7/7 avatar QA**: inline SVG Z path (`M6.7 7.6h10.6l-10.8 8.8h10.9`) with no direct letter text; Light computes a 32 px deep-sapphire radial seal with pearl Z (`rgb(248, 251, 255)`) and softbox highlight; Dark switches live to a luminous Moon-tide pearl seal with ink-navy Z (`rgb(10, 23, 56)`); header has a 14 px gutter, label 1 px below seal top and 6 px above body at 12.5 px / 650; thinking row reuses the mark; 390 px mobile uses the 28 px seal / 17 px Z / 10 px gutter with no overflow; zero console errors.
- **8/8 transition QA**: shared names `zivo-orb/zivo-hero/zivo-composer/zivo-title/zivo-menu` and keyframes verified; theme switch raises `vt-kind-theme`, lands dark (#050508, Moon-tide, localStorage dark) with menu hidden and focus on the appearance button; light voice entry raises `vt-kind-voice` and lands listening (96 px orb in slot, theme light, tide); exit returns 52 px orb to composer and theme light; theme switch inside listening keeps voice open and swaps dark Moon-tide → light Tide Lens; rapid Auto dark/light system changes produce two transitions and settle light with no `vt-active` or `vt-kind-*` left; reduced-motion theme/voice/exit paths call `startViewTransition` zero times and apply states immediately; zero console errors.
- **7/7 working-trace QA**: immediate "Working through your question" state with placeholder before reasoning; streamed reasoning text with live clock; auto-follow (scrollTop 54 → 157, scrollHeight 184 → 287, trace 130, at bottom, top mask active) in an inert panel (0 buttons, pointer-events none, user-select none, hidden overflow, aria-hidden); phase Writing with trace retained; final answer replaces row and polling stops (17 → 17); light 390 px fit without overflow; zero console errors. Real typed Pi turn streamed 197 → 1,005 → 2,000 reasoning chars with auto-follow to bottom and answered at ~22 s.
- **27/27 full live QA** (explicit Dark): voice opens the dark workspace (body bg rgb(5,5,8), no voiceStage, placeholder Type, send hidden, mic/end visible, hint Listening, welcome visible with hero hidden, doc 900/900); voice orb 96 px centred at x=720, bottom 640 above pill top 654; halo raised; mic mute disables track, aria Unmute, unmute restores; dark thinking keeps orb disabled but opacity 1 and focused as the only orb; speaking keeps 96 px orb at x=720/bottom 640, hint “Zivo is speaking…”, no dock, text reveals gradually, topbar sticky; after speech dark voice idle persists (input enabled, Type, orb/mic/end enabled, hint Tap the orb to speak, 141/141 words, no gated blocks); Type/pointerdown exits to the same dark chat (#050508) with transcript intact, wave 52 px inside composer, send back, mic/end hidden; new chat reload stays dark + upload answer + zero console errors.
- **10/10 voice controls QA** (explicit Dark): dark voice opens from welcome (hero hidden, 96 px orb, doc 900/900); Escape cancels listening and restores the dark welcome (bg #050508, hero visible, wave 52 px in composer, placeholder Ask anything, no media active, 0 msgs, 0 errors); blue × cancels listening likewise; thinking is dark/cancelable; blue × during thinking aborts quietly, removes thinking row, inflight false, dark welcome restored; mobile 390×844 has no horizontal overflow (docW 390) and dark voice orb is 86 px centred x=195 bottom 741 above pill top 753; mobile × restores dark welcome with no overflow; zero exceptions/console errors.
- **11/11 Tide Lens visual QA**: DPR1 hero 480 / wave 320, DPR2 480/320, DPR3 720/320; composer inside pill; mobile 390 no overflow with 46 px bead at 320 backing; reduced-motion frames 650 ms apart hash-identical, frozen clock breath=0.500.
- **8/8 scroll guard**: welcome 1440×900 docH 900, 1440×757 docH 757, 390×844 docH 844; short 2-message exchange docH 900 (no scroll); 18 messages docH 1795 maxScroll 895 (scrolls); new chat returns non-scrolling welcome.
- **DPR1/2/3** screenshots, voice-mode states and the Auto/Light/Dark galleries are in [screenshots](screenshots/). App green in the browser at 1440×900 and 390×844 with zero console errors.

### Quality-first: no LLM budget

The user's standing rule: quality is what matters; do not trade it for token savings. Applied across the app:

- **Pi-only tutor:** every learner turn runs through Pi 1.10.0 RPC (persistent Pi session per conversation; custom static `--system-prompt`; no tools/skills; `--thinking max` even for greetings). There is no direct OpenCode/DeepSeek HTTP client in Zivo and no silent direct fallback. Every turn defaults to max thinking for quality and cache continuity; `REASONING_EFFORT` / request `reasoning_effort` remain for deliberate overrides. Pi's model configuration governs output (384k model maximum); Zivo sets no completion cap and does no low-effort downgrade.
- **Diagram illustrator:** a second Pi run (`--mode json`, `thinking=max`, no timeout by default, no-budget brief, diagram skill + checker). Jobs stay pollable for 24h; chat/voice never wait on the illustration. Live Pi-only run: tutor returned quiz + 1,934-char rough SVG; Pi job ready in **407.9 s**; final **2,307-char** SVG passed validator + checker; tutor-speaking in live QA at 15.1 s and upload answer at 16.9 s.
- **Context:** Pi owns conversation memory in persistent per-conversation sessions; the final refined diagram SVG is appended as context to the next Pi tutor turn so follow-ups stay grounded in what was shown; uploads are sent in full up to 200k chars/file and 1.2M chars per turn (six full files). Extraction caps remain only as file-ingest safety limits.
- **Caching is not a budget:** Pi's tracked header `x-opencode-session: zivo-pi-cache` is shared by tutor + illustrator. Default all-max turns keep the prefix stable; persistent Pi sessions append history. Measured tutor hits: 87.6% → 84.4% → 79.8% over `cache_probe` turns, 90.0% / 87.1% on memory-turn follow-ups, 91.3% on a fresh isolated session, 91.7% on the diagram-question turn. No reasoning tier is lowered to save tokens.
- **Pi token/cache visibility:** every Pi run - tutor RPC and illustrator JSON - aggregates assistant `message_end` usage into `usage` + mapped `cache`, logs `[pi] tutor … tokens …` / `[pi] job … tokens input=… cacheRead=… output=… reasoning=… hit=…%`, returns it on `/api/chat` / `/api/diagram_job`, and folds it into `/api/cache_stats` + `/api/health.pi_cache` with `roles: {tutor, diagram}` and `cache_scope: "zivo-pi-cache"` (per server process). Live Pi-only run: tutor cache hits 91.7% (diagram question); Pi job ready in 407.9 s with input 70,389 / cacheRead 851,712 / cacheWrite 0 / output 41,718 / reasoning 38,235 / 963,819 total / **92.4% hit** / $0.03814; final 2,307-char SVG passed validator+checker. Memory probe: MANGO-7391 remembered in-session, NO-WORD in a fresh session; tutor hits 90.0%, 87.1%, 91.3%.
- **Text policy:** zero em/en dashes across tracked app, prompt, docs and QA text; tutor and SVG output normalized by `strip_long_dashes()`; `qa_text_policy.py` passes.
- **Verification after the Pi-only + quality-first + responsive + motion + stable-appearance + smooth-transition + monogram + visual-coherence + live-trace passes:** 101/101 unit (including visual-guard and progress-trace tests), 13/13 checker, 27/27 full live Dark voice mode QA (through Pi tutor, max thinking), 10/10 Dark voice-control QA, 11/11 orb QA, 13/13 orb motion QA, 15/15 appearance QA, 8/8 transition QA, 7/7 avatar QA, 6/6 visual-coherence UI QA, 7/7 working-trace QA, 8/8 scroll-guard QA, 151/151 responsive QA; Pi tutor memory/isolation + live tutor→illustrator diagram job verified (ready 407.9 s, cache 92.4%); live Big Bang request with illustration disabled returned quiz + inline 1,253-char timeline diagram (98.6 s at max thinking); live typed trace turn showed reasoning within 2.6 s and finished in ~22 s.
### Files

- [tutor_harness.py](../tutor_harness.py) - Pi-only tutor runtime: one-shot Pi RPC process per turn, persistent Pi sessions, static `--system-prompt`, no tools/skills, JSONL event/usage parsing, session TTL and concurrency lock.
- [diagram_harness.py](../diagram_harness.py) - Pi illustrator harness + shared Pi token/cache stats with `tutor`/`diagram` roles.
- [web/index.html](../web/index.html) - living Tide Lens: Auto/Light/Dark appearance controller with no-flash head bootstrap, View Transition choreography (theme dissolve, shared-orb voice morph, hero retreat/arrival, composer control handover, menu fade, reduced-motion bypass), menu/ARIA/keyboard, persistence and theme-color, deep + uLight Moon-tide shader with pointer/press uniforms, hero entrance/levitation/aura motion, tap-to-speak hero button, theme-aware Tide Lens / Moon-tide assistant monogram seals with inline vector Z, light and dark voice rooms, voice state machine (enter/exit, mute, abort, Type/Escape, mobile), responsive tiers/safe areas/keyboard, drag/drop and upload integration.
- [qa_live_full.js](../qa_live_full.js) - full live voice-mode + reveal + typed upload + audio QA.
- [qa_voice_controls.js](../qa_voice_controls.js) - Escape/blue-stop cancel, thinking abort, mobile dark layout and welcome restore.
- [qa_orb_lens.js](../qa_orb_lens.js) - DPR, mobile, backing and reduced-motion visual QA.
- [qa_orb_motion.js](../qa_orb_motion.js) - living Tide Lens motion QA: entrance/levitation, liquid drift, pointer parallax, press ripple, hero tap-to-speak and reduced-motion freeze.
- [qa_themes.js](../qa_themes.js) - Auto/Light/Dark appearance QA: system following, persistence, menu keyboard, theme-aware orbs, dark uploads/chat/quiz/diagram/feedback, light voice, live switching and 280 px menu fit.
- [qa_smooth_transitions.js](../qa_smooth_transitions.js) - smooth View Transition QA: shared-element wiring, theme and voice transition lifecycles, voice-open live switching, rapid Auto changes, reduced-motion bypass and error checks.
- [qa_avatar.js](../qa_avatar.js) - assistant monogram QA: inline SVG Z, light Tide Lens and dark Moon-tide seal materials, header spacing, thinking-row reuse, compact mobile sizing and error checks.
- [qa_visual_guard.js](../qa_visual_guard.js) - visual coherence UI QA: reply rewrite, sketch placeholder above quiz, quiz usable while pending, SVG swap and clean failure.
- [qa_live_trace.js](../qa_live_trace.js) - live working trace QA: reasoning stream, auto-follow, inert panel, phases, cleanup, light mobile fit and error checks.
- [qa_scroll_guard.js](../qa_scroll_guard.js) - no-phantom-scroll regression.
- [qa_text_policy.py](../qa_text_policy.py) - zero long-dash policy across tracked text plus sanitizer behavior.
- [qa_responsive.js](../qa_responsive.js) - all-device responsive QA: 41-portrait/landscape/tablet/laptop/ultrawide/zoom viewports, transcript stress, long input, toast, keyboard offset, rotation and long-filename uploads.
- [docs/orb_design_council.md](orb_design_council.md) - all 100 council personas plus the 8 live specialists' synthesis.
- [README.md](../README.md) - user-facing overview, screenshots, tests and run instructions.

> Earlier orb iterations (the “more globe”, fbm and halo passes) are preserved in git history. This document is the current design record.
