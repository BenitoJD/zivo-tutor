# Live code-check quality pipeline

Zivo's live code-check path is optimized for quality first. Each Pi call and the
whole live author+verify turn have wall-clock safety budgets
(`ZIVO_VERIFY_CALL_TIMEOUT`, default 120 s per call, and
`ZIVO_VERIFY_GEN_BUDGET`, default 120 s per turn) so a slow or cancelled request
always falls back quickly instead of leaving the learner on the code-gen
placeholder; the learner can still stop it with the normal cancel control, which
now reaches ETA worker jobs too.

## Thinking and stages

- `VERIFY_THINKING = "high"` is used for every live code-check Pi call:
  - `code_generate`: compact task-specific author prompt with explicit
    self-checking instructions and exact JSON shapes.
  - `code_verify`: stage 1 blind correctness check. It sees only language, task,
    contract and shown code. It must return a concrete `failing_input`,
    `expected` and `actual` for `buggy`, or concrete `edge_cases` for `sound`.
  - `code_verify_meta`: stage 2 metadata check. It verifies witness checks,
    explanation, key points, traces, canonical and accepted fixes, distractors
    and why points against the contract and reference code.
  - `code_pick`: critic that compares two verified candidates for Challenge
    cards and scores clarity, unambiguity, bug quality and freshness.
- Pasted-code review uses the same split: `code_review_paste`, then stage 1,
  then stage 2, all at `high` thinking.
- Starter and Standard cards return the first card that passes both stages.
  Challenge (`stretch`) cards generate two verified candidates (up to four
  author attempts total), ask `code_pick` to choose the stronger one, and fall
  back deterministically if the critic is unavailable. Set
  `ZIVO_VERIFY_BEST_OF=0` only if you intentionally want to disable best-of-two.
- Mutation `from` and `to` are normalized as single-line fragments so model
  indentation in the replacement cannot create an accidental second bug.

## Quality metrics

`code_verify.live_quality_metrics()` returns an in-memory copy of counters:
`live_cards_ok`, `live_cards_failed`, `live_seconds_total`, `author_calls`,
`author_rejects`, `core_checks`, `core_rejects`, `meta_checks`, `meta_rejects`,
`best_of_runs`, `best_of_candidates`, `critic_calls`, `critic_picks`,
`critic_fallbacks`, `reject_reasons`, `by_level` and `last`. Each successful or
failed live generation also logs a structured `[code_verify] live generation`
line with level, attempts, candidate count, critic use and elapsed seconds.

## Small evaluation set

`qa_fixtures/codereview_quality_eval.json` contains six fixed generation specs
covering intro/core/stretch, check/fix, sound/buggy, Python, JavaScript, Java
and SQL. Validate it without model calls:

```bash
python3 scripts/eval_codereview_quality.py
```

Run real Pi generation and check the thresholds before a rollout:

```bash
ZIVO_EVAL_LIVE=1 python3 scripts/eval_codereview_quality.py --runs 1
# or
python3 scripts/eval_codereview_quality.py --live --runs 1 --out /tmp/code_quality.json
```

The summary reports acceptance rate, language/task/verdict match rates, trace
rate, average checks, duplicate rate, average and p95 seconds, per-result
failures, and a snapshot of live quality metrics. The default gates are in the
fixture: acceptance at least 0.8, verdict match 1.0, duplicate rate 0.0; CLI
flags can override them for experiments.
