# Learning Chat - end-to-end wiring (2026-12-26)

Zivo's chat is now a learning-only tutor surface: every substantive reply can carry a structured `[[LESSON]]` contract, interactive diagrams and inline learning cards, and the server keeps a persistent per-chat learning state plus per-learner learning preferences. This document maps every idea from the 10-scout brainstorm (`docs/chat_learning_brainstorm_2026-12-26.md`) to its implementation.

- **Server engine:** `chat_learning.py` (state, lesson validation, prompt context, graders, spine, spec, course, class, Monday, postcard, shadow, exam metrics).
- **Action routes:** `feature_learning_chat.py` (GET routes + 20 core `POST /api/learning/action` actions for the daily loop + Tutor Protocol lesson endpoints; 52 experimental actions are opt-in via `ZIVO_EXTENDED_LEARNING_ACTIONS=1`).
- **Pi coach:** `harness/prompts/learning_coach_system.md` + `tutor_harness.run_learning_coach` (isolated, tool-free; every server action falls back deterministically when Pi is unavailable).
- **Core client:** `web/features/learning_chat.js` + `learning_chat.css` (exposes `window.ZivoLearning`).
- **Visuals:** `web/features/learning_visuals.js` + `learning_visuals.css`.
- **Voice:** `web/features/learning_voice.js` + `learning_voice.css` (exposes `window.ZivoVoice`).
- **Accessibility:** `web/features/learning_access.js` + `learning_access.css` (exposes `window.ZivoLearningAccess`).
- **Practice extras:** `web/features/learning_practice.js` + `learning_practice.css` (One-Step Board, Fading Ladder, Rung Ladder, autopilot reset).
- **Loader:** `web/features/loader.js` loads all six modules and stylesheets; `web/index.html` passes `lesson` and `learning` on live replies and the core module hydrates history rows from state.
- **Chat pipeline:** `tutor_app.py` appends `chat_learning.build_turn_context` every turn, parses `[[LESSON]]` through `learning_blocks.py`, applies `chat_learning.apply_turn` after save, stores `learning_chat` in `chat_sessions.metadata`, and returns `lesson` + `learning` on `/api/chat`.
- **MCP / Tutor Protocol:** `POST/GET /api/learning/lesson` plus the `zivo_learning_lesson` MCP tool in `zivo_mcp.py`.

## Data model (no schema changes)

- Per chat: `chat_sessions.metadata['learning_chat']` holds `mode`, `lessons` keyed by assistant message id, `three_things`, `parked`, `energy`, `hints`, `exit_ticket`, `block`, `rough_patch`, `recall`, `context_used`, `margins`, `teachbacks`, `mnemonics`, `rung`, `stats` and related fields. `chat_learning.save_state` creates an empty `chat_sessions` row when a learner sets a mode or preference before the first message (`list_sessions` only lists sessions with messages).
- Per learner: `learner_profile.prefs['learning']` holds toggles and ledgers: `straight_talk`, `focus_lane`, `thread_torch`, `fair_check`, `switch_path`, `kids_mode`, `call_mode`, `whisper_mode`, `heard_confirm`, `think_aloud`, `code_switch_lang`, `two_lane_lang`, `autopilot`, `spec`, `monday`, `misconceptions`, `proofs`, `phrases`, `courses`, `classes`, `swap_invites`, `topic_watch`, `tricky_words`, `postcards`, `tts_lang`.

## LESSON block

Optional `[[LESSON]]{...}[[/LESSON]]` JSON at the end of a tutor reply, validated by `chat_learning.normalize_lesson_block` (bounded strings, unknown keys dropped, dashes stripped, 9000 char cap). Keys: `objective`, `hints[4]`, `cloze`, `pretest`, `predict`, `teach_back`, `defend`, `viva`, `flaw`, `mark`, `misconception`, `transfer`, `remember`, `prereq`, `detour`, `board`, `fading`, `phrase`, `why`, `hotspots`, `visual` (scrub/whatif/mnemonic/plate/lab/figure/marks/board plus steps/predict/whatif/mnemonic/plate/lab/figure/marks payloads), and `math_steps`. Malformed or oversized blocks never leak into visible text or speech; the streaming preview hides partial markers. `learning_blocks.block_instructions()` appends the Lesson Contract and block schema; `tutor_app.SYSTEM` therefore carries it into the static Pi prompt.

## Feature matrix (every brainstormed item)

### Images and visuals (priority)

| Feature | Client | Server / data |
|---|---|---|
| Tap-a-Part Diagrams | `learning_visuals.js`: hotspots from SVG text labels, highlight ring, popover, Explain, keyboard focus; title labels included | `hotspot_explain` (Pi coach + deterministic fallback), `lesson.hotspots` |
| Hide-label / Label-the-Diagram quiz | Visuals hotspot quiz mode; core menu launcher dispatches `zl-label-diagram-open` | `label_quiz_result` |
| Scrub-the-Mechanism | Visuals `.zl-scrub` panel, prediction gate, play/pause/back/next, label highlights; sequential TTS narration | `visual_answer` (kind scrub/predict), `lesson.visual.steps/predict` |
| What-If Diagrams | Visuals `.zl-whatif` prediction lock + live range slider + SVG trend | `visual_answer`, `lesson.visual.whatif` |
| Voice-Synced Visual Narration | Visuals wraps `playAnswer`/audio clock and lights matching SVG labels; "Walk me through it" sequential TTS | `lesson.visual.steps/hotspots` |
| Snap and Mark | Visuals `.zl-marks` callout cards on photo replies; core Study tools "Snap to teach" uploader | `lesson.visual.marks`, `capture_action` |
| Field-Guide Plates | Visuals `.zl-plate` pinned plate with mascot, hide-labels self test | `lesson.visual.plate` |
| Mnemonic Scene Maker | Visuals `.zl-mnemonic` scene + recall mode + save | `mnemonic_save`, `mnemonic_check`; voice adds jingle playback and sing-back |
| Explain This Figure | Visuals figure layers (what you see / how to read / what it means / trap), region chips, "Figure lens" button on uploaded images | `lesson.visual.figure`, `hotspot_explain` |
| Dial-a-Diagram | Visuals "Another way: Graph / Storyboard / Table / Flowchart" chips + why-this-view | `ZL.ask` prompts, `lesson.why` |
| Whiteboard Co-Solve | Core launcher + visuals modal canvas (pen/eraser/undo/grid); saves PNG to uploader and asks Zivo | `zl-whiteboard-open` event, `visual_answer` |
| Build-to-Learn Mini Labs | Visuals `.zl-lab` for slider, order, lever, ramp, circuit; prediction gate; follow-up question | `visual_answer` (kind lab) |

### Core tutoring loop

| Feature | Implementation |
|---|---|
| Lesson Contract | `chat_learning.lesson_contract_policy` + `lesson_instructions`; lesson card objective; "I'm stuck, show me" (`stuck` logs skipped retrieval); mode contract strip |
| Mode pill + strip | Composer plus menu learning-mode submenu (hidden pill hook) and strip; `set_mode` validates 9 modes (explain, lesson, coach, quiz, homework, socratic, feynman, exam, spec) |
| Composer plus menu | ChatGPT-style flat sheet from the + button: Add photos & files (file picker), Tools (study tools + extras submenu), learning-mode submenu, Check code and All tools gallery; legacy Tools, mode and Check code buttons stay mounted hidden for API/test hooks |
| Hint Ladder | Core `.zl-hint-box`, one rung at a time, `hint_next` / `hint_reset`, "Solved with N hints" |
| One-Step Board | `learning_practice.js`: pinned problem, one open step, `step_check`, accepted steps lock, hints, twin problem |
| Fading Ladder (I do / we do / you do) | `learning_practice.js`: tracked phases, last-step check via `fading_check`, model reveal, solo handoff |
| Fading from lesson block | `lesson.fading` normalized with example / last_step / solo |
| Because-Cloze | Core inline `.zl-cloze` input -> `cloze_check`, feedback |
| Wait-Time Gate | Voice module think-aloud mode: listening ring, 10 second silence hold, Hint / Ready, no auto-reprompt; server context in socratic mode |
| Teach-Back Role Flip | Core Teach-back modal (`teachback`), deterministic coverage + Pi scorecard, gap question, patch retry, proof award |
| Feynman Mirror | Same modal with four-row rubric (accurate, simple, example, jargon-free) |
| Defend It | Inline `.zl-defend-card` + modal; `lesson.defend`, `teachback` kind defend |
| Viva Room | `viva_start` / `viva_answer` multi-turn skeptical examiner with three-axis verdict |
| Flaw Finder | Inline `.zl-flaw-card` clickable lines + explanation -> `teachback` kind flaw |
| Living Mark Scheme | Inline `.zl-mark-card` draft + criteria, `teachback` kind mark, margin notes and partial marks |
| Photo Proof / Snap-to-Teach | Core Study tools camera uploader -> coach prompt -> lesson card workflow |
| Rung Ladder | `learning_practice.js` modal: `rung_start` / `rung_answer`, level/streak bar, options or short answers, micro re-teach |
| Misconception Microscope | Inline `.zl-misconception-card` two-lane rule vs model + probe -> `microscope_answer` |
| Misconception Ledger | `chat_learning` prefs ledger upserted by `apply_turn`; core strip/state shows recurring misconceptions; `recurring_misconception` in turn result |
| Cold-Open Pretest / Predict-First | Inline `.zl-guess` card (pretest and predict) with locked options -> `pretest_guess` -> side-by-side guess and outcome |
| I'm Lost Triage / Breakpoint Finder | Core `lost_triage` popover beats + All / Not sure which -> repair chat turn |
| Still Fuzzy? Re-Encode | Core More menu Story / Picture / Counterexample / Real world -> targeted chat turn |
| Prerequisite Gate / Bridge Check | Inline `.zl-prereq` "Before we start" card, checks, mini-lesson, retry; `lesson.prereq` |

### Memory and personalization

| Feature | Implementation |
|---|---|
| Knowledge Spine / Mindscape | `chat_learning.spine_data` from path items, archive, mastery, proofs, misconceptions, phrases; core map modal + strip chip; node click asks to resume |
| Remember-this-from-Tuesday? | Server builds due recall from review queue and context; core inline `.zl-remember-card` -> `recall_answer` / `recall_snooze` |
| Style Autopilot | `record_quiz_outcome` updates autopilot stats from `/api/quiz_answer`; `derive_suggestions` picks style; context + strip chip; reset action |
| In Your Words | `lesson.phrase` stored in prefs phrases by `apply_turn`; injected in turn context; shown in map panel |
| Code-Switch Explainer | Pref `code_switch_lang`, settings modal + server context instruction |
| Exam Radar / Spec Mode | Pref `spec`, core spec chip + editor, `spec_set`, `spec_grade` predicted band/gap/breakdown, context framing |
| Session Compass / Three Things / Exit Ticket | Core session card, `three_things`, `three_thing_toggle`, `exit_get` / `exit_save`, Wrap up button |
| Next-Step Scout | `derive_suggestions.next_steps` in state, path follow-up items, strip/map suggestions |
| Memory Provenance ("Why this?") | `build_turn_context` returns `context_used`; `apply_turn` stores per message; core `why_this` popover |

### Voice and audio

| Feature | Implementation |
|---|---|
| Echo Arm / Shadow Coach | Voice modal: record via SpeechRecognition or MediaRecorder -> server `transcribe` (DeepInfra cloud ASR) or typed fallback, `shadow` word accuracy strip, syllable/mouth drill, replay via TTS |
| Wait For It: Think-Aloud | Voice module ring/silence hold + server socratic context; pref `think_aloud` |
| Barge-In Coach | Voice module strip wrapper listens for wait/slower/back/example/stop while speaking, ignores backchannels; Pause/shortcuts |
| Steerable Speech strip | Wraps `playAnswer`: Slower, Back one idea, Example, Pause using `audioEl` + `/api/tts` |
| Walk and Recall | Voice modal using `walk_queue` due flashcards, TTS question, 3 second think ring, reveal, grade -> `/api/review/grade` |
| Two-Host Recap | `recap` two-host script; voice modal plays Coach (Mia) and Student (Milo) alternating, transcript, end question |
| Point-and-Speak | Visuals walkthrough highlight + TTS narration (`.zl-voice-walk-btn` avoids duplicate buttons) |
| Say-It Exam | Voice modal timed speaking mock, SpeechRecognition/typed, `say_exam` metrics: wpm, fillers, long pauses, clarity, hesitation spans, model answer |
| Half-Baked Questions | Voice "Jot a Thought" modal recorder (SpeechRecognition or MediaRecorder -> `transcribe`) -> `jot_clean` question card -> Ask + replay memo |
| Hum-Built Mnemonics | Voice module enhances mnemonic cards: Hear jingle (TTS line highlight), Sing it back (SpeechRecognition or `transcribe`) -> `mnemonic_check` |
| Whisper Class | Pref `whisper_mode` + body class, moon toggle, lower volume, dimmed quiet UI; server context |

### Inputs and multimodal study material

| Feature | Implementation |
|---|---|
| Snap-to-Teach | Core Study tools uploader (camera capture) + prompt; image OCR joins existing upload path; chat lesson cards |
| Figure Lens / Explain This Figure | Core Study tools + visuals figure layers and Figure lens buttons on attachments |
| Syllabus-to-Study-Set | Core Study tools uploader + prompt; tutor PATH block creates the active roadmap |
| Page-to-Lesson Scan | Core Study tools uploader + prompt; tutor emits lesson/study cards for detected page blocks |
| Ink-to-Outline | Core Study tools whiteboard event + prompt |
| Label-the-Diagram Quiz | Visuals hotspot quiz / core launcher; `label_quiz_result` |
| Past Paper to Mock Exam | Core Study tools uploader + prompt to workspace `manage_practice` tools |
| Lecture Highlight Reel | Core Study tools prompt (YouTube/lecture source flows through existing research tools) |
| Margin Layer | Core "Margin note" action, `margin_add` / `margin_delete` / `margin_list`, inline highlight matches |
| Topic Watch | Core modal `topic_watch_add` / `topic_watch_brief` / `topic_watch_delete` with feed fetch + coach fallback brief |

### Motivation, habits and emotion

| Feature | Implementation |
|---|---|
| Three Things | Core session checklist, `three_things` auto/manual, toggles; lesson objective overlap marks done |
| Parked Questions | Core Park it + opener card + tray, `park_add` / `park_action` |
| Rough Patch | `detect_rough_patch` on user text; `apply_turn` sets support state + reframe; core card with breather/hint/easier -> `rough_choice` |
| Look How Far | Core Lookback modal -> `lookback_data` Then/Now comparison |
| Proofs, Not Points | Prefs proofs/passport awarded by teachback, transfer, visual answers, proof_award, proof_list; core Proofs modal |
| Teach-Back Postcard | Core postcard generation/link (`postcard`, self-contained `#zl-postcard=` viewer) |
| One Block | Core One Block modal `block_get`, step card + `block_step` tracking through start/next actions |
| Two-Tap Check-In | Core composer energy chips -> `checkin`; server context adjusts pacing |
| Question Swap | Core modal create/answer -> `swap_create` / `swap_grade`; self-contained `#zl-swap=` payload link with two questions |

### Category structures and allocation

| Feature | Implementation |
|---|---|
| Mindscape | See Knowledge Spine |
| Course Forge | Core modal `course_forge` create/list/resume; micro-course lessons from path; lesson click asks prompt |
| Spec Mode | See Exam Radar |
| Ink Chat | Whiteboard co-solve canvas + PNG upload |
| Teach-Back Passport | Prefs proofs/passport + core Proofs and passport modal |
| Monday Call | Core scheduling UI (`monday_schedule`, `monday_status`), call card, sequential TTS questions, `monday_start` / `monday_answer` |
| Class Mode | Core modal create class, assign, record mastery, results grid, parent digest, delete (`class_create` / `class_assign` / `class_record` / `class_results` / `class_digest` / `class_delete`) |
| Tutor Protocol | `GET/POST /api/learning/lesson` + MCP tool `zivo_learning_lesson` in `zivo_mcp.py` |

### Interleaving and transfer

| Feature | Implementation |
|---|---|
| Interleaved Detour | Inline `.zl-detour` card with Answer / Defer (Defer parks); `lesson.detour` |
| Transfer Bridge | Inline `.zl-transfer-card` attempt then reveal, proof award; also used for twin problem in one-step board |

### Accessibility and inclusion

| Feature | Implementation |
|---|---|
| Focus Lane | Access module micro-task card (done/back/next, time label, stuck/park/break 60s, parked tray); pref + body class |
| Straight Talk | Access per-reply "Say it straight" via `rewrite` straight_talk + Show original; pref drives server instruction |
| Two-Lane Answers | Access per-reply "English + Hindi" via `rewrite` two_lane, aligned lanes, glossary terms; pref |
| Sound It Out | Access word selection popover with syllable split, play word/context, save tricky words (`tricky_add`, `tricky_list`, `tricky_clear`), tricky tray |
| Thread Torch | Access screen-reader toolbar (Next reply / Replay / Latest quiz / Follow-ups / Read as plain text), live region, focus outline, shortcuts |
| Heard That Right? | Access wraps `doChat` for voice turns: editable "Here's what I heard" confirm card (`heard_confirm` pref), state strip Listening/Thinking/Speaking/Your turn |
| Math Out Loud | Access math tools: speak equation (TeX to words), step explore, simple Nemeth copy, aria labels |
| Fair Check | Access quiz wrap: Show what I know panel, read question/choices, replay options, narrow to two choices, voice answer, retry, untimed |
| Switch Path | Access scanning highlight bar cycling controls, Space/Enter select, Back/Next, pref + body class |
| Open Door | Access Kids' Garden (PIN-locked exit, simplified UI, hides uploads) and Call Mode (giant Start/End, slow/repeat, large-print recap); prefs + server context |

## API surface

`GET /api/learning/state?session_id=`, `GET /api/learning/prefs`, `GET /api/learning/spine?session_id=`, `GET /api/learning/proofs`, `GET/POST /api/learning/lesson` (Tutor Protocol), and `POST /api/learning/action` with 20 core daily-loop actions: `set_mode`, `stuck`, `three_things`, `three_thing_toggle`, `checkin`, `exit_save`, `hint_next`, `hint_reset`, `cloze_check`, `pretest_guess`, `teachback`, `viva_start`, `viva_answer`, `step_check`, `lost_triage`, `microscope_answer`, `recall_answer`, `proof_list`, `why_this`, `verify_set`. Experimental studio/classroom/planner actions are disabled by default (HTTP 403) and available only with `ZIVO_EXTENDED_LEARNING_ACTIONS=1`.

## Daily-loop simplification

- **One default action surface:** the 20 core actions above cover Learn, Check the AI, Defend out loud, and Review. Extended quiz, planner, classroom, postcard, swap, visual-bank, and capture handlers are opt-in tooling rather than the default product surface.
- **One job runtime:** production work runs on the ETA workers (IO/CPU/scheduler). `job_service` submits native ETA executions/DAGs and exposes the public job status/cancel API; there is no local in-process job worker or legacy tenant `jobs` table.
- **One voice seam:** ASR/TTS capabilities and adapters flow through `speech_adapters.DEFAULT_SPEECH_ROUTER` over `cloud_speech`, with a single cache key that includes model and instruct style.
- **Simple study chat UI:** the sidebar keeps only New chat, a compact Review row (single `#reviewOpenBtn` with due badge), Tools and Settings. The hero orb is back with the old illustrated suggestion cards, the sidebar rows carry the old artwork thumbnails, the composer mic streams client-side live TinyASR text into the input (Send/Enter while dictating finishes and sends once), streaming replies render Markdown/Math live with bold as it arrives, tapping **Diagram** draws a sanitized diagram inline in that chat row (pending sketch, Try again on failure), **Listen** plays the answer in fast prefetched sentence chunks with the spoken word highlighted in sync, the topbar Speak replies switch is opt-in, Review is a centered focused modal and Settings has a sticky section nav with a synced Speak replies switch (`web/features/simple_study.js/.css`). Chat replies use a clean explanation plus bottom **Make it stick** and **What next?** rails; learning tools stay in the Tools gallery. Legacy lesson/practice/follow-up surfaces stay hidden and the active prompt defaults to plain text.
- **Server-derived correctness:** `visual_answer` ignores client-supplied `correct` and derives correctness from the stored server lesson; verified proof minting is server-only.

Every LLM-backed action calls the isolated learning coach with a strict JSON prompt and merges a deterministic local fallback; a missing Pi key or Pi error never breaks an action.

## Verification

```bash
.venv/bin/python -m unittest test_chat_learning test_learning_chat_features test_learning_chat_pipeline test_lesson_block test_learning_blocks
node --check web/features/learning_chat.js   # plus visuals, voice, access, practice
node qa_learning_chat.js                      # 22/22 headless Chrome checks on test server + CDP
```

`qa_learning_chat.js` mocks only `POST /api/chat` (no live LLM needed) and hits the real `/api/learning/*` routes on the test database. It covers: boot and zero console errors, mode change persistence, full Lesson Card with all inline cards, real hint ladder rungs, because-cloze grade, pretest reveal, interactive diagram enhancement, Tap-a-Part popover + hotspot Explain, scrub prediction gate and step advance, Why this? provenance, What-If slider, accessibility pref body classes, Three Things, Mindscape map, teach-back modal, voice/visual/access module APIs, reopening a saved chat to hydrate its Lesson Card from persisted session state, One-Step Board, Fading Ladder, Rung Ladder, and 390 px dark layout fit. Setup: start `PORT=8799 ZIVO_DATABASE_URL=postgresql:///zivo_tutor_test .venv/bin/python tutor_app.py` and headless Chrome on CDP port 9223, or set `ZIVO_URL` and `CDP_URL`.
