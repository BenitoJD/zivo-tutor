# Streamed chat replies (2026-12-24)

Assistant answers now stream into the chat thread while Pi is still writing. The full structured reply still lands at the end, so quizzes, diagrams, study blocks, suggested follow-up questions, sources, voice and reply actions keep their existing behavior.

## Request and transport

- The web client sends `stream: true` with the normal `/api/chat` JSON body and `Accept: text/event-stream`.
- Validation, quota, replay and cache responses that finish before Pi starts still return plain JSON. The client reads `Content-Type` and falls back to `res.json()` for those responses and for older servers or proxies.
- Once the Pi turn starts, the server switches that response to HTTP/1.1 chunked `text/event-stream` with `Cache-Control: no-store, no-cache, no-transform`, `X-Accel-Buffering: no` and `Connection: close`. This setting is local to the streaming response; every other endpoint keeps the default framing.
- A streamed error after headers are sent is emitted as an SSE `error` event with the original HTTP status and JSON payload rather than mixing JSON into the event stream.
- `/api/chat` without `stream: true` remains the original plain JSON endpoint. API tokens, MCP, the quiz engine and existing tests continue to use that path.

## SSE events

| Event | Data | Meaning |
|---|---|---|
| `meta` | `{session_id, turn_id, reasoning_effort, reasoning_why, reasoning_mode}` | Pi is starting. |
| `phase` | `{phase}` | High-level progress (`thinking`, `writing`, `compacting` and so on) shared with the progress trace. |
| `answer` | `{text, chars}` | Sanitized visible snapshot of the answer so far. A reset event sends `{text: "", chars: 0, reset: true}`. |
| `done` | Full existing `/api/chat` response JSON | Turn completed and persisted; includes ids, quiz, diagram job, blocks, followups, audio, sources and timings. |
| `error` | `{status, payload}` | The turn failed after streaming began, for example a retryable `504` `tutor_timeout`. |

### Safe live text

`_visible_stream_text(raw)` keeps the live preview readable and prevents block markup from leaking into the bubble:

- Runs `strip_long_dashes` so the text policy holds during streaming too.
- Trims an incomplete marker tail such as `[[QU` or `[[QUIZ]` before it becomes a full marker.
- Runs `parse_blocks_with_issues` on the partial raw text so complete or incomplete `[[STUDY]]`, `[[QUIZ]]`, `[[DIAGRAM]]` and `[[FOLLOWUP]]` regions, JSON and SVG are removed from the visible answer.
- Strips `[S#:P#]` citation tokens and collapses extra whitespace.

The server sends a snapshot when the visible text changes, throttled to avoid a write for every token at very high token rates; the final pending snapshot is flushed before `done`. The browser replaces the text of the same live row in place, keeping scroll follow only when the reader is already near the bottom.

## Tool loops and retries

- Pi can emit a short pre-tool text message and then a final message after a tool result. `tutor_harness.py` tracks whether the current assistant message streamed any text; when a new assistant message starts it emits an `answer` progress event with `reset: true`.
- The server clears its raw accumulator and emits an empty reset answer event; the browser hides the stale preview until the final answer starts.
- A context-overflow retry emits `compact_start`; the server clears any partial answer from the failed attempt before the retried Pi run so answers are never concatenated.

## Browser behavior

- The live preview is a `.msg.ai.streaming-answer` row placed under the live Thinking row, with `aria-busy="true"` and a flat 2 px caret that turns off under reduced motion.
- It has no reply actions, quiz, sources or diagram cards while streaming; those appear once the `done` payload is rendered through the normal `addAssistant` path.
- `Stop` aborts the fetch reader, posts `/api/chat/cancel` for the turn id and removes the live preview and thinking row.
- An SSE timeout error removes the partial preview, restores the question into the composer and shows the existing recovery alert. Typing mode remains silent (`speak: false`); orb voice mode still plays the returned audio with the normal reveal after the final payload.
- Live reasoning still uses `/api/progress` polling, so the Thinking disclosure behaves the same as before.

## Verification

- `test_chat_streaming.py` **6/6**: safe partial text (including partial follow-up markers), markers/citations/em dashes, real HTTP SSE stream with timed early answer event, reset, full done payload and persisted quiz plus followups, follow-up block roundtrip and idempotent replay, SSE timeout error framing, and plain JSON default.
- `test_tutor_harness.py` **27/27**: added pre-tool answer reset progress event coverage.
- `qa_chat_streaming.js` **11/11**: live partial row, in-place snapshot updates, reset and fresh row, done handoff with actions and quiz, SSE timeout restore in Dark, Stop cancellation, plain JSON fallback, 390 px mobile fit, zero console/network errors.
- Existing browser suites that share chat rendering (`qa_chat_stall.js`, `qa_explanation_prominence.js`, `qa_orb_voice_gate.js`, `qa_chat_diagrams.js`, `qa_visual_guard.js`, `qa_wave_features.js`) still pass.

## Captures

Live stream mid-turn: [Light desktop](screenshots/chat-streaming-light.png), [390 px mobile](screenshots/chat-streaming-mobile-light.png). Completed structured reply: [done](screenshots/chat-streaming-done-light.png).
