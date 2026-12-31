# Simple study chatbot

Zivo's learner surface is a calm study assistant, not a workspace of dashboards. Chat is the product; tools stay in their own area.

> Updated 2026-12-31 by the simplification pass. The current shell adds the "What do you want to learn?" welcome, a composer with an always-visible mic (Send appears with text), visible Listen and Stop states, inline guest cards instead of the guest modal, visible saved chat history on the main chat, four Tools tiles plus "More tools", five Everyday Settings cards plus "More settings", and mobile bottom navigation on Chat. Where this document conflicts with the code, `docs/simplification_pass.md` and `web/features/simple_study.js` are authoritative.

## The surface

- **Sidebar:** New chat, Review (only visible as a compact row with due badge), Tools, Settings, search, chat history and the account row. The old Daily loop wrapper, full page launcher inside the sidebar, Saved/Files quick tiles, mobile 9-chip strip and profile prompt are no longer shown on the learner surface.
- **Topbar:** chat title and one opt-in **Speak replies** control (off by default, saved in `localStorage` as `zivo-speak-replies`). It is a calm pill with a speaker icon and a real on/off switch (knob track) instead of the old diagonal slash. The old Speed/Writing/Jobs/Theme controls, duplicate New chat, status pill and old voice toggle are hidden; their capabilities stay in the Tools area / Settings.
- **Sidebar artwork:** the Review, Tools and Settings rows use the old illustrated thumbnails (`review.webp`, `explore.webp`, `settings.svg`) as small 28x21 rounded image tiles aligned with their labels, with the compact row height and due badge unchanged.
- **Home:** the animated Tide Lens **hero orb** is back above the serif headline with a soft halo, one subline and the old illustrated suggestion cards in a calm 4-up desktop grid (2-up mobile): compass/map (`explore.webp`) for "Why is the sky blue?", microphone (`speaking.svg`) for "Teach me basic Spanish", diagrams (`diagrams.webp`) for recursion, and target (`practice.webp`) for world history. Tapping the orb starts the same client-side live dictation as the composer mic (no old full-screen voice mode), and while listening it shows a pulsing ring and `is-listening` state. No starter modal or degraded banner.
- **Composer:** upload / `+` menu, textarea, **mic** (always visible so you can talk at any time) and Send (shown when there is text). While dictating, a live bar above the composer shows a recording dot, `Listening on this device` and elapsed time, the composer border highlights, and partial words stream straight into the textarea. Reasoning, Style, mode pills, old voice orb/voice controls and meta hint row are hidden.
- **Reply:** clean, full answer text (explanations are never collapsed). While an answer is still streaming, Markdown/Math renders progressively through `ZivoRich` instead of showing raw markers until the end: `balanceStreamingMarkdown` temporarily closes an unmatched trailing `**`/`__`/`~~` delimiter so bold appears as soon as the first emphasized words arrive, and the live row keeps its streaming caret and auto-follow. The final structured row renders the same rich Markdown. Old forced practice/follow-up rows, lesson cards, inline quiz/blocks/diagrams and verbose reply actions are hidden; Copy and Regenerate stay. Every substantive answer ends with two quiet blocks:
  - **Make it stick** - `Quick check`, `Flashcards`, `Diagram`, `Notes`, `Listen`, `More`
  - **What next?** - three generated follow-up questions plus `More questions`; tapping a question sends it as the next chat message.
- **Diagram:** tapping `Diagram` draws a visual explanation **inside that answer row**, between the explanation and the bottom rails. The shell shows a calm pending sketch (`Drawing a diagram for this answer…`), calls `POST /api/diagram_job` with the turn question and reply, polls `GET /api/diagram_job?id=` until ready, sanitizes the SVG with the shared `sanitizeSvg` (scripts and inline handlers stripped) and mounts it as a full-width `figure.zs-diagram-card`. It never jumps to the Diagrams tool page or opens an overlay. If the chat shell already has a hidden diagram for the row, it adopts that SVG inline without starting another job (and waits for an in-progress hidden job instead of duplicating it). Clicking again keeps the same diagram; failures show an inline message with `Try again`.

## Voice and live mic (client-side)

- **Mic icon** (`#zsMicBtn`, composer) and the **hero orb** (`#heroOrbBtn`) use client-side real-time TinyASR: `ZivoTinyASR.startLive(lang, {onUpdate, onProgress, onStatus, onError})` runs in a browser Web Worker, audio is captured through the page AudioContext, resampled to 16 kHz in the browser and pushed into the worker session. Partial committed/tentative words are written into the composer on every `onUpdate`, so the text grows in real time while speaking. Stopping finishes the worker session and leaves the final editable transcript in the composer. Pressing **Send** (or Enter) while dictating finishes the transcript and sends it in one action: the Send button announces `Finish dictation and send`, the capture handler waits for the final live/fallback transcript, then calls the normal composer submit once; the mic/orb reset immediately so the next click starts a fresh spoken turn. Escape cancels a pending send. It never auto-speaks or opens the old dark voice mode and never calls `/api/listening`.
- If `startLive` or the AudioContext is unavailable, the mic falls back to the browser `MediaRecorder` clip + `ZivoTinyASR.transcribeBlob` on-device transcription, still with no speech API call.
- **Speak replies** (`#zsSpeakBtn`, topbar; also exposed as a switch in Settings > Voice) is a separate opt-in output toggle. Off by default. When on, new assistant replies are spoken through `ZivoEta.ttsAsync` (on-device client TTS with server fallback) with a single floating **Stop speaking** pill. Turning it off stops audio and keeps replies silent.

## Listen read-aloud (fast chunks + synced highlight)

- Tapping **Listen** (or auto Speak replies) reads the visible answer in **short sentence/clause chunks** instead of waiting for one full-reply TTS request. `speechChunksFromUnits` splits the rendered display words into a small first chunk (about a sentence, <=120 chars, split at sentence/clause boundaries) and later <=210-char chunks, with markdown removed from the spoken text. The first chunk synthesizes and plays as soon as it is ready; the next chunk is prefetched while the current audio is playing so consecutive sentences stay seamless.
- While speaking, the answer stays in place as rich Markdown (`ZivoRich.renderInto(..., { reveal: true })` wraps word atoms with `.reveal-word`, kept fully visible by the `.zs-reading` CSS) and the current word gets `.zs-read-active` with a soft blue highlight (dark theme variant included). Word timing uses the server `zivo.speech` per-word starts when present (`speechTimingForUnits`, scaled to the actual audio duration); otherwise a character-weighted, punctuation-aware audio-time schedule (`speechFractions`) advances the highlight against `audio.currentTime`, so it stays synced for on-device client TTS too. The active word auto-scrolls into view if it leaves the reading area.
- Clicking the active **Listen** button again or the floating **Stop speaking** pill cancels playback, ignores stale async chunks, removes the reading wrappers/highlight and restores the original rich `.ai-text` DOM. Natural completion does the same and hides the pill. A failed TTS request restores the text, clears the speaking state and shows a quiet retry toast for a manual Listen; nothing is left stuck.

## Quick check and Flashcards (focused views)

Both open in their own focused overlay (`#zsToolOverlay`), never injected into the chat transcript.

- `POST /api/study/quick_check` generates one 4-option MCQ grounded in the reply, with the answer key stored server-side. `POST /api/study/quick_check_answer` grades the selected option, records the attempt against a review item and returns correctness plus explanation.
- `POST /api/study/flashcards` generates 3-4 cards and seeds review items; the overlay flips cards and grades with **Again / Got it** through `POST /api/review/grade`.
- `Listen` reads the answer aloud in fast sentence chunks with synchronized word highlighting and toggles stop/restore; `Diagram` draws the diagram inline in the chat message; `Notes` opens its tool area; `More` opens the Tools area.

## Review room

The sidebar Review button opens a centered focused modal over a dimmed, blurred backdrop (`max-width 860px`, rounded 24px panel) instead of the old full-width page with calibration/forecast clutter. It has:

- A calm title/subtitle header, circular close button with a soft focus ring, a `Review` / `Spoken review` switch row, and a right-aligned due/strong/saved summary.
- A centered card column (`max-width 660px`) with `Item X of Y` progress bar, Quick check/Flashcard pill and topic label, optional "From <topic> / Back to lesson" origin row.
- Light/soft quick-check cards: large readable question, four rounded options with letter circles, immediate green/red feedback and explanation, `I know this`, and compact low-emphasis snooze actions.
- Flashcard flip cards with `Question`/`Answer` states, a `Show answer` pill, and four calm `Again / Hard / Good / Easy` rating buttons.
- Friendly empty, loading, error and completion states with a star/check badge and centered actions. The old calibration forecast card (`.zfl-insights`), learning map tab, kicker and art illustration are hidden here (data and backends stay intact). The `Spoken review` button still opens the voice review overlay.

## Settings

Settings is now a calm single-column card workspace (`max-width 1080px`) with a sticky grouped section nav on the left (`Experience`, `Voice & AI`, `Workspace`, `Privacy & data`) that jumps to any card; on narrow screens the nav becomes a horizontal scrolling pill row and cards stay one column.

- Header art and uppercase kicker are hidden; the title/subtitle are compact and keyboard shortcuts stay as a quiet pill.
- Cards have consistent 18px radius, light borders and quiet `--surface` tokens; all existing controls remain: theme choices, language card (2-column field grid with Save), reading comfort, voice, thinking depth, language model options, account, quick actions, privacy, How I learn + goal spaces, Your data & backups, About you & memory, Automations.
- Language fields are reordered into a tidy 2x2 grid (interface / target language, practice level / voice language) with the Save row and timezone full-width.
- The Voice card now shows a modern **Speak replies** switch synced with the topbar toggle, a **Live dictation** row explaining on-device streaming and an `On-device` badge, followed by the voice picker and speaking speed controls. Legacy "Go to orb" / hands-free rows stay hidden.
- Buttons, selects, inputs, chips, file inputs and the data-card grid use the same calm monochrome token set across light and dark.

## Endless next questions

`POST /api/study/next_questions` returns three short next questions grounded in the reply and question, mixing deeper, applied and connected angles. It always returns questions: Pi (via the isolated `study_helper` runner) is used when available, with a deterministic fallback. Questions already asked or previously suggested for the session are excluded; returned questions are persisted on the assistant message (`chat_sessions.metadata` key `study_next_<message_id>`) and hydrated as `next_questions` by `GET /api/sessions/<id>`. `More questions` asks again with the current set excluded.

## Tools area

The existing Tools gallery remains the single place for every capability: Notes studio, Diagrams studio, Audiobooks, Number memory, Practice hub, Library, Sources, Plan, Vocabulary, Jobs, Writing coach, Speaking lab, Progress, Profile, Account, Settings, Help, Shortcuts, File share, and an added Quick access section for **Saved excerpts**, **Files & uploads**, **Check the AI**, **Signed proofs** and the **Dictation speed log**. Tool pages keep their own UI; they are not embedded in chat. The AI verification/proof backend is untouched and remains available through the Proofs API/MCP.

## First paint and loading

The legacy app paints its inline base styles and markup first, so the simple shell is bootstrapped from `<head>`:

- `/features/simple_study.css` is a static render-blocking stylesheet placed after every inline `<style>` block in `web/index.html`, so the very first paint already has the calm shell, orb, illustrated cards and hidden legacy chrome instead of the old design.
- `/features/simple_study.js` is a static deferred script in `<head>` and is removed from the ordered async feature-module queue in `loader.js`, so it no longer waits behind 20+ feature scripts. The loader re-appends the static stylesheet link at the end of the cascade once feature styles arrive, keeping the simple shell overrides last.
- `web/index.html` sets `<body data-zs-simple="1">` statically and `simple_study.js` uses `data-zs-built` to guard init, so sibling features that execute earlier or later (notably `agi_verify.js`) see the simple shell immediately and never mount the retired Daily loop or move Review into it.

## Prompt

The static tutor prompt in `tutor_app.py` is intentionally short: warm, patient study assistant; answer the question first; explain in plain natural language one idea at a time with an example or analogy; re-explain differently when confused; be honest and ground claims in documents; plain text is the default and quizzes/flashcards/lessons/diagrams are only added when the learner asks; non-explicit workspace tool use is limited to explicit requests and at most 8 actions per turn. Detailed block/lesson protocol strings remain in their modules for backward-compatible parsing but are no longer appended to the active tutor system prompt.

## Verification

- `qa_simple_study.js` - 27-check browser QA rewritten for the simplified shell: first-run welcome, always-visible mic composer with saved history visible in the main chat sidebar, Tools and Settings tiers, answer rail and Listen toggle, Quick check and Flashcards overlays, mobile layout and bottom nav, guest strip, Progress/Today/Vocabulary/Help first screens, Review overlay routing, real Spanish UI switching and the trimmed landing page, with zero runtime errors (screenshots in `/tmp/zivo_simplified_shell_qa`).
- `qa_stream_send.js` - 13-check browser QA for live streaming Markdown (including unclosed `**bold` during partial events, multiple bold spans, final rich handoff), Send/Enter while dictating, orb+Send, a repeat spoken turn after sending, real submitFromInput integration and zero runtime errors.
- `qa_inline_diagram.js` - 12-check browser QA for tapping Diagram: pending sketch inline, single `POST /api/diagram_job` with the turn question/reply, sanitized SVG in a visible `.zs-diagram-card` below the answer and above the rail, stays on the tutor page, no duplicate job on repeat click, inline failure + Try again recovery, and adoption of existing hidden diagrams / in-progress hidden jobs without a duplicate job.
- `qa_listen_highlight.js` - 15-check browser QA for Listen: short first sentence chunk, next-chunk prefetch during playback, exact `zivo.speech` timing sync, weighted audio-time fallback without timing, bold Markdown staying visible, Listen toggle/Stop pill restore with stale-chunk guard, TTS failure cleanup, auto Speak replies chunking/highlighting on plain text, and zero runtime errors.
- `test_simple_study_surface.py` - static contract tests for first-paint loader order, shell/orb/mic/review/settings hooks, streaming rich render/voice-send hooks, inline diagram hooks, Listen chunk/highlight hooks/CSS selectors and minimal prompt.
- `test_study_chat.py` - backend unit tests for next questions, quick checks, flashcards, fallback/Pi paths and review seeding.
