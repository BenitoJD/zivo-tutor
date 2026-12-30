# Diagrams in normal chat (2026-12-30)

Zivo keeps plain text as the default tutor reply and treats diagrams, flowcharts and other visual/study blocks as optional aids. The tutor includes a `[[DIAGRAM]]` or `[[STUDY]]` block only when the learner explicitly asks for a visual/study format, or when an inherently visual idea (spatial structure, cycle, geometry or branching process) truly needs a picture that words alone cannot make clear. It never adds visual blocks just to make a reply look richer.

## How Zivo decides

- **Static tutor prompt (`tutor_app.py` and `learning_blocks.py`):** plain text is the default. The model includes a diagram or study block only on an explicit learner request or when a visual is genuinely necessary, and skips visual blocks for ordinary explanations, greetings, facts and clarifying turns. When a visual is used, the spoken reply stays complete enough for a voice-only learner and never duplicates the visual.
- **Strict triggers:** explicit requests for a diagram, flowchart, chart, graph, picture, sketch, visualization, illustration or mind map. Ordinary explanation words such as explain, teach me, how something works, why, compare or differences do not by themselves trigger a diagram.
- **Voice and safety rules stay:** a reply still never says "look at the diagram" or refers to a picture that is not present, and a quiz that depends on a picture must include the `DIAGRAM` block in the same reply.
- **Existing illustration pipeline:** when Pi illustration is available and allowed for the workspace, a valid tutor draft SVG is upgraded asynchronously by the same clean or cartoon Pi illustrator used before. Other accounts keep the valid tutor-authored SVG. The learner preference in Settings > How I learn > Diagram style still selects clean or cartoon.

## Automatic fallback for explicitly requested visuals

The prompt gives the tutor first choice. As a deterministic safety net, `should_illustrate_reply()` in `tutor_app.py` queues the same durable diagram job only when the learner explicitly requests a visual and the tutor reply came back with text only. Normal explanation requests never auto-queue diagrams.

It only qualifies when all of these are true:

- The request explicitly asks for a visual/study format: diagram, draw, sketch, visualize, illustrate, infographic, flowchart, chart, graph, mind map, or a picture/image/map of something.
- The reply is substantive (at least 12 words and 60 characters), does not end as a clarifying question, and is not a quiz-only or meta clarification request such as "Quiz me on..." or "Why did you say that?".
- The reply has no valid diagram, no diagram marker, no pictorial study block (`flowchart`, `mindmap`, `timeline`, `compare`, `graph`, `worked`, `steps`), no attachments, and no diagram in the last two turns.
- Pi illustration is enabled and allowed for the tenant, Pi is available, and the daily diagram quota allows one more job. The job is persisted and linked to the assistant message exactly like a model-emitted diagram, so history and the native ETA job service stay consistent.
- `ZIVO_AUTO_DIAGRAM` is on (default `1`). Set `ZIVO_AUTO_DIAGRAM=0` to keep only model-emitted diagrams.

When the model emits a `[[DIAGRAM]]` block or a diagram marker, the automatic fallback steps aside so one diagram is never queued twice.

## In-chat rendering (`web/index.html`)

- **Valid draft present:** a normal chat reply with a valid tutor draft now shows that diagram immediately in the existing diagram slot beneath the prominent explanation, with `aria-busy="true"` on the slot while the illustrator works. When the job resolves, the polished 480x300 SVG replaces the draft in place and `aria-busy` is cleared. If the illustrator fails, the valid draft stays and the reply never shows a blank card.
- **No draft yet:** a reply with a diagram job but no draft, such as the automatic fallback path, shows the existing sketching placeholder above the caption. The finished SVG replaces it in the same slot; failure or expiry removes the slot cleanly.
- **Normal reply shape:** the diagram sits inside the reply body, takes part in the explanation-first layout that leads with primary explanation text, keeps the prose caption intact, and works in Light, Dark and 390 px mobile layouts.
- **History:** the resolved SVG is saved to the assistant message and hydrated normally, so reopening a chat keeps the same diagram. Pending jobs keep polling through the existing `/api/diagram_job` route.

## Quality gate

The finished SVG is not trusted on the illustrator's own report. After safety validation, `diagram_harness.generate_diagram()` runs `harness/skills/diagram/scripts/check_diagram.py` in headless Chrome. It checks the root accessibility contract, 20.25-unit minimum effective type at 480 wide, text edge margins, text/text overlaps, text straddling rect edges, text crossed by a stroked line, polyline or path, and shapes outside the viewBox. Blocking issues are written into the next `request.md` beside the saved `previous.svg` and returned to Pi for up to 2 repair rounds (`ZIVO_DIAGRAM_REPAIR_ROUNDS`, default 2). A diagram that still fails is rejected and not cached; the rough tutor draft stays visible as the fallback. A runner without Chrome reports the checker as unavailable rather than blocking valid work. The cache key is version 3 so older pre-gate SVGs are regenerated.

Tutor-emitted drafts also follow the house style now: a finished 480x300 figure with white paper, 28-unit ink title, 21-22 unit labels, ink and cobalt palette, 4-7 labelled elements and one of seven proven layouts. In the chat card the white paper stays white in Light and Dark, so the ink palette remains readable instead of dark text on a dark card. See [docs/diagram_quality.md](diagram_quality.md).

## Files

- `tutor_app.py`: prompt guidance, finished house-style draft contract, `should_illustrate_reply()` and automatic diagram queue wiring in `api_chat()`.
- `learning_blocks.py`: updated `block_instructions()` prompt for diagrams as a normal output.
- `web/index.html`: immediate valid draft display in the diagram slot, in-place upgrade and busy-state cleanup.
- `test_chat_diagrams.py`: unit tests for prompt guidance, opportunity decisions, automatic job queueing, flag off, pictorial block skip, quota exhaustion and model-emitted diagram compatibility.
- `qa_chat_diagrams.js`: headless Chrome QA for immediate draft display, polished swap, failed-upgrade fallback, automatic queued diagram placeholder and resolution, 390 px Dark mobile fit and zero console errors.
- `.github/workflows/ci-cd.yml`: browser job runs the 15-check checker suite, `qa_chat_diagrams.js`, `qa_diagram_quality.js` and `qa_visual_guard.js`.

## Verification

- `test_chat_diagrams.py` **9/9**.
- `qa_chat_diagrams.js` **10/10**.
- `qa_diagram_quality.js` **8/8**.
- `test_diagram_quality.py` **8/8**.
- `harness/skills/diagram/scripts/test_check_diagram.py` **15/15**.
- `qa_visual_guard.js` **6/6**.
- `qa_text_policy.py` PASS and the full unit suite green.
