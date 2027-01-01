# MCQ quality rubric and evaluation

Research date: 2027-01-01.

The authoring pipeline has grounding, self-containment, uniqueness, expert review
and final verification layers. This note records the extra deterministic quality
layer added to make the MCQ makers consistently exam-grade rather than merely
factually correct.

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
  LLM-Generated Multiple-Choice Questions" (2026): seven-category rubric covering
  answer correctness, distractor incorrectness, topic relevance, writing clarity,
  distractor linguistic features, semantic plausibility and semantic uniqueness.
- Item Writing Flaws (IWF) and LLM-generated MCQ evaluation studies: answer-length
  cues, longest option correct, implausible distractors, overlapping choices,
  unfocused stems, absolute terms, weak feedback and missing distractor rationale
  are the most common quality failures.

## Rubric

`mcq_eval.evaluate_item()` returns issue codes, blocking issues, a 0-100 score,
a letter grade and six dimension scores:

| Dimension | What it checks |
|---|---|
| validity | format validation, answer shape, self-containment, exam artifacts |
| clarity | negative or unfocused stems, markup, excessive stem length |
| distractors | answer-length cue, overlapping or subsuming options, absolute terms |
| explanation | thin explanation, missing key rationale, missing distractor rationale, option labels |
| passage | passage validity and requirement, using the passage-first rules |
| style | markup, long dashes, smart quotes |

Issue codes include `answer_length_cue`, `overlapping_options`,
`absolute_terms`, `unfocused_stem`, `weak_explanation`,
`explanation_missing_answer`, `explanation_missing_distractor_analysis`,
`option_label_reference`, `negative_stem`, `scoring_artifact`,
`embedded_options`, `misplaced_rearrangement_parts` and `passage_missing`.

`mcq_eval.evaluate_items()` aggregates batch metrics: average score, ready rate,
grade distribution, issue counts, blocking issues, dimension averages, format
distribution and answer-position balance.

## Pipeline gates

- `mcq_studio._question_score` adds penalties and flags for overlapping options,
  unfocused stems, weak explanations, missing answer rationale, missing
  distractor rationale and absolute terms. `parse_chunk_reply` rejects
  overlapping-option, unfocused-stem and weak-explanation items.
- `apply_review_reply` verifies deterministic blocking flaws on pass and fix.
- `catalog_verify.apply_verify_reply` rechecks deterministic blocking flaws on
  pass and fix. The verifier prompt asks for a six-dimension `rubric` object;
  when supplied, any dimension below 60 rejects a pass, and the rubric is stored
  in `payload.verification.rubric`.
- `catalog_supply._prepare_catalog_item` and `catalog_repair.validate_fixed_item`
  run the same deterministic blocking checks before publish.
- `llm_policy.CATALOG_POLICY` now includes the cover-the-options stem test,
  distractor test, explanation rationale test and item-writing flaw checklist.
  Authoring, review and verification prompts include the same rubric, and the
  chunk prompt includes an explicit quality self-check.

## Evaluation commands

```bash
# Golden deterministic fixture (24 cases across all supported formats and flaw categories)
.venv/bin/python scripts/eval_mcq_quality.py

# Fixture with full JSON detail
.venv/bin/python scripts/eval_mcq_quality.py --fixture qa_fixtures/mcq_quality_eval.json --json

# Approved catalog items in the configured database
ZIVO_DATABASE_URL=postgresql:///zivo_tutor_test .venv/bin/python scripts/eval_mcq_quality.py --db --limit 200 --require-passage

# Unit and integration tests
.venv/bin/python -m unittest test_mcq_eval test_mcq_studio test_mcq_standalone test_catalog_supply test_catalog_verify test_catalog_repair test_catalog_papers
```

Deploy verification runs the golden rubric assertion and prints the production
catalog quality summary for the most recent 120 approved items.
