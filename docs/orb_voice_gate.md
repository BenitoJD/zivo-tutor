# Orb-only audio gate and instant text replies (2026-12-24)

Typed text mode is silent by default and renders replies immediately. Audio, microphone, spoken replies and Listen controls belong only to an orb voice session.

![Default silent text mode in Light](screenshots/orb-only-default-light.png)
![Instant typed reply with only Copy and Download](screenshots/orb-only-typed-light.png)
![Orb voice session listening in Light](screenshots/orb-voice-open-light.png)
![Voice reply with Play answer, Listen and Queue available](screenshots/orb-voice-reply-light.png)
![Listen queue active inside the orb voice session](screenshots/orb-voice-listen-light.png)
![After leaving voice mode, old reply audio controls are hidden](screenshots/orb-only-after-exit-light.png)
![Silent text default on 390 px Dark mobile](screenshots/orb-only-mobile-dark.png)

## Behavior

- **Fresh default:** the shell starts with `body.voice-off`, `voiceEnabled = false` and `voiceMode = false`. Initialization clears any old `zivo-voice` localStorage value instead of reading it, so previous opt-ins cannot turn audio back on. The welcome and composer orbs remain visible as the only voice entry.
- **Silent text replies:** typing a question always sends `speak:false` with no `voice_speed`, even if the response contains `audio_b64`. The reply is rendered complete on arrival with no word-by-word reveal delay, Copy and Download are immediately visible, and no Play answer, Listen, Queue, topbar speaker or speed pill is shown.
- **Server default:** `/api/chat` now runs cloud TTS only when the request explicitly sends `speak:true` or `speak:"sentences"`. Missing or false `speak` returns `audio_b64: null` and `timings.tts_sec: 0.0`.
- **Orb voice session:** selecting the welcome orb or the composer orb starts recording and enters the voice workspace. `voiceEnabled` becomes true only for that session: the topbar speaker appears pressed, the orb floats above the composer, microphone mute and end controls appear, the voice speed pill appears, and replies send `speak:true`. Spoken replies auto-play and use the synced word reveal; Play answer, Listen and Queue are available. When Listen is open in voice mode, its queue bar sits above the floating orb instead of covering it.
- **Leaving voice:** typing, focusing the composer, pressing Escape or End, or navigating away sets the audio gate false immediately, closes the Listen queue, pauses spoken audio, hides every audio control and returns to the silent text composer. In-flight replies after leaving voice mode render instantly and silently.
- **Other audio entry points:** `setVoiceEnabled(true)` from the topbar, Settings, command palette or `G` then `Q` refuses in text mode with `Tap the orb to start a voice session.` instead of enabling audio. The command palette hides voice, Listen and hands-free actions outside voice sessions. Selection Listen actions and quote Listen buttons are removed or gated in text mode. Settings shows the orb explanation and a Go to orb button. The Speaking lab start button routes to the Tutor orb and asks for a tap instead of starting the microphone itself.

## Files

- `web/index.html`: initialization that clears the stored voice opt-in, `setVoiceAudioActive`, orb-gated `setVoiceEnabled`, `startRecording({ fromOrb: true })`, instant silent `addAssistant` rendering, strict `spokenTurn = voiceEnabled && voiceMode` request logic, Listen and selection audio gates, Settings and command palette updates, and the final CSS gate hiding topbar speaker, Listen/Queue, quote Listen and Listen bar in `body.voice-off`.
- `tutor_app.py`: TTS runs only for explicit `speak:true` or `speak:"sentences"`.
- `qa_orb_voice_gate.js`: 15 browser checks covering default cleanup, hidden controls, refused audio entry paths, typed silence and instant rendering, full orb voice session, spoken audio, Listen inside voice mode, exit cleanup, follow-up typed silence, reload and 390 px mobile.
- `test_history_db.py`, `test_visual_guard.py`, `test_public_site.py`, `qa_wave_features.js`: updated contracts and assertions.
- `.github/workflows/ci-cd.yml`: runs `qa_orb_voice_gate.js` in browser QA.

## Verification

- `qa_orb_voice_gate.js`: 15/15.
- `qa_wave_features.js`: 36/36.
- `qa_thinking_ui.js`: 19/19.
- `qa_explanation_prominence.js`: 12/12.
- `qa_chat_diagrams.js`: 10/10.
- `qa_chat_stall.js`: 9/9.
- `qa_orb_avatar.js`: 9/9.
- `qa_visual_guard.js`: 6/6.
- Full unit suite: 1007 tests OK.
- `qa_text_policy.py`: PASS.
