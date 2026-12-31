# UX Audit 04: Chat answer experience

Slice: sending a question -> reading the answer -> reacting to it (streaming, Markdown, Make it stick, What next?, inline diagram, Listen, Quick check, Flashcards, Copy/Regenerate, long answers, errors, history reload).
Sources read: `web/index.html` (doChat, addAssistant, addThinking, openHistorySession, addReplyExportButtons, addReplyTools, openRegenRow, error handling), `web/features/simple_study.js` (rails, diagram, Listen, overlays), `web/features/simple_study.css`, `web/features/studio_theme.css`, `web/richtext.js`, `docs/simple_study_chat.md`, `qa_simple_study.js`. Current-shell screenshots: `/tmp/zivo_simple_study_qa/01-chat-light.png`, `02-quick-check-light.png`, `03-flashcards-light.png` (Dec 31 12:06) and `05-mobile-dark.png` (Dec 30, slightly older rail). The `docs/screenshots/chat-*.png` and `explanation-*.png` files are legacy UI and not representative.

## What the learner sees today

1. Send -> composer locks, a quiet "Thinking" row appears (`addThinking`, index.html:12806), then the answer streams into `.msg.ai.streaming-answer` with a caret, live rich Markdown (`createStreamingAnswer` 13649, `balanceStreamingMarkdown` 13629) and auto-follow only when already near the bottom (gap < 260).
2. Final answer replaces the streaming row. A "Thought for Ns >" disclosure sits above the text for any turn over 1 second (index.html:13064-13106). There is no avatar or "Zivo" label.
3. Under the text: Copy and Regenerate (ghost 28px text buttons), a rule, "MAKE IT STICK" with Quick check / Flashcards / Diagram / More (Notes, Listen, All tools are hidden inside More), then "WHAT NEXT?" with 2 follow-up questions and "More questions". "Finding next questions..." shows briefly while the API call runs.
4. Quick check and Flashcards open `#zsToolOverlay`; Diagram draws inline between the answer and the action row; Listen (inside More) highlights words in place and shows a floating "Stop speaking" pill.
5. History reload rebuilds every row, repeats the full rails on every old answer, scrolls to the bottom before the rails and next questions finish mounting.

## Findings, prioritized

### P0 - broken or trapping

1. **Regenerate is a dead button.** `openRegenRow` (index.html:25161) inserts a `.regen-row` preset picker (Retry / Simpler / With an example / Go deeper / Cancel). `simple_study.css:475` hides `#thread .msg.ai .regen-row` with `display:none !important`, so tapping Regenerate does nothing visible and moves focus to an invisible button. Docs say Regenerate stays.
2. **Quick check's only primary button throws the question away.** "Another check" is rendered before an option is chosen (`renderQuickCheck`, simple_study.js:2012-2014; screenshot 02). A first-time user sees one big dark pill and taps it instead of an option. Grading failure dead-ends: `answered = true` is set before the POST (1976), the catch (2001-2005) leaves all four options disabled with a raw error string and no retry.
3. **Overlay exits are leaky.** Closing the loading overlay while the POST is in flight reopens the overlay when the response lands (`openQuickCheck` 1941-1956, `openFlashcards` 2018-2035, no token check in `setOverlay`/`closeOverlay` 1905-1920). No focus trap and no focus return. `setOverlay` focuses `.zs-close` (1912-1913), so Close paints with a loud accent focus ring as the visual primary (screenshots 02 and 03). Opening an overlay does not stop Listen: audio keeps playing behind the dim layer and the Stop pill (z-index 1300, css 958-979) is covered by the overlay (z-index 1400, css 808-817).
4. **Chat errors are dead ends that erase partial work.** In `doChat` catch (index.html:13831-13859) the streamed text is removed (13835), the user bubble stays, and a plain red line reads "Something went wrong: " + raw exception (13857; `.error` css at 249/1066). No Retry. `retryable` is computed (13782, 13858) and never used. The timeout path (13846-13855) is the opposite: it deletes the bubble and restores the question to the composer. Two failure styles, neither with a retry button.

### P1 - cognitive load and ambiguity

5. **The rails, not the answer, dominate.** Every completed answer over 120 characters gets 9 visible controls (Copy, Regenerate, 4 pills, 2 follow-ups, More questions) plus 3 hidden in More, and this repeats on every old answer in a thread. On top of that, live answers carry "Thought for Ns >", which expands to "No extra reasoning details for this turn." when there is no trace (index.html:13085).
6. **Labels collide and hide the voice-first path.** "More" (opens a menu) sits next to "More questions" (replaces follow-ups) and flips to "Less" while the menu items render after the word Less. "All tools" sits under "Make it stick" but leaves the chat entirely. "Make it stick" and "What next?" are idioms. **Listen is two taps deep inside More** even though listening is a core action, and while speaking its label stays "Listen" (no "Stop" state; `handleRailAction` 1602-1606). "Diagram" is a bare noun with no preview, no hide, and an error state that offers both Try again and the Diagram pill for the same restart.
7. **Canned follow-ups pass as personal ones.** `renderNextQuestions` (simple_study.js:1416) fills any empty list with `localNextQuestions` templates ("Give me a simple everyday example of this."). The history branch (1582-1591) calls it with `[]` for every old answer and then appends "Open More questions for fresh ideas.", so old chats show the same two stamped questions plus a debug-sounding instruction. Docs and `qa_simple_study.js` (139, 159) expect 3 questions; the UI shows 2 (`slice(0, 2)` at 1417). The rail label check at `qa_simple_study.js:152` uses `querySelectorAll`, which also matches hidden menu buttons, so it passes while Notes/Listen are hidden.
8. **Small targets, silent failures, invisible content in Copy.**
   - Tap targets: `.zs-action` 32px (34px mobile), `.replay` 28px, `.zs-next-item` 6px padding, `.zs-next-more` 12px text / 3px padding (css 484-494, 524-543, 686-724, 1040-1041). All below 44px; mis-tapping a What next item sends immediately.
   - Auto "Speak replies" failure is silent: `handleSpeechChunkFailure` (simple_study.js:653) only toasts when `manual`; the switch stays on with no sound.
   - Flashcards rebuild the panel on every flip and grade (2059, 2075-2088), dropping keyboard focus. Deck complete (2046-2051) has no Done button and always says "Saved for your next review" even when a card had no item id. Grade POST failure is swallowed (2086).
   - Copy copies more than what is on screen: `replyCopyText` (index.html:12007-12025) appends hidden `blocks`, hidden `quiz` with the correct answer and explanation, and the hidden legacy diagram label.
   - Opening a history chat shows no loading state (`openHistorySession` 14400-14449) and jumps to the bottom before rails and questions mount.

## The simplest answer card

**Answer first.** Only the answer text. Remove "Thought for Ns" from the learner shell unless real reasoning text exists. Keep streaming caret and auto-follow. Font and width stay as they are.

**One action row directly under the answer (max 4 quiet controls, 44px targets):**

| Control | Action | Notes |
| --- | --- | --- |
| Listen | Reads aloud; label becomes **Stop** while playing | Visible, never in overflow. Tapping stops. |
| Copy | Copies exactly the visible answer text | Label becomes "Copied" for 1.6s; no extra toast. |
| Practice | Opens one overlay with a "Quick check / Flashcards" switch | Replaces the "Make it stick" label and two pills. |
| More | Overflow menu | Holds Regenerate (one tap, no preset picker), Draw a diagram, Make notes. Remove "All tools" (sidebar has it). |

**Follow-ups only under the newest answer:** label "Ask next", two question buttons, and a "New questions" text button. Older answers keep only the action row (3 items: Listen, Copy, More). Drop "What next?" and "More questions" wording entirely.

**Inline diagram:** button label "Draw a diagram"; pending text "Drawing a diagram..."; success adds a quiet "Hide diagram"; error reads "That diagram did not render." with one Try again.

**Feedback states and copy:**

- Stream error: keep partial text dimmed, show inline card "I could not finish this answer." with [Try again] that re-sends the same question. Never print raw errors. Your question stays where it is.
- Quick check loading: "Making a quick check..." (no "Study tool / One moment"). Failure: "Could not make a quick check." [Try again] [Close].
- Quick check unanswered: no footer primary button. Answered: "Correct!" or "Not quite. The right answer is C." plus the explanation, then [Another check] primary and [Done] quiet. Grading failure: "Could not save that answer." [Try again] with the chosen option kept. Mark the rail button done after any graded attempt.
- Flashcards: complete state "Nice. You knew 3 of 4." with [Done] primary. Say "Saved for review" only for cards actually graded with an id.
- Listen failure: "Could not read this aloud. Tap Listen to try again." Show the same toast for auto Speak replies and switch the toggle off.
- Overlays: focus the panel, not Close; trap Tab; Esc, backdrop, Close all return focus to the button that opened the overlay; ignore responses from a closed overlay request. Stop speech when an overlay opens.
- History: light loader in the thread, one scroll after rails settle, no canned questions on old answers.

## Quick wins (exact locations)

1. **Regenerate:** either remove `.regen-row` from the hide list at `web/features/simple_study.css:475` and style it, or simpler: in `simple_study.js` intercept `.reply-regen` and call `window.runRegenerate(mid, 'retry')` directly (index.html:25182), leaving `openRegenRow` unused. One tap, no preset jargon.
2. **Listen first-class:** in `makeRail` (simple_study.js:1524-1558) move `['listen','Listen']` into visible `actions` and keep Notes/All tools in the menu; in `speakText` (705-801) set `opts.trigger.textContent = 'Stop'` and restore "Listen" in `finishSpeechRun` (553-581); call `stopSpeaking()` at the top of `openQuickCheck` (1941) and `openFlashcards` (2018).
3. **Overlay lifecycle:** add a `overlaySeq` counter bumped in `setOverlay`/`closeOverlay` (simple_study.js:1905-1920); capture it in `openQuickCheck`/`openFlashcards` and drop stale responses. In `setOverlay` focus `.zs-panel` (`tabindex="-1"`) instead of `.zs-close` (1912-1913), trap Tab, and store/restore the trigger element in `closeOverlay`.
4. **Quick check dead ends:** in `renderQuickCheck` (1959-2016) append the `.zs-panel-actions` only after an answer exists (or until then show a quiet "Skip question"); on grading catch (2001-2005) keep `answer` and offer Retry via the same POST; give start failures at 1954-1956 a Retry button. In `renderDeck` (2038-2096) add `.zs-panel-actions` [Done] at completion, restore focus to `.zs-flashcard` after flip, and fix the "Saved for your next review" claim.
5. **Rail noise and labels:** in `makeRail` (1508-1595) build the follow-up block only when `row` is the newest ready reply; rename `More` to a labelled overflow ("More actions") and `More questions` (1567) to "New questions"; drop the `localNextQuestions` autofill at 1416 and the "Open More questions for fresh ideas." line at 1590; bump targets in css 484-494, 524-543, 686-724 and 1040-1041 (`min-height: 44px` on mobile).
6. **Error card with Retry:** in `doChat` catch (index.html:13831-13859) keep the streamed row (dim it) instead of `streamingAnswer.remove()` at 13835, and replace `addError('Something went wrong: ' + e.message)` at 13857 with a friendly `.chat-error-card` carrying a [Try again] button that calls `doChat(payload, opts)` again; keep raw error text in `console.warn` only. Restore the question to the composer for non-retryable failures the same way the timeout path does (13846-13855).
7. **Hide thought noise:** add `#thread .msg.ai .thought-summary { display: none !important; }` to `simple_study.css` (or return null from `finalize` at index.html:13064-13066 when `!streamText`), and keep the summary only when a real trace exists. In `handleSpeechChunkFailure` (simple_study.js:645-654) toast for auto runs too and turn `speakReplies` off on failure.
8. **Copy what is visible and sync docs/tests:** in `addReplyExportButtons` (index.html:12200-12218) copy `row._replyText` (the visible answer) instead of `collectReplyExport` + `replyCopyText`; drop the "Copied to clipboard" toast since the button already says "Copied". Update `docs/simple_study_chat.md:12-14` and `qa_simple_study.js:139-170` to assert visible controls through computed style, new labels, and 2 follow-ups.

## Verification steps

1. Static: `python3 -m unittest test_text_policy test_simple_study_surface test_study_chat` (or `python3 qa_text_policy.py`) passes; no em or en dashes in touched docs.
2. Existing browser QA with the local server and CDP running (`ZIVO_URL` default `http://127.0.0.1:8788`, `CDP_URL` default `http://127.0.0.1:9334`): `node qa_simple_study.js`, `node qa_stream_send.js`, `node qa_inline_diagram.js`, `node qa_listen_highlight.js`. Update the rail assertions at `qa_simple_study.js:139-170` first so they fail on the current build for the right reasons.
3. Regenerate: one click on Regenerate replaces the answer and keeps the page on the same chat; no focus lands on an invisible element. Inspect with `document.activeElement`.
4. Error path: stub `/api/chat` to stream 40 characters then return 502. Expect partial text still visible, "I could not finish this answer." card, one [Try again] that replays the same question; no "HTTP 502" text on screen.
5. Quick check: close during loading and confirm the overlay does not reopen when the POST resolves; open and confirm focus is not on Close; confirm no primary button exists before choosing an option; pick a wrong option and confirm "Not quite." + correct option + explanation + [Another check] + [Done]; stub grade POST to fail and confirm [Try again] works with the same selection; Esc, backdrop and Close all return focus to the rail button.
6. Flashcards: flip and grade using only the keyboard and confirm focus stays inside the panel; finish a deck and confirm [Done] closes it; check "Saved for review" wording when an item has no id.
7. Listen: tap Listen and confirm the label reads "Stop", the active word highlights, tapping Stop restores the answer; open Quick check while Listen is playing and confirm audio stops (no hidden audio behind the overlay); force TTS failure with Speak replies on and confirm a visible message plus toggle off.
8. History: reload a 5-answer chat; confirm a loader appears, the view lands on the newest answer with its action row and follow-ups visible, older answers show no follow-up questions and no "Open More questions for fresh ideas.", and a second reload does not duplicate rails. Run once at 390px dark and check all action targets are at least 44x44 and there is no horizontal overflow.
9. Before/after counts to record: visible controls per answer (currently 9 + 3 hidden), taps to start Listen (currently 2), taps to stop speech (1 via pill, or reopen More), and visible controls on a 5-turn history thread (currently about 45).
