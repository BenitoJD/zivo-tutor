# Complete, self-contained questions

Every question and explanation is authored and gated as a complete exam item:
a learner sees only the stem, options and explanation, never the source chunk.
A stem or explanation must never point at unseen material such as the source,
passage, text, book, reference book, chapter, extract, article, document or
notes. The learner-facing wording has to state the tested fact, passage,
scenario, statement set, list, sequence, table, quantity or unit inside the
question itself. The only legal demonstrative phrases are `the statements given
above`, `the table above` or `the passage` when that exact payload is printed in
the same stem.

- `mcq_standalone.py` is the shared pure contract: `STANDALONE_RULE` and
  `EXPLANATION_RULE` feed every quiz prompt, `standalone_issue()` detects
  source, book, passage and missing-payload references with guards for subject
  terms such as source code, source of the river, passage of a bill, Article 14
  and table of contents, and `strip_source_attribution()` cleans legacy
  explanation lead-ins.
- `mcq_studio.py` adds the contract and expert quality bar to
  `MCQ_STUDIO_SYSTEM`, `FORMAT_GUIDANCE` and `build_chunk_prompt`. The parser
  rejects incomplete stems and explanations before grounding with reason codes
  such as `source_reference`, `missing_context`, `missing_statements`,
  `missing_data`, `missing_scenario`, `dangling_stem` and
  `explanation_source_reference`. `_question_score` also flags incomplete items.
- `catalog_supply.py` renews the catalog explanation builder so option notes
  never say "supported by the source passage" or "stated in the source";
  `_prepare_catalog_item` and `_publish_items` re-run the completeness gate on
  the final stem, options and explanation payload.
- `catalog_papers.py` rejects scraped stems that point at a passage, table or
  figure not included in the item and builds clean fallback explanations
  without option letters or paper citations in the learner copy.
- `catalog_repair.py` requires every corrected item to pass the completeness
  gate and forbids dismissing an incomplete item; the repair prompt tells the
  writer to embed the needed facts. `validate_fixed_item` stays strict.
- `catalog_quality.py` audits approved catalog items. Explanation-only defects
  are repaired deterministically in place; stem or option defects become
  internal `quality_audit` reports, quarantine the item and enqueue the normal
  durable `report_triage` repair. `catalog_ops.ops_tick` runs the planner each
  tick. `scan_self_contained()` is a read-only audit used by verification.
- `mcq_public.py` and `mcq_explainers.py` preserve the previous public slug in
  `payload.public_slug` when a repair rewrites a stem, so old explainer URLs keep
  working after an in-place fix.

### Exam expert reviewer

`mcq_studio.MCQ_REVIEW_SYSTEM` is a second-pass exam expert reviewer run
through `tutor_harness.run_mcq_review`. For each refill batch it checks
completeness, no source references, one clear answer, plausible parallel
distractors, source grounding, format structure and teaching explanation. It
returns `pass`, `fix` or `reject` per candidate. Fixes are revalidated through
the same format, grounding, completeness, quality and duplicate gates before
selection. It is disabled by default in local tests and turned on in production
by `ZIVO_CATALOG_REVIEW=1` (`ZIVO_CATALOG_REVIEW_MIN_SCORE`, default 60;
`ZIVO_CATALOG_REVIEW_TIMEOUT`, default 120s). When the reviewer is unavailable
the pipeline keeps the deterministic gates instead of blocking generation.

### Tutor quiz prompts

The same no-source, self-contained rule is carried by the chat QUIZ block, the
study quick-check fallback and prompt, quiz packs, notes studio quizzes,
selection-quiz actions and audiobook quick checks. `learning_blocks.normalize_quiz`
and `quiz_packs._normalize_item` reject questions or explanations that point at
a passage, reply, text, book or source instead of embedding the needed facts.

Production knobs: `ZIVO_CATALOG_QUALITY_AUDIT=1`,
`ZIVO_CATALOG_QUALITY_REPAIR_PER_TICK=20` (up to 20 internal repair reports per
2-minute scheduler tick), `ZIVO_CATALOG_REVIEW=1` and
`ZIVO_CATALOG_REVIEW_MIN_SCORE=60`. Trusted web research for thin topics and the
final answer/explanation correctness verification gate (with durable audit of
existing approved items) are documented in [mcq_verification.md](mcq_verification.md).
Tests: `test_mcq_standalone.py`, `test_catalog_verify.py`.
