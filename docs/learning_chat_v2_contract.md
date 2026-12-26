# Learning Chat v2 - implementation contract (2026-12-26)

This is the build contract for wiring the learning-only chat brainstorm (docs/chat_learning_brainstorm_2026-12-26.md) end to end. Every feature in that brainstorm must map to a real UI element, server action and/or prompt behavior below.

## Hard rules

- ASCII only in code, comments, strings and docs: no em dashes, en dashes or typographic quotes. Use `-`, `:`, `(`, `)`.
- No new external dependencies. No schema changes. No rewritten core files by agents: each agent owns only its new files and only edits existing files explicitly assigned.
- All state persists in `chat_sessions.metadata['learning_chat']` (per chat) and `learner_profile.prefs['learning']` (per learner). Never store secrets. Never store raw passwords/PINs.
- Client modules are additive vanilla JS under `web/features/`, prefixed `zl-` in CSS, Light and Dark via existing CSS variables with fallbacks, flat surfaces (no gradients, shadows, glass). Everything degrades silently if a global or endpoint is missing.
- Respect existing `qa_text_policy.py`: text files stay ASCII clean.

## A. Server module `chat_learning.py` (pure Python, no network)

Public constants:
- `MODES = ('explain','lesson','coach','quiz','homework','socratic','feynman','exam','spec')`
- `MODE_LABELS` dict of human labels.
- `LEARNING_COACH_SYSTEM` long static prompt for the isolated Pi learning coach (teach-back grading, Feynman rubric, defend-it, viva, step check, flaw check, mark scheme, straight talk rewrite, two-lane translation, hotspot explanation, swap grading, jot clean, viva). It must define a strict JSON response shape and forbid dashes.
- `LESSON_OPEN = '[[LESSON]]'`, `LESSON_CLOSE = '[[/LESSON]]'`.

### Lesson block (emitted by the tutor inside a reply, parsed by learning_blocks.py)

JSON object, all keys optional, unknown keys dropped:
```json
{
  "objective": "short learning objective",
  "hints": ["rung 1", "rung 2", "rung 3", "rung 4"],
  "cloze": {"before": "Ice floats because ", "after": ".", "answer": "it is less dense", "accept": ["less dense"]},
  "pretest": {"question": "...", "options": ["...","...","..."], "answer": 1, "why": "..."},
  "predict": {"question": "...", "options": ["...","...","..."], "answer": 0, "why": "..."},
  "teach_back": {"prompt": "Teach it back in one minute", "key_points": ["...","...","..."]},
  "defend": {"challenge": "What if...", "ideal": "..."},
  "viva": {"topic": "...", "openers": ["Convince me that...", "What if...", "Where does this break?"]},
  "flaw": {"title": "...", "lines": ["step 1", "step 2", "step 3"], "buggy": 1, "why": "..."},
  "mark": {"prompt": "...", "criteria": ["...", "..."]},
  "misconception": {"wrong": "...", "right": "...", "probe": "..."},
  "transfer": {"question": "...", "answer": "...", "key_points": ["..."]},
  "remember": {"question": "...", "answer": "...", "accept": ["..."]},
  "prereq": {"checks": [{"question": "...", "options": ["...","...","..."], "answer": 0}, {"question": "...", "options": ["..."], "answer": 0}], "mini_lesson": "...", "retry": "..."},
  "detour": {"question": "...", "topic": "...", "answer": "..."},
  "phrase": "learner phrase worth reusing, optional",
  "why": "why this visual or teaching move was chosen",
  "hotspots": {"Label text": "what this part is and why it matters"},
  "visual": {"kind": "scrub|whatif|mnemonic|plate|lab|figure|marks|board", "steps": [{"label": "matches a diagram text label", "detail": "..."}], "predict": {"question": "...", "options": ["..."], "answer": 0}, "whatif": {"question": "...", "variable": "price", "unit": "$", "min": 1, "max": 10, "start": 5, "outcomes": ["low", "mid", "high"], "answer": 1}, "mnemonic": {"scene": "...", "items": [{"label": "...", "detail": "..."}], "jingle": ["line 1", "line 2"]}, "plate": {"title": "...", "pins": [{"label": "...", "detail": "..."}], "mascot": "..."}, "lab": {"kind": "slider|order|lever|ramp|circuit", "question": "...", "predict": ["...","..."], "answer": 0, "items": ["..."], "variable": "...", "unit": "...", "min": 0, "max": 10, "start": 5}, "figure": {"see": "...", "read": "...", "means": "...", "trap": "...", "regions": [{"label": "...", "detail": "..."}]}, "marks": [{"n": 1, "label": "...", "note": "..."}], "whiteboard_notes": ["..."], "explain_prompt": "..."}
}
```
`normalize_lesson_block(data) -> (lesson_or_None, error_or_None)`: bounds every string (max 240 chars; hints max 4; key_points max 6; options 2 to 4 for pretest/predict, 2 to 4 for prereq), strips dashes, deep-copies only known keys. `LESSON` max JSON chars 9000.

Other functions (exact names; feature routes and tutor_app depend on them):
- `lesson_instructions() -> str`: prompt text appended after learning_blocks `_BLOCK_INSTRUCTIONS`, explaining the LESSON block and Lesson Contract: every substantive reply carries a short learning objective; teach before answer, never dump the final answer before an attempt; emit LESSON block when a check/teach-back/predict/cloze/visual interaction would help; keep spoken prose clean of markers.
- `lesson_contract_policy() -> str`: one paragraph for the static system prompt (Lesson Contract).
- `normalize_state(raw) -> dict`, `empty_state() -> dict`, `normalize_prefs(raw) -> dict` (complete defaults for prefs listed below).
- `get_state(session_id) -> dict`: read `chat_sessions.metadata.learning_chat` via history_db.get_session_meta; resilient.
- `save_state(session_id, state) -> None`: history_db.update_session_meta(session_id, {'learning_chat': normalized}) catch errors.
- `load_prefs() -> dict`, `save_prefs(updater)` where updater is dict patch or callable(prefs)->prefs: read/update `learner_profile.prefs['learning']` with advisory lock; use history_db._connect/_jsonb; never drop sibling prefs keys.
- `state_public(state, prefs, session_id, path=None, mastery=None) -> dict`: client-facing state: mode, three_things, parked, energy, exit_ticket, block, rough_patch, recall, lessons (dict keyed by string message id), spine, spec, prefs (public subset), model, proofs, misconceptions, phrases, course, classes, watch, monday, margins, tricky_words, suggestions, next_steps, active_style, context_used, source. Also include `learning_path` if given.
- `build_turn_context(state, prefs, *, profile=None, memories=None, user_text='', path=None, review_items=None, subject='') -> tuple[str, list[dict]]`: compact private `[Learning chat]` context appended to the learner context every turn. Includes mode contract instruction, three things, energy pacing, parked question to open with, active recall question, misconceptions to avoid/revisit, autopilot style, spec/exam radar framing, code-switch and two-lane language, straight talk/focus lane/kids/call/whisper instructions, rough patch instruction, hint level state, last lesson interaction, learner phrases, and capture of common action requests in user text. Returns `(text, context_used)` where context_used is a list of `{kind, label, detail}` provenance rows for "Why this?".
- `apply_turn(state, prefs, *, lesson, user_text, reply, message_id=None, turn_index=0, path=None, quiz=None) -> tuple[dict, dict, dict]`: returns `(new_state, new_prefs, result)` where result is client-facing `{rough_patch: {...}|None, recurring_misconception: str, lesson: lesson|None, context_used: list}`. Stores lesson under `state['lessons'][str(message_id or 'turn:%d' % turn_index)]`; updates three_things done by token overlap with lesson objective/followups; adds `lesson.phrase` to prefs phrases (dedupe max 30); upserts misconception ledger (count++ when repeated); rough patch detection; recall bookkeeping; records style used. Also exposes `record_quiz_outcome(session_id, topic, correct, style='')` for tutor_app hook.
- `detect_rough_patch(text) -> bool`: phrases like "i'm dumb", "i am stupid", "i can't do this", "this is impossible", "i give up", "i quit", "i suck at this", "i will never get this", "i hate this".
- `derive_suggestions(path, prefs, mastery=None) -> dict`: `{three_things: [str,...], next_steps: [{'id','title','prompt','kind'}], block: {'title','minutes','steps':[{'label','minutes','prompt'}]}, exit_ticket: {...}, autopilot_style: str}` deterministic from path items/next_steps/review topics.
- Graders and helpers:
  - `grade_cloze(answer, lesson_or_cloze) -> dict` (`correct`, `expected`, `feedback`)
  - `grade_short(answer, expected, accept=None) -> dict` (normalized text/numeric compare)
  - `grade_teachback_local(text, key_points, kind='teachback') -> dict` (coverage score, covered, missed, words; used as deterministic fallback and always merged)
  - `coach_prompt(kind, payload) -> str` for kinds: `teachback`, `feynman`, `defend`, `viva`, `viva_next`, `step`, `flaw`, `mark`, `straight_talk`, `two_lane`, `hotspot`, `swap_grade`, `jot`, `wrap`, `recap`, `topic_watch`. Prompt must demand strict JSON with double quotes, no markdown fences, no dashes.
  - `parse_coach_json(raw, fallback) -> dict`: extract first JSON object robustly, coerce, cap lengths, strip dashes; fallback on failure.
  - `fill_teachback_result(kind, local, parsed, payload) -> dict`: unified client shape `{kind, score, verdict, rows:[{label, ok, note}], covered, missed, gap, question, model, strengths, next, fallback}`.
  - `spine_data(state, prefs, path=None, mastery=None) -> dict`: `{nodes:[{id,label,status,mastered,score,topic,kind,detail}], edges:[{from,to}], stats:{total,mastered,shaky,proofs,misconceptions}, proofs, misconceptions}`. Nodes from path items, archive topics, mastery topics, prefs misconceptions/proofs/phrases.
  - `spec_grade(prefs, mastery=None) -> dict`: `{board,subject,tier,date,days_left,predicted_pct,predicted_band,gap_to_next,bands:[...], topic_breakdown:[...]}`. Deterministic bands for common boards (GCSE 9-1/A*-U, A-level, CBSE %, generic).
  - `shadow_compare(target, heard) -> dict`: word diff list `{word, ok, hint}`, `accuracy` (0-100), `missed` words with `syllables` and `mouth` hint (small heuristic phoneme map for th, r, v/w, s/sh, vowels), `tip`.
  - `say_exam_metrics(transcript, seconds, pauses=None) -> dict`: `{wpm, words, fillers, filler_count, long_pauses, pause_ratio, clarity}`
  - `syllable_split(word) -> list[str]`, `phoneme_hint(word) -> str`.
  - `lookback_data(session_id, state, prefs, topic='') -> dict`: compare earliest and latest learner explanations/messages in the chat (via history_db.get_prior_messages or session messages) or phrase history; return `{before:{text,at}, after:{text,at}, changed:[...], message}`.
  - `course_forge(path, prefs, topic='', state=None) -> dict`: create/list a micro-course `{id, title, topic, lessons:[{id,title,prompt,index,done}], current}` from path items or generic next steps; save into prefs courses (max 20) via save_prefs if persist.
  - `class_*` helpers minimal: `class_create(prefs,name)`, `class_assign(prefs,class_id,title,prompt)`, `class_record(prefs,class_id,student,mastery_pct,weak)`, `class_results(prefs,class_id)`, `class_digest(prefs,class_id)` returning plain-language parent digest text. Store in prefs classes (max 10).
  - `tutor_protocol_plan(question, mode='lesson', topic='') -> dict`: structured Lesson Contract object for external callers `{contract_version, question, objective, lesson_steps:[...], check, teach_back, hint_rungs:[...]}` deterministic.
  - `postcard_payload(text, source='teachback') -> dict` `{v:'zlpostcard1', text, at}` and `encode/decode` base64url helpers for share links.
  - `monday_bundle(path, review_items, prefs) -> dict` `{questions:[{item_id,prompt,kind,answer?}], teach_back, preview}`; do not reveal answers in client fields except grade result.
  - `margin_*` trivial list operations in state.
- `apply_action(state, prefs, action, payload, *, path=None, mastery=None, llm=None) -> dict`? No: action routing lives in feature_learning_chat.py; chat_learning only provides helpers.
- `record_quiz_outcome(session_id, topic, correct)`: updates prefs autopilot stats (per style+subject bucket from state mode/style) and saves.

## B. `feature_learning_chat.py` (HTTP routes using chat_learning)

Auto-discovered by feature_routes. Must expose `handle_get(handler, path)` and `handle_post_json(handler, path, data)`. Use `parse_qs(urlparse(handler.path).query)`, reply with `handler._send(status, dict)`. Session ids validated `^[A-Za-z0-9_-]{4,80}$`. Never crash: unknown action returns 400 `{ok:false,error}`; DB/Pi failures return structured fallback or 503 as appropriate. All JSON keys camel-free snake_case matching contract. Use `tutor_harness.run_learning_coach` via a small helper `_llm(prompt)` wrapped in try/except (returns None when unavailable/fails); feature routes do not edit tutor_harness.

Routes:
- `GET /api/learning/state?session_id=` -> `{ok, state: chat_learning.state_public(...), lessons}`. Pull path from session meta, mastery via history_db.mastery() best-effort.
- `GET /api/learning/prefs` -> `{ok, prefs}`
- `GET /api/learning/spine?session_id=` -> `{ok, spine}`
- `GET /api/learning/proofs` -> `{ok, proofs, passport}`
- `GET /api/learning/lesson?question=&mode=&topic=` -> `{ok, plan: tutor_protocol_plan(...)}` (external Tutor Protocol read API)
- `POST /api/learning/lesson` accepts `{question, mode?, topic?}` same result plus `{contract_version, prompt, lesson_steps, check, teach_back, hint_rungs}` (no auth change; feature layer already after auth).
- `POST /api/learning/action` body `{action, session_id?, ...payload}`. Implement dispatcher with these actions (grouped; all wired):

  Session and contract:
  - `set_mode` {mode}: validate; save state.mode; return state public + `{mode}`.
  - `stuck` {message_id?, objective?}: increment state.stuck count; respond friendly step-one prompt text (no LLM); record skipped retrieval.
  - `three_things` {items:[str], auto?:bool}: save list with done false; if auto build derive_suggestions.
  - `three_thing_toggle` {index}: toggle done.
  - `checkin` {energy}: fumes|steady|sharp or '' to clear; save.
  - `hint_next` {message_id?, lesson?}: read lesson hints from state lessons or payload; increment state.hints[msg].level up to 4; return `{rung, index, total, solved_with}`; if no hints derive deterministic four rungs from objective/question text.
  - `hint_reset` {message_id?}.
  - `cloze_check` {message_id?, answer, cloze?}: grade; mark solved; update path via keep_learning if item aligned? best effort; return result.
  - `pretest_guess` {message_id?, guess, kind: 'pretest'|'predict'|'prereq', q_index?}: store; return reveal data `{correct, answer, why}` if options given else `{saved:true}`.
  - `recall_answer` {answer, message_id?}: grade against state.recall accept; record outcome; clear/park; return `{correct, expected}`.
  - `recall_snooze`: remove recall.
  - `exit_get` / `exit_save` {lines:[str]}: derive or save exit ticket from path/state; return ticket.
  - `rough_choice` {choice: 'breathe'|'hint'|'easier'}: log; return `{ok, followup}` prompt text for client.
  - `park_add` {question, why?}, `park_action` {id, action:'done'|'dismiss'|'answer'}: manage state.parked.
  - `energy` alias of checkin if needed.

  Teach-back and grading (LLM with deterministic fallback):
  - `teachback` {message_id?, kind: 'teachback'|'feynman'|'defend'|'viva'|'flaw'|'mark', text, lesson?, ...}: build payload; run coach prompt via _llm; fill fallback with local grade; for flaw check `choice` int vs buggy; for mark draft criteria overlap; store record in state.teachbacks, increment proof if score>=70 (prefs proofs, dedupe by topic/item), update phrase if high score; return filled result + `proof_awarded`.
  - `viva_start` {message_id?, lesson?}: opener question from lesson.viva or coach fallback; store state.viva.
  - `viva_answer` {text}: grade answer; ask next challenge from opener list; final verdict at 3 answers.
  - `step_check` {problem, step, previous:[str], lesson?, current_index?}: grade one step via LLM fallback token overlap/answer key; return `{accepted, feedback, why, next?}`; store in state.board if message id.
  - `fading_check` {message_id?, answer, expected, accept?}: grade last-step completion.
  - `rung_start` {topic?}: assemble questions from history_db.review_queue(all) / question_bank via best-effort; fallback from lesson/followups; store state.rung `{level:2? start 1, streak:0, queue, index}`; return current question without answer.
  - `rung_answer` {index, answer}: grade; promote/drop rung and streak; return correct, correct_answer, explanation, micro_reteach, level, streak, next (next question or done).
  - `lost_triage` {text}: split reply text into 2 to 5 clickable beats (sentences or list items, max 80 chars each); return beats.
  - `microscope_answer` {answer, probe?}: log misconception resolved/active; update prefs ledger; return `{resolved, ledger_count}`.

  Visual learning actions:
  - `hotspot_explain` {part, context, session_id?}: LLM explanation of a diagram part with fallback template; return `{title, explanation, why}`.
  - `visual_answer` {kind:'whatif'|'predict'|'scrub'|'lab', answer, correct?, detail?}: record response; award proof when matched; return `{correct, recorded}`.
  - `mnemonic_save` {scene, items}: store state.mnemonics; return saved list.
  - `mnemonic_check` {terms, said}: compare coverage of key terms in sing-back text; return `{score, covered, missed}`.
  - `label_quiz_result` {correct, total, missed}: record state stats; return `{ok, accuracy}`.
  - `margin_add` {quote, note, session_id?}, `margin_delete` {id}, `margin_list`.
  - `tricky_add` {word}, `tricky_list`, `tricky_clear`.
  - `swap_create` {topic, questions, mine?}: save invite `{code, topic, questions, at}` in prefs swap invites (max 10) and return `{code, link}` where link uses `#zl-swap=<code>`; `swap_grade` {questions, answers, topic}: LLM grade with deterministic overlap fallback; return results + private feedback.
  - `postcard` {text, source?}: save in prefs recent postcards (max 10) and return `{link, payload, saved}` with fragment link `#zl-postcard=<base64url>`.

  Memory, prefs, spec:
  - `prefs_set` {prefs:{...allowed keys...}}: validate/whitelist keys: code_switch_lang, two_lane_lang, straight_talk, focus_lane, thread_torch, fair_check, switch_path, kids_mode, call_mode, whisper_mode, heard_confirm, think_aloud, autopilot (dict), spec (dict), monday (dict), tts_lang. heard_confirm defaults to False. Save; return prefs.
  - `spec_set` {board, subject, tier, date}: save to prefs.spec; return spec_grade.
  - `why_this` {message_id?}: return last/that message context_used list from state.
  - `lookback` {topic?}: return lookback_data.
  - `rewrite` {kind: 'straight_talk'|'two_lane', text, lang?}: LLM coach rewrite/two-lane translation with deterministic sentence-split fallback for straight talk and `unavailable` note for two-lane if LLM down; return `{ok, kind, original, result, lines?, lang, fallback}`.
  - `autopilot_reset`: reset stats; return prefs.

  Motivation and structures:
  - `block_get` {auto?}: return derive_suggestions block plan; `block_step` {index} mark step? just return.
  - `proof_list`, `proof_award` {topic,title,quote}.
  - `course_forge` {topic?, action:'create'|'list'|'resume', course_id?}: create/list/update from path; return `{courses, course}`.
  - `monday_schedule` {enabled, weekday, hour}, `monday_start`, `monday_answer` {item_id, answer}: build bundle from due review items; grade via history_db.review answer endpoint semantics (best effort; if no DB item, simple check omitted). Return questions without answers until answered; record last_call_at.
  - `monday_status`: whether due now per prefs schedule.
  - `class_create` {name}, `class_assign` {class_id,title,prompt,due?}, `class_record` {class_id, student, mastery, weak}, `class_results` {class_id}, `class_digest` {class_id}; also `class_delete`.
  - `topic_watch_add` {topic, url?}, `topic_watch_brief` {id?}: optional fetch URL via `feed_fetch.fetch_feed_text`/`web_research.fetch_url` if available; LLM brief fallback deterministic 60-second brief from path topics; save brief; return `{brief, topic, items, at}`; `topic_watch_delete`.

  Voice helpers:
  - `shadow` {target, heard}: chat_learning.shadow_compare; return result.
  - `say_exam` {transcript, seconds, pauses?, prompt?}: say_exam_metrics + optional LLM rubric; return metrics + sample answer from lesson payload if supplied.
  - `recap` {session_id}: build two-host script (LLM coach, fallback deterministic from active path items + lesson objectives + messages maybe via history_db.get_session_with_messages) -> lines `[{speaker:'coach'|'student', text, voice:'Mia'|'Milo'}]` max 14; return `{lines, title}`.
  - `jot_clean` {text}: LLM clean-up of rambling memo into one clear question card with fallback heuristic strip fillers; return `{original, question, suggestion}`.
  - `walk_queue`: due flashcards from history_db.review_queue(mode='due', kind='flashcard') limited 10; return `{items:[{item_id,prompt}]}` (no answers so client can call review/grade; but walk display answer needs answer: include `answer_text` as review queue does for flashcards).
  - `capture_action` {kind: 'snap'|'figure'|'page'|'ink'|'syllabus'|'past_paper'|'lecture'|'label'}: return `{prompt, mode}` canned prompt for the composer launchers; optional.

  All actions return `{ok:true, ...}`. Include `state` selectively? Client calls refreshState after mutations where needed; action responses can include `{state: ...}` for simple cases or client refreshes. Document which.

## C. Client core module `web/features/learning_chat.js` + `learning_chat.css`

Owns `window.ZivoLearning` API (must exist before other modules run, loaded first):
- `api(action, payload)` -> POST /api/learning/action with session_id attached; returns parsed JSON; never throws (resolves `{}` on failure).
- `state` cached object, `prefs`, `sid()`, `refreshState()` -> GET state; dispatches `document` CustomEvent('zivo-learning-state', {detail: state}) and calls registered `onState` handlers.
- `onReply(fn)` register per-assistant-row handler `(row, opts)`; core invokes always after its own DOM mount (live and hydrated history rows).
- `onState(fn)`; `onToolbar(fn)`? not needed (other modules can call ZL.onReply and inject).
- `toolbar(row)` returns the reply actions container.
- `lessonFor(opts)` / `lessonForRow(row)`: look up from `opts.lesson` or `state.lessons[message_id]`.
- `ask(text)`: calls `window.askFollowUp(text)` if present; else set composer input and submit.
- `speak(text, opts)` / `stopSpeak()`: POST /api/tts `{text, speed?, voice?, language?}`, plays via shared Audio; fallback speechSynthesis; opt `{voice:'Mia'|'Milo'|'Chloe'|'Dean', lang:'en-us'|'hi'.., speed}`.
- `toast(msg)`, `el(tag, cls, text)`, `btn(label, cls, onClick, attrs)`, `esc(s)`, `uid(prefix)`, `plain(text)`.
- `openModal({title, kicker?, body, wide?, onClose?})` -> returns `{overlay, card, body, close}` built with class `zl-modal`; `closeModal()`. Accessible (role dialog, Escape close, focus trap best-effort).
- `recordSpeech(opts)` helper: optional browser SpeechRecognition (`webkitSpeechRecognition`) or manual text fallback via callback; exposes `{stop(), text}`. Other modules can implement own.
- Core wraps `window.addAssistant` to call its reply mounting (own cards + all registered handlers) with opts; watch for `opts.lesson` passed by index.html (we will add). For history rows, fallback lookup by row.dataset.messageId from state.lessons.
- Boot: on load and whenever `sid()` changes (poll 1000ms or wrap `newChat`/session load by observing thread session? simplest poll), call refreshState. On `#thread` mutation, ensure history rows without mounted cards get them (checking dataset flag `zlMounted`).

UI owned by core:
1. Mode pill in composer + slim mode strip above thread with Exit. Modes: Explain, Lesson, Coach me, Quiz me, Homework help, Socratic, Feynman, Exam sprint. Labels friendly; clicking persists via `set_mode`; active strip text explains contract (for coach: "You solve, I hint"). Also display active autopilot style chip and spec chip ("CBSE Class 10 - 62 days") in strip; clicking spec opens spec editor modal (board/subject/tier/date -> spec_set -> predicted grade card with band, confidence, gap, topic breakdown).
2. Lesson card mounted after each reply with lesson data: objective marker, "You now know / Still shaky" footer derived from lesson/state, hint ladder button, "I'm stuck, show me" chip (`stuck`), "Why this?" provenance link (`why_this` -> popover), "Park it" action (prompt why -> park_add), "I'm lost" (lost_triage -> popover beats -> ask("I'm lost. Please repair just this step: ...")), "Still fuzzy?" chips (Story/Picture/Counterexample/Real world -> ask), "Teach back" button opens teachback modal, "Defend it" button if lesson.defend, "Viva" if lesson.viva, "Look how far" maybe in overflow; keep toolbar tidy: primary row `Hint · Teach back · I'm lost · More`. More menu has Park it, Still fuzzy, Defend, Viva, Flaw finder, Living mark scheme, Look how far, Send postcard, Why this.
3. Inline cards from lesson: `cloze` (inline input + Check -> cloze_check, shows feedback), `pretest`/`predict` (locked outcome card; options -> pretest_guess -> reveal correct/why; side-by-side your guess vs outcome), `prereq` (Before we start card with checks; pass fills Ready bar; miss shows mini_lesson + retry question via ask), `teach_back`, `defend`, `flaw` (Flaw Finder card lines clickable + why input -> teachback kind flaw), `mark` (Living Mark Scheme draft textarea + "Grade now"/auto margin note via teachback kind mark), `misconception` (two-lane Your rule vs model + probe -> microscope_answer), `transfer` (Same idea, new place card -> attempt -> reveal -> award proof), `remember` (From Tuesday recall card -> recall_answer / local grade), `detour` (90-second tinted detour card with Answer/Defer, Defer -> park_add), `prereq` as above, `visual.kind` visuals handled by visuals module.
   Inline cards should mount only when lesson present; history reload restores from state lessons (same state persisted).
4. Session cards rendered above thread/composer when tutor page active: Three Things start checklist (auto from state three_things; editable; checkboxes -> three_thing_toggle; appears when empty with "Set today's 3 things" button, hidden after complete/dismiss in session state? keep compact), Two-Tap Check-In chips (fumes/steady/sharp; hidden after chosen or optional), One Block start card (block_get -> 15-minute plan modal with steps + Start -> sequential ask prompts), Rough Patch support card whenever state.rough_patch active (three choices -> rough_choice, breathe shows 20s timer + reframe), Parked opener card if state.parked non-empty at fresh chat (answer -> ask(question), dismiss).
5. Wrap up / Exit Ticket: a quiet "Wrap up" button near composer/mode strip -> exit_get -> renders editable card "Where we landed" (You can now / Still shaky / Next time start with...) with Save -> exit_save; updates three things/proofs display.
6. Mindscape panel: "Map" button in mode strip -> full modal with SVG/flex graph from state.spine nodes/edges grouped by topic, status colors (solid/shaky/new), proofs badges count, misconception ledger list, phrases; clicking node `ask(node.detail || node.label + '')` to resume; mindmap strip in strip shows mastered/total.
7. Proofs/Passport modal: proofs list + passport entries (topic, date, quote) from prefs.proofs; earned proofs reflected from actions.
8. Course Forge modal: list courses, "Forge a course from this chat" -> course_forge create -> rendered lessons, click a lesson -> ask(prompt); resume weak node.
9. Question Swap modal: create two questions (from lesson quiz/followups or text), copy link `#zl-swap=<code>`; paste code/answer -> swap_grade -> private feedback. Also handle URL hash `#zl-swap=` by opening modal prefilled.
10. Teach-Back Postcard modal inside teachback result: "Send postcard" -> postcard -> copy link; on load detect `#zl-postcard=` -> render read-only postcard card with "Try this in Zivo" CTA (no external scripts).
11. Monday Call card/modal: schedule weekday/hour toggle -> monday_schedule; on boot monday_status due -> show call card above composer "Monday Call ready"; start -> sequential TTS questions (use ZivoLearning.speak), answer via text or SpeechRecognition, monday_answer shows feedback; after -> render call summary card appended to thread. Also manual "Start now" in menu.
12. Class Mode modal: create class, assign lesson/exam objective, record student mastery/weak spots, results grid with predicted bands, common misconceptions, re-teach prompt buttons, parent digest plain-language text copy.
13. Topic Watch modal: add topic/feed -> topic_watch_add; list briefs -> topic_watch_brief -> card with brief + "Quiz me on today's brief" (askFollowUp).
14. Margin layer: "Margin note" in More menu quotes current selection or row text + note -> margin_add; margin panel lists/deletes; highlights matched text in reply underline class where feasible.
15. Input launchers ("Study tools" button in composer next to +): menu with Snap to teach, Figure lens, Page to lesson, Ink to outline, Label this diagram, Past paper to mock exam, Syllabus to study set, Lecture reel, Whiteboard. Each captures the `capture_action` prompt from server (or local canned prompt), opens file picker where needed, calls `ZivoUpload.addFiles([file])` (if available), then `ask(prompt)`. Ink/Whiteboard -> visuals module canvas hook via CustomEvent `zl-whiteboard-open`; Label diagram -> visuals module label mode. Whiteboard canvas itself lives in visuals module; core launcher dispatches event.
16. Memory provenance: "Why this?" popover from state.context_used (last or per message stored via state.context_by_message? state.context_used is latest; for rows older, show current state context used or generic).
17. Look How Far: modal from lookback -> Then/Now card.
18. Prefs panel (within a "Learning settings" modal accessed from More/mode menu): toggles for straight talk, focus lane, thread torch, fair check, switch path, kids mode, call mode, whisper mode, code-switch lang, two-lane lang, autopilot on/off, tricky words list. Calls prefs_set and applies body classes (`mode-straight`, `mode-focus-lane`, `mode-thread-torch`, `mode-fair-check`, `mode-switch-path`, `mode-kids`, `mode-call`, `mode-whisper`).
19. app font/CSS tokens: zl classes; all Light/Dark; 390 px safe; `prefers-reduced-motion` respected.
20. "Why this?" provenance rows surface source kinds.

## D. `web/features/learning_visuals.js`

Owns visual learning interactions (wraps `buildDiagram`, `buildStudyBlocks` if needed, `.diagram-card` MutationObserver):
- Tap-a-Part: every inline diagram SVG gets interactive layer: extract `<text>` labels (and grouped text lines) into hotspots; clicking/tapping highlights bounding region/label with outline + popover showing part name, lesson.hotspots[label] description (if present), and Explain button -> `hotspot_explain` -> shows why; keyboard accessible (tabindex/Enter); inline "Tap any part to explore" hint; voice asks? Support `voiceMode`: after reply finished, "ask about a part" button focuses hotspot picker. Hide-label self-test toggle turns labels invisible and prompts tap-to-name with choices from labels, score -> label_quiz_result.
- Voice-synced visual narration: wrap `window.playAnswer` to observe `audioEl.currentTime` vs speech word timing/reveal: match spoken words against SVG text labels and add `.zl-lit` class when a label's words appear; also "Walk me through it" button on diagrams with `lesson.visual.steps` or fallback labels: sequential TTS via ZivoLearning.speak + highlight; stop button.
- Scrub-the-mechanism: if `lesson.visual.kind==='scrub'` and steps: render scrubber card under diagram with play/pause, chapter dots, step text, back/next; highlights matched label in SVG; prediction question gate (`lesson.visual.predict` -> question before advance? simpler after first step). Record via visual_answer. Fallback: if no steps but diagram exists, auto derive steps from labels in reading order (label + detail from hotspot map or title/desc).
- What-If: `lesson.visual.kind==='whatif'` with whatif data: render card with prediction chips then large range slider and SVG mini trend (3-5 outcome labels interpolated), readout; record via visual_answer (correct if prediction matches `answer`/mid logic; just record choice).
- Mnemonic scene: `lesson.visual.kind==='mnemonic'`: render numbered hotspot scene card; recall mode blanks labels, tap/say reveals; save -> mnemonic_save; sing-back check using recordSpeech or text -> mnemonic_check; show jingle lines with highlight.
- Field-guide plate: `lesson.visual.kind==='plate'`: render vignette SVG plate with numbered pins placed around, mascot, alt text; tap pins; hide-labels self test; supports figure explanations.
- Explain This Figure: on any uploaded image attachment (or image preview in reply) add a "Figure lens" button -> ask prompt; when lesson.visual.kind==='figure' or lesson.figure? Support lesson.hotspots + lesson.why; also render three collapsible layers from `lesson.visual` optional `see/read/means/trap` keys? Contract: within lesson.visual: `figure: {see, read, means, trap, regions:[{label, detail, x?, y?}]}`. Render layers with box/region chips -> hotspot_explain.
- Dial-a-Diagram: toolbar under diagram: chips "Show me another way: Graph / Storyboard / Table / Flowchart / Cartoon" -> ask prompt changing representation; "Why this view?" uses lesson.why.
- Build-to-Learn Mini Labs: `lesson.visual.kind==='lab'` with lab spec: render interactive `slider` (range + outcome readout with 3-5 labels), `order` (tap to order items, check), `lever` (effort arm slider + torque bars), `ramp` (angle slider + force split), `circuit` (V and R sliders, I readout) using SVG; prediction lock; record via visual_answer; ask follow-up on finish.
- Whiteboard co-solve: core dispatches `zl-whiteboard-open`; visuals module opens modal with canvas (pen colours, eraser, undo, clear, grid), Save & ask -> canvas.toBlob -> `ZivoUpload.addFiles([new File([blob],'whiteboard.png',{type:'image/png'})])` then `ask("Zivo, this is my whiteboard working. Read it, circle the exact step where my reasoning breaks, and ask me one next-step question.")`; also annotation overlay layer for Zivo's reply (text notes pinned from lesson.visual.whiteboard_notes if supplied, else note list).
- Snap and Mark: when a reply has image attachments or asks about photo: render annotated overlay preview if `lesson.visual.kind==='marks'` or `lesson.visual.marks`: numbered callouts on a thumbnail (use attachment preview URL if discoverable via existing DOM `.user-attachments`/message images or hidden), count badges; tapping mark shows note; "Retry from leak" -> ask. Fallback list marks as chips if no image element found. If no lesson marks: label quiz / fingerprint remains.
- Snap/Figure/Page/Ink/Syllabus/PastPaper/Lecture launchers: core menu calls `capture_action`; visuals handles Label-the-Diagram Quiz and whiteboard; others are prompts + uploader in core.
- "Explain any figure" selection action hook if easy.

## E. `web/features/learning_voice.js`

Owns voice/audio extras (all modals via ZL.openModal, TTS via ZL.speak):
- Steerable Speech strip: wrap `playAnswer`; while speaking show slim `zl-speech-strip` above composer with Slower (replay current sentence slower at 0.75x via /api/tts), Back one idea (replays prior sentence), Example (pause and ask("Give me a quick concrete example of that.")), Pause (pause audioEl). Also barge-in: while speaking, listen if browser SpeechRecognition available for keywords wait/wait a second/slower/back/example/stop and act; "mm-hm/okay/right" ignored. Shortcut keys: Space pause, ArrowLeft/Right sentence jump. Stop strip on speech end.
- Wait-Time / Think-Aloud: when mode is socratic or think_aloud toggled (local pref), after a tutor question in voice mode show "I'm listening, take your time" ring and hold 10s silence timer; add composer slot "Your turn - think aloud" with Hint / I'm ready; never auto-reprompt. Simple deterministic client.
- Echo Arm / Shadow Coach modal: target text (default selected reply or user input); record via MediaRecorder / SpeechRecognition or "type what I said"; server shadow action -> accuracy strip (green/amber/red words), missed word drill (syllable split + mouth hint + Hear it via ZL.speak), retry; 3-second phoneme drill practice.
- Walk & Recall modal: fetch walk_queue -> show "Question ... think ..."; speak prompt question; 3s silent countdown ring; reveal answer and speak; Again / Got it -> POST /api/review/grade {item_id, grade:'again'|'good'}; dim orb/card mode; progress "4 of 12".
- Two-Host Recap modal: action recap -> script lines; play sequentially alternating voices Mia (Coach) and Milo (Student) via ZL.speak; transcript with chapter markers; ends with one question -> ask; download/stop/pause.
- Say-It Exam modal: prompt input/topic; timer 60/90s; record speech via SpeechRecognition (or typed fallback), track pause gaps; action say_exam {transcript, seconds, pauses} -> metrics cards wpm, filler count, long pauses, clarity; hesitation spans highlighted; model answer; replay your answer text; Ask Zivo to coach.
- Hum-Built Mnemonics: inside mnemonic card in visuals; voice module adds "Hear jingle" using TTS with rhythmic line highlight + "Sing it back" recordSpeech -> mnemonic_check.
- Whisper Class: toggle prefs whisper_mode; body class; adds moon button in composer/mode strip; lowers playback volume (audioEl.volume 0.65 for app speech), disables notification chimes (toast silently?), dims UI class; server prompt respects.
- Half-Baked Questions "Jot a thought": button in Study tools menu opens modal recorder (SpeechRecognition or typed); action jot_clean -> cleaned question card -> "Ask this" -> ask(question), original memo playable via TTS.
- Point-and-Speak walkthrough hook: adds "Walk me through it" button to diagrams if visuals module doesn't; coordinate by registering onReply; avoid duplicate buttons (check existing selector).
- Barge-In/voice commands: hook existing voice command handling if feasible; at minimum strip + keyboard + recognizer.

## F. `web/features/learning_access.js`

Owns accessibility & inclusive modes:
- Pref toggles apply body classes from state.prefs on state refresh; listen for changes.
- Straight Talk: reply button "Say it straight" (in core More menu or auto-added to reply actions) -> action rewrite kind straight_talk -> renders replacement block below original with "Show original"; when pref straight_talk on, server prompt handles new replies; also transform existing? Only via button.
- Two-Lane Answers: pref two_lane_lang + per reply "English + हिन्दी" button in More / toolbar -> action rewrite kind two_lane with lang -> renders paragraph-aligned lanes (stack on mobile), tappable key-term glosses impossible without data: show glossary table if result includes `terms`; fallback message if unavailable. Also allow replying in either language (server prompt).
- Focus Lane: when pref focus_lane, wrap each substantive reply into one micro-task card "Step 2 of 5" derived from paragraphs/steps: show one step at a time with Done/Back/Next, time budget label (reading estimate), "I'm stuck", "Park it", "Break" (60s calm timer -> park it), dims rest; parked tray accessible.
- Sound It Out: in replies, double-click or select a word -> popover with syllables (heuristic via ZL.api('syllables'? not in contract) use local syllable algorithm), Play word / Play in context via ZL.speak, Save to tricky words -> tricky_add; tricky tray modal from menu with practice.
- Thread Torch (screen-reader-first): pref adds toolbar at top of thread: Next reply, Replay, Latest quiz, Follow-ups, Read as plain text; sets aria landmarks/heading semantics on rows (role article, aria-label "Zivo reply N"), single polite live region for complete replies (suppresses noisy mutation announcements by setting aria-live off during streaming and announcing at end), focus tracking outline class `.zl-torch-focus`; shortcuts Alt+Down/Alt+R. Ensure keyboard-operable.
- Heard That Right?: wrap `window.doChat` (or commitLiveBubble path): when payload.voice===true && payload.text and pref heard_confirm (default on for dictation? maybe toggle default true when user enables Heard That Right in settings; don't block normal by default) -> show editable "Here's what I heard" card in composer with textarea + Send / Fix / Try again; only call original doChat after confirm; Send with edited text. Also fixed visual state strip for Listening/Thinking/Speaking/Your turn via body class & labels (shapes + text, aria-live). Provide pref `heard_confirm` default false? Add to prefs whitelist? Contract prefs lacks heard_confirm; agent may use localStorage-only `zivo-heard-confirm` default on? Better add prefs key? I'll add `heard_confirm` to contract allowed prefs. I'll note it.
- Math Out Loud: after ZLRich/ZivoMath render, find math elements (`.katex`, `.math`, or elements with data-tex) and add buttons: Speak equation (convert TeX to spoken words heuristic: x^2 -> x squared, fractions -> over, operators), Step explore if lesson.math_steps (array of {step, why}) or generic; Copy as Nemeth (simple mapping grades 1-2: digits/letters/symbols) copy; aria-label text. Users can click.
- Fair Check: wrap `window.buildQuiz` when pref fair_check or a per-quiz "Show what I know" button: add read-aloud question/options via ZL.speak, per-option speak buttons, "Narrow to two choices" removes two wrong options (leaving correct + one distractor), answer by voice (SpeechRecognition maps "A/B/C/D" or text match), retry, untimed label, saved accommodation note; never blocks normal quiz.
- Switch Path: pref switch_path renders a scanning highlight bar cycling focusable elements (messages actions, quiz options, composer buttons) every 1.2s; Space/Enter select, Back/Next step buttons; toggle from mode strip; ensure no trap when disabled.
- Open Door: Kids' Garden mode (pref kids_mode): body class zo-kids, playful card corners via CSS, hides upload/links? Keep upload? Contract prompt says no links/uploads; client disables upload button + hides advanced menus; PIN-locked exit modal (PIN stored localStorage hashed, default set flow) + "Hand to a grown-up"; server prompt via prefs. Call Mode (pref call_mode): full-screen "call" layout with giant controls, Start/End using existing enterVoiceMode/exitVoiceMode globals if present, slow/repeat buttons control playback rate, one question at a time, large-print recap; body class zo-call.
- Accessibility tests: ensure buttons have aria-labels and 32px+ targets.

## G. Integration performed by the main agent (not agents)

- `learning_blocks.py`: add LESSON parsing via chat_learning.normalize_lesson_block; include `'lesson'` key in parse result only when a LESSON block was seen; add chat_learning.lesson_instructions() to block_instructions().
- `tutor_app.py`: import chat_learning; set learning coach system prompt; append chat_learning.build_turn_context to learner_ctx; after parse capture lesson; after save call chat_learning.apply_turn + save state in session metadata; include `'lesson'` and `'learning'` in /api/chat JSON; stream partial marker regex includes LESSON; record quiz outcome hook.
- `tutor_harness.py`: add LEARNING_COACH_SYSTEM_FILE, set_learning_coach_system_prompt, pi_learning_coach_available, run_learning_coach.
- `web/index.html`: pass `lesson: j.lesson || null` to addAssistant on live chat; pass `lesson: m.lesson || null` on history hydration; load feature scripts via `web/features/loader.js`.
- `web/features/loader.js`: append `learning_chat.js` first, then `learning_visuals.js`, `learning_voice.js`, `learning_access.js`.
- `zivo_mcp.py`: add `learning_lesson_contract` tool if time (Tutor Protocol).
- Tests, README, docs matrix.

## Feature coverage checklist (all must be reachable)

Images: Tap-a-Part, Scrub-the-Mechanism, What-If, Voice-Synced Visual Narration, Snap and Mark, Field-Guide Plates, Mnemonic Scene Maker, Explain This Figure, Dial-a-Diagram, Whiteboard Co-Solve, Build-to-Learn Mini Labs.
Core: Lesson Contract, Mode pill, Hint Ladder, One-Step Board, Fading Ladder, Because-Cloze, Wait-Time Gate, Teach-Back Role Flip, Feynman Mirror, Defend It, Viva Room, Flaw Finder, Living Mark Scheme, Photo Proof, Rung Ladder, Misconception Microscope, Misconception Ledger, Cold-Open Pretest/Predict, I'm Lost Triage, Still Fuzzy Re-Encode, Prerequisite Gate.
Memory: Knowledge Spine/Mindscape, Remember-this-from-Tuesday, Style Autopilot, In Your Words, Code-Switch, Exam Radar/Spec Mode, Session Compass/Exit Ticket, Next-Step Scout, Memory Provenance.
Voice: Echo Arm/Shadow Coach, Wait For It, Barge-In/Steerable Speech, Walk and Recall, Two-Host Recap, Point-and-Speak, Say-It-Exam, Half-Baked Questions, Hum-Built Mnemonics, Whisper Class.
Inputs: Snap-to-Teach, Figure Lens, Syllabus-to-Study-Set, Page-to-Lesson Scan, Ink-to-Outline, Label-the-Diagram Quiz, Past Paper to Mock Exam, Lecture Highlight Reel, Margin Layer, Topic Watch.
Motivation: Three Things, Parked Questions, Rough Patch, Look How Far, Proofs Not Points, Teach-Back Postcard, One Block, Two-Tap Check-In, Question Swap.
Structures: Mindscape, Course Forge, Spec Mode, Ink Chat, Teach-Back Passport, Monday Call, Class Mode, Tutor Protocol.
Interleaving: Interleaved Detour, Transfer Bridge.
Accessibility: Focus Lane, Two-Lane Answers, Sound It Out, Thread Torch, Heard That Right?, Math Out Loud, Fair Check, Switch Path, Open Door, Straight Talk.
