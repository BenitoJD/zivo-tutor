# Code Sense: a five-minute verification drill

## One line

Look at a short snippet and its contract, choose the review finding that is
actually true, and learn why each other option is a trap. Five snippets, no
timer, no streaks, no code execution.

Code Sense is the default code experience inside **Check the AI** (Tools >
Code Sense (5 min), composer Study tools > Code Sense (5 min), or `Alt+V`).
The deeper in-chat code review card (verdict, mark the root-cause line, write
or say the reason, then fix) stays available and unchanged.

## Why this exists

The in-chat review card trains causal verification but is slow and heavy for
daily repetition. Code Sense is the fast recognition layer: four competing
review judgments per snippet, immediate misconception feedback, and a session
summary that names false alarms, weak bug families and calibration. Sound
cards are first-class so the drill does not train learners to invent bugs in
correct AI code.

## What the learner sees

1. **Start:** Tools or Study tools open Check the AI on the Code Sense drill.
   Language (Mix, Python, JavaScript, SQL) and level (Any, Starter, Standard,
   Challenge) selectors sit above the card and persist in `localStorage`.
2. **Card:** neutral title, contract, line-numbered snippet, a question, four
   options, optional confidence chips (Sure / Unsure / Guessing), Hint and
   Report.
3. **Check:** choose one option and press Check answer.
   - Correct: the card unlocks the explanation, key points, witness checks
     (declarative input -> expected strings, never executed), the correct
     option's rationale and a reference fix when the code is flawed.
   - Wrong: the chosen option is removed with the exact misconception behind
     it. The learner can pick again or Show answer. The correct option is not
     revealed yet.
   - Show answer: locks the card as revealed, unlocks the full card and does
     not count as a first-try catch.
4. **Session summary:** first-try calls, sound code caught, false alarms,
   items needing another look, weakest bug family, optional confidence check
   (shown only when at least three items carry confidence), all-time totals,
   missed-item review, Review misses, 5 more snippets and Done.
5. **Progress:** completed outcomes are stored in `prefs.learning.verify_drill`
   (bounded, no raw code or free text). The next session prefers unseen cards
   and previously missed bug families and excludes reported cards. Pending
   (unsolved) attempts never contribute to the public counts, family breakdown
   or calibration, so a wrong option cannot leak whether the card is sound or
   buggy through progress.

## Question types

| `question_type` | What the learner chooses |
|---|---|
| `verdict` | The correct review finding: sound with a reason, or buggy with the mechanism |
| `root_cause` | The line that causes the failure and why |
| `failing_input` | The call that exposes the defect, with the observed versus expected result |
| `minimal_fix` | The smallest safe change, or that no change is needed for sound code |
| `bug_or_nit` | Whether a specific review comment is a real defect for the stated contract |

All options are review judgments, not syntax trivia. Every option has its own
`why` rationale, and the correct option is never padded to be the longest.

## Curated deck

`qa_fixtures/code_drill_deck.json` holds 31 curated cards (12 sound, 19 buggy;
Python 10, JavaScript 10, SQL 11; 11 starter, 14 standard, 6 challenge).
Pure-data validation (`verification_core/drill.py:validate_deck`) enforces:

- at least 24 cards, 35-50 percent sound share
- at least 6 cards per language, 4 per level, 3 per question type
- four distinct options A-D, one valid answer, a rationale for every option
- no all/none-of-the-above options, balanced answer positions, no long-dash
  characters and no "find the bug" wording
- the correct option is not more than 1.45x the average distractor length
- sound cards have no fix and use `bug_family: none`; buggy cards carry a
  concrete family and reference fix
- root-cause and failing-input cards are buggy-only

No snippet is executed by the product. Witness checks are declarative text
shown only after the card unlocks. The `oracle` for option cards is labelled
`curated` with `ok: null`; a syntax parser is never presented as proof that a
snippet is semantically correct.

## Session builder

`verification_core/drill.py:build_session` picks cards from the deck using
bounded progress:

- 5 cards by default (clamped 1-10); 35-50 percent sound target (2 of 5),
  never three of the same verdict in a row
- at least one `minimal_fix` and at least one non-verdict card when the
  filtered pool allows; at most two cards of one question type when feasible
- Language and difficulty filters are honored; reported cards are excluded
- Unseen cards rank above seen cards; previously missed families receive a
  weakness bonus; ties are broken with seeded Gumbel noise for varied,
  repeatable tests

If a narrow filter cannot satisfy every soft constraint, the builder relaxes
question-type constraints first and still returns distinct cards without
duplicating any card.

## API

`GET /api/learning/verify_deck?domain=code&drill=1&count=5&lang=Python&difficulty=core`

- Returns `{ok, domain, cards, count, drill, progress}`.
- Without `drill=1`, `domain=code` returns the full spoiler-safe deck.
- Validation: `count` integer 1-10; `lang` Python, JavaScript, SQL or mix;
  `difficulty` intro, core or stretch; `verdict` sound or flawed.
- Cards never include `answer`, `why`, `correct`, `explanation`, `verdict`,
  `checks`, `key_points` or the reference fix before the card is solved or
  revealed.

`POST /api/learning/verify_check`

```json
{
  "domain": "code",
  "fp": "<card fingerprint>",
  "action": "check",
  "option_choice": "B",
  "confidence": "sure"
}
```

- Option cards accept `action` `check`, `reveal` or `report`, and require
  `option_choice` A-D for `check`. The card is resolved by `fp` or
  `card_index` against the curated deck; a raw client-supplied option card is
  rejected with 400.
- **State is server-authoritative.** A client `prev_state` is ignored for
  option cards; the server reconstructs the prior attempt from the stored
  `verify_drill.states[fp]` inside the locked prefs mutator. Forged
  `stage: done`, `status: solved`, attempts or option history cannot unlock a
  card, fake a first-try catch or race a concurrent tab.
- Wrong returns `status: wrong`, `reason: wrong_option` for every wrong option
  (never a sound/ buggy hint), the chosen option's `feedback.why` only, and no
  correct answer, verdict or defect family.
- Correct returns `status: solved`, `stage: done`, `first_try` true only when
  solved on the first attempt, the unlocked card, and `signed_proof: null`.
  Option cards never mint a signed proof from a single tap.
- Reveal locks as `revealed` and unlocks the card. Report adds the fingerprint
  to the bounded reported list and is returned as `reported: true`; the current
  card is not locked by reporting.
- Errors: 400 malformed choice/action/filter, raw option card or forged
  completed `prev_state` on a non-option card; 404 unknown card; 429 from the
  existing verify rate limiter. Non-option cards keep the existing
  verdict/mark/reason/fix behavior and proof minting, except that a client
  cannot hand in an already completed `prev_state`.

MCP (`zivo_mcp.py`): `zivo_verify_deck` gains `drill`, `count` and `lang`;
`zivo_verify_check` gains `option_choice` and accepts `action=report`.
Existing API token scopes already cover both routes.

## Persistence

`prefs.learning.verify_drill` is normalized by `chat_learning.normalize_prefs`
and bounded by `verification_core/drill.py`:

```json
{
  "items": {
    "<fingerprint>": {
      "language": "Python", "difficulty": "core", "question_type": "verdict",
      "family": "boundary", "verdict": "flawed", "first_try": false,
      "solved": true, "revealed": false, "false_alarm": false,
      "attempts": 2, "confidence": "sure", "last_at": "2026-12-31T08:10:38Z"
    }
  },
  "reported": ["<fingerprint>"],
  "states": {
    "<fingerprint>": {
      "status": "wrong", "stage": "judge", "attempts": 1,
      "option_choices": ["A"], "option_choice": "A", "option_correct": false,
      "first_try": false, "reason": "wrong_option", "confidence": "sure",
      "reported": false
    }
  },
  "updated_at": "2026-12-31T08:10:38Z"
}
```

Items are capped at 160 (newest retained) and reported fingerprints at 120.
`states` is server-only attempt state used to grade the next option; it is
stripped from `public_progress`, `/api/learning/prefs`, `prefs_set` responses,
learning state responses and MCP deck responses. Public progress items, counts
and family/calibration aggregates include only solved or revealed cards.
Once a card has been missed or revealed, a later first-try solve in a new
session does not rewrite that history; a missed card stays not-first-try for
weakness weighting. No new database table or migration is required.

## Files

| File | Role |
|---|---|
| `qa_fixtures/code_drill_deck.json` | Curated option deck |
| `verification_core/drill.py` | Deck loader, validator, session builder, progress |
| `verification_core/grading.py` | Option card projection, grading and feedback |
| `verification_core/plugins/code.py` | Code plugin adapter for Check the AI |
| `feature_learning_chat.py` | Deck/session GET and option grading POST |
| `chat_learning.py` | `verify_drill` preference normalization |
| `zivo_mcp.py` | MCP parameters for drill sessions and option choices |
| `web/features/agi_verify.js` / `.css` | Code Sense drill UI inside Check the AI |
| `web/features/learning_verify.js` | `startCodeSense` now opens the drill |
| `web/features/simple_study.js` | Tools label: Code Sense (5 min) |
| `test_code_sense.py` | Deck, grading, progress, session, API and MCP tests |
| `qa_code_sense.js` | Browser QA for the drill flow, spoilers, retry, summary, mobile |

## Non-goals

No code editor, compiler, runner, sandbox, Run button, syntax course, streak,
leaderboard, timer pressure, public accuracy table or signed proof from a
single option tap. Live-generated option cards are intentionally deferred;
the curated bank is the ground truth.
