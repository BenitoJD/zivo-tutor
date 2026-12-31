# Zivo simplification pass (2026-12-31)

This pass turns the UX audit in `docs/ux_audit/` into shipped behavior. The bar: one obvious next tap on every beginner surface, no dead controls, no technical words on first run, and no misleading promise.

## What changed

### Welcome and first run
- The welcome screen now asks one question: "What do you want to learn?" with "Type a question or tap the blue ball to talk." under it.
- The orb has a visible "Tap to talk" caption. Its accessible name is "Talk to Zivo" and it mirrors the listening state.
- The composer is grouped with the welcome content (it returns to the fixed bottom bar once a chat starts). The mic stays visible at all times; Send appears when there is text. Saved history stays visible in the sidebar on the main chat whenever there is a past conversation to return to.
- Three plain text chips replace the old stock-photo suggestion cards: "Why is the sky blue?", "Teach me basic Spanish", "Quiz me on animals".
- First run hides empty sidebar navigation, history, search, New chat, Read aloud and the old MCQ pill until the first chat exists.
- Local storage still marks the old starter guide as dismissed; the old starter and sample overlays are no longer reachable from Help.

### Guest mode
- `window.zivoOnGuestLimit` now renders an inline card above the composer instead of a modal. The "Not now" loop and the reload popup are gone.
- Active guests see a small strip: "You are trying Zivo as a guest. You can ask 6 questions. Sign in to save your chats." At two or fewer questions left it turns into a warning line.
- At zero, the composer is replaced by one card with a single primary "Sign in to continue" link.
- Feature blocks (uploads and similar) show an inline notice and keep the composer usable.

### Composer and voice
- The composer keeps the mic visible at all times and shows Send when there is text. During dictation the mic becomes a red Stop square, Send becomes "Send now", and the live bar says "Listening... tap Stop when you are done" with a "Writing down your words..." state while finishing.
- The live timer is `aria-hidden` so screen readers are not spammed every 180 ms.
- Mic failures render an inline, dismissible notice instead of a raw toast: insecure page, missing permission, no microphone, or unknown error each get a plain sentence.
- Starting the mic stops any speaking first. Navigating away, hiding the tab, starting a new chat or sending a suggestion stops dictation and speech.
- The "+" button always opens the file picker directly. The old seven-row plus menu is bypassed in the simple shell.
- "Listen" is a visible answer action, changes to "Stop" while speaking, and is restored when playback stops or fails. Auto read-aloud failure turns Read aloud off with a visible message.
- Top bar: "Speak replies" is renamed "Read answers aloud" (top bar label "Read aloud", visible on mobile) and the MCQ pill is removed from the top bar. A compact New chat button appears on screens narrower than 1200 px.

### Answers and overlays
- Regenerate now works (the hidden `.regen-row` override is replaced with a visible flex row). Thought summaries are hidden in the simple shell.
- A failed chat turn keeps any streamed partial text (dimmed), removes technical error text, and shows a friendly error card with one "Try again" button that replays the turn without consuming attachments twice.
- Quick check and flashcard overlays now have a sequence token so closing while loading cannot reopen them later, a focus trap, focus return to the opener, and `aria-labelledby` tied to the panel title.
- Quick check actions ("Another check" and "Done") stay hidden until an answer is graded; grading failure offers "Try again" without losing the selection; start failure offers retry.
- Flashcards complete with a Done button and move focus to the new card or the completion button.
- Old history answers no longer show follow-up questions; "What next?" appears only on the newest answer and no longer uses "(1)" style fallback questions. "More questions" is now "New questions".

### Tools, navigation and pages
- Sidebar gains a Chat row and keeps New chat, Review, Tools, Settings. The first-run empty state hides all of them.
- The Tools gallery opens with four large tiles (Review, Notes, Diagrams, Practice). Everything else, including the old Quick access chips, lives behind a closed "More tools" button.
- Header Refresh buttons are hidden across tool pages in the simple shell.
- Speaking lab shows the user's report or empty state first and tucks the extra voice tools into a closed "More speaking tools" disclosure.
- Practice shows one friendly empty state with "Ask Zivo a question" and "Make a quiz from my notes" instead of dead exam controls when the bank is empty.
- Notes hides its disabled toolbar until a sheet exists and uses plain empty copy.
- Number memory opens on "Remember a number" and moves the Secret code strip into the peg table tab.
- Library no longer embeds a second full vocabulary notebook.
- Review room hides the dead "Open learning map" buttons and rewrites ledger wording in its empty and completion states.
- Help no longer injects buttons for hidden starter or sample overlays.
- The `G then N` chord now actually starts a new chat instead of opening Number memory.

### Settings
- Everyday view shows five cards: Appearance, Language, Voice, Account, About you and memory. The other eight cards live behind one "More settings" button.
- Appearance gains a Text size row (Small, Medium, Large, Extra large) wired to `ZivoReading.setPref`.
- Settings nav is built in DOM order, drops the dead "Profile & memory" entry, and follows scroll with an active state.
- Language: selectors save without wiping or jumping the page; target language and level autosave on change; labels are plainer ("Zivo's language", "I am learning", "My level", "Spoken language").
- Voice: "Read answers aloud" with a plain description, and "Talking to Zivo" replaces "Live dictation" with "Private" instead of "On-device" or engine names.
- Privacy bullets, workspace summary, and backup copy use plain words instead of database, schema, Pi and engine names.
- Theme toggles and language saves still keep every existing API contract.

### Mobile
- Bottom navigation (Chat, Review, Library, Tools) is now visible on the Chat page too and sits at the bottom of the screen.
- Composer sits above the bottom navigation with a visible gap; list padding accounts for both; the Listen queue anchors to the measured composer height.
- Top bar and composer padding respect left, right and bottom safe-area insets with higher-specificity overrides.
- Secondary form fields use 16 px text on mobile so iOS no longer zooms on focus.
- Touch targets reach at least 44 px on coarse pointers (sidebar rows, rail actions, overlay buttons, tool tiles, chips).
- The mobile Library tab opens the page; the mobile Review tab opens the calm Review overlay.

### Visual system and accessibility
- `--faint` is raised to readable contrast in both themes; block labels are 12 px sentence case instead of 10.5 px uppercase.
- Global `:focus-visible` rings apply to buttons, links, inputs, selects, textareas and tab stops. The Review close button uses a real focus ring instead of an 18% gray shadow.
- Reduced motion now overrides component transitions with high specificity.
- Rate limited contrast and focus fixes apply to both Light and Dark themes.

### Front door
- Landing primary CTA labels unify to "Start learning free"; the hero copy is shorter and guest limits are honest (6 questions, 20 minutes).
- Hero side card, duplicate workspace links, floating corner orb, modes carousel, interactive console, compare preview and Learn grid are hidden with CSS so the visible landing is roughly 6 desktop screens and 10 phone screens, down from 9.7 and 16.9.
- The practice CTA on the pricing card now points at the real practice app (`/mcq/` on the app origin). The library link stays on the static explainers.
- Pricing removes the false "no trial countdown" and "same daily quotas for every account" claims.
- Login page: "Start learning free", one filled primary action ("Try it first, no account"), Google sign-in as a calm secondary button, mobile gallery collapsed so the first button is above the fold, and friendlier allowlist error copy.
- Every `?q=...` prefill from the site now sends itself once the app is ready, so one click from the landing produces a first answer with no typing.

## Verification

- `python3 qa_text_policy.py`: PASS (zero em/en dashes).
- `node --check` on all touched JavaScript and on every inline script block in `web/index.html`, `site/index.html` and `web/login.html`: PASS.
- `node qa_simple_study.js` against the live local server and headless Chrome: 27/27 PASS (welcome, always-visible mic composer, saved history in the main chat sidebar, Tools, Settings, mobile layout, guest strip, Quick check overlay, zero runtime errors).
- `.venv/bin/python -m unittest test_simple_study_surface test_text_policy test_guest_access test_public_site`: PASS after updating contracts for the new copy and paths.
- Headless Chrome screenshots reviewed for welcome desktop and mobile, Tools, Settings, landing desktop and login mobile.

## Follow-up pass (same day)

- **Deep pages:** Progress keeps the summary and Today/Report cards and folds the rest behind "More about my progress". Today drops stats, quick starts and the MCQ header button so the focus card leads. Vocabulary drops stats, helper essay and Devanagari button so add word and the list lead. Help is rebuilt around four plain quick-help answers, with system status and guides in closed disclosures and plain privacy copy. Jobs uses plain copy. Any navigatePage("review") call opens the calm Review overlay instead of the legacy review page.
- **Settings copy:** Unavailable model options say "not available right now" instead of "key missing" or "API key is not configured".
- **Real UI translation:** 88 new shell keys were added to English, Spanish, Hindi and Marathi locale bundles. The welcome, sidebar, top bar labels, guest strip, mic notices, live bar, answer rail, Quick check and Flashcards overlays, Tools tiles, and Everyday Settings card titles and nav follow the selected language live. Settings titles keep an English identity key so collapse logic stays stable.
- **Landing HTML:** the hidden hero card, duplicate workspace links, intro block, modes carousel, workflow console, how-it-works tiles, comparison block, Learn grid and floating corner orb were removed from `site/index.html` instead of only hidden with CSS. The page is about 4.5 desktop screens.
- **QA:** `qa_simple_study.js` was rewritten for the current shell and now passes 27/27 checks. `qa_simplified_shell.js` was folded into it and removed.
- **Tests:** `test_public_site.py` updated for the physically trimmed landing, the practice route and the login copy; `test_guest_access.py` updated for the new login button copy.

## Still open

- Legacy QA scripts besides `qa_simple_study.js` (workspace pages, review, notes, diagrams, landing, login) still carry some old shell assertions and need trimming when those suites are next run.
- Remaining advanced Settings cards (Automations, backups danger zone, model card) are hidden behind More settings but still use technical wording inside.
- Translations cover the learner shell and core Settings titles; deep tool pages and advanced Settings forms remain English.
