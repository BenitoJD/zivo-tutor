# UX Audit 02: Composer, Typing, Voice/Mic, Orb, Upload, Speak Replies

Read-only trace of `web/index.html`, `web/features/simple_study.js`, `web/features/simple_study.css`, `web/upload.js`, `web/features/learning_chat.js` (plus menu), `web/features/tinyasr_client.js`, `docs/simple_study_chat.md`. Note: the images in `docs/screenshots/` predate the simple shell (they still show the Auto pill, wave orb and old sidebar), so findings below come from code.

## Verdict

Typing and sending are clean. The voice layer is not "monkey simple": four voice controls compete, two different features are both called "Speak", the in-listening state never tells you how to finish or send, and the most likely failures (permission, HTTPS, model load) are technical, misdiagnosed, or hang forever.

## Findings (P0 blocks a novice, P1 confuses, P2 polish)

### P0-1. Four voice controls, two mental models, colliding words
- Welcome shows three voice things at once: hero orb `#heroOrbBtn` (`index.html:9338`, handler `simple_study.js:238-251`), composer mic `#zsMicBtn` (`simple_study.js:253-269`), and topbar "Speak replies" `#zsSpeakBtn` (`simple_study.js:192-205`). After the first answer a fourth appears: "Listen", hidden under "More" in the answer rail (`simple_study.js:1524-1558`).
- "Speak" means input in "Speak to type" / "tap the orb to talk" and output in "Speak replies" / "Stop speaking". Orb and mic call the same `toggleMicDictation`, but look unrelated, and the orb vanishes after the first message, so the "main gesture" silently changes.
- At 720px and below the "Speak replies" label is hidden (`simple_study.css:2407-2408`), leaving a speaker icon and a 28x16 switch.
- On the welcome screen the orb sits at the top while the live "Listening" bar and streaming words appear at the bottom, off the user's gaze.

### P0-2. While dictating, nothing says how to finish or send
- `setMicListeningVisual` (`simple_study.js:874-898`) only changes `aria-label`/`title` on Send ("Finish dictation and send"): visually the send button is still the same up-arrow. The mic glyph never becomes a stop square. The textarea is silently `readOnly` (line 885), so tapping your own words does nothing.
- The live bar just says "Listening on this device" plus a timer (`simple_study.js:803-833`). A novice has to guess between tapping the mic (stops, keeps text, needs a second tap on Send) and tapping the arrow (stops and sends immediately).
- If the user taps Send before any word streams in, the button is disabled and nothing explains why.

### P0-3. Mic failures are technical, misdiagnosed, or hang forever
- Insecure origin (plain http): `navigator.mediaDevices` is undefined, so the toast says "Voice input is not available in this browser." (`simple_study.js:956-958`) although the browser is fine and HTTPS is the issue.
- Permission denied shows the raw browser string: `'Microphone unavailable: ' + err.message` (`simple_study.js:977-981`). It is a 3.6s toast, with no "blocked" card, no address-bar instructions, no Retry.
- While the permission prompt is pending, `micBusy` silently swallows every second tap (`simple_study.js:948-953, 968`); there is no "Waiting for microphone permission..." state.
- Model/worker failure: `loadModel` rejects (`tinyasr_client.js:294-301`), but `simple_study.js` only sets `live.failed = true` (`1145-1149, 1149`). The bar stays on "Preparing on-device speech model... 45%" (`1120-1126`) with no timeout. On stop, the backup transcription fails the same way and the user is told "I did not catch that. Try again." (`1175-1179`).
- Live stream errors surface as "On-device stream paused. Tap the mic to finish." (`1134-1139`), internal jargon with no reason and no retry.

### P0-4. Zivo talks over the mic, and audio outlives the screen
- `startMicRecording` (`simple_study.js:955-982`) never calls `stopSpeaking()`. If Speak replies or Listen is playing, tapping orb or mic records Zivo's own voice into the composer.
- Nothing stops dictation or speech on New chat, suggestion tap, sidebar navigation, or hidden tab. The `zivo-nav-page` listener (`simple_study.js:2535-2537`) only re-enhances pages, so the mic stays hot on Settings/Tools and the old answer keeps talking. Escape exists only for a pending mic send (`2526-2534`).

### P0-5. "+" is a junk drawer, not Attach
- The visible "+" in the composer is the upload button (`upload.js:1010-1018`), but its click is intercepted by `learning_chat.js:5063-5071` and opens `renderPlusMain` (`learning_chat.js:1195-1239`) with 7 rows: Add photos & files, Quick check, Flashcards, Diagram, Study notes, More tools, Tools. Upload is row 1 of 7, and its subtitle "Upload from computer" is wrong on a phone.
- `decorateUploadButton` (`learning_chat.js:1097-1108`) overwrites the label to "Add photos and files, and study tools". It is the same "+" glyph as the sidebar "New chat" button.
- `qa_composer_plus.js:57-58` expects a different 5-row menu ("Add photos & files|Tools|Explain|Check code|All tools"), so the live menu and its QA already disagree.

### P1-1. "Listen" is two taps deep and contradicts the docs
- `makeRail` (`simple_study.js:1508-1595`) shows Quick check, Flashcards, Diagram, More. Notes, Listen and All tools live in the hidden `.zs-stick-more-menu` (`1536-1546`). `docs/simple_study_chat.md:13` lists Listen in the visible row.
- "All tools" inside More duplicates sidebar Tools and the + menu's Tools row.

### P1-2. Read aloud is fragile even after you find it
- Auto Speak replies only reads the newest finished row (`observeThread`, `simple_study.js:2360-2363`). A failed auto read is completely silent: `handleSpeechChunkFailure` toasts only when `run.manual` (`653`).
- The floating Stop pill is shown the moment TTS is requested (`speakText`, `simple_study.js:730-731`) although first audio can take seconds; there is no "Starting voice..." state.
- If auto-speak is reading row A, tapping Listen on row A restarts it from the top instead of stopping, because that button never gets `.is-speaking` (`1602-1605`). Only the pill stops it.
- Turning Speak replies on while an answer is already finished does not read that answer; the next reply is the first one spoken.

### P1-3. Dictation language is silently wrong for most languages
- `MODEL_BY_LANG` covers only en/es/it/pt and hi/mr/ur (`tinyasr_client.js:22-25`); `languageCode` returns `en` for everything else (`40-48`) and `tinyVoiceLang` passes the voice setting through it (`index.html:15456-15464`). A French, German, Chinese, Arabic or Japanese learner silently gets the English model. Settings' "Live dictation" row (`simple_study.js:2258-2265`) lists no languages.

### P1-4. Touch targets, focus and keyboard
- Mic, Send and + are 34x34px (`simple_study.css:748-753, 776-790, 794-801`); rail buttons are 32px (`529`). Below the 44px touch baseline.
- After a dictation stop, `finalizeLiveMic` calls `applyComposerText(..., true)` which focuses the textarea (`simple_study.js:1173, 868-871`). On phones this can raise the on-screen keyboard right after the user chose to talk, shifting the composer and hiding the Send arrow.
- Enter sends (`index.html:10389`), so a phone cannot write a second line; Shift+Enter and Escape-cancels-send (`simple_study.js:2526-2534`) have no visible hint.

### P1-5. Attachment chips are mini admin panels
- Each ready chip exposes Study, Open and x (`upload.js:489-521`), plus meta like "OCR 87% - check text" or "Already on your shelf", and failures like "Upload failed (HTTP 413)." (`788`). Limits are 8 files / 1 GB (`114-117`).
- While uploading, Send is disabled with no reason shown (`index.html:10328`); pressing Enter only fires a toast (`index.html:14031, 14045`).

### P2
- Settings' "Live dictation" row looks like a setting but is a dead row with a badge (`simple_study.js:2258-2265`).
- Stop-speaking pill (`simple_study.css:958-979`, fixed at bottom 100px) and the new live bar stack in the same zone above the composer; with auto-speak and dictation both active they collide.
- Orb gets `.is-listening` but no `aria-pressed` (`simple_study.js:882`). No shortcut focuses the composer or starts dictation.

## Target design: the 5-year-old composer

One row, one primary action, one voice identity. Delete the + menu from the simple shell.

Idle: `[ + ]  [ Ask anything...                     ]  [ (mic) ]`
With text: `[ + ]  [ Ask anything...                     ]  [ -> Send ]`

The right-hand slot is a single 44px round button that changes role: mic when the box is empty, Send arrow when there is text. Never two buttons competing for the same thumb.

| State | "+" | Text box | Right button | Bar above composer |
|---|---|---|---|---|
| Idle, empty | opens file picker | editable, "Ask anything..." | mic, label "Talk to Zivo" | hidden |
| Listening | disabled | read-only, streaming words, placeholder "Listening... your words appear here" | red rounded square, label "Stop" | pulsing dot + "Listening - tap Stop when you are done" + 0:07 |
| Finishing | disabled | "Writing down your words..." | spinner | hidden |
| Ready with text | opens file picker | editable, caret at end (desktop only) | dark round Send, label "Send" | hidden |
| Reply speaking | unchanged | unchanged | unchanged | no extra bar; source button and pill both read "Stop" |

Exact changes:
- One word per idea. Input is always "Talk" with a mic glyph. Output is always "Read aloud" with a speaker glyph. Remove "Speak" from output copy ("Speak replies" becomes "Read answers aloud"; keep the label visible at all widths, compact to "Read aloud" on phones).
- Orb: keep it as the welcome centerpiece, but give it the same mic glyph centered on the orb with a visible caption "Tap to talk", and swap to the Stop square while listening. Orb and composer mic share state, `aria-pressed`, and handler. After the first message the orb is gone and the composer mic is the only input control.
- Per-answer "Listen" becomes a visible pill beside Copy/Regenerate, not inside More. When any read-aloud starts (auto or manual), its trigger becomes "Stop", the pill shows "Starting voice..." until first audio, then "Stop".
- "+" always opens the file picker directly. Tools stay in the sidebar and the answer rail. On success, one compact chip: name, status, x. Drop Study/Open/Review buttons from the chip in the simple shell ("Study" duplicates Quick check/Flashcards).
- Errors render as a dismissible inline card where the live bar sits, not a toast:
  - Denied: "Microphone is off for Zivo. Tap the lock icon in the address bar, allow Microphone, then tap Try again." [Try again]
  - Insecure origin: "Voice needs a secure connection (https). You can still type."
  - No device: "No microphone found. You can still type."
  - Model failure or 20s timeout: "Voice typing could not start. Check your connection." [Try again] [Type instead]
  - Empty result: "We did not hear anything. Tap the mic and try again."
- Listening hygiene: starting a mic stops any speech first. Stopping happens automatically on navigation, New chat, suggestion tap, and hidden tab. Do not autofocus on touch after stopping.
- Language honesty: Settings row lists "Voice typing works in English, Spanish, Italian, Portuguese, Hindi, Marathi and Urdu." If the chosen voice language is outside that set, show "Voice typing uses English for now" before the mic is tapped (or disable it with that note).

## Quick wins (in order)

1. Stop audio before listening and on leaving: `web/features/simple_study.js` `startMicRecording` (line 955) add `stopSpeaking()` after the capability checks; in `init`, extend the `zivo-nav-page` listener (2535-2537) and add `visibilitychange` to call `stopSpeaking()` and `stopMicRecording()`.
2. Surface Listen: `web/features/simple_study.js` `makeRail` move `['listen', 'Listen']` from line 1537 into the `actions` array (1524-1528). Update `test_simple_study_surface.py:38` and rail checks in `qa_simple_study.js`.
3. Real stop/send visuals while dictating: `web/features/simple_study.js` `setMicListeningVisual` (874-898), `ensureMicLiveBar`/`updateMicLiveBar` (803-833); `web/features/simple_study.css` `#zsMicBtn[aria-pressed="true"]` (1364-1376) swap to a stop-square glyph, and under `body.zs-mic-live` give `#sendBtn` an accent ring. Live bar idle copy (810-815, 1081): "Listening - tap Stop when you are done".
4. Plain mic errors: `web/features/simple_study.js` `startMicRecording` (956-981) check `window.isSecureContext`, map `NotAllowedError` / `NotFoundError` / `NotReadableError`, and render persistent text in `#zsMicLive` with `role="alert"`; in `startLiveRecording` (1145-1149) handle `startPromise` rejection by cancelling capture and showing the model-failure card with a 20s timer.
5. Make "+" attach again: `web/features/learning_chat.js` `zivo-upload-plus` listener (5063-5071) return early when `document.body.dataset.zsSimple === '1'`; `web/upload.js` lines 1014-1015 set label "Add a file". Re-sync or retire `qa_composer_plus.js` for the simple shell.
6. Fix read-aloud toggle and silent failures: `web/features/simple_study.js` `handleRailAction` (1602-1605) treat `speechRun.row === row` as stop; `observeThread` (2362) pass the row's Listen button as trigger; `handleSpeechChunkFailure` (653) toast for auto runs too; `speakText` (730-731) show "Starting voice..." until playback resolves.
7. Language guard: add `ZivoTinyASR.supportsLanguage(code)` in `web/features/tinyasr_client.js` (after 40-48); in `simple_study.js` `startMicRecording` (960-965) block unsupported languages with the inline note; update Settings row (2258-2265) to list supported languages.
8. Tap targets and mobile focus: `web/features/simple_study.css` 748-805 set `.zivo-upload-btn`, `#zsMicBtn`, `#sendBtn` to 44x44 and raise `.zs-action` (529) on coarse pointers; `simple_study.js:1173` pass `moveCaret = !matchMedia('(pointer: coarse)').matches`; keep `.zs-speak-label` visible (2407-2408).

## Verification steps

- Viewports: 1440x900, 1024x768, 768x1024, 390x844, 320x568, 844x390 landscape; light and dark; keyboard-only; prefers-reduced-motion.
- Welcome: one input identity (orb and composer mic share glyph, label, pressed state), one visible output label at every width, + opens the file picker in one tap, 44px targets, live bar never overlaps welcome cards or composer.
- Typing: Send enables on text; Enter sends; Shift+Enter newline on desktop; empty Send is visibly disabled; stop and queue-send do not collide while streaming; queued chip cancels.
- Dictation happy path: start from orb, from mic, and on a second turn (orb gone); partials stream; mic shows Stop square; Send sends in one action; Escape cancels; manual stop keeps editable transcript; browser mic indicator turns off after stop, send, navigation, New chat and hidden tab; starting the mic silences any playing reply.
- Failures (mock in DevTools or Playwright): permission denied, prompt left pending 5s then allowed, missing `mediaDevices` on http, offline model download, model load hanging past 20s, silent room/empty transcript, rapid double-tap mic, + tapped while permission pending, unsupported file type, >1GB file, 9th file, interrupted upload with Retry, Enter while uploading.
- Read aloud: Speak replies on reads the next finished answer; its row button and pill both say Stop; tapping the row button stops instead of restarting; pill shows Starting before audio; manual and auto failures both show a message; toggling off or navigating away stops mid-sentence; Listen is visible without opening More; text restores to rich Markdown after stop.
- Languages: voice language French shows the English-only note and does not silently record; each supported language loads its pack; blob fallback shows the same states.
- Regression: `qa_simple_study.js`, `qa_stream_send.js`, `qa_listen_highlight.js`, `qa_composer_plus.js` (after sync), `test_simple_study_surface.py`, `test_text_policy.py`.
