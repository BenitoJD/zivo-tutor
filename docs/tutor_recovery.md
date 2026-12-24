# Stalled tutor turn recovery (2026-12-24)

A tutor reply could sit on "Reading your question" indefinitely when the Pi child process or its provider connection went silent, especially if a deploy restarted the container during the turn. The symptom was a calm working trace that never advanced and no visible way to stop it in text mode.

## Root causes

- `tutor_harness._run_tutor_turn_locked()` blocked on `proc.stdout.readline()` with no first-reply, idle or total watchdog. A stalled provider or dead warm worker left the HTTP request thread waiting forever.
- Text mode disabled the Send button while thinking and had no Stop control. The existing blue voice stop only appeared in voice mode, and `stopActiveWork()` was reachable only through new chat, opening history or deleting data.
- `/api/progress` pruned traces after `PROGRESS_TTL_SEC=180` based on the last event. A silent turn could lose its live trace even while the request was still in flight.
- A timeout response had no dedicated recovery path, so the learner would lose the typed question and see only a generic error.

## Server fix: Pi tutor watchdogs

`tutor_harness.py` now reads Pi output through a watchdog-aware `select` reader with three limits, read per turn and configurable:

- `ZIVO_TUTOR_FIRST_TIMEOUT` (default `60` seconds) waits for the first assistant event (`message_start` or `message_update`). Tool and compaction activity also counts as the first event.
- `ZIVO_TUTOR_IDLE_TIMEOUT` (default `120` seconds) limits silence once the assistant has started, resetting on every Pi JSON event (reasoning deltas, tool start/end, compaction events).
- `ZIVO_TUTOR_TIMEOUT` (default `600` seconds) caps total turn wall time. `0` disables any individual limit.

When a limit fires, the harness kills the entire Pi process group, evicts any warm worker for that conversation, records usage already reported, logs `[pi] tutor session=... stalled timeout=first|idle|total after ...`, and raises a clear `Pi tutor stalled` error. The test-double line path remains supported for unit tests; real POSIX pipes use the non-blocking watchdog path. Cancellation (`cancel_event`) is checked on the same short select loop, so `/api/chat/cancel` stops a real Pi child promptly.

## Server response: retryable 504

`tutor_app.api_chat()` recognizes stall errors with `is_tutor_stall_error()` and returns:

- HTTP `504`
- `{ok: false, error: "Zivo took too long to reply. Nothing was saved. Your question is back in the box, ready to send again.", error_code: "tutor_timeout", retryable: true}`

The turn number is rolled back, no assistant or user row is saved, no TTS runs, and the progress trace is marked done with an error. `/api/progress` also touches active (not done) traces when polled, so a live browser poll keeps the trace alive for the whole turn while finished traces still expire normally.

## Frontend recovery

- **Stop button in text mode:** while `state === "thinking"` and voice mode is closed, the composer hides Send and shows a square `#chatStopBtn` in the same slot (`aria-label="Stop replying"`). It calls `stopActiveWork()`, which posts `/api/chat/cancel` with the turn id, aborts the fetch, returns to idle, and shows a `Stopped` toast. The user bubble stays and no error row is added. The control inherits the existing Send sizes at 1440, 390 and 280 px and stays hidden in voice mode where the blue stop already exists.
- **Timeout recovery:** when `/api/chat` answers with `error_code: "tutor_timeout"`, the catch path removes the unsaved user bubble, puts the learner's original text back into the composer, restores the welcome if the thread is empty, focuses the input, shows a clean `role="alert"` error row, and plays a toast. The existing Send button is immediately enabled so pressing send retries the same question.
- Existing guest-limit, generic error, abort and voice-mode paths are unchanged.

## Files

- `tutor_harness.py`: watchdog limits, non-blocking reader, process-group kill, stall logging and cancellation handling.
- `tutor_app.py`: `is_tutor_stall_error()`, retryable 504 response in `api_chat()`, active-progress touch in `api_progress()`.
- `web/index.html`: `#chatStopBtn` markup, composer swap styles, `chatStopBtn` enable/disable in `updateSend()`, stop click handler, timeout error-code capture and input restore.
- `test_tutor_harness.py`: watchdog env parsing, stalled first reply, stalled idle after partial activity and real POSIX cancellation tests (real sleeping child killed within seconds).
- `test_tutor_watchdog.py`: 504 payload / no-save contract, active progress touch and prune, stop/timeout UI contract.
- `qa_chat_stall.js`: headless Chrome QA for Stop visibility/click/cancel, timeout restore, mobile fit and zero console errors.
- `.github/workflows/ci-cd.yml`: browser job runs `qa_chat_stall.js`.

## Verification

- `test_tutor_harness.py`: 26 tests OK, including real-process watchdog kill tests.
- `test_tutor_watchdog.py`: 4/4 OK.
- `qa_chat_stall.js`: 9/9 checks passed.
- Full unit suite: 1007 tests OK; `qa_text_policy.py` PASS across 622 text files.
