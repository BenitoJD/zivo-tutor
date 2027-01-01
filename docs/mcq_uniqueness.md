# MCQ uniqueness system

Every generated multiple-choice question passes through one deterministic
uniqueness gate before it is saved to the catalog or a learner's question bank.
The gate is implemented in `mcq_uniqueness.py` and is shared by catalog refills,
current affairs, bulk MCQ Studio packs and quick quiz packs.

## Question DNA

Each item gets a Question DNA with these dimensions:

- normalised question text, content tokens and character 4-gram signature;
- its tested fact: canonical source-point ids or keys when present, otherwise
  the grounded source quote and its content tokens;
- the correct answer and the option set;
- the perspective: question format plus question intent inferred from the stem
  (location, cause, effect, function, property, sequence, comparison, definition,
  calculation, identification, exception and so on);
- an exact fingerprint over normalised stem and sorted options.

## Duplicate rules

An item is rejected when any rule matches an existing item or an item accepted
earlier in the same batch:

- exact question fingerprint or normalised stem equality;
- paraphrase similarity on content tokens, character n-grams, sequence ratio or
  stem containment;
- the same option set asked with a different stem;
- the same tested fact with the same perspective (same format and intent), even
  when the wording is completely different;
- the same correct answer with the same question focus;
- more than the allowed number of distinct perspectives for one fact
  (`ZIVO_MCQ_UNIQUE_MAX_PER_FACT`, default 3, maximum 8);
- near-identical option sets with overlapping stems.

A simple topic can still produce several genuinely different questions: a
second item on the same source fact is accepted when its format or intent is
different (for example a location `single_best` question and an
`assertion_reason` question grounded in the same point), as long as the wording
is not a paraphrase. Comparison is global across topics and across the
whole workspace question bank, not just the current topic or pack.

## Enforcement points

- `mcq_studio.build_chunk_prompt` and `MCQ_STUDIO_SYSTEM` tell the writer that
  every item must be unique in fact or angle and that rewording or option reuse
  is forbidden.
- `mcq_studio.parse_chunk_reply` checks generated candidates against existing
  items and earlier candidates in the same reply, with acceptance metadata.
- `mcq_studio.select_items` applies the same gate while ranking and choosing
  candidates and randomly shuffling option order for shuffleable formats.
- `catalog_supply._publish_items` re-runs the gate inside the publish
  transaction under a global advisory lock, so concurrent workers cannot insert
  twins in different topics. Accepted catalog items store their uniqueness
  metadata in `catalog.items.payload['uniqueness']`; refill task results store a
  compact report in `result['uniqueness']`.
- `catalog_supply._process_refill` (and coverage refills after the coverage
  merge) filters parsed candidates against the global catalog before selection.
- `history_db.append_quiz_pack_items` loads the workspace question bank inside
  the pack transaction under a workspace advisory lock, rejects duplicates and
  near-duplicates, stores metadata in `question_bank.provenance['uniqueness']`,
  and reports `uniqueness_rejected` and `saved`.
- `quiz_packs.parse_pack` enforces within-pack uniqueness for quick packs.
- `GET /api/admin/mcq/uniqueness?limit=5000` (owner only) audits stored catalog
  items on demand and returns duplicate pair findings by reason, unique
  question/fact counts, perspective variants and recent refill uniqueness
  reports.

## Tunables

- `ZIVO_MCQ_UNIQUE_MAX_PER_FACT` default 3: distinct perspectives allowed per
  fact before the gate rejects another variant.
- Thresholds live in `mcq_uniqueness.DEFAULT_CONFIG` and are covered by
  `test_mcq_uniqueness.py` (16 tests) and
  `test_mcq_uniqueness_integration.py` (5 tests across Studio, catalog and the
  admin endpoint).
