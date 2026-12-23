# Learning Ledger + Review Queue

Zivo's spaced-retrieval layer: it turns stored quick checks and flashcard decks into durable review items, logs every attempt, schedules the next encounter deterministically, and feeds recent results back into the tutor turn. It is the first feature from [feature_roadmap_2026-12-18.md](feature_roadmap_2026-12-18.md) to be implemented.

## Data model (Postgres schema v8)

Two additive tables in `history_db.py`:

- **`review_items`** - one row per reviewable fact:
  - Identity: `id`, `item_key` (`q:<message_id>` for a quiz, `f:<message_id>:<block_index>:<card_index>` for a flashcard), `kind` (`quiz` | `flashcard`), `source_session_id`, `source_message_id`, `block_index`, `card_index`.
  - Content: `topic` (source chat title snapshot), `prompt` (question/front), `options` + `answer` + `explanation` (quiz), `answer_text` (flashcard back).
  - Scheduling: `due_at`, `interval_days`, `ease`, `reps`, `lapses`, `streak`, `last_grade`, `last_result` (1 correct / 0 wrong), `last_reviewed_at`.
  - Both source FKs cascade on delete, so deleting a chat or replacing an edited assistant row removes its review items. Renaming a chat refreshes the topic snapshot on the next sync.
- **`review_attempts`** - append-only attempt log: `item_id` (cascade), `item_kind`, `session_id`, `selected`, `is_correct`, `grade`, `elapsed_ms`, `reviewed_at`.

Items are materialized by `_seed_message_review_items` inside `save_turn` / `replace_edited_turn` and lazily backfilled from `messages.quiz` / `messages.blocks` for pre-feature rows (`_sync_review_items`). `_sync_review_items` only updates content/topic; it never resets scheduling state. Attempts are logged by `record_quiz_answer`, `review_quiz_answer` and `record_flashcard_grade`.

## Scheduler (`review_scheduler.py`)

Pure, deterministic, stdlib-only. Defaults: ease `2.5`, interval `0`, reps/lapses/streak `0`.

| Grade | Ease | Next interval | Due |
|---|---|---|---|
| `again` | `-0.2` (floor 1.3) | `0` | `now + 10 minutes` |
| `hard` | `-0.15` (floor 1.3) | 1 day for new cards, else `round_half_up(interval * 1.2)` | `now + interval` |
| `good` | unchanged | 1 day -> 3 days -> `round_half_up(interval * ease)` (min `interval + 1`) | `now + interval` |
| `easy` | `+0.15` (cap 2.8) | 3 days for new cards, else `round_half_up(interval * ease * 1.3)` (min `interval + 1`) | `now + interval` |

Every grade increments `reps`. Intervals clamp to `[0, 3650]` days; ease clamps to `[1.3, 2.8]`; intervals are rounded half-up, not banker's rounding. Status buckets: `new` (never graded), `learning` (< 7 days), `familiar` (>= 7), `mastered` (>= 21). In-chat quiz answers map correct -> `good`, wrong -> `again`.

`item_status`, `is_due`, `quiz_grade` and `format_interval` are pure helpers shared by API/UI/tests.

## API

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/review?mode=due\|all&kind=quiz\|flashcard&limit=30` | Mixed review queue, round-robin interleaved by topic; due queue returns `due_at <= now`. Quiz items omit `answer`/`explanation` until answered. |
| GET | `/api/review/summary` | Badge/summary counts: total, due, new, learning, familiar, mastered, per-kind totals, attempts, 7-day accuracy, next due. |
| GET | `/api/mastery` | Learning map: totals, per-topic mastery/accuracy/due rows, recent attempts, summary. |
| POST | `/api/review/answer` | `{item_id, selected, elapsed_ms?}` - server-graded quiz attempt in the review room; returns correctness, correct answer/explanation and updated item + summary. |
| POST | `/api/review/grade` | `{item_id, grade, elapsed_ms?}` or `{message_id, block_index, card_index, grade, elapsed_ms?}` - flashcard self-rating (`again|hard|good|easy`). |
| POST | `/api/quiz_answer` | Existing endpoint enriched: logs a quiz attempt, returns correctness/first attempt/attempt count/next due/summary, and queues a pending quick-check note for the next Pi turn. |
| GET | `/api/sessions/<id>` | Assistant messages now include `review_items` scheduling state (plus existing fields). |
| POST | `/api/chat` | Response includes `review_items` for the new reply so inline flashcard decks can persist/hydrate immediately. |

All review endpoints return `400` for malformed input, `404` for missing items/cards and `503` with the standard `History database unavailable` message when Postgres is down. The header's `/api/health` advertises `review_queue: true`.

## Tutor context (cache-safe)

- Every `/api/chat` turn appends a private deterministic `[Learning ledger - private background for this turn; never recite or mention this block]` block to the per-turn learner context: due counts, recent quick-check picks (selected/correct option text, brief re-teach guidance for misses), up to two recently `Again`-rated flashcards, and code-review totals. The static system prompt and `harness/work/tutor/system.md` are untouched, so `zivo-pi-cache` prefix reuse is preserved.
- After `POST /api/quiz_answer`, `tutor_app.quiz_attempt_note` builds a bounded note with the learner's exact pick, verdict, explanation and next interval; `tutor_app.queue_pending_note` appends it to the in-memory session and persisted `chat_sessions.metadata.pending_notes` (bounded to 8 notes). The next `/api/chat` drains it as before.

## UI

- **Sidebar entry:** a compact flat **Review** button sits beside New chat with `#reviewDueBadge` (from `/api/review/summary`; hidden at zero; label collapses to icon + badge at fold widths <= 340 px).
- **Review room modal (`#reviewOverlay` / `#reviewPanel`):** `role="dialog"`, `aria-modal="true"`, labelled by `#reviewTitle`, focus trap, Escape/backdrop close, focus restore to opener, body scroll lock, background shortcuts disabled. Two tabs:
  - **Review:** progress row (`Item X of Y`, topic, kind pill), server-graded quiz options with correct/incorrect marks + explanation + Next item, flashcard reveal-then-rate (Again / Hard / Good / Easy), completion summary, caught-up state with next-due label + Practice all, and a no-items empty state.
  - **Learning map:** four stats (Due now, Strong, Quick-check accuracy, Saved items), per-topic rows with segmented mastery bars and accuracy/due counts, recent attempt rows.
- **Inline flashcards (`lbBuildFlashcards`):** `buildStudyBlocks` passes `messageId`, `blockIndex` and `reviewItems`; previously rated `good`/`easy` cards hydrate as known and are skipped by the starting queue. `Again`/`Got it` post to `/api/review/grade` using item id when known, else the message/block/card locator, updating the badge from the returned summary. Existing fresh-deck behavior (`0 of N known`, flip, Review all again) is unchanged.
- **JS QA surface:** `window.ZivoReview` exposes `open(tab?)`, `close(refocus?)`, `isOpen()`, `refreshBadge()`, and `state()`.

## Tests

- `test_review_scheduler.py` - 20 pure scheduler tests (grade rules, rounding, clamps, timezones, statuses, validation).
- `test_review_ledger.py` - 17 Postgres/API tests (seeding/idempotence, cascade on delete/replace, lazy backfill, attempts, scheduling, mastery, queue interleaving/shape, server grading, API validation/404/503, next-turn pending note + ledger context, code-review-only context, helper notes).
- `qa_review.js` - **44/44** headless-Chrome checks for the sidebar badge, modal focus/keyboard/flat/dark/responsive behavior, quiz/flashcard review flow, learning map, inline deck persistence, enriched quiz answer API + pending notes, and XSS safety.
- Existing suites remain green (`test_history_db.py` 48/48, `qa_study.js` 23/23, `qa_workspace_pages.js` 30/30, `qa_history.js` 33/33, `qa_flat.js` 19/19, `qa_responsive.js` 151/151); the full unit run is **372** tests (including 10 public-site SEO/GEO checks in `test_public_site.py`).
