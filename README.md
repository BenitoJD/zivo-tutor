# Zivo: a voice-first personal tutor

**Talk to Zivo. She explains simply, asks you back, quizzes you, and draws the idea when a picture helps.**

Zivo is a personal, single-learner AI tutor that runs locally on a Mac. **Pi (https://pi.dev) is the only LLM runtime, end to end**: every tutor turn, quiz decision, follow-up and refined diagram executes inside Pi 1.10.0 through its built-in OpenCode Go provider. There are no direct provider HTTP calls in Zivo. The interface is deliberately minimal with two tuned appearances: **Light** is warm paper, ink type and one deep blue Tide Lens; **Dark** is an obsidian workspace with the luminous Moon-tide orb across home, composer, dock and voice, plus dark chat, quiz, diagram and upload surfaces. **Auto** follows the system everywhere; choosing Light or Dark overrides it everywhere. The theme never changes because you tapped the orb, started listening or stopped voice - only the appearance control (or a system change in Auto) changes it. No timers. Speech (Parakeet + Kokoro), OCR and parsers remain local deterministic components.

![Zivo home - ink question, one blue ocean orb: the Tide Lens](docs/screenshots/home.png)

## What works

- **Pi-only, end to end**: every learner turn is a real Pi RPC session with **persistent Pi-owned conversation memory**. Zivo stores no transcript: Pi's session file is the history. A second turn remembers what the first said (MANGO-7391 → MANGO-7391), and a new conversation knows nothing of it (NO-WORD). Quizzes/diagram decisions come from that Pi run; diagrams are then redrawn by Pi's illustrator harness. All token and cache accounting is Pi's own. Legacy direct-provider scripts were removed (still in git history).
- **No em dashes, anywhere**: UI strings, toasts, quiz feedback, prompts, docs and QA text are ASCII-clean. The tutor policy forbids em/en dashes, and every Pi reply plus every final SVG is normalized by `learning_blocks.strip_long_dashes()` before parsing, TTS, quiz display or validation. `qa_text_policy.py` guards all text files and the sanitizer.
- **Light and dark, both first-class - Auto | Light | Dark**: the topbar sun/moon button opens an appearance menu with roving focus, arrow keys, Escape/outside close and ARIA radio state (`aria-checked`, `aria-expanded`). **Auto** follows live system appearance everywhere; **Light** is always warm paper; **Dark** is always obsidian. The voice room follows the resolved theme: Light voice is a paper room with the deep Tide Lens, white glass pill and white mic; Dark voice is obsidian with Moon-tide and the dark pill. **Tap-to-speak, blue stop, typing and voice-state changes never alter the theme.** The choice persists in `localStorage` (Auto clears the key), updates `data-theme`, `data-orb`, `theme-color`, `color-scheme` and the sun/moon icon, survives reload, and switches live even while listening. The menu fits a 280 px fold. Verified by `qa_themes.js`: **15/15** checks. Images: [light and dark home](docs/screenshots/theme-home-light-dark.png), [light and dark voice](docs/screenshots/theme-voice-light-dark.png), [dark chat](docs/screenshots/theme-dark-chat.png).
- **Fiercely smooth transitions**: theme switches crossfade paper and obsidian while the orb material morphs; voice entry and exit glide the same orb from the composer bead to the floating slot (and back), retreat/return the hero, move the headline and hand composer controls over without overlap. Shared-element View Transitions with CSS fallbacks and a reduced-motion bypass; `qa_smooth_transitions.js` **8/8**. Strips: [theme](docs/screenshots/transition-theme-strip.png), [voice](docs/screenshots/transition-voice-strip.png).
- **Assistant monogram**: every Zivo reply and thinking row opens with a bespoke 32 px glass seal instead of a plain black initial disc: deep sapphire Tide Lens with a pearl-white hand-drawn Z on light, luminous Moon-tide pearl with an ink-navy Z on dark. A top-left softbox glint, cool rim, hairline and contact shadow give it the same fixed-light material as the orb; a rounded inline SVG path replaces the system letter. The name label is refined (12.5 px, 650 weight, tracked, aligned 1 px from the seal top, 6 px above body copy, 14 px gutter); compact ≤640 px layouts use a 28 px seal and 17 px mark with a 10 px gutter; thinking rows reuse the seal. Verified by `qa_avatar.js`: **7/7**; [avatar-marks.png](docs/screenshots/avatar-marks.png).
- **No phantom pictures**: fixed the Big Bang lesson bug where Zivo said "Pick the answer that matches the picture we just built" but nothing had been drawn. The prompt now requires a DIAGRAM block in the same reply whenever a picture is referenced or a quiz depends on a visual; a server guard (repair_dangling_visual_references) rewrites unbacked picture/diagram/chart references to "the explanation" before TTS and response, then queues a recovery Pi illustration from the question, explanation and quiz. The UI shows the normal "Illustrator is sketching..." card above the quiz, accepts an answer while it renders, swaps in the finished SVG, or removes the placeholder cleanly if illustration fails; a next-turn memory note prevents claiming a picture was shown. **9** new unit tests (**97** total) + `qa_visual_guard.js` **6/6**; a live Pi Big Bang turn returned the quiz with a 1,253-char inline timeline diagram. [visual-coherence-bigbang.png](docs/screenshots/visual-coherence-bigbang.png).
- **Live working trace while Pi cooks**: no more bare "Thinking deeply..." wait. While a turn generates, the thinking row becomes an instrument panel: rotating cobalt glyph, "Working through your question", live phase (Reading your question → Thinking it through → Writing the answer → Finishing up), running clock and "Max thinking", above a glass trace streaming Pi's real reasoning deltas via `/api/progress` (150 ms poll). It auto-follows the newest lines with a soft top fade inside a fixed height, and is deliberately inert: no buttons, no scrollbar, `pointer-events:none`, unselectable text and an `aria-hidden` trace, so you can only watch. Before the first token (or when no reasoning stream is emitted) a calm animated placeholder holds the state; the final answer replaces the trace row. QA: `qa_live_trace.js` **7/7**; a real typed turn verified 197 → 1,005 → 2,000 streamed chars, phase switch to Writing, and final answer. Images: [dark desktop](docs/screenshots/working-trace-dark.png), [light phone](docs/screenshots/working-trace-light-mobile.png).
- **Voice mode - transcript-visible, no detached Listening screen**: tap the orb and Zivo opens the voice workspace rather than a black orb-only overlay. In **Dark** (or Auto on a dark system) it is the obsidian focus room: the conversation stays visible (or the welcome headline turns white before the first turn), and a luminous 96 px Moon-tide orb floats bottom-centre above a dark pill: **+**, **Type**, **mic**, and a bright blue **stop (×)**. In **Light** (or Auto on a light system) it is a warm paper voice room with the deep Tide Lens, a white glass pill and a white mic control. The theme does not change when voice opens or closes. Listening → thinking → speaking → voice idle all use the same floating orb. The workspace persists after the reply, ready for a follow-up, until you exit with the blue stop, Escape, or by clicking/typing in **Type** (or the + attachment). If you cancel before a reply, the welcome returns; after a conversation the transcript stays in the same appearance. Typed messages still send from the standard composer.
- **Real conversation**: Zivo teaches one thing at a time, gives an example, and checks understanding with a misconception-based quick-check MCQ when a good one exists. No quiz spam: many plain factual answers need none.
- **Premium composer**: a luminous floating glass pill: layered soft shadow + blue ambient haze, living focus halo, a recessed tactile attach button, an SVG send arrow that wakes into a glossy black circle as soon as there is text, and the Tide Lens seated as a **full-bleed glass bead** at the right - no white moat, no ring at rest. Dark appearance turns it into an obsidian pill with a pearl send button and Moon-tide bead; Light voice keeps a white glass pill with a white mic control, while dark voice uses the dark pill described above.

![Premium composer - glass pill with focus halo, active send arrow, and the full-bleed Tide Lens bead](docs/screenshots/composer.png)

![Tide Lens living motion: rest, liquid drift, pointer-driven glint, press ripple](docs/screenshots/orb-motion-strip.png)

- **The Tide Lens (always-visible orb)**: the orb material follows the resolved theme. On light paper it is one lit sapphire-glass lens: a single fixed upper-left soft key, a deep saturated cobalt shadow mass (~55% of the face), one neutral pearl softbox reflection, one slow internal tide arc, and a thin directional rim dying to a dark hairline seat. On obsidian the same geometry becomes the **Moon-tide** orb: luminous periwinkle and pearl-white with a soft blue-white aura. So every light room uses the deep Tide Lens, including Light voice; every dark room uses Moon-tide, including Dark home, chat and voice. The orb owns the blue: the headline is ink on paper and pale on obsidian, hint chrome is muted, and the period in **zivo.** is a 6 px micro-lens. Supersampled at DPR 1/2/3 with analytic AA; reduced motion freezes the composed frame. Full record: [docs/orb_tide_lens.md](docs/orb_tide_lens.md).
- **Living Tide Lens motion**: the orb behaves like a heavy, lit glass object rather than a looping GIF. On welcome it focuses in over 0.9 s (soft scale + rise), then levitates on an 8.6 s asymmetric drift while its aura breathes on a 9 s cycle. Inside the glass one shader animates a slow caustic pool, a travelling internal tide arc, a breathing softbox glint, a faint diagonal refraction sweep, rim shimmer and a state-driven light. Moving the pointer or dragging a finger shifts the glint and caustic with spring lag (0.19 s); pressing sends one wide, soft luminous ripple, and the hero orb is a real **Tap to speak** button that wakes voice listening with a ripple. The orb keeps the current theme (deep Tide Lens on paper, Moon-tide on obsidian); tapping never flips the theme. Listening follows mic RMS, speaking uses a soft organic energy wave, thinking slows to a 0.27 glow, and every state change wakes a gentle ripple. Composer and dock orbs breathe by 0.9 px. Everything freezes under `prefers-reduced-motion` (pointer and ripple become inert). Verified by `qa_orb_motion.js`: **13/13** checks; visual strip: [orb-motion-strip.png](docs/screenshots/orb-motion-strip.png).
- **Gradual reply reveal**: while Zivo's Kokoro audio plays, her reply appears word by word, synced to the audio clock (250 ms reading-speed fallback). Blocks and the Play/reasoning actions stay hidden until the reveal finishes. In voice mode the transcript and floating orb stay in the active voice workspace throughout (obsidian in dark rooms, warm paper in light rooms).
- **Voice controls**: while listening the mic button toggles mute (the recorder track is disabled, aura dims, aria-pressed updates), and the orb or blue stop ends recording. Thinking keeps the orb lit but disabled; the blue stop aborts it quietly. Speaking can be stopped with the blue stop; Escape also exits voice mode.
- **Responsive from 280 px folds to 3440 px ultrawides**: fluid layout plus intentional compact tiers: short-height desk windows and laptops (≤700 px), landscape phones / tiny portrait screens / 200-300% zoom (≤560 px), extreme 400% zoom (≤300 px) and folded narrow phones (≤340 px). Landscape keeps the transcript visible above a 64 px voice orb; portrait keeps 170 px hero and 86 px voice orb; desktop keeps 96 px. Safe-area insets for notches and home indicators, 100dvh, interactive-widget keyboard resizing, a visualViewport keyboard offset, live rotation, dynamic dark theme-color, long multi-line input, wrapping upload chips, long-file-name truncation and 320 px toasts are all covered. Verified by `qa_responsive.js`: **151/151** checks over 41 viewports and 25 transcript sizes.
- **Pi token/cache accounting**: every Pi run (tutor RPC and diagram illustrator) reports exact tokens and cache reuse through the same pipeline: `[pi] tutor …` / `[pi] job …` logs, per-response `usage`/`cache`, role-split `/api/health.pi_cache.roles` and `/api/cache_stats.pi`.
- **Quality-first, no LLM budget**: every turn runs at Pi's **maximum thinking level (`max`)**, including greetings, so there is no low-effort downgrade and no cache-breaking effort switch. Zivo sets no completion cap; Pi's model configuration governs output (384k model maximum). `REASONING_EFFORT` or a request-level `reasoning_effort` can still deliberately override. Prompt caching is kept because it lowers cost/latency without touching quality.
- **No time limit**: no timers, no fixed question count, no deadlines. Stop and return whenever.
- **No phantom scroll**: light welcome and short exchanges fit the viewport exactly: an empty `#thread` reserves no composer padding, so there is no scrollbar until a conversation genuinely fills more than the screen. Voice-mode listening from welcome is also exactly one viewport; the transcript scrolls only when it really overflows (verified by `qa_scroll_guard.js` and the voice QA).
- **Inline learning blocks**: optional quick-check MCQ (four options, answer index 0-3, explanation naming the tempting trap) and an inline 480×300 SVG diagram, parsed and validated server-side before TTS or DOM. Raw marker/JSON/SVG can never reach speech; malformed or unsafe blocks never render. Dark appearance styles quiz/diagram cards for the obsidian workspace; Light keeps paper cards. Inline blocks stay legible in both.
- **Pi diagram illustrator**: Zivo's rough SVG is handed to the **Pi coding-agent harness**, which redesigns it with a house art-direction skill, renders it with headless Chrome, runs a geometry checker and looks at its own preview before writing the final SVG. The final artifact is validated by the app before display. See below.
- **Uploads**: PDF, DOCX, TXT/MD/CSV/JSON/HTML and images (OCR). A `+` button in the composer uploads through `/api/upload`; attachment chips show progress and ready states. The full extracted text (up to 200k chars per file; up to 1.2M chars across six files in a turn) is injected into the Pi tutor prompt with the filename, so answers can cite the actual material.

![Pi-illustrated diagram - stack vs queue: two tinted panels, 21+ unit typography, arrows, one-glance reading path](docs/screenshots/pi-diagram.png)

## Dark voice gallery: inspired by ChatGPT voice

*These captures show the dark voice room and dark chat that belong to **Dark** (and Auto on a dark system). Light theme uses the paper voice room in [Light and dark modes](#light-and-dark-modes).*

![Voice mode listening - dark welcome, the luminous Moon-tide orb floating above the dark pill with +, Type, mic and blue stop](docs/screenshots/voice-mode-listening.png)

![Voice mode thinking - Z thinking deeply in the dark transcript while the orb stays put](docs/screenshots/voice-mode-thinking.png)

![Voice mode speaking - transcript visible, orb floating, word-by-word reveal](docs/screenshots/voice-mode-speaking.png)

![Voice mode idle after the reply - dark workspace waits for the next spoken turn](docs/screenshots/voice-mode-idle.png)

![Exited to normal dark chat - Dark theme keeps transcript, composer and Tide Lens in the same obsidian appearance; the theme never flips on exit](docs/screenshots/voice-mode-exited.png)

<img src="docs/screenshots/voice-mode-mobile.png" width="330" alt="Zivo voice mode at 390 px, 3× Retina: Moon-tide orb floating above the dark pill with +, Type, mic and blue stop">

## Light and dark modes

The topbar appearance button opens **Auto | Light | Dark**. Auto follows the system everywhere, including voice. Light and Dark override the system everywhere. These are real appearance modes, not a side effect of voice: tapping the orb, pressing the blue stop, typing, or switching between listening, thinking, speaking and idle never changes the theme.

![Light home and dark home - same layout and orb geometry, deep Tide Lens on paper and Moon-tide on obsidian](docs/screenshots/theme-home-light-dark.png)

In Light, the orb is the deep sapphire Tide Lens in the hero, composer, dock and voice room. In Dark, every orb switches to the luminous Moon-tide material and every surface - transcript, quiz options and feedback, diagram placeholders, attachment chips, composer and toasts - uses the dark palette.

![Light voice and dark voice - light paper voice room with deep Tide Lens and white mic; obsidian voice room with Moon-tide orb and dark pill](docs/screenshots/theme-voice-light-dark.png)

The choice persists across reloads, updates browser `theme-color` and `color-scheme`, and can be switched live from the topbar while listening. The menu works at 280 px folds and uses roving focus, arrow keys, Escape and outside-click close. A dark chat sample with quiz feedback and active send:

![Dark chat - obsidian transcript, dark diagram card, dark quiz with green/red feedback and pearl send button](docs/screenshots/theme-dark-chat.png)

Theme QA: `qa_themes.js` - **15/15** checks covering Auto light voice remaining light with no theme flip, Auto dark/light system following, persistence, keyboard menu, dark home, dark orb/stop stability, dark uploads, dark transcript/quiz/diagram, active send contrast, light voice, live switching inside voice, blue-stop handoff, 280 px menu fit and zero console errors.
## Smooth transitions

Every appearance change and every voice-room change is choreographed, not snapped.

![Theme crossfade from Dark to Light at 0, 90, 190, 310, 440 and 580 ms](docs/screenshots/transition-theme-strip.png)

**Theme switches** use a View Transition: paper and obsidian surfaces crossfade while the orb material crossfades between deep Tide Lens and luminous Moon-tide; the appearance menu fades out with the old page; title, hero orb, composer and menu are named shared elements so they dissolve cleanly instead of ghosting. Auto system changes use the same path, including rapid dark/light changes.

![Voice enter choreography at 0, 90, 190, 310, 440 and 580 ms - the hero orb retreats, the same orb glides from the composer bead into the floating voice slot and composer controls swap](docs/screenshots/transition-voice-strip.png)

**Voice enter and exit** are a shared-element morph: the exact same `#waveBtn` (with its live shader canvas) glides from the composer bead to the floating slot and back, scaling along a 520 ms eased path; the hero orb retreats and returns with a short fade and scale; the welcome headline glides between layouts; composer controls hand over with a sequential fade so ask/send and Type/mic/stop never double-expose. The new page sits still underneath (voice transitions hide the root crossfade) so transcript text does not flash. `prefers-reduced-motion` skips all View Transitions and applies changes instantly. Browsers without View Transitions keep the CSS orb entrance fallback and color transitions.

Transitions QA: `qa_smooth_transitions.js` - **8/8** checks covering shared names and keyframes, theme-kind and voice-kind lifecycles, dark persistence and focus return, orb geometry in slot/composer, live switching while listening, rapid Auto system changes, reduced-motion bypass and zero console errors.
## While Zivo works: the live working trace

A slow answer should never look like a frozen empty row. The thinking step now shows what Pi is actually doing instead of only claiming that it is thinking.

![Live working trace in dark mode - glowing cobalt glyph, working clock and streaming reasoning text in a glass panel](docs/screenshots/working-trace-dark.png)

- **Real stream, not simulated copy:** Pi RPC already emits `thinking_delta` and `text_start/text_delta` events. `tutor_harness.run_tutor_turn(..., on_progress=...)` forwards them; `tutor_app` keeps a thread-safe trace per client `turn_id` (tail capped at 9,000 chars, long dashes stripped, done traces pruned after 180 s) and serves `GET /api/progress?id=<turn_id>`.
- **Visible working state:** before the first token the card shows "Reading your question and planning the best way to explain it..." with a pulsing orb glyph. The phase moves to "Thinking it through" when reasoning arrives, then "Writing the answer" when Pi starts drafting, with footer labels "Live thinking" / "Drafting the answer" and an animated bar meter. The clock runs locally every 250 ms; "Max thinking" states the effort.
- **Auto-scrolling, non-interactive:** the trace area is fixed-height with `overflow:hidden` and no scrollbar; each update jumps the scroll to the newest lines and rAF smooths follow-up; a top mask fades old lines so text never looks harshly cut. It has no buttons or links, `pointer-events:none`, `user-select:none`, and the trace is `aria-hidden`: the learner cannot open, collapse, scroll or select it, only watch the work happen. Completed rows vanish when the answer appears.
- **Calm fallback:** if a turn has no reasoning tokens, the placeholder + phase + timer + bars keep the state honest until the answer lands. Reduced motion disables the decorative animations; the trace still updates.
- **Measured live turn:** typed "Explain in a few clear sentences why the sky is blue, then give me a quick check." Against real Pi at max thinking: 197 chars of real reasoning already at 2.6 s (phase Thinking it through), 1,005 chars at 5.5 s, 2,000 chars at 9 s, scrollTop following 169 → 501 with `atBottom` true, phase Writing the answer at 14 s, and the finished reply + quiz at 22 s. No phantom picture, no error.
- **QA:** `qa_live_trace.js` **7/7** checks with deterministic mocked transport: immediate calm working state, real reasoning text + clock, auto-follow in an inert panel (0 controls, pointer none, userSelect none, hidden overflow, mask, at-bottom), Writing phase, clean swap to final answer with polling stopped, light 390 px fit, zero console errors.

![Live working trace on a light phone - compact glass panel with streaming reasoning and auto-following lines](docs/screenshots/working-trace-light-mobile.png)
## Responsive across devices

The same page is tested from a 280×653 folded phone to a 3440×1440 ultrawide, including landscape phones (480×320, 568×320, 667×375, 844×390, 932×430), tablets and split view (600×960 → 1180×820, including a short 768×600 window), laptops with browser-chrome heights (1280×650, 1366×650, 1440×700), 4K/ultrawide, and 200-400% zoom (720×450, 640×360, 480×270, 320×225). Short landscape and tiny portrait screens switch to a compact header, compact welcome/hero, 64 px Moon-tide orb and tighter pill/thread padding so transcript + orb + controls all fit; folded 280 px phones get a tighter pill with a 44 px orb and one-line placeholder. Safari/Chrome mobile get safe-area padding, dynamic-viewport fallbacks, keyboard offset and live orientation handling.

![Landscape phone home - 568×320 compact header, hero, headline and pill with zero scroll](docs/screenshots/responsive-landscape-home.png)

![Landscape phone dark voice mode - 568×320 listening with the 64 px Moon-tide orb and dark pill](docs/screenshots/responsive-landscape-listening.png)

![Landscape phone dark voice transcript - content, MCQ, orb and controls all fit at 568×320](docs/screenshots/responsive-landscape-transcript.png)

![Folded 280 px phone - compact pill, one-line placeholder and upload chip with long filename](docs/screenshots/responsive-fold-upload.png)

<img src="docs/screenshots/responsive-fold-home.png" width="250" alt="Zivo home on a 280×653 folded phone">
<img src="docs/screenshots/responsive-phone-320-listening.png" width="250" alt="Zivo dark voice listening on a 320×480 phone">
<img src="docs/screenshots/responsive-rotation-landscape.png" width="380" alt="Zivo dark voice transcript after live rotation to 844×390 landscape">

## Pi harness: tutor and illustrator, the only LLM path

[Pi](https://pi.dev) 1.10.0 (`@earendil-works/pi-coding-agent`, pinned in `harness/package.json`) is **the only runtime that talks to a model**. There is no OpenCode/DeepSeek HTTP client in Zivo anymore: direct-provider experiments and the old interview-coach prototype were deleted (kept in git history). Pi's built-in `opencode-go` provider runs `deepseek-v4.1-flash`; the API key is read from `~/.local/share/opencode/auth.json` only to hand to the Pi child as `OPENCODE_API_KEY`, and is never written into the repo.

### Tutor runtime: persistent Pi RPC sessions (`tutor_harness.py`)

Each learner conversation maps to a persistent Pi session (deterministic id `zivo_<sha256(session_id)[:32]>`). Every turn starts a fresh one-shot Pi RPC process that resumes that Pi session, appends the new user message, runs the model and exits; Pi writes the session JSONL under `harness/work/tutor/sessions/` (git-ignored, 24 h TTL). **Zivo keeps no transcript**: Pi owns conversation memory.

```text
pi --agent-dir harness/agent --mode rpc \
   --session-dir harness/work/tutor/sessions --session-id zivo_<hash> \
   --provider opencode-go --model deepseek-v4.1-flash --thinking max \
   --no-tools --no-skills --system-prompt harness/work/tutor/system.md \
   --no-mcp --no-extensions --no-context-files --no-prompt-templates --no-themes --offline
```

- `--system-prompt` **replaces** Pi's default coding-assistant persona with Zivo's tutor policy + quiz/diagram contract. The system prompt is generated at startup from `SYSTEM` in `tutor_app.py` into `harness/work/tutor/system.md`; it is static and cache-friendly.
- `--no-tools --no-skills --no-mcp --no-extensions --no-context-files --offline`: the tutor run is a pure language turn - no files, shell, skills or MCP.
- The user message (plus attachment text or a pending redrawn-diagram note) is sent as an RPC `prompt` command on stdin, so 1.2M-character attachment context never hits argv limits. JSONL events on stdout supply the final assistant text, stop reason and exact per-turn token/cache usage.
- `--thinking` is set per turn from Zivo's effort selection. Default is **`max` for every turn** (including greetings) so quality is maximised and the cache prefix is never disturbed by effort switching; `REASONING_EFFORT` or a request-level `reasoning_effort` can still override deliberately.
- If a turn requests a diagram, the tutor's valid rough SVG is passed to the separate Pi illustrator (below). When the illustrator finishes later, its final SVG is queued as context for the next tutor turn in the same Pi session, so follow-ups stay grounded in what was actually shown.
- Turn serialization: a per-Pi-session lock prevents two processes from writing the same session file; different conversations can run concurrently. If Pi is unavailable, `/api/chat` returns an explicit error - there is no silent direct-provider fallback.

### Diagram illustrator: Pi JSON mode + diagram skill (`diagram_harness.py`)

1. The Pi tutor writes the explanation + quick-check MCQ plus a rough SVG draft (used only as a content guide / fallback).
2. The backend queues a background job and returns `diagram_engine: "pi-pending"` with a `diagram_job` id; the frontend shows **“Illustrator is sketching this diagram…”**.
3. Pi runs in `--mode json` with only `read,write,edit,bash` tools in the fixed, serialized `harness/work/current` workspace, `--no-session`, no MCP/extensions/context files, the local `diagram-design` skill and `--thinking max` (no timeout by default). The brief receives the learner question, explanation, quiz context and rough SVG in `request.md`.
4. Pi writes `diagram.svg`, runs the skill's checker (structure + headless-Chrome geometry + 1000 px preview), views its own preview and iterates until it is genuinely clean. Output is a flat 480×300 editorial SVG: ink/cobalt/amber palette, 21-unit minimum type, 4-7 labelled elements, one idea.
5. The backend re-validates with `learning_blocks.validate_diagram` and serves the SVG; the frontend polls `GET /api/diagram_job` indefinitely until ready/failed/expired (404 after 24 h) and falls back to the valid rough SVG or removes the card. Pi's `usage`/`cache` and `[pi] job … tokens …` logs expose the illustrator's cost.

Config: `ZIVO_PI_DIAGRAM=0` disables the Pi illustrator (Tutor's raw SVG remains); `ZIVO_PI_THINKING=max` for the illustrator; `ZIVO_PI_TIMEOUT=0` (no timeout; set seconds for a hard ceiling); `ZIVO_PI_MODEL` / `ZIVO_PI_PROVIDER` (defaults `deepseek-v4.1-flash` / `opencode-go`, shared by tutor and illustrator); `ZIVO_TUTOR_SESSION_TTL` (default `86400` s). `ZIVO_MAX_OUTPUT` / `ZIVO_LLM_CACHE_KEY` no longer exist.

### Measured on the live Pi-only build

- **Pi tutor conversation memory:** turn 1 “Reply with exactly: STORED” → `STORED`; same `session_id` turn 2 “What was the access word?” → **`MANGO-7391`**; a fresh `session_id` asked the same question → **`NO-WORD`** (zero leakage).
- **Pi tutor cache:** `cache_probe.py` on the live server (all turns max): turn 1 prompt 1,096 / cached 0 / **0.0%**; turn 2 1,169 / 1,024 → **87.6%**; turn 3 1,365 / 1,152 → **84.4%**; turn 4 1,604 / 1,280 → **79.8%**; aggregate 66.0% across all calls. Earlier 3-turn memory probe: 90.0% and 87.1% cached; fresh personality-isolated session: 91.3%; diagram-question tutor turn: 91.7% (1,024 of 1,117 prompt tokens cached; 46.6 s LLM, 4,400 completion tokens of which 3,296 reasoning).
- **Live tutor → illustrator run:** tutor reply `engine: pi-pending`, quiz parsed, rough 1,934 chars; Pi job ready in **407.9 s**; final **2,307-char** SVG differed from rough, validator + checker **0 errors**. Pi job accounting: input 70,389 / cacheRead **851,712** / cacheWrite 0 / output 41,718 / reasoning 38,235 / total 963,819 tokens, **92.4% cache hit**, $0.03814. Log: `[pi] job ebe50f52f68e404c ready in 407.9s | tokens input=70389 cacheRead=851712 cacheWrite=0 output=41718 reasoning=38235 hit=92.4%`.
- **Role accounting:** `/api/health.pi_cache.roles` splits `tutor` and `diagram` (calls, input/cacheRead/cacheWrite/output/reasoning/total tokens, cache_hit_rate, cost_usd, last). At the end of the diagram probe: tutor 10 calls / 6,144 cacheRead / 53.0% / $0.00408; diagram 1 call / 851,712 cacheRead / 92.4% / $0.03814.
- **Full QA on the Pi-only build:** **27/27** live voice+reveal+upload QA on Dark theme (latest rerun: Pi reply began speaking at 15.1 s, returned idle at 67.6 s, upload answer in 16.9 s), **10/10** voice-control QA (Dark), **11/11** orb visual QA, **13/13** orb motion QA, **15/15** appearance QA (Auto/Light/Dark, no theme flip on orb or stop), **8/8** transition QA, **7/7** avatar QA, **6/6** visual-coherence QA, **7/7** working-trace QA, **8/8** scroll guard, **151/151** responsive QA, **101/101** unit, **13/13** checker.

## Stack

- **All LLM / agent work:** Pi 1.10.0 (`@earendil-works/pi-coding-agent`) with its built-in `opencode-go` provider on DeepSeek V4.1 Flash. Tutor turns use Pi RPC + persistent Pi sessions (no tools, custom Zivo system prompt, `max` thinking); diagrams use Pi JSON mode + the `diagram-design` skill and checker. One tracked cache scope: `x-opencode-session: zivo-pi-cache`.
- **Listening:** NVIDIA Parakeet Unified English 0.6B (Q8_0 GGUF) through transcribe.cpp 0.6.0 + Metal dylibs in `tcpp/`, local deterministic speech-to-text.
- **Speech:** Kokoro-82M v1.0 ONNX (`kokoro-onnx`) with the small voices file, local TTS.
- **Server:** Python 3.11 standard-library `ThreadingHTTPServer` - no web framework; background daemon threads for Pi illustrator jobs; one-shot Pi RPC subprocesses for tutor turns.
- **Frontend:** one self-contained `web/index.html` (WebGL orb, CSS, vanilla JS) + `web/upload.js`, `web/upload.css`. No build step.
- **Not LLM calls:** file extraction/OCR (`file_ingest.py`), block parsing/validation (`learning_blocks.py`), speech and PDF checks remain local code. Every model invocation - tutor, quiz, diagram, follow-up - goes through Pi.

## Run it

Requirements: macOS on Apple Silicon, Python 3.11, `ffmpeg`, `pdftotext`/`pdftoppm` (poppler) and `tesseract` (eng) for PDF/OCR uploads, plus **Node.js ≥ 22.19** and **Google Chrome** for Pi and its checker. Local model files expected:
- `~/.cache/huggingface/hub/models--handy-computer--parakeet-unified-en-0.6b-gguf/snapshots/*/parakeet-unified-en-0.6b-Q8_0.gguf`
- `~/.cache/huggingface/hub/models--onnx-community--Kokoro-82M-v1.0-ONNX/snapshots/*/onnx/model_quantized.onnx`
- `voices-small.npz` in the repo root (committed).

```bash
cd zivo-tutor
python3.11 -m venv .venv
.venv/bin/pip install -r requirements.txt
# Pi runtime for BOTH tutor and illustrator (Node >= 22.19; node_modules is git-ignored)
cd harness && npm install --ignore-scripts --no-audit --no-fund && cd ..
PORT=8787 .venv/bin/python tutor_app.py
# open http://127.0.0.1:8787
```

Pi uses the local OpenCode Go key at `~/.local/share/opencode/auth.json` (`opencode-go`); nothing is hard-coded. No login, telemetry or cloud storage. Only Pi's model calls leave the machine. Runtime state is git-ignored: `harness/work/tutor/system.md` (generated tutor prompt), `harness/work/tutor/sessions/*.jsonl` (Pi-owned conversations, 24 h TTL), `harness/work/current` (diagram workspace, cleaned per job), `harness/agent/{auth.json,models-store.json}`.

## API

`POST /api/chat`

```json
{ "session_id": "...", "turn_id": "...", "text": "Why does ice float?", "attachments": ["attachment-id"] }
```

or `{ "session_id": "...", "audio_b64": "...", "mime": "audio/webm" }`. `attachments` is optional; `text` can be empty when attachments are present. `session_id` identifies the persistent Pi tutor session; omit it for a one-off server-generated session.

Response contains `reply` (clean spoken text), `audio_b64` (WAV), `transcript`, `quiz` (`null` or `{question, options[4], answer: 0-3, explanation}`), `diagram` (`null` or SVG string; when `pi-pending`, this is the rough fallback), `diagram_engine` (`"llm"` = raw tutor diagram, `"pi-pending"` = Pi illustrator working, or `null`), `diagram_job` (id or `null`), `reasoning_effort` (`max` by default unless overridden), `reasoning_why`, `llm_runner: "pi"`, `timings` (`asr_sec, llm_sec, llm_first_sec, diagram_sec, tts_sec, total_sec`), `usage` (raw Pi usage totals: `input, output, cacheRead, cacheWrite, reasoning, totalTokens, cost`) and `cache` (mapped: `prompt_tokens, cached_tokens, uncached_tokens, cache_hit_rate, completion_tokens, reasoning_tokens, input_tokens, cache_read_tokens, cache_write_tokens, cost_usd`). Errors return `{ok:false, error}` - Pi failure never silently falls back to a direct API.

`turn_id` is optional; when supplied, the client polls `GET /api/progress?id=<turn_id>` while `POST /api/chat` is still running. It returns `{ok, id, phase: starting|thinking|writing|done|error, thinking (tail up to 9,000 chars), thinking_chars, answer_chars, events, elapsed, done, error?}`. Only the current process keeps traces; entries are pruned 180 s after their last update. The browser polling is read-only and the working-trace UI is non-interactive.

`GET /api/diagram_job?id=<job-id>`

`POST /api/upload` - `{filename, mime, b64}` → `{ok:true, id, filename, chars, preview, truncated, format}`. Uploads live in memory 6 h (max 6 per turn; 20 MB raw/file; 200k extracted chars stored; up to 200k/file & 1.2M total context). Upload text is sent to the Pi tutor prompt.

`GET /api/health` returns `llm_runner: "pi"`, `llm`, `reasoning: "quality-first"`, `reasoning_levels`, `pi_tutor`, `pi_diagram`, ASR/TTS names and uploads, plus the Pi cache aggregate in both forms: `cache` (legacy main-cache field names mapped onto all Pi calls) and `pi_cache` (full snapshot: tokens, `cache_hit_rate`, `cost_usd`, `roles: {tutor, diagram}`, `cache_scope: "zivo-pi-cache"`). `GET /api/cache_stats` returns the same `cache` fields expanded at top level plus `pi`/`roles`. `/upload.js` and `/upload.css` are static assets.

## Prompt caching & token accounting

- **One Pi cache scope for the single learner**: tracked `harness/agent/models.json` pins `x-opencode-session: zivo-pi-cache` for Pi's built-in `opencode-go` provider. Tutor RPC sessions and illustrator JSON sessions share it.
- **Static system prefix**: Pi tutor runs receive a fixed Zivo system prompt (`--system-prompt harness/work/tutor/system.md`); Pi illustrator runs use the fixed diagram skill + brief in a fixed `harness/work/current` workspace. The same prefix is reused across turns/conversations and warms provider cache.
- **Persistent Pi sessions**: Pi stores append-only conversation history per conversation; no transcript rewriting/reordering by Zivo. Cache grows as the conversation grows (probe: cached 1,024 → 1,152 → 1,280 tokens over turns 2-4).
- **No effort switching by default**: every turn is `max` thinking, so the cache prefix isn't invalidated by low/high/max switches; deliberate `REASONING_EFFORT` overrides can change that.
- **Exact Pi accounting**: tutor RPC events and illustrator JSON events both report Pi's per-assistant-turn `usage`; `diagram_harness._record_pi_usage(..., role=...)` aggregates process-wide totals, split into `tutor` and `diagram`. `/api/chat` returns tutor `usage`/`cache`; `/api/diagram_job` returns illustrator `usage`/`cache`; logs print `[pi] tutor … tokens input=… cacheRead=…` and `[pi] job … tokens input=… cacheRead=…`; `/api/health` and `/api/cache_stats` expose the aggregates. Totals reset on server restart; Pi session files persist on disk for 24 h.
- **Cost/latency, not a quality cap**: caching never changes the prompt or caps output. Measured tutor hits: 87.6% / 84.4% / 79.8% on the all-max `cache_probe` turns (turn 1 cold, 0%); 90.0% / 87.1% on the two follow-up memory turns; 91.3% on a fresh isolated session; 91.7% on the diagram question. Illustrator live run: **851,712 cache-read tokens, 92.4% hit** (input 70,389, output 41,718, reasoning 38,235, total 963,819; $0.03814).
- Provider cache TTL/eviction is outside our control: the first call after a cold scope/eviction is uncached, and cache-read tokens are billed at the provider's reduced rate. A future multi-user deployment would want per-learner cache keys.

## Repo map

| Path | What it is |
|---|---|
| `tutor_app.py` | Server, Zivo tutor policy, local ASR/TTS, uploads, block parsing, visual coherence guard, live working-trace registry + `/api/progress`, `/api/chat` (calls Pi RPC tutor), `/api/upload`, async `/api/diagram_job`, Pi-only cache/health views |
| `tutor_harness.py` | **Pi-only tutor runtime**: one-shot Pi RPC process per turn, persistent Pi sessions (`--session-id`), static `--system-prompt`, no tools/skills, live `on_progress` event callback, event/usage parsing, session TTL, role accounting |
| `diagram_harness.py` | Pi illustrator harness in fixed `harness/work/current` workspace; JSON-mode usage parser, shared Pi token/cache stats with tutor/diagram roles, missing-visual recovery request context |
| `harness/agent/models.json` | Tracked Pi OpenCode Go override: stable `x-opencode-session: zivo-pi-cache` cache scope |
| `harness/package.json`, `package-lock.json` | Pi runtime manifest (`npm install` in `harness/`) |
| `harness/prompts/diagram_artist.md` | Pi illustrator operating brief: write → check → view → revise, no-budget craft standard |
| `harness/skills/diagram/` | `diagram-design` art direction, archetypes, worked examples, checker + fixtures |
| `harness/work/tutor/` | Generated `system.md` + Pi-owned `sessions/*.jsonl` (runtime, ignored) |
| `learning_blocks.py`, `file_ingest.py` | Deterministic quiz/diagram parsing/validation, dangling visual-reference repair, document/image extraction |
| `web/index.html`, `web/upload.js`, `web/upload.css` | Frontend: Tide Lens + Moon-tide shader, Auto/Light/Dark appearance menu + dark surfaces, light and dark voice rooms, living motion, smooth View Transitions, Tide Lens / Moon-tide assistant monogram seal, live auto-scrolling working trace, reveal, quiz renderer, Pi diagram poll, responsive 280→3440 px tiers, safe areas, keyboard offset, rotation |
| `cache_probe.py` | Four-turn live Pi tutor prompt-cache probe + `/api/cache_stats` |
| `qa_live_full.js`, `qa_voice_controls.js`, `qa_orb_lens.js`, `qa_orb_motion.js`, `qa_themes.js`, `qa_smooth_transitions.js`, `qa_avatar.js`, `qa_visual_guard.js`, `qa_live_trace.js`, `qa_scroll_guard.js`, `qa_responsive.js`, `cdp_blocks_test.js` | Headless Chrome QA suites (live voice through Pi, controls, DPR orb, living orb motion/tap-to-speak, Auto/Light/Dark themes, smooth View Transition lifecycle, avatar monogram, visual-coherence recovery UI, live working trace, scroll, all-device responsive, blocks) |
| `docs/orb_tide_lens.md`, `docs/orb_design_council.md`, `docs/learning_quality.md` | Orb/material/voice design record, 108-voice council, learning-block pedagogy |
| `test_learning_blocks.py`, `test_file_ingest.py`, `test_visual_guard.py` | 101 unit tests (visual coherence + live progress trace) |
| `sample_answer_48k.wav` | Fake-microphone fixture for voice QA |

Legacy direct-provider scripts and the earlier interview-coach prototype were removed in the Pi-only migration; they remain in git history.

## Tests

```bash
# 101 unit tests (learning blocks, file ingest, visual coherence guard, live progress trace):
.venv/bin/python -m unittest test_learning_blocks test_file_ingest test_visual_guard
.venv/bin/python harness/skills/diagram/scripts/test_check_diagram.py      # 13 checker tests (Chrome)
# Headless Chrome on :9222 (fake mic flags for voice tests), server on :8787:
node qa_live_full.js                    # 27/27 voice mode + Pi tutor + reveal + upload
node qa_voice_controls.js               # 10/10 Escape / blue-stop / abort / mobile dark layout
node qa_orb_lens.js                     # 11/11 DPR1/2/3, mobile, backing, reduced-motion stillness
node qa_orb_motion.js                   # 13/13 levitation, liquid drift, pointer glint, press ripple, hero tap-to-speak, reduced-motion freeze
node qa_themes.js                       # 15/15 Auto/Light/Dark, stable theme across orb/stop, persistence, keyboard menu, dark chat/upload/quiz, light voice, 280px menu
node qa_smooth_transitions.js           # 8/8 View Transition lifecycle: theme dissolve, orb glide, live switching, rapid Auto changes, reduced-motion bypass
node qa_avatar.js                       # 7/7 assistant Tide Lens / Moon-tide monogram seal, header alignment, thinking reuse, mobile sizing
node qa_visual_guard.js                 # 6/6 no-phantom-picture repair UI: sketch above quiz, usable quiz, SVG swap, clean failure
node qa_live_trace.js                   # 7/7 live working trace: real reasoning stream, auto-follow, inert panel, phases, mobile light
node qa_scroll_guard.js                 # 8/8 welcome/short chat never scroll; long chat does
node qa_responsive.js                   # 151/151 all-device responsive (41 viewports, 25 transcript sizes, interactions)
node cdp_blocks_test.js --api-only      # /api/chat quiz+diagram contract (via Pi tutor)
python3 cache_probe.py                  # Pi tutor prompt-cache hit rates + role/token aggregates
python3 qa_text_policy.py               # zero em/en dashes in tracked text + runtime sanitizer
```

**Latest live runs on the Pi-only build (all Pi turns thinking=max):**
- **Pi tutor memory/isolation:** access word MANGO-7391 remembered across turns in one Pi session; a fresh `session_id` answered NO-WORD (no leakage).
- **Pi tutor cache (`cache_probe.py`):** turn 1 0.0% (cold, prompt 1,096) → 87.6% (1,024/1,169) → 84.4% (1,152/1,365) → 79.8% (1,280/1,604); aggregate 66.0% including cold/tool calls. Memory probe follow-ups: 90.0% and 87.1%; new isolated session 91.3%; diagram-question turn 91.7%.
- **Pi tutor → Pi illustrator:** diagram turn returned quiz + rough 1,934-char SVG; Pi job ready in 407.9 s; final 2,307-char SVG passed validator + checker; job cacheRead **851,712 / 92.4% hit**, total 963,819 tokens, $0.03814.
- **Text policy:** `qa_text_policy.py` passes with zero em/en dashes in app, prompts, docs and QA text; live Pi replies and SVGs are normalized through `strip_long_dashes()`.
- **Orb motion:** **13/13** checks: hero button + live canvas; entrance/float/breath animations active; continuous levitation (translateY change); pointer glint/aura spring tracking top-left to bottom-right; press ripple (orbPulse 0.74); tapping the hero orb starts voice listening in the current light theme (96 px voice orb in slot, hint Listening, hero hidden, no theme flip) and blue stop returns to light home; ripple decays below 0.08; pixel diffs prove idle drift (mean 2.22, 30.6% pixels), pointer change (1.76, 13.9%) and ripple change (3.34, 33.4%); reduced-motion clip stays still within sub-2-level raster noise and ignores pointer/ripple; zero console errors.
- **Avatar:** **7/7** checks: bespoke inline SVG Z path (not a font letter); light deep-sapphire Tide Lens seal with pearl Z; dark luminous Moon-tide seal with ink-navy Z switched live; 14 px gutter, label offset and 12.5 px / 650 name label; thinking row reuses the mark; compact 28 px mobile seal / 17 px mark / 10 px gutter without overflow; zero console errors.
- **Themes:** **15/15** checks: Auto light baseline light home + deep Tide Lens; menu roles/roving focus/arrows/Escape; **Auto light tap-to-speak stays light Tide Lens with white mic and restores light welcome, with no theme switch**; Auto follows live system dark/light; Dark selection persists and swaps orb to Moon-tide; **Dark orb click stays dark Moon-tide and blue stop returns to dark home**; dark upload chip surfaces; dark transcript, quiz, diagram card and user bubble; dark feedback + pearl active send; Light persists into light voice with deep Tide Lens, white mic and paper composer; live theme switch inside voice stays listening and swaps Moon-tide/Tide Lens; stop returns to light home; Auto clears storage; 280 px menu fits light and dark without overflow; zero console errors.
- **Transitions:** **8/8** checks: shared names/API/keyframes wired; theme switch runs theme-kind transition and lands dark persisted with menu closed and focus returned; voice entry runs voice-kind transition and glides the orb into the 96 px slot while staying light; voice exit returns the 52 px orb to the composer; theme switch inside listening keeps voice open and swaps material; rapid Auto system changes settle light with no stale overlay; reduced motion skips all View Transitions; zero console errors.
- **Visual coherence:** **9/9** new visual-guard unit tests (101 total) and **6/6** UI checks: Big Bang phantom-picture phrase rewritten to "matches the explanation"; definite visual claims repaired while metaphors and hypotheticals stay untouched; missing-picture reply queues a recovery Pi illustrator job from explanation+quiz; valid inline diagrams pass untouched; prior visible diagrams and learner attachments are respected; recovery placeholder sits above the quiz, quiz answers while the job runs, finished SVG swaps in, failed job cleans up, zero console errors. Live Pi Big Bang turn with illustration disabled returned a real 1,253-char timeline diagram above the quiz with no visual-guard trigger.
- **Working trace:** **7/7** browser checks: immediate calm working state before reasoning; real reasoning stream with running clock; auto-follow to newest lines (scrollTop 54 → 157, scrollHeight 184 → 287, trace 130, at bottom, mask active) in an inert panel (0 controls, pointer-events none, user-select none, overflow hidden, aria-hidden); Writing phase with stream retained; final answer replaces the row and polling stops (17 polls before and after); light 390 px fit with no overflow; zero console errors. Real typed Pi turn at max thinking showed 197 → 1,005 → 2,000 streamed chars, phase Thinking it through → Writing the answer, and the answer + quiz at ~22 s.
- **QA:** **27/27** full live Dark-theme voice+reveal+upload (Pi reply speaking at 15.1 s, idle at 67.6 s, upload answer at 16.9 s), **10/10** dark voice controls, **11/11** orb, **13/13** orb motion, **15/15** themes, **8/8** transitions, **7/7** avatar, **6/6** visual guard, **7/7** working trace, **8/8** scroll guard, **151/151** responsive (41 viewports, 25 transcript sizes, long input/toast/keyboard/rotation/uploads), **101/101** unit, **13/13** checker. Zero page exceptions / zero console errors.
- **Architecture audit:** no direct provider HTTP calls remain in application code; Pi is the only LLM runtime (`llm_runner: "pi"`, `pi_tutor: true`, `pi_diagram: true`). Local speech (`Parakeet`/`Kokoro`), OCR/extraction and validators stay local and deterministic.

## Status

This is an early personal prototype. One user, localhost only, no login, no telemetry. No warranty - Zivo can be wrong; verify what matters.
