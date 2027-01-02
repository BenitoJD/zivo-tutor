# MCQ quality rubric and evaluation

Research date: 2027-01-01.

The authoring pipeline has grounding, self-containment, uniqueness, expert review
and final verification layers. This note records the deterministic quality layer
that makes the MCQ makers consistently exam-grade rather than merely factually
correct, plus the catalog cleanup that removes items published before these gates.

## Research basis

- ACS multiple-choice item-writing guidelines: focused positive stems, parallel
  options, plausible misconception-based distractors, no all/none options, no
  grammar or length clues.
- ASC 2025 Item Writing Guide: cover-the-options stem test, one construct per
  item, homogeneous options, no subsuming options, no specific determiners,
  key does not stand out, distractors based on common errors.
- "The Art and Science of Item Writing" review (2025): content alignment, stem
  clarity, distractor plausibility and formatting consistency.
- "Quality Assessment Through Learning Engineering: An Evaluation Rubric of
  LLM-Generated Multiple Choice Questions" (2026): seven-category rubric covering
  answer correctness, distractor incorrectness, topic relevance, writing clarity,
  distractor linguistic features, semantic plausibility and semantic uniqueness.
- Item Writing Flaws (IWF) and LLM-generated MCQ evaluation studies: answer-length
  cues, longest option correct, implausible distractors, overlapping choices,
  unfocused stems, absolute terms, weak feedback and missing distractor rationale
  are the most common quality failures.
- Item-writing flaw screening research (2026) on clinical and exam items: contrast
  options that swap terms, reorder the same items or differ only in truth value
  (`must` vs `need not`, `true` vs `false`) are distinct choices, not overlaps.

## Rubric

`mcq_eval.evaluate_item()` returns issue codes, blocking issues, a 0-100 score,
a letter grade and six dimension scores:

| Dimension | What it checks |
|---|---|
| validity | format validation, answer shape, self-containment, exam artifacts, OCR garble, multi-question bleed |
| clarity | negative or unfocused stems, markup, excessive stem length |
| distractors | answer-length cue, repeated or subsuming options, absolute terms |
| explanation | thin explanation, generic template explanations, missing key rationale, missing distractor rationale, option labels, and complete option notes for every option-based format including fixed-order formats |
| passage | passage validity and requirement, using the passage-first rules |
| style | markup, long dashes and smart quotes across the stem, options, passage, core, takeaway and every option note |

Blocking issue codes include `validation_error`, `scoring_artifact`,
`exam_metadata_artifact`, `embedded_options`, `misplaced_rearrangement_parts`,
`source_reference`, `missing_context`, `missing_statements`, `missing_data`,
`missing_scenario`, `dangling_stem`, `negative_stem`, `unfocused_stem`,
`answer_length_cue`, `overlapping_options`, `weak_explanation`,
`explanation_missing_answer`, `explanation_missing_distractor_analysis`,
`generic_explanation`, `garbled_item`, `multi_question_bleed`,
`missing_option_notes`, `weak_option_notes`, `duplicate_option_notes`,
`fragmented_option_notes`, `option_note_mismatch`, `option_label_reference`,
`markup_or_long_dash`, `smart_quotes` and `passage_missing`.

Key deterministic behaviour:

- **Structured explanations are understood and enforced.** `evaluate_item()`
  reads all explanation parts, including `option_notes`. For structured
  option-based items every option needs its own note in every format that has
  options, including `assertion_reason`, `statement_based`, `match_list`,
  `sequence_order`, `error_spotting` and `sentence_rearrangement`: the note
  count must match the option count, the `Correct` / `Incorrect` label must
  match the answer key, each note body must be a complete statement (not a
  fragment, abbreviation stub, operator-led piece or truncated clause) and
  unique, and notes may not start or end as dangling clause fragments. The
  builder splits sentences safely around initials and abbreviations such as
  `S.P. Charan`, `P.G.V.R. Naidu` and `Dr B. R. Ambedkar`, keeps full candidate
  sentences, and builds format-aware notes for statement combinations, match
  codes, assertion-reason choices, orderings and error-spotting parts.
  Placeholder notes such as `Incorrect - this option does not match the
  established fact.`, template core text such as `The correct answer is X. The
  other options do not match the fact asked in the question.` and the
  previous-year `Among the given choices ... accepted answer` fallback trigger
  blocking `generic_explanation` or `weak_option_notes`.
- **Every learner-facing text is style-checked.** Markup, long dashes and smart
  quotes are rejected in stems, options, passages, explanation cores, takeaways
  and option notes.
- **Passages are mandatory for published catalog rows.** Database evaluation
  with `--require-passage` treats a missing or invalid reading passage as
  blocking, and deploy verification requires that flag for the full approved
  catalog.
- **Exam-paper metadata and bare plus-one marks are rejected.** Stems, options
  and explanations may not contain `Question Number:`, `Question Id:`,
  `Question Type:`, `Option Shuffling:`, `Is Question Mandatory:`,
  `Correct Wrong Options:` or a bare `(+1)` scoring mark.
- **Previous-year items need real explanations.** `catalog_papers` no longer
  publishes an answer-only question with a template explanation. Marking-scheme
  explanations are parsed and stored with the answer key, and items without a
  substantive explanation are skipped.
- **High-precision overlap detection.** Exact normalized duplicates, hedge-only
  duplicates (`ATP and NADPH` vs `ATP and NADPH only`) are flagged. Options that
  reorder the same terms, swap two terms or differ only in polarity/truth value
  are excluded as contrast options. Semantic synonym or subsumption checks stay
  with the LLM reviewer, whose prompt explicitly distinguishes contrast options.
- **Garble and multi-question checks.** Repeated adjacent words or digits,
  dangling conjunctions, session headers, bare trailing mark digits and a nested
  next question in a stem or option trigger `garbled_item` or
  `multi_question_bleed`.
- **Answer-length cue and validation fixes.** `mcq_eval` validates the option
  count against 4 or 5 rather than the supplied list length, numeric explanations
  accept digit or spelled-out values, and option validation rejects variants such
  as `all/none of these` and `both A and C` while preserving case-sensitive
  options such as `BB X bb` and `bb X bb`.

`mcq_eval.evaluate_items()` aggregates batch metrics: average score, ready rate,
grade distribution, issue counts, blocking issues, dimension averages, format
distribution and answer-position balance.

## Pipeline gates

- `mcq_eval.BLOCKING_ISSUES` is the single blocking policy. `catalog_supply`,
  `catalog_verify`, `catalog_repair` and `mcq_studio` reject every blocking issue
  instead of maintaining narrow local allow-lists that silently drop new codes.
- `mcq_studio._question_score()` penalizes `generic_explanation`, `garbled_item`
  and `multi_question_bleed`; `parse_chunk_reply()` rejects hard item-writing
  flaws, and review/fix paths re-run the full rubric.
- `catalog_supply._explanation_for_catalog()` builds option notes by matching
  each option to its own distinct explanation clause with lightweight stemming,
  keeps the correct fact as the takeaway, and leaves an unmatched option empty
  instead of duplicating another option's note or inventing generic filler.
  `_prepare_catalog_item()` evaluates the full structured explanation before
  publish, so an item with a missing, duplicate, mislabeled or fragmented option
  note is rejected.
- `catalog_papers.py` removes next-question bleed during option cleanup, rejects
  forbidden options, case-sensitive duplicates, overlaps and garble before
  parsing, infers `assertion_reason` and `statement_based` formats, improves
  subject matching from camel-case paper titles, and requires a substantive
  explanation (falling back to a transparent answer-key explanation only when
  no source explanation exists) before publish.
- `llm_policy.CATALOG_POLICY`, the MCQ Studio review prompt and the verification
  prompt include the garble, template-explanation and contrast-vs-overlap rules.

## Database cleanup

Public migration `p0043_quarantine_blocked_mcq_items` audits every approved row
once with the deterministic rubric and moves blocked rows to
`status = 'quarantined'` with a durable `catalog.item_revisions` record.
Quarantined rows stay auditable but leave every practice pool.

Public migration `p0044_repair_mcq_quality_gates` then repairs every approved
row whose explanation and option notes can be rebuilt cleanly from its core
text and quarantines rows that still fail the stricter option-note, template,
metadata or scoring gates. It also adds the
`catalog.paper_answer_keys.explanations` JSONB column used by the previous-year
crawler. The migration is idempotent.

Public migration `p0045_mcq_quality_goal` applies the complete quality goal to
every approved row: curated seed rows are refreshed from `catalog_seed.json`
(restoring their reading passages and clean explanations), failing
non-seed rows get complete rebuilt explanations and option notes when possible,
and any row that still fails the rubric with a required passage is quarantined
with an audit record. Public migration `p0046_balance_mcq_option_positions`
then shuffles stored option order for shuffleable approved rows with balanced
target positions (remapping multi-select indexes and parallel option notes)
while leaving fixed-order formats and items held by unanswered practice
snapshots unchanged. Public migration `p0047_quarantine_missing_passage_items`
quarantines any approved row that still lacks a passage after the previous-year
backfill. Previous-year paper publishing now also creates its reading passage
before approving an item (through the passage writer in production), and the
durable passage sweep treats a previous-year explanation as evidence when no
source chunk is attached. Deploy verification then asserts that 100% of
approved rows are ready with no blocking issue across every format present.

**Continuous production tracking:** `catalog_quality.plan_quality_goal_sweep`
runs inside `catalog_ops.ops_tick` on a bounded rolling cursor over approved
rows. It evaluates each row against the full rubric with required passages,
rebuilds a clean explanation when possible, quarantines residual failures with
an audited revision, and stores cycle progress in the
`catalog.quality_audit` heartbeat (`quality_goal` block). `catalog_health`
exposes that block, and `catalog_quality.quality_goal_report()` gives an
on-demand per-format readiness report.

`scripts/clean_mcq_catalog.py` provides the same deterministic audit and repair
on demand:

```bash
# Dry run report
.venv/bin/python scripts/clean_mcq_catalog.py

# Rebuild clean explanations and quarantine rows that still fail
.venv/bin/python scripts/clean_mcq_catalog.py --apply

# JSON report
.venv/bin/python scripts/clean_mcq_catalog.py --limit 500 --json
```

The 2027-01-01 audit of the local `zivo_tutor` catalog (302 approved rows)
quarantined 194 rows: 186 generic/template explanations, 15 garbled items,
12 answer-length cues, 3 validation failures, 2 multi-question bleeds and 2
embedded-option runs (some rows had several codes). The 8 affected seed items
were rewritten in `catalog_seed.json` into parallel options and re-imported;
after cleanup all 116 approved items pass the rubric. The 2027-01-02 production
audit found 1,071 approved rows with 153 rubric failures under the stricter
gates (mostly malformed option notes and fixed-order notes, plus 30 legacy seed
rows missing passages). Migration `p0045` and the seed refresh repaired every
recoverable row and left the catalog at 100% readiness with one stale-source
row quarantined.

## Evaluation commands

```bash
# Golden deterministic fixture (46 cases across all 15 supported formats and flaw categories)
.venv/bin/python scripts/eval_mcq_quality.py

# Fixture with full JSON detail
.venv/bin/python scripts/eval_mcq_quality.py --fixture qa_fixtures/mcq_quality_eval.json --json

# Approved catalog items in the configured database, strict exit code
ZIVO_DATABASE_URL=postgresql:///zivo_tutor_test .venv/bin/python scripts/eval_mcq_quality.py --db --limit 5000 --require-passage --strict

# Unit and integration tests
.venv/bin/python -m unittest test_mcq_eval test_mcq_studio test_mcq_standalone test_catalog_supply test_catalog_verify test_catalog_repair test_catalog_papers
```

`evaluate_items()` returns a `by_format` block with count, readiness, average
and minimum score and blocking issue codes per format so format-level quality
can be tracked alongside the overall 100% readiness goal.

Deploy verification runs the golden rubric assertion against the full approved
catalog with required passages and prints the production summary plus the
per-format readiness summary. A failed item blocks the rollout.
