# Code verification brainstorm - 2026-12-26

_Twenty read-only scouts reviewed the codebase and brainstormed features for one founder brief: "Show a piece of code and the learner checks whether it is right or wrong. No one is expected to write code anymore - AI writes code, people verify it." No code was changed and no tests were run. Ideas are merged, deduped and ranked below. The separate build contract lives in `docs/code_verification_spec_2026-12-26.md`. A follow-up expansion for live snippet generation, language choice and "fix it" tasks is in `docs/code_verification_live_fix_brainstorm_2026-12-26.md` and `docs/code_verification_live_fix_spec_2026-12-26.md`._

## The core gap found

The repo already has a `codereview` study block, but it can only express "this code is buggy, tap the buggy line(s) and explain":

- `_normalize_codereview` (`learning_blocks.py:755`) requires a valid `line` and `explanation`, so every snippet must contain a bug. There is no `sound`/correct branch.
- `evaluate_code_review` grades marked lines against that one span and accepts any explanation of 2+ characters (`learning_blocks.py:796-855`). `crEvaluateLocal` (`web/index.html:11476`) duplicates the same logic.
- `LESSON.flaw` renders a "No flaw - it is sound" button (`web/features/learning_chat.js:2451`), but the normalizer drops any flaw without `0 <= buggy < len(lines)` (`chat_learning.py:545-561`) and `_flaw_local` only rewards `choice == buggy` (`feature_learning_chat.py:783-807`). The sound answer can never win.
- The prompt demands "exactly one real bug" (`learning_blocks.py:1973`) and the UI says "Spot the bug" (`web/index.html:11517`). If every example is buggy, Zivo trains suspicion, not verification.
- `messages.code_reviews` JSONB (`history_db.py:1965`) already survives reload, sharing counts and the review ledger, but has no confidence, timings, bug-family tag, explanation score or attempt trail. `save_code_review` locks solved/revealed forever (`history_db.py:4082`). Edit/regenerate wipes state (`history_db.py:6332`).

So the feature is not a reskin: it needs a **verdict-first, sound-and-buggy** code check that grades the reason, keeps code as data, and plugs into the existing state and learning chat instead of building a parallel store.

## The 12 bets (ranked)

### 1. Verdict-first "Right or Wrong?" check (the must-ship)
Ask "Is this code right, or does it have a bug?" before "where is the line?". One card, neutral title and prompt, with three actions: **Looks right**, **Has a bug**, **Not sure**. Optional confidence strip: **Sure / Mostly / Guessing**.
- Buggy branch: line marking arms; learner marks a line or range and explains what goes wrong and what should happen instead.
- Sound branch: marking stays off; learner explains why the code is sound and which invariant or check proves it. Marking lines on a sound item is a false alarm, tracked as a positive-control error.
- "Not sure" is a door, not a failure: offer Hint, a descriptive line-by-line trace that never reveals the answer, or Park for later.
- Mix roughly 35-50% sound snippets across a session and never show more than two of a kind in a row. Prompts describe intended behaviour and preconditions only; never "Find the bug", never assume a bug in the title, prompt or comments.
- Backend: add an additive `verdict: "buggy" | "sound"` field, optional `line`/`line_end`/`fix` for sound, and update both evaluators. Legacy blocks with `line` default to `buggy`. Fix `LESSON.flaw` so sound/flawed is a real branch.

Why: directly matches the brief and removes the always-buggy base rate that causes over-flagging of correct AI code. Where: `learning_blocks.py`, `chat_learning.py`, `feature_learning_chat.py`, `history_db.py`, `tutor_app.py`, `web/index.html` `lbBuildCodeReview`, `ledger_db.py`.
Risk: sound snippets authored by the same LLM can be accidentally buggy; requires the independent gate in bet 3.

### 2. "Why?" is the grade, not a 2-character afterthought
A solved verdict requires verdict + correct location (when buggy) + an accepted reason. Grade 2-4 expected ideas (trigger, consequence, fix/invariant) with a deterministic, lenient local coverage matcher and an optional Pi debrief that can explain but cannot flip pass/fail. Reject filler like "xx"; accept paraphrase, short correct answers and spoken transcripts. Multi-step follow-ups: **Ask for the test** (smallest failing input), **Let me fix it** (pick the minimal fix among 3-4 options), **Now say the fix** by voice, or **Teach it back** for sound code.

Why: today a lucky tap wins; verification is causal reasoning, not finger-pointing. Where: `evaluate_code_review`, `save_code_review`, `api_code_review`, `crEvaluateLocal`, reuse `chat_learning.grade_teachback_local` and coach JSON patterns. Acceptance: exact line + "it is wrong" returns "line right, explain what goes wrong" and does not lock; exact line + "len is one too big, last index is len-1" solves.

### 3. Trustworthy exercise supply: curated deck + independent check, no arbitrary execution
Three layers:
- **Curated Verify Deck first:** 24-30 hand-vetted Python, JavaScript and SQL cards tagged with level, language, bug family, mental model, expected verdict, lines, reference why, key points and fix. Include 6+ clean controls and paired source->sink->control security examples.
- **Mutation-backed taxonomy:** start from a correct reference + spec + small witnesses; apply a named mutation or none. Closed families: boundary/off-by-one; null/empty/type; operator/condition; state/mutation/aliasing; async/order; numeric/text; API contract; security; review-only. Review-only nits (dead code, style) never flip a verdict.
- **Independent static verification gate:** after generation, a second isolated Pi call sees only language, intended spec, code and declarative input->expected checks, and returns verdict, root-cause lines and confidence. Ship only on agreement at high confidence; one repair try, then downgrade to a concept quiz or plain teaching. Never label a snippet "executed" or "proven"; copy says "static check" or "as far as these checks go". Store verifier version/result metadata. Add a selective "Report a wrong snippet" action.

**No Run button in v1.** The sandbox scouts were clear: executing AI or learner code server-side without a real OS sandbox is remote code execution; browser execution runs untrusted code on the learner's device. SQL is the only runner that already exists in a read-only SQLite authorizer (`sql_playground.py`), so a narrow SQL proof lane may follow behind a flag, but not a general Python/JS runner.

Why: a hallucinated bug misgrades learners and poisons review. Where: new golden corpus fixtures + tests, `block_instructions`, post-parse gate in `tutor_app.py`, `chat_learning.py` coach kinds. Acceptance: a golden corpus with buggy and clean fixtures is a CI gate; ambiguous/multi-bug/style-only cases are rejected before they reach a learner.

### 4. Review ladder, bug-family mastery and spaced re-verification
V1 scope is **Python, JavaScript and SQL** (plus read-only SQL proofs), not every language in `_CODE_RE`. Structure progression as a path-native ladder: Spot (4-8 lines), Trace (8-15 lines), Diagnose/Fix (pick a fix), Sound-or-buggy (12-20 lines), and a later 30-40 line PR capstone composed of linked excerpts. Tag every block with a small `bug_family` / `skill` enum and difficulty tier.
- Feed outcomes into the existing review queue and mastery path: wrong/missed -> needs review; exact first try -> a spaced re-verification with a **fresh twin snippet** of the same family (different names/context/language), not the identical card. Two clean twin solves retire the pattern; a later miss reopens it.
- Add bug-family nodes to the Knowledge Spine and a compact bug-aware weakness summary in exit tickets, next-step chips and One Block warm-ups.
- Record first-try vs hinted vs revealed; one exact solve is "verified once", not mastery.

Why: current `code_reviews` stats are only solved/wrong/revealed counts; nothing knows "missed off-by-one 3 of 5". Where: `ledger_db.py`, `review_scheduler.py`, `keep_learning.py`, `chat_learning.py` state/context, `history_db.mastery`. Do not build a second SRS store.

### 5. One code reader: range marking, accessibility, mobile and fix diff
The current card is mouse-first: each line is its own tab stop, arrows only move focus, no range marking, labels erase indentation at 140 chars, controls hide while focused, color carries much of the state, code stays 12.8px, and `white-space:pre` forces panning on a 280px fold. One shared snippet reader can fix all of this:
- Two-anchor range marking: tap line A then B to mark A..B; Shift+Arrow extends; Space/Enter toggles; Home/End jump; roving tabindex (one tab stop for the grid); full line in the accessible name including indent; live announcement only on explicit toggle.
- On Check/Reveal move focus to the result heading; keep line buttons inspectable and use `aria-disabled` rather than removing the focused control; preserve the learner's marks on reveal with distinct icon+word badges ("your mark" vs "bug line" vs "not here"), not hue alone.
- Wrap toggle (default on for <=480px or very long lines), hanging indent, 44px line targets on coarse pointers, reading-comfort scaling including code, forced-colors/high-contrast rules, syntax tint optional.
- Neutral toolbar: normalized language badge (Python/JavaScript/SQL), Plain toggle, Copy raw code, "Hear code" button.
- Solution view: why + key-point check + one fix shown as unified diff (computed locally, small LCS) with +/- glyphs; optional inline `trace` notes after lock.
- Mobile verdict controls stay reachable (sticky strip inside the card under 640px) and result is announced without page jump.

Where: replace/centralize `lbBuildCodeReview` rendering (or additive `web/features/learning_verify.js` + CSS loaded by `loader.js`) while keeping the existing `.cr-card`/`code_reviews` state and history hydration. Avoid three divergent readers (chat card, ledger replay, Flaw Finder plain lines).

### 6. Voice-first code check, not a voice code editor
An audio loop for active cards: Zivo narrates 4-8 lines in concise code-speech while highlighting the current line; learner says "looks right", "mark line three", "unmark line three", "read line four", "slower", "why line four?", "check it". Before submitting by voice, read back marks and reason and ask "check it, change it, or say it again" - never silently submit a guessed parse. Spoken explanations are transcribed into the editable textarea (Heard That Right? pattern), graded leniently for wording. After solve: "Now say the fix" in plain words, optional boundary follow-up. Barge-in works during narration and feedback (wait/slower/back/example/pause/resume). Spoken-form normalizer handles line numbers/homophones only, never rewrites explanations. No voice entry of raw code syntax; code comes by paste/upload/text.

Why: Zivo is voice-first, but today's prompts suppress speaking code entirely and the card is tap+type only. Where: `web/features/learning_voice.js`, `voice_commands.py` + JS mirror, existing `/api/tts`, `learning_chat.js` `recordSpeech`. Voice is progressive enhancement; touch/keyboard remain complete.

### 7. "Check the AI" desk: paste, upload, screenshot, link
Meet the brief literally: learners bring AI-written code (or their own) and must judge it before seeing Zivo's review. Add a "Check code" entry to the composer/tools:
- Paste a snippet or another assistant's answer; parse fenced code candidates, separate claimed behaviour from actual code, cap blocks, treat as untrusted data.
- Upload code files as first-class lossless `code` (accept `.py/.js/.sql/...`, preserve tabs/indent/original line numbers; today `upload.js` rejects them even though backend `_looks_like_text` could read them).
- Screenshot/photo "Snap code": OCR reconstruction shown side-by-side with the image, low-confidence tokens highlighted, editable, require "Confirm code" before any review.
- GitHub blob/Gist/raw URL lane with path/ref/commit provenance and original line numbers; snapshot the file, one file at a time.
- Review window slicer: 20-line cap means split large files on def/class/function/SQL boundaries and keep origin line numbers.

Learner commits a verdict first (Sound / Bug / Unsure) and a short why; then Zivo shows its review and where they differ. Never auto-post an AI bug list first: that makes verification passive and pressures Zivo to invent bugs in correct code. Store drafted review state in learning-chat metadata; attempts in `messages.code_reviews` JSONB; no schema change. Risks: OCR distortion, prompt injection, huge files, copyright/proprietary code warnings.

### 8. AI-era review workflows beyond one snippet ("Review Desk" phase 2)
Single-snippet right/wrong is the wedge; the durable skill is reviewing what an AI actually hands over:
- **Would you ship this diff?** A 2-3 criterion ticket, compact diff, CI summary; learner commits ship/hold/ask, marks suspect lines, tags risk (requirement, logic, edge, security, deleted test, hallucinated API, scope), requests one check; key hidden until commit.
- **Green suite, broken proof:** test-sabotage scan (deleted assertion, skipped test, weakened expectation, over-mock) plus one legitimate refactor.
- **Requirements trace:** mark each acceptance criterion met / unmet / unproven with evidence, and write one PR question ("where + concern + proof needed").
- **Ask for the test:** pick or write input + expected result + why CI misses it; no execution needed.
- **Hallucinated API check:** label claims supported / contradicted / unverified, choose the cheapest next check (docs, help, type check, minimal call, test, ask author).
- **Edge-case grid:** pick boundary inputs (empty, zero, one, duplicate, huge, null/type, Unicode/timezone, permission) and name the missed class.
- **Security blast-radius triage:** name the trust boundary, pick a risk tag and minimal safer action or "stop and verify with owner"; no exploit writing.

This later generalizes to a subject-agnostic "Check the work" card unified with Flaw Finder (math steps, science/history claims) while code stays the first surface. Phase 2 only; each mode needs its own curated answer key and ambiguity policy.

### 9. Memory: bug-pattern ledger, attempt tape and calibration
- After a miss or reveal, one-tap confirm a bug-family tag ("bounds/off-by-one, equality/assignment, null, mutation, async/order, trusted-code, other"). Upsert `code:<lang>:<tag>` into existing `prefs.learning.misconceptions`, inject at most two active patterns into the next turn and next snippet choice, show a small "Why this snippet?" provenance row. Require learner confirmation and repeated evidence across distinct snippets; decay/retire after clean twin solves; never diagnose from one miss.
- Attempt tape: append bounded per-attempt records `{marked, reason, status, at, confidence, tag}` (cap 6-8) so learners and reports can see "marked line 4 twice, then line 6"; keep legacy fields. Add `v`, fingerprint (`fp` of code+lines+language), `first_at`, `last_at`, `hint_used`, `fix_seen`. Update `clean_code_reviews` or new fields are silently dropped.
- Confidence before verdict plus private calibration receipts ("sure and missed 3 of 5" at n>=3); never shame, never affect score.
- Code verification profile: languages attempted, active families, helpful repair style ("trace first", "show the fix"), editable, one cache-safe context line. No raw code or explanations in prefs.

Where: `clean_code_reviews`, `save_code_review`, `evaluate_code_review`, `chat_learning.apply_turn`/`build_turn_context`, `learner_style.py`, Profile/Map UI, `ledger.js`.

### 10. Motivation without a second arcade
- **Verification of the Day:** one optional 2-minute right-or-wrong snippet in the session strip (rotating sound/buggy, 5-12 lines), reason required, skip/dismiss allowed, offer a fresh twin later. Local-date keyed in `prefs['learning'].verify`. Not a streak.
- **Confidence without shame:** Sure / Wobbly / Guess inline; calibration feedback is private and neutral ("Sure and missed - this is a common trap").
- **Sneaky-miss dignity:** after a second miss or reveal, grounded micro-repair: what was right, the hidden assumption in one sentence, then smallest hint / easier twin / 20-second breather (reuse Rough Patch).
- **Proofs on transfer, not per solve:** a solve gives a private "checked" mark; one fresh same-family transfer snippet with a correct verdict and reason earns one proof and the learner's quote. Revealed answers earn no proof.
- **Share the catch, not the tally:** optional postcard with the learner's "how I checked" line and "Want to check one?", no accuracy total, no public table.
- Can fold into a 15-minute One Block (warm-up 3 / new idea 8 / verify 4), compass, Three Things and exit ticket. No verify streak pressure, points, decay, leaderboards or sad icons.

Where: `feature_learning_chat.py` actions, `chat_learning.derive_suggestions`, `learning_chat.js` session strip, `prefs['learning']` JSONB; proposals only.

### 11. Classroom, sharing, MCP and Tutor Protocol
- **Bug-class rollup for Class Mode and parent digest:** tag every block with `bug_class`/`topic`; Class Mode assignment "Check the AI" shows verdicts, false alarms and reason marks; class digest says "weak: off-by-one (2)", counts only, never raw code or transcripts. Add one-tap "Log this review" in the card; assignments panel with Start / Copy hand-out / Edit.
- **Printable worksheet:** numbered snippets + "Buggy line(s): __ / Why: __" with an optional teacher key page (print CSS, no deps).
- **Spoiler-safe MCP:** `zivo_chat`/`zivo_get_session` currently return raw `codereview` blocks including `line`, `explanation`, `fix` to every MCP host. Redact these until solved/revealed; `zivo_code_review` returns state; add code-review workflow to `GUIDE_MARKDOWN`; add missing route rules in `api_tokens._ROUTE_RULES` for `/api/learning/lesson` (currently default-denied for scoped tokens).
- **Tutor Protocol `verify` mode:** `GET/POST /api/learning/lesson` and MCP `zivo_learning_lesson` return a code-review check with the answer key stripped; a grade call re-derives deterministic grading from a seed. Move `tutor_protocol_plan` output toward one resumable `check` object.
- **Share report counts only:** `sharing.py` projections already have solved/wrong/revealed counts but rendered report/CSV omit them; add a "Verifying code" section only when total > 0, with small-N suppression. Fix fork double-counting and report windowing by attempt timestamp.
- Do **not** build a multi-account classroom gradebook / Google Classroom OAuth sync / LMS in this feature. Class Mode is a manual single-workspace gradebook today.

### 12. Positioning, naming and honesty
Umbrella name **"Check the AI"**: "AI wrote it. You check it. Right or wrong, say why." Card title **"Right or Wrong?"** (or "Check this code"), action label for the bug path **"Spot the bug"**. Retire visible "Code review" jargon on learner surfaces. Compare copy: ChatGPT/Claude generate; Zivo makes the learner judge. LeetCode/HackerRank prep interviews; Mimo/Codecademy teach syntax; Zivo verifies school/exam work by voice and shows why. Say "AI drafts, you judge", not "no one writes code" to learners whose exams still require writing it. Never sell exam-board endorsement: call it exam-aware practice, support Python/JavaScript/SQL first and record demand for Java/HTML/CSS/others instead of claiming coverage.

## Fast starts (small, high leverage)

1. **Fix the sound branch already promised by Flaw Finder** (S): allow `buggy: -1` / `verdict: sound` in `LESSON.flaw`, reward "No flaw" with a reason, update `mountFlawCard` tests.
2. **Verdict-first codereview block + both evaluators** (M): `verdict` field, optional line for sound, `key_points`/reason gate, legacy default buggy; mirror in `crEvaluateLocal` and `crNormalizeState`.
3. **Neutral prompts and balanced sampling** (S): rewrite `block_instructions`/`SYSTEM` examples to "does this meet the spec?", 35-50% sound target, ban answer leaks in captions/comments; never auto-speak code or verdict.
4. **Curated Verify Deck** (M): 24-30 cards, 35-50% clean controls, bug-family tags, paired secure/insecure examples.
5. **Explanation gate with local fallback** (M): concept coverage from `key_points`, filler rejected, Pi coach only as optional debrief, never flips pass/fail.
6. **State v2 fields and consumers** (M): confidence, timings, fingerprint, trail, `hint_used`, explanation score; update `clean_code_reviews`, report windowing, edit/regenerate carry-forward; proof on transfer only.
7. **Independent static verifier + report action** (M): blind second Pi check, agreement required, one repair then downgrade, report button, kill switch.
8. **Code reader pass** (M): range marking, keyboard roving grid, focus-safe result, wrap/mobile, preserved marks on reveal, non-color badges, raw Copy.
9. **Spoiler-safe MCP + Tutor Protocol route rules** (S): strip answer keys from chat blocks, add `/api/learning/lesson` token rules.
10. **One card, one store** (S principle): extend `.cr-card` and `messages.code_reviews`; do not add a second verdict/state store in lesson metadata.

## Suggested build order

- **Wave A (make the core true):** verdict-first block (sound + buggy), fix `LESSON.flaw` sound, reason gate with lenient local matcher, neutral prompt + TTS hygiene, curated deck + golden corpus/CI, independent static verifier, state v2 + spoiler-safe MCP. Ship with 35-50% sound cards.
- **Wave B (make it teach):** bug-family tags and mastery/twin review, confidence + calibration, verify card accessibility/mobile/range marking, voice loop, "Why this?" provenance, Verification of the Day and transfer proof, report button.
- **Wave C (make it useful beyond curated cards):** Check-the-AI desk (paste/upload/OCR confirm/AI answer extractor), SQL proof lane behind flag, Classroom worksheet + digest, Review Desk diff/ticket and ask-for-test modes, subject-agnostic Check the Work unification.
- **Never (for this feature):** code editor/runner/sandbox by default, syntax courses, interview prep, multi-file IDE, code-writing tasks, LMS/OAuth gradebook, verify streaks/points/leaderboards, executing AI code to label it "verified".

## The 20 scouts at a glance

| # | Lens | Top pick | Other standout ideas |
|---|---|---|---|
| 01 | Learning science | Verdict, Confidence, Reason (VCR) card; sound and buggy both first-class | Bug-or-nothing twin pairs; bug-family tag; fading verification ladder; "what test exposes it?"; deliberate ambiguity / "not enough info" |
| 02 | In-chat UX | Verdict-first card: Looks right / Has a bug / Not sure then line+why | Confidence chips; one-tap Debrief with Zivo; Not Sure -> hint/trace/park; neutral twin wording; voice verdict; sticky mobile verdict; fix-it follow-up |
| 03 | Bug taxonomy | Mutation-backed, taxonomy-typed cards with spec + witnesses | Two-axis catalog; multi-bug cards (0-3); verify ladder triage/locate/explain/repair; blind second pass; fair certified alternate lines; balanced clean share |
| 04 | AI-era review skills | Review Desk: ticket + diff + CI, commit ship/hold/ask | Sound / buggy / not-enough-evidence slates; ask for the test; test-sabotage scan; requirements trace; hallucinated API check; edge-case grid; security triage; blind-spot ledger |
| 05 | Curriculum scope | Path-native Review Ladder for Python/JS/SQL | Sound-or-buggy habit; bug-family skill tags; exam-aware lenses not board claims; explanation grading; 40-line PR capstone from linked excerpts; gate language expansion |
| 06 | Verification engine | Tiered "verified as far as checked" engine + grounded explanation grading | SQL proof lane via existing read-only runner; safe Python static/AST micro-eval; opt-in OS-sandboxed subprocess only later; sound/ambiguity representation; verification provenance; predict-then-verify test chips; fallback ladder |
| 07 | Pi pipeline | Verdict-first codereview v2 behind independent Pi proof gate | Two-branch schema + checks as witnesses; routing matrix codereview/flaw/quiz/teach; trigger-gated compact prompt; speech hygiene; repair once then downgrade; score both branches; balanced branch schedule; fix LESSON flaw sound path |
| 08 | Mastery/adaptive | Bug-class verification loop feeding mastery, SRS, next step, exit ticket | Clean twins; delayed re-verification of solved snippets; reason-aware roadmap updates; bug-class spine nodes; persistent adaptive difficulty; grade explanation; filter codereview from text rung/Monday until supported |
| 09 | Memory/personalization | Code-bug pattern ledger loop with learner-confirmed tags | Attempt tape; verdict trials and rubber-stamp detection; confidence calibration signature; "Why this snippet?" provenance; twin resurfacing; profile signature; checklist and repair menu; evidence-based retirement |
| 10 | Voice | Audio code-review loop read -> judge -> mark -> read back -> check | Right/wrong verdict voice flow; meaning-graded spoken why; code speech phrasebook + line parser; read-back before locking; barge-in during narration; audio-only trace walkthrough (<=8 lines); say-the-fix repair round |
| 11 | Code presentation | `zl-snippet` code reader with two-anchor range marking | Verdict-first frame; wrap/fold rules; Plain toggle + honest per-language highlighter; Copy raw; inline trace notes after lock; unified fix diff; preserve marks on reveal; normalized badge; one reader everywhere |
| 12 | Persistence/exports | Attempt-stamped fingerprinted code_review state | Preserve verdicts across edit/regenerate/fork; report semantics and hint-rate; export parity (markdown, study note, Anki); shareable challenge via notes; one source of truth with Learning Chat v2; retention tests; Tutor Protocol state |
| 13 | Bug & security catalog | Vetted "Verify This" deck tagged by level, language, bug class, misconception | Why gate; positive controls ("is this actually fine?"); source-sink-control pairs; bug-class triage; AI-code red flags; progression by mental model; multi-issue diff with false-positive penalty |
| 14 | Classroom/protocol | Bug-class tagging + verification evidence rollup | Tutor Protocol verify mode + stateless grading; spoiler-safe MCP; Class Mode launchable assignments + "log this review"; printable worksheet; challenge postcard; copy-for-Classroom hand-out; MCP class tools; report share section |
| 15 | Accessibility | Verifier access layer: one keyboard/AT contract for both cards | Line grid without mouse (roving tab, Shift range, spoken indent); focus-managed verdict; code scaling + wrap at 280px; "say what's wrong" voice; Straight Talk/two-lane for card content; Focus Lane includes card; non-color/forced colors; hint ladder; claim-check alternate view |
| 16 | Motivation | Verification of the Day | Confidence without shame; sneaky-miss micro-repair; proof on transfer; Verify Block/compass/exit ticket; next-step neighbor chips; share the catch not the tally; soft verification rhythm (no streaks) |
| 17 | Safety/sandbox | Static-only verification with deterministic verdict (no execution) | Independent snippet vetting gate; secrets/PII/copyright screen; prompt-injection quarantine for code-as-data; rationale-first deterministic grading; rendering/link/Unicode hardening; provenance + report + kill switch; sandbox only as separate service if ever |
| 18 | Input sources | "Check Code" desk with verdict-first review | Code files as first-class lossless `code`; OCR "Confirm code" gate; GitHub/Gist resolver with pinned provenance; "verify this AI answer" extractor; own-code sound/bug/unsure; "did the fix fix it?" diff; review-window slicer; voice for intent and explain-back only |
| 19 | QA/metrics | Golden code-review corpus as a CI gate | Mutation matrix + client/server parity; env-gated live Pi proof; explanation rubric calibration; privacy-safe telemetry/timestamps/confidence; browser QA matrix (clean, ambiguous, offline, voice, a11y, leak, 280px); generation lint log-only rollout; feature flags; isomorphic transfer check |
| 20 | Positioning/roadmap | "Check the AI" - AI wrote it, you check it, say why | "Right or Wrong?" sound items + confidence; why by voice; paste-the-AI-answer desk; subject-agnostic Check the Work; exam mark scheme + Class Mode; proofs and spaced review not streak points; landing/compare wedge |

## Contrarian warnings that survived every lens

- Do not build a bug-hunting game. Sound snippets, "Looks right" and false-alarm stats must ship with the bug hunt or Zivo will train learners to invent bugs in correct AI code.
- Do not let Pi generate and Pi grade with only the line number as truth. Every shipped block needs a golden fixture / blind static agreement; ambiguous snippets are rejected or turned into plain teaching.
- Do not add a Run button, an editor, a code playground or a second state store. This is a reading-and-judgment feature inside learning chat, not a bootcamp or IDE.
- Do not duplicate the card. Extend `lbBuildCodeReview`, `code_reviews` JSONB, `ledger_db`, exports and history hydration so every surface agrees.
- Do not grade a verdict on a two-character explanation. Verdict alone is a coin flip; the reason and one follow-up are the learning.
