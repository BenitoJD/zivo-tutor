# Notes studio: notes, revision sheets, flashcards and quizzes

Notes studio turns one source into four editable study formats, modeled on Scribely's study toolkit.

## Formats

| Output | Content shape | Study actions |
| --- | --- | --- |
| Study notes | `sections[].heading`, `sections[].points[]` | Edit title, subtitle, headings and points; add/remove sections and points |
| Revision sheet | Same as notes, dense one-page prompt | Same editing, Copy, PNG and PDF |
| Flashcards | `cards[].front`, `cards[].back`, `cards[].type` (`qa` or `cloze`) | Edit cards, switch type, add/remove card, flip-card Study cards mode with previous, next, shuffle and exit |
| Quiz | `questions[].question`, `options[4]`, `answer` (0 to 3), `explanation` | Edit stem, options and explanation, mark the correct option, add/remove question, Try quiz mode with instant feedback, score, reset and exit |

Every format is generated from a YouTube lecture link, pasted study material or an existing shelf document and can be uploaded inline as a PDF, Word, PowerPoint, Excel, EPUB, text, Markdown, CSV or image file.

## Options

- Study modes: `quick`, `detailed`, `exam`
- Handwriting styles (16): `student`, `digital`, `casual`, `exam`, `sketchy`, `formal`, `bubbly`, `minimal`, `student-pro`, `exam-ready`, `casual-flow`, `idea-sketch`, `clean-digital`, `marker`, `typewriter`, `script`
- Paper layouts (8): `ruled`, `grid`, `dotted`, `cornell`, `legal`, `blank`, `two-column`, `kraft`
- Focus text narrows long sources with `source_ingest.apply_focus` before the prompt is built

## Pipeline

1. The browser posts `source_kind` (`youtube`, `text` or `document`) plus mode, style, paper and kind to `POST /api/notes/generate`.
2. `tutor_app.api_notes_generate` validates inputs, resolves the YouTube transcript with `lecture_ingest` or reads the shelf document text, and submits a durable job through `studio_jobs.submit_notes_job`.
3. `studio_jobs._handle_notes` builds the kind-specific prompt with `notes_studio.build_prompt` and runs one isolated tool-free Pi turn through `run_notes_architect`.
4. `notes_studio.parse_studio_reply` validates the reply for the requested kind:
   - notes and revision need at least one non-empty section and point
   - flashcards drop incomplete or duplicate cards, normalize cloze blanks to `_____`, cap at 24 and require at least 2
   - quiz requires four unique non-empty options, rejects all-of-the-above and none-of-the-above, normalizes letter or numeric answers to a zero-based index, requires an explanation, drops duplicates, caps at 12 and requires at least 1
5. The normalized sheet is stored in PostgreSQL `notes_sheets` with its kind and options; `PATCH /api/notes/<id>` autosaves edits through `notes_studio.normalize_content`, preserving sibling `sections`, `cards` and `questions` arrays so switching the output picker never discards work.
6. `POST /api/notes/<id>/study` exports plain structured text as a shelf document with a `(notes)`, `(flashcards)` or `(quiz)` suffix for Tutor handoff. Copy, PNG and PDF exports work client-side for every format.

## API

- `GET /api/notes?limit=40`
- `GET /api/notes/<id>`
- `POST /api/notes/generate`
- `PATCH /api/notes/<id>`
- `DELETE /api/notes/<id>`
- `POST /api/notes/<id>/study`

## Files

- `notes_studio.py` pure validation, prompts, parsers, plain text and study text
- `studio_jobs.py` durable `notes_generate` job handler
- `tutor_app.py` HTTP handlers and readiness
- `web/notes.js` editor, card/quiz study modes, rendering and PNG/PDF export
- `web/notes.css` paper, handwriting style, card and quiz styling
- `sharing.py` read-only shared note, flashcard and quiz HTML
- `test_notes_studio.py` unit, Postgres API and frontend hook tests
- `qa_notes_studio.js` headless Chrome QA

## Verification

- `.venv/bin/python -m unittest test_notes_studio` (16 tests)
- `node qa_notes_studio.js` (41 checks, expects local server on `ZIVO_URL` and Chrome CDP on `CDP_URL`)
- `.venv/bin/python qa_text_policy.py`
