# Simple study chatbot

Zivo's learner surface is a calm study assistant, not a workspace of dashboards. Chat is the product; tools stay in their own area.

## The surface

- **Sidebar:** New chat, Review (only visible as a compact row with due badge), Tools, Settings, search, chat history and the account row. The old Daily loop wrapper, 23-page launcher inside the sidebar, Saved/Files quick tiles, mobile 9-chip strip and profile prompt are no longer shown on the learner surface.
- **Topbar:** chat title and one opt-in **Speak replies** toggle (off by default, saved in `localStorage` as `zivo-speak-replies`). The old Speed/Writing/Jobs/Theme controls, duplicate New chat, status pill and old voice toggle are hidden; all their capabilities stay in the Tools area / Settings.
- **Home:** serif headline, one subline and four plain text suggestion links. No hero orb, no illustration cards, no starter modal, no degraded banner.
- **Composer:** upload / `+` menu, textarea, **mic** and Send. Reasoning, Style, mode pills, old voice orb/voice controls and meta hint row are hidden.
- **Reply:** clean, full answer text (explanations are never collapsed). Old forced practice/follow-up rows, lesson cards, inline quiz/blocks/diagrams and verbose reply actions are hidden; Copy and Regenerate stay. Every substantive answer ends with two quiet blocks:
  - **Make it stick** — `Quick check`, `Flashcards`, `Diagram`, `Notes`, `Listen`, `More`
  - **What next?** — three generated follow-up questions plus `More questions`; tapping a question sends it as the next chat message.

## Voice

- **Mic icon** (`#zsMicBtn`, composer) records a short clip and transcribes with the browser's on-device TinyASR (`ZivoTinyASR.transcribeBlob`), then puts the text into the composer for editing/sending. It never auto-speaks or opens the old dark voice mode.
- **Speak replies** (`#zsSpeakBtn`, topbar) is a separate opt-in output toggle. Off by default. When on, new assistant replies are spoken through `ZivoEta.ttsAsync` (on-device client TTS with server fallback) with a single floating **Stop speaking** pill. Turning it off stops audio and keeps replies silent.

## Quick check and Flashcards (focused views)

Both open in their own focused overlay (`#zsToolOverlay`), never injected into the chat transcript.

- `POST /api/study/quick_check` generates one 4-option MCQ grounded in the reply, with the answer key stored server-side. `POST /api/study/quick_check_answer` grades the selected option, records the attempt against a review item and returns correctness plus explanation.
- `POST /api/study/flashcards` generates 3–4 cards and seeds review items; the overlay flips cards and grades with **Again / Got it** through `POST /api/review/grade`.
- `Listen` reads the answer once manually through the same TTS path; `Diagram` / `Notes` open their tool area; `More` opens the Tools area.

## Endless next questions

`POST /api/study/next_questions` returns three short next questions grounded in the reply and question, mixing deeper, applied and connected angles. It always returns questions: Pi (via the isolated `study_helper` runner) is used when available, with a deterministic fallback. Questions already asked or previously suggested for the session are excluded; returned questions are persisted on the assistant message (`chat_sessions.metadata` key `study_next_<message_id>`) and hydrated as `next_questions` by `GET /api/sessions/<id>`. `More questions` asks again with the current set excluded.

## Tools area

The existing Tools gallery remains the single place for every capability: Notes studio, Diagrams studio, Audiobooks, Number memory, Practice hub, Library, Sources, Plan, Vocabulary, Jobs, Writing coach, Speaking lab, Progress, Profile, Account, Settings, Help, Shortcuts, File share, and an added Quick access section for **Saved excerpts**, **Files & uploads**, **Check the AI**, **Signed proofs** and the **Dictation speed log**. Tool pages keep their own UI; they are not embedded in chat. The AI verification/proof backend is untouched and remains available through the Proofs API/MCP.

## Prompt

The static tutor prompt in `tutor_app.py` is intentionally short: warm, patient study assistant; answer the question first; explain in plain natural language one idea at a time with an example or analogy; re-explain differently when confused; be honest and ground claims in documents; plain text is the default and quizzes/flashcards/lessons/diagrams are only added when the learner asks; non-explicit workspace tool use is limited to explicit requests and at most 8 actions per turn. Detailed block/lesson protocol strings remain in their modules for backward-compatible parsing but are no longer appended to the active tutor system prompt.

## Verification

- `qa_simple_study.js` — 28-check browser QA for the shell, rails, real `/api/study/*` endpoints, focused overlays, mic dictation, opt-in speech, Tools area, Review simplification and 390 px Light/Dark layout/pixel fit (screenshots in `/tmp/zivo_simple_study_qa`).
- `test_study_chat.py` — backend unit tests for next questions, quick checks, flashcards, fallback/Pi paths and review seeding.
