# Zivo speed roadmap - making learning much faster (2026-12-24)

_Four read-only scouts reviewed the current working tree across four lenses: per-turn latency, learning science, material-to-mastery workflow, and interaction friction. Every claim below is grounded in the code with file and line evidence; nothing was changed for this analysis. The uncommitted SSE answer-streaming work in tutor_app.py, tutor_harness.py and web/index.html is treated as in progress._

## At a glance

"Super fast" breaks into four separate clocks:

| Clock | What it measures | Biggest lever today |
|---|---|---|
| **Time to first word** | Submit to first visible or audible token | Finish SSE streaming through the rich UI, start TTS at the first sentence, cut reasoning time |
| **Time to mastery** | First exposure to durable mastery of a topic | Placement diagnostic to skip what the learner already knows, misconception repair, exam-date-aware scheduling |
| **Time from material to practice** | Upload or topic to the first graded practice item | One-click "Study this source" fan-out and studio-to-review handoffs |
| **Interaction overhead** | Clicks and waiting between learning actions | Keyboard-first answering with auto-advance, queue the next turn, zero-wait review |

## 1. Make the loop feel instant (latency and streaming)

1. **Finish the streaming reply as a first-class UI (in progress).** The uncommitted diff streams plain text into `createStreamingAnswer` (`web/index.html:11304-11332`) and swaps to rich rendering only on `done` (`10674-10680`). Render markdown/math while streaming, show reply actions early, and reserve the diagram and study-block slots so the layout does not jump. Kill the 150 ms `/api/progress` poll while SSE is active (`web/index.html:11025-11044`; `_sse_answer_progress` ignores thinking events, `tutor_app.py:2371`) and emit SSE phases instead of one giant `done` JSON with base64 WAV (`tutor_app.py:8320-8352`). Saves 50-300 ms plus layout jank.
2. **Sentence-pipelined TTS over SSE (voice).** Spoken turns currently synthesize the whole reply serially after persistence (`tutor_app.py:8298`, `synthesize_streamed_reply` single-shot at `945-953`) and only play when `done` arrives. Split complete sentences from answer deltas (`tts_cache.split_sentences`), synthesize sentence 1 immediately and sentence 2+ in parallel over the pooled `requests.Session` (`cloud_speech.py:142-159`), emit `audio` SSE events, and queue playback in the browser. Existing but unused pieces: `speak:'sentences'` / `speech_segments` (`tutor_app.py:8255-8285`), `/api/tts?seg=` (`3191-3258`), `tts_cache.key_flight` (`tts_cache.py:35`). First audio starts at the first sentence instead of the end of the turn. Effort M.
3. **Fast reasoning tier.** `choose_reasoning_effort` only emits `low/high/max` (`tutor_app.py:199, 249-282`): ordinary factual questions get `high`, and code/math/long/attachment turns get `max`. Pi supports lower levels (`tutor_harness.py:171`). Add `minimal`/`fast` for short factual "what is/define" turns and quiz reactions, keep auto escalation and manual override for hard prompts. Saves 1-8 s on many turns. Effort S.
4. **Parallelize post-Pi work and open SSE earlier.** `api_chat` opens SSE only after roughly ten sequential DB/context reads (`tutor_app.py:7422-7945`) and only starts TTS after citations, review hydration, pregen, diagram submit, visual guard and session-meta writes (`8018-8255`). Begin SSE/progress at the top, emit preparing/transcribing phases, and run save/review/pregen/diagram/memory concurrently. Effort M.
5. **Pre-warm Pi and keep warm on attachment turns.** Warm pool only reuses a process after a completed turn (`tutor_harness.py:1388-1432`); every new/reopened chat cold-spawns Node, and any attachment turn takes the cold path and evicts the warm worker (`216-224`, `tutor_app.py:792-796`). Pre-warm on session start or first composer focus, and do not evict on attachments. Saves 0.5-2.5 s on first and post-attachment turns. Effort S/M.
6. **Voice stop should not wait twice.** Stop awaits the chunk flush plus `/api/listening/end` (`web/index.html:13073-13257`, `tutor_app.py:7183`) before `doChat`, and the blob fallback pays synchronous Whisper inside `/api/chat` (`tutor_app.py:7648`). Start the chat immediately from the last committed live transcript, reconcile with the final ASR in parallel, and begin SSE before ASR in the fallback. Saves 0.5-2 s per spoken turn. Effort S/M.
7. **Caption before blocks.** The visual-first prompt (`tutor_app.py:331-348`) lets replies start with a large `DIAGRAM`/`STUDY` block, which `_visible_stream_text` strips (`1907-1929`), so nothing visible or audible happens until the block finishes. Ask Pi to emit 1-2 spoken sentences first, then the blocks; make visible-text extraction incremental. Effort S.
8. **Reuse the Pi session on edit and regenerate.** Both call `delete_pi_session` (`tutor_app.py:7763-7766`), evicting the warm worker, then rebuild and re-inject all prior history and cold-spawn (`7770`). Snapshot/truncate the Pi session instead, with a fallback to full rebuild. Saves 1-5 s. Effort M.
9. **Faster diagrams.** Diagram jobs run isolated Pi at `max` thinking (`diagram_harness.py:48`), headless-Chrome check up to 35 s (`75-95`), up to 2 sequential repair rounds (`33`, `614-665`), serialized on one global lock (`53-55`). Lower default thinking, allow per-tenant concurrency, shorten checker timeouts, and show a rough first SVG immediately. Effort M.
10. **Expanded cache and single-flight.** `answer_cache` is only consulted and stored when there are attachments (`tutor_app.py:7857`, `8210`), so repeated unattached questions never hit. Cache self-contained no-tool/no-source answers keyed by normalized question plus effort and persona/context hash, coalesce identical concurrent questions, and cache TTS sentence segments. Exclude follow-ups, pending notes, memory edits and tool answers. Saves entire LLM turns on repeats. Effort S/M.
11. **Proactive compaction.** `reserveTokens: 250000` / `keepRecentTokens: 40000` (`harness/agent/settings.json`, `tutor_harness.py:698-728`) lets long chats carry huge contexts and then pays a synchronous compaction call inside a turn, or a full retry on overflow (`tutor_app.py:994-1045`). Compact between turns or on idle and estimate tokens pre-flight. Effort M.

## 2. Make mastery arrive sooner (learning science)

1. **Placement "skip what you know" diagnostic.** Nothing in Zivo currently records known vs unknown topics: profile fields are only name/location/profession/about/prefs (`history_db.py:164-174, 258`) and every review item starts due immediately (`history_db.py:201`). Before a topic or source, run a short adaptive concept check (5-10 items), mark confidently-correct items known with a long interval or exclude them, and teach/review only what is unknown; spot-check later instead of permanent skip. Hooks: `review_items`/`review_scheduler.schedule|easy` (`review_scheduler.py:52-99`), `ledger_db.attempt` (`ledger_db.py:762-870`), `question_bank` (`history_db.py:330-345`), `curriculum` topics (`curriculum.py:428-510`), `goal_spaces` (`history_db.py:260-267`). Effort M.
2. **Misconception ledger and automatic repair loop.** Wrong picks, confidence, hints used and per-option `wrong_counts` are already stored (`history_db.py:215-225, 647-649`, `ledger_db.py:671-688, 807-816`), and sure-but-wrong calibration exists (`ledger_db.py:896-996`), but diagnosis is ephemeral and sure-but-wrong only shows a note (`web/features/ledger.js:452-455`). Persist a bounded misconception label per wrong option or typed error, aggregate recurring wrong picks by topic, and auto-route leeches and sure-but-wrong items to re-teach plus a fresh transfer item, recording whether repair worked. Reuse the hint ladder and remediation prompt (`remediation.py:102-189, 280-318`, `tutor_app.py:3580-3648`). Effort S/M.
3. **Exam-date-aware compressed scheduling.** `goal_spaces.target_date` is stored (`history_db.py:260-267, 4602-4627`) but only reaches prompts (`learner_style.py:423-457`); the scheduler is date-blind (`review_scheduler.py:52-198`) and the planner only sees LMS deadlines (`tutor_app.py:1058-1099`, `study_kit.py:696-709`). Compute days to exam, front-load and compress intervals before the date, rank topics by weakness times exam weight, add an opt-in final pass, and restore normal intervals afterward. Effort M.
4. **General explain-back grading with gap seeding.** Say-it-back exists but only over an existing review item (`ledger_db.py:1297-1455`, `oral_recall.py:107-284`); teach-back is only a persona note (`learner_style.py:49-52`). After a reply or study block, offer "explain it back", grade against a rubric (keyword plus optional Pi), show missed points, and seed targeted review items from the gaps. Effort M.
5. **Difficulty-targeted selection.** Item stats and stored difficulty/cognitive level exist (`history_db.py:652-655, 6394-6415`, `ledger_db.py:671-688`, `mcq_studio.py:546-592`) but review order is fixed (`history_db.py:3288`, `ledger_db.py:1059-1060`) and exams pick by least-recent exposure (`history_db.py:6808-6852`). Aim queues at a roughly 75-85% success band: step up on streaks, down on misses, with priors for sparse items. Effort M.
6. **One-click weakness-to-practice routing.** Today the weak-topic action is only an `ask` prompt (`habits.py:110-119`) and plan practice blocks are generic (`study_kit.py:776-788`). From Mastery, Progress or exam results, build a targeted graded set (missed items, fresh variants, leeches), seed it and open practice. Reuse `exam_misses` seeding (`ledger_db.py:1142-1290`) and the MCQ generation pipeline (`mcq_studio.py:215-310`). Effort S/M.
7. **Mastery sprint and "I know this" fast-forward.** A compact session over wobbly/leech items (`ledger_db.py:1002-1079`) with a spot-checked "known" skip and an immediate finish state. Cuts low-value items from reviews without timers or pressure. Effort S.
8. **Mastery-weighted coverage and time-to-mastery metric.** Coverage counts any evidence row as covered (`curriculum.py:395-488`); count mastered/familiar/learning/new per canonical topic instead. `elapsed_ms` is stored (`history_db.py:223, 3441`) but never aggregated (`history_db.py:10180`); compute per-topic minutes and attempts to mastery to rank the next target. Effort S/M.

## 3. Collapse material to practice (workflow)

1. **One-click "Study this source" fan-out.** Source cards only offer Ask/Preview/Pin/Rename/Delete (`web/index.html:17223-17234`), uploads end after extraction (`tutor_app.py:7280-7331`), and studio handlers are five isolated kinds with no chain (`studio_jobs.py:23-29`). Add one durable job from a source, upload or transcript that produces notes, a flashcard deck and a quiz, seeds review items, and opens the first practice item. Reuse existing handlers and jobs (`job_service.py` over native ETA executions); dedupe and bound cost. Effort M-L.
2. **Route Notes Studio and Diagrams into Review/Practice.** Study cards and the Try quiz mode are local-only (`web/notes.js:1247-1260, 1334-1398`); "Ask Zivo"/"Quiz me" detour through a text document and a chat turn (`web/notes.js:1696-1723`, `web/diagrams.js:936-938`). Add "Send to Review", grade card/quiz attempts into the ledger, and make diagram quizzes seed review items directly. Effort S-M.
3. **Exam-date and source-aware study plan.** Plan generation accepts only minutes/days/start (`web/index.html:20771-20785`, `tutor_app.py:4048-4070`), ignores goal targets and sources (`study_kit.py:696`), and plan rows have no artifact link (`history_db.py:7080`). Add "Plan for this source by [date]" using goal-space `target_date` and link blocks to real activities. Effort M.
4. **Auto-prepare the first study kit after upload or transcription, plus a Study Jobs tray.** Job status APIs exist (`feature_jobs.py:6-8`), but polling lives only inside Notes and MCQ modules (`web/notes.js:324-380`, `web/features/mcq_studio.js:246-281`). Enqueue one opt-out low-priority kit on successful extraction and surface running/ready jobs across Today and the workspace. Effort M.
5. **Pre-generate the next practice session.** Pregen only covers the fresh chat quiz's first hint rung (`tutor_app.py:1515-1540, 8181`); packs, notes and review items get none and spoken review synthesizes on demand. Pre-generate the next N due items, spoken-review audio and warm-up sets, expiring on content edits. Effort M.
6. **Executable plan blocks and "Start today's session".** Plan toggles only PATCH `done` (`web/index.html:20757-20764, 22577-22583`) and Today only offers Ask/Review (`21919-21925`). One button walks due reviews, weak-topic quiz, then the next plan block, and records real practice. Effort M.
7. **"Quiz me on this document" from Sources.** Launch the existing bulk MCQ job (`web/features/mcq_studio.js:297-320, 531-586`) for that document without re-selecting it in the wizard. Effort S-M.
8. **One-source "Generate study set" in Notes Studio.** Generate notes, cards and quiz in one fan-out job instead of re-running Pi per format (`docs/notes_studio.md:23-33`, `tutor_app.py:5825-5900`). Reuse `content_map` sections and cap counts. Effort S-M.
9. **Per-source mastery and weak-section drill.** Mastery groups by free-text topic (`history_db.py:3475-3567`), while content maps and quiz packs already carry source and section provenance (`docs/mcq_studio.md:7-9`, `history_db.py:6041-6112`). Show per-source progress and "practice missed from this source". Effort M.
10. **Upload-chip quick study action.** Ready upload chips only expose Open and Review text (`web/upload.js:429-439`). Add one primary "Study this" action, no auto-send. Effort S.

## 4. Remove interaction friction (UX)

1. **Keyboard-first answering and auto-advance.** Review options, flashcards, inline quizzes, inline flashcards and exam options are click-only (`web/index.html:15603-15615, 15572-15595, 9245-9253, 9765-9782, 20094-20110`); the global handler returns inside the review overlay (`16358-16363`) and Next is a separate click (`15637`). Bind 1-4/A-D, Enter/Space flip, 1-4 grade, Enter next, Esc leave; auto-advance after a correct quick check only. Effort S-M.
2. **Type-ahead queue while Zivo works.** The composer is disabled while thinking/speaking/listening (`web/index.html:8703`), `submitFromInput` only accepts idle/inflight (`11558-11560`) and `doChat` drops concurrent calls (`11391-11393`). Keep the composer enabled, queue one follow-up that sends when the turn finishes, show a cancelable "Queued" chip. Effort S-M.
3. **Reply-to-practice actions and "Continue studying".** Reply tools only expose Listen/Queue/Regenerate/Branch (`web/index.html:21601-21619`); the good presets hide behind a regen row (`21621-21640`). Surface "Quiz me on this", "Make flashcards" (or reuse existing review seeding), and add palette actions Continue studying, Review due, Start sprint, Practice weakest topic. Welcome chips are four static prompts (`7804-7808`). Effort S-M.
4. **Zero-wait review.** Grading waits for POST before advancing (`web/index.html:15793-15829`), and Review re-fetches a queue Today already loaded (`22177-22195`, `15497-15509`). Advance optimistically with rollback on failure, reuse cached due items, prefetch the next item. Effort S-M.
5. **Sprint Review mode.** A minimal-chrome overlay with a preloaded queue, answer keys, and a "Missed only / Again" finish; today the review room renders full tabs and chrome (`web/index.html:15542-15645`, markup `7770-7800`). Effort M.
6. **Practice hub instant sets.** The bank requires ticking checkboxes before starting a timed exam (`web/index.html:20415-20526`). Add Quick 5, Random 5, Weakest topic, and practice-pack-now actions. Effort S-M.
7. **Focus sprint becomes a learning sprint.** Today it opens only after a POST (`web/index.html:19553-19560`), is just a timer plus note box (`19607-19645`), and blocks global shortcuts (`16353`). Open instantly, add 5/10-minute options, embed "Start due review / Quick 5", end with "Quiz me on this sprint". Effort M.
8. **Study library cards get action buttons.** Cards dead-end to Open chat (`web/index.html:14524`); add Practice deck, Quiz again, Review this. Effort S.
9. **Personalized welcome resume.** Replace generic chips with Continue last topic, Review N due, and topic-aware starters; keep the 2x2 mobile layout. Effort S.

## Recommended waves

### Wave A - "Make it feel instant" (latency plus interaction quick wins)

- Finish SSE streaming as first-class UI: rich render while streaming, early actions, phase events, kill progress polling during SSE.
- Fast reasoning tier (`minimal` for short factual turns) and caption-before-blocks ordering.
- Pre-warm Pi on chat open and keep warm on attachment turns.
- Keyboard-first answering with auto-advance across review, inline quiz, flashcards and exams.
- Type-ahead: keep the composer enabled and queue one next turn.
- Sentence-pipelined TTS over SSE for the voice gate.

Expected effect: first visible text in under a second after Pi starts emitting; first spoken sentence plays while the model is still writing; review becomes hands-on-keyboard one keystroke per item; no dead waiting to ask a follow-up.

### Wave B - "Study this, practice this" (workflow handoffs)

- One-click "Study this source" fan-out (notes + cards + quiz, seeds review).
- Route Notes Studio and Diagrams into Review/Practice and grade their attempts into the ledger.
- Reply-to-practice actions plus Continue studying / Review due palette and welcome entries.
- Zero-wait review (optimistic grading, reused queue, prefetch).
- Auto-prepare the first study kit after upload plus a global Study Jobs tray.

Expected effect: upload to first graded item in one tap; generated cards and quizzes stop dead-ending in chat; review starts instantly.

### Wave C - "Skip what you know, repair what you miss" (mastery speed)

- Placement diagnostic with known-topic fast-forward.
- Misconception ledger and automatic repair loop.
- Exam-date-aware compressed scheduling from goal-space target dates.
- Difficulty-targeted item selection and one-click weakness-to-practice.
- Per-source mastery and time-to-mastery metric.

Expected effect: fewer wasted reviews on known material, fewer repeated misses, and schedules that respect exam dates.

### Top 10 quick wins (S or S-M effort, ship first)

1. Fast reasoning tier for short factual turns (`tutor_app.py:249-282`).
2. Pre-warm Pi on chat open; keep warm on attachment turns (`tutor_harness.py:1388-1432`).
3. Caption-before-blocks prompt ordering plus incremental visible-text extraction (`tutor_app.py:331-348, 1907-1929`).
4. Keyboard-first answering and auto-advance in review, quiz, flashcards, exams (`web/index.html:15572-15645, 9245-9253, 9765-9782`).
5. Type-ahead queue for the next turn (`web/index.html:8703, 11391-11393, 11558-11560`).
6. "Quiz me on this" / "Make flashcards" reply actions and Continue studying palette entries (`web/index.html:21601-21640, 15842-15882`).
7. Zero-wait review: optimistic grade, reuse due queue, prefetch next (`web/index.html:15793-15829, 22177-22195, 15497-15509`).
8. Enable answer cache for unattached self-contained questions and coalesce duplicates (`tutor_app.py:7857, 8210`).
9. Route Notes Studio/Diagrams study attempts into the review ledger (`web/notes.js:1247-1260, 1334-1398`).
10. Personalized welcome resume with Continue last topic and due badge (`web/index.html:7804-7808, 22010-22030`).

## Shipped in this pass (2026-12-24)

- Fast reasoning tier: `minimal` auto level for short factual lookups (`tutor_app.py`), with tests updated.
- Caption-before-blocks prompt contract in the tutor system prompt and learning block instructions.
- Pi prewarm on chat open: `prewarm_tutor_session` in `tutor_harness.py`, `POST /api/prewarm`, debounced client warm on new chat, history open and composer focus.
- Answer cache expanded to fresh unattached standalone questions (turn 1), still skipping tool answers, memory updates and edits.
- Keyboard-first answering: review room 1-4/A-D answers, 1-4 flashcard grades, Enter next; inline quick checks and flashcards accept keys when focused.
- Type-ahead follow-up queue: composer stays enabled while Zivo thinks in text mode, Enter queues one message with a cancelable chip, auto-sends after the reply completes, restores on failure or Stop.
- Reply practice actions: a separate reply-practice row adds "Quiz me on this" and "Flashcards" one-click follow-ups without disturbing existing reply actions.
- Source shelf "Quiz me" action starts a grounded quick-check chat with that document attached.
- Notes Studio "Send to Review" for flashcard and quiz sheets, backed by idempotent `seed_note_review_items` and `POST /api/notes/<id>/review`; edits update wording without resetting schedules.
- "Weak spots" button on the Review page opens the ledger's existing wobbly/leech filter.
- Goal-space target dates now feed the study plan and `/api/plan` deadlines (`goal_space_deadlines`).
- Sentence-pipelined TTS: `speak:true` voice turns now synthesize only the first sentence up front and return `speech_segments`/`speech_more`; the browser plays sentence 0 and fetches the remaining sentences through `/api/tts?seg=` while revealing words per segment with `startRegion`, falling back to reading on failure. Single-sentence replies stay a single call.
- Edit and regenerate prewarm a fresh Pi worker immediately after deleting the old session, keeping the warm pool usable.
- Diagram illustrator default thinking lowered from `max` to `high` (`ZIVO_PI_THINKING` still overrides).
- Practice hub bank adds one-tap `Quick 5`, `Random 5` and `Weakest 5` sets without ticking checkboxes.
- Focus sprint accepts 5/10/15/25/50 minutes, adds 5 and 10 minute Today buttons, shows Due reviews / Quick 5 shortcuts inside the sprint, and adds `Quiz me on this` after the debrief.
- Today header gets `Start session` (opens due review or Practice quick set).
- Sources cards add `Study set` (generates a 5-question quiz pack from that document, seeds Review, opens review room).
- Command palette adds Continue studying, Review weak spots, Quick 5 practice, and Start a 5-min focus sprint.
- Review Learning map adds average answer time / focused minutes logged and a Recurring wrong picks section built from wrong quiz attempts, with a Review weak spots action.
- Study library cards add a `Quiz me` action that reopens the source chat and starts a quick check.
- Reply practice row adds `Explain back`, which asks Zivo to collect a free-form teach-back and grade gaps.
- Placement-lite `I know this` in the review room: `POST /api/review/known` fast-forwards a quiz item with the Easy interval (spot check in 3 days) and logs a self-reported attempt with detail `{origin: "known"}`.
- Study library quiz action and explain-back reply action.
- Earlier SSE: chunked stream starts before session/context preparation and emits `preparing` and `transcribing` phases so the live trace shows progress sooner.
- Parallel post-Pi TTS: cloud speech synthesis starts in a copied-context worker thread as soon as the final reply text is ready and overlaps with Postgres turn persistence, review hydration, job queueing and session metadata; the request joins the TTS result before emitting the final payload.
- Proactive compaction thresholds: tracked Pi settings and harness defaults now compact once about 550k tokens are used (`reserveTokens` 450000) and keep the last 30k tokens verbatim.
- Today adds a Study Jobs tray (`GET /api/jobs`, cancel active jobs) showing Notes studio, diagram, diagram refine and hint precompute work.
- Upload chips gain a `Study` action that builds a 5-question quiz pack from the uploaded document, seeds Review, refreshes the badge and opens the review room.
- Upcoming due quiz items pre-generate their first hint rung automatically when a due review queue is fetched with `ZIVO_PREGEN=1`.
- Explore library adds a `Placement check first` prompt template.
- Weak-spot review queues (`filter=wobbly`/`leech`) order leeches and relearning items first, then lapse-heavy cards, then shortest success streaks.
- Tests: new prewarm, notes review seeding, reasoning tier, single-flight, source mastery and `I know this` coverage; full unit suite passes 1035/1035. Browser QA `qa_chat_streaming.js` 11/11 and `qa_chat_stall.js` 9/9; custom headless pass verified type-ahead queue, auto-send and reply practice actions 4/4.
- Server-side single-flight coalescing: concurrent identical cache-eligible questions share one in-flight Pi turn; followers receive the leader's parsed reply/quiz/blocks result (coalesced or cache hit) instead of running another Pi call, with timeout and stale-flight cleanup.
- Difficulty-band ordering: `/api/review?order=adaptive` scores each due item's predicted success from per-item attempt accuracy or streak/reps priors and orders leeches/relearning, then items inside the 75-85% target band, then by closeness; Review page adds a `Smart order` action.
- Per-source mastery: quiz packs store `scope.document_ids`, `GET /api/documents/mastery` aggregates linked pack questions, attempts, accuracy and mastered/familiar/learning/new review states per document, and Sources cards show a `Study set: N questions · accuracy · mastered · to learn` line.
- Automatic exam-date compression: `review_scheduler.schedule` accepts `deadline_at`; grade paths look up the nearest goal-space target date within 60 days and conservatively cap long intervals at half the remaining days (never below one day, never extending, Again and short first reviews untouched).

## Risks and constraints to respect

- Keep the flat UI and text policy (no em or en dashes anywhere, including prompts and docs).
- No pressure language: no timers, countdowns or streaks in learning surfaces; speed comes from less waiting and fewer steps, not urgency.
- Memory/personalization isolation when caching answers; never cache follow-ups, tool answers or memory edits.
- Voice pacing must keep word-reveal timing aligned when TTS is segmented; keep skip/cancel clean.
- Schema additions must stay tenant-safe and versioned (placement known-topics, misconception labels, source-linked plan blocks).
- The uncommitted SSE work already in the tree should be completed and tested before layering pipelined TTS or queued turns on top of it.
