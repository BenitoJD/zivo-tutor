# UX Audit 06: Settings, Preferences, Account and Profile

Auditor: UX auditor 6 of 10. Read-only audit of the learner shell (`body[data-zs-simple="1"]`).
Files inspected: `web/index.html`, `web/features/simple_study.js`, `web/features/simple_study.css`, `web/features/reading_comfort.js`, `web/features/personalization.js`, `web/features/tokens.js`, `web/features/learning_chat.js`, `web/features/learning_access.js`, `web/i18n.js`, `web/locales/*.json`, `docs/simple_study_chat.md`, `docs/clarity_refresh.md`, `docs/screenshots/*`, `qa_simple_study.js`.
Context: the clarity refresh restyled Settings into 13 calm cards with a section nav, but the card count, control count and technical copy are still current.

## Snapshot: what Settings is today

- One page (`#pageSettings`, rendered by `renderSettingsPage`, web/index.html:18401-18555) with 13 cards injected from six modules: Appearance, Language, Reading comfort, How I learn, Voice, Thinking depth, Language model, Account, Quick actions, Automations, Privacy, Your data & backups, About you & memory.
- Roughly 110 always-visible controls (3 theme + 6 language + 24 reading comfort + 9 voice + 4 thinking + 2+ model choices + 1 account + 4 quick actions + 7 automations + 25 how-I-learn + 19 data/backup + 7 profile/memory), plus per-item backup and memory buttons.
- Sidebar has only New chat, Review, Tools, Settings (simple_study.js:130-161). Profile and Account are buried inside Tools (`tools-page` gallery, index.html:28958+) or inside Settings cards; the sidebar profile prompt is hidden (simple_study.js:172-173).
- A second, separate "Learning settings" modal with 10 more checkboxes lives in `web/features/learning_chat.js:1950-2049` and is reachable only from chat tool popovers (lines 1026, 1269, 1336). Settings never links to it.
- A third preferences surface is the onboarding "About you" modal (web/index.html:9527-9554), which edits the same four profile fields as Settings and the Profile page.

## Findings, prioritized

### P0: a novice cannot see the forest for the cards

1. **Too many controls, no hierarchy.** ~110 controls across 13 cards, all expanded at once. A learner who wants "dark mode" or "bigger text" scrolls past voice, thinking depth, model plans, webhooks, PostgreSQL stats and three delete forms. Nothing is labelled Everyday vs Advanced.
2. **Section nav order does not match page order.** `SETTINGS_NAV_GROUPS` (simple_study.js:2140-2145) orders How I learn inside Experience, but its card is DOM card 10; Workspace lists Automations (card 13) before About you & memory (card 12) and Your data (card 11); Privacy (card 9) is last in the nav. Clicking down the nav jumps up and down the page. The nav also contains a dead entry, `'Profile & memory'` (line 2143), which matches no card title. Active state is set only on click (lines 2192-2195); it never follows scroll and resets whenever the page re-renders. On mobile it becomes a 13-pill horizontal scroller.
3. **Text size, the most-needed accessibility control, is buried.** Appearance (index.html:18411-18423) has only Auto/Light/Dark. Text size lives inside the 24-control Reading comfort card (web/features/reading_comfort.js:59-67, 538-581) alongside line height, letter spacing, word spacing, line width, reading font, reduce motion and high contrast.
4. **Very little reading age.** Card titles and helper copy assume a developer ("Thinking depth", "To debug...", "On-device", "Language model"). Sections are dense paragraphs of server vocabulary.

### P0: jargon and contradictory privacy copy

5. **Technical vocabulary on the main Settings screen.** Privacy bullets (index.html:18532-18538): "PostgreSQL database", "TinyASR WebAssembly", "NeuTTS Mini 1 WebAssembly", "Pi". Data card: "Local PostgreSQL ... schema v22" (24763), "owner read only", ".zivo.tar.gz" (24835), "Pi session files", "Live in-memory caches" (24857-24858), "JSON is lossless" (24841), "LMS feeds" (24907), "retention window". Automations: "webhook endpoint such as n8n", "X-Zivo-Signature header", "HMAC signing", raw event names `turn_finished`, `review_due`, `backup_done`, `diagram_finished` (web/features/tokens.js:9, 625-627, 647-663). Voice card says "TinyASR" and "On-device" badge (simple_study.js:2261-2264). Help troubleshooting (lines 27717-27725) says "confirm the selected plan has a key configured" and "server NeuTTS weights installed".
6. **Privacy statements contradict each other.** Settings Privacy (index.html:18534) says reply text is never sent to any speech API; Account page (27505) says "Voice characters count text sent to cloud text-to-speech. Speech recognition calls count cloud transcription requests" and lists `tts_chars` / `asr_calls` meters (27484). The same privacy prose is repeated three times (Settings Privacy 18532-18538, data card "What leaves this server" 24866-24878, Help page 27702-27708) and they drift.
7. **Help page dead-end and duplication.** Help has a separate "Where things live" link list, "Public guide & trust" links incl. GitHub source, a second privacy summary, and troubleshooting aimed at operators. "Open data controls" (27703) navigates to Settings and scrolls to `#dataCard` after a 220 ms timeout, racing the async render.

### P1: settings split across hidden surfaces and mixed save models

8. **Learning settings is orphaned and the Fair Check hint goes nowhere.** `PREF_TOGGLES` (learning_chat.js:58-69) includes Straight talk, Focus lane, Thread torch, Switch path, Style autopilot, Kids mode, Call mode, Whisper class, Heard That Right?, Think-aloud wait, Tricky words. The quiz copy tells the learner to "Turn on Fair Check in Learning settings" (web/features/learning_access.js:2772), but the Settings page has no link, button or card that opens that modal.
9. **Language card mixes three save behaviours.** Interface language saves on change (index.html:20123), Voice language saves on change (20148), target language and level require a "Save language practice" button (20137-20140). The timezone row adds a fourth pattern ("Refresh from browser", personalization.js:1546-1605).
10. **Saving language wipes the Settings page.** `saveProfilePrefs` re-renders the whole page unless `{rerender:false}` (index.html:19953-19965). The UI-language call (20123) and target-language Save (20139) omit that flag, so the page is rebuilt: focus is lost, the nav active state clears, async cards (model, account, data, speech packs) flash loading and refetch, and the scroll position can jump. The UI-language toast "Interface language updated" (20123) fires before the request resolves.
11. **Interface language is mostly a placebo.** `web/i18n.js` loads 69-key bundles (en/hi/mr/es) and only translates `[data-i18n]` nodes. `web/index.html` has 17 `data-i18n` attributes (old hidden sidebar rows only); `web/features/*.js` has zero. Every Settings label, the simple-study sidebar (simple_study.js:151-160) and all dynamic pages stay English after choosing Hindi, Marathi or Spanish.
12. **Profile, memory and goals are edited in two or three places.** Settings card "About you & memory" (index.html:19643-19686) duplicates Profile page "About you" and "Saved memories" (27166-27236); "Goal spaces" sits inside Settings "How I learn" (24694-24707) and again on Profile (27238-27272); onboarding modal duplicates the four fields. Profile page "Open learning settings" (27201) dumps the user at the top of Settings, not the card. Profile fields are card 12 of 13, so a new user never finds them (profile prompt hidden, simple_study.js:172-173).
13. **Account card is a stub.** Settings Account (18501-18509) only shows sign in/out status; usage meters, workspace ID and plan live only on Account page (27390-27508), which has no link from the Settings card. Account metrics use jargon ("API requests", "TTS characters", "MCQ generation", 27484).
14. **Quick actions and Keyboard shortcuts are duplicate noise.** Header "Keyboard shortcuts" (18406) + Quick actions card (18511-18526) + Shortcuts page (18558-18639) + Tools gallery entry all lead to the same 20-row shortcut sheet aimed at power users.
15. **Voice card has dead DOM and two sources of truth.** Legacy `#setVoiceToggle` / `#setHandsFreeToggle` rows are still built (18430-18450) and hidden by CSS class (simple_study.js:2236-2240). Speaking speed has both a 0.5 to 2 slider in 0.05 steps (18456-18465) and 5 preset buttons (18466-18474). Voice picker (20057-20114) shows only 2 English voices, or a "No Hindi voice ... will use the English voice" paragraph. The "Voice language" select lives in the Language card, not the Voice card.

### P1: hidden sync, persistence and safety issues

16. **Topbar and Settings speak-replies sync works, but only via localStorage.** `toggleSpeakReplies`/`updateSpeakButton` (simple_study.js:209-231) and `syncSettingsSpeakRow` (2217-2226) keep `aria-pressed`, `aria-checked` and `zivo-speak-replies` aligned, and qa_simple_study.js:489-498 verifies it. However theme (`zivo-theme`, index.html:9756), speak replies (`zivo-speak-replies`, simple_study.js:14), speed (`zivo-voice-speed`, 9713), reasoning (`zivo-reasoning`, 9743) and hands-free (`zivo-hands-free`, 22686) are device-local, while reading comfort and language prefs POST to `/api/profile`. Nothing tells the user which settings follow their account and which silently reset on another browser or device.
17. **Settings theme click briefly shows stale selection.** `setThemeChoice` (17992-17997) calls `syncSettingsPage()` immediately outside the view-transition callback; the selected chip only catches up when `applyTheme` calls `syncSettingsPage()` again inside the transition (9815). Under `document.startViewTransition` this is one frame late; without transitions it is fine.
18. **Irreversible actions sit in the open.** Delete all chats / Delete everything / Replace all / Restore from file / Prune now are always visible in "Your data & backups" (index.html:24792-24916). Typed confirmations exist (DELETE ALL CHATS, DELETE EVERYTHING, RESTORE), but there is no backup-first step, no undo, and "Delete everything" explicitly leaves backup archives on disk (24915), which contradicts the label. "Delete all chats" also silently removes review items, quiz packs, exams and plan items (24907). Backup/summary copy is written for an operator, not a learner.
19. **Model card exposes server administration.** `renderLlmOptions` (18342-18367) lists provider plan, model label and "key missing" / "API key is not configured". A child cannot act on this; if a key is missing it is an operator problem. Help page reinforces it as a user fix (27716).
20. **Onboarding/profile optionality is unclear.** Modal fields "Where do you live?" and "What do you do?" look required; only the last field says "Optional" (index.html:9541-9546). "Skip for now" silently POSTs an empty profile with `onboarded: true` (19546-19556).

## Proposed two-tier Settings model

Everyday (default view, 5 cards, about 22 controls, no disclosure):
1. **Look** - Theme: Auto (Match my device) / Light / Dark. Text size: Small / Medium / Large / Extra large (moved up from Reading comfort, bound to `ZivoReading.setPref('size', ...)`).
2. **Voice** - "Read answers out loud" on/off switch (synced with topbar). Voice: Arthur (male) / Nora (female). Speaking speed: Slower / Normal / Faster plus "Fine tune" slider. One static info row: "Talk to Zivo by tapping the mic or orb. Your voice stays on this device."
3. **Language** - "Zivo speaks": English / Hindi / Marathi / Spanish (with an honest note until fully translated). "I am learning": text field plus "My level": Beginner / Intermediate / Advanced. All autosave, no Save button.
4. **About you** - "What should Zivo call you?"; "Things Zivo remembers" list with Remove and Add; link "Open my full profile".
5. **Account** - "Signed in as {name}" plus Sign out (or Sign in with Google); link "See usage and limits" to Account page; link "Help and keyboard shortcuts".

Advanced (single collapsed `<details>` titled "Advanced settings", placed last, closed by default; plain labels, no server terms):
- **How Zivo explains** (was How I learn): Reading level (Simple / Standard / Expert), Explanation style (Default / Example first / Step by step / Direct / Exam focused / Socratic / Big picture), Tone (Default / Warm / Neutral / Playful / Direct), Answer length (Default / Short / Full), Diagram style (Clean / Cartoon). Remove Goal spaces (keep on Profile/Plan).
- **How much Zivo thinks** (was Thinking depth): Auto (Recommended) / Quick (Low) / Balanced (High) / Deepest (Max).
- **Reading comfort**: Line spacing, Letter spacing, Word spacing, Line width, Reading font (Default / Serif / Easy to read), Reduce motion (Match my device / On / Off), High contrast, Reset defaults. Keep Text size in Look only.
- **Accessibility and learning modes** (merged Learning settings modal): Straight talk, Focus lane, Fair Check, Kids mode, Call mode, Whisper class, Heard That Right?, Think-aloud wait time; nest "Thread torch" and "Switch path" under "Screen reader and switch access". Remove Style autopilot and Tricky words from the main list or label them plainly.
- **Answer engine** (was Language model): 2 to 3 plain choices such as Standard / Fast / Most careful; if unavailable show one sentence "This option is not available on this server."
- **Connected apps** (was Automations): plain event labels ("When a chat answer finishes", "When review cards are due", "When a backup completes", "When a diagram finishes"); keep URL/secret behind "Set up a connection".
- **Time zone and date format**: auto-detected value plus "Update from this device".
- **Privacy and your data**: 3 plain sentences on what is kept and what leaves the device (no contradiction with Account page). Actions: "Download a copy", "Back up now", then a collapsed red "Danger zone" containing "Delete my chats" and "Delete all my data" with a "Back up first" button and the note "Saved backup files still keep copies." Retention, restore from file, temporary files and raw backup list stay under a nested "Restore or clean up" disclosure.
- **Keyboard shortcuts**: one link row; remove the duplicate Quick actions card.

Top 15 labels, now vs proposed:

| # | Now | Proposed |
|---|---|---|
| 1 | Appearance: Auto (Match system) / Light (Light paper) / Dark | Theme: Auto (Match my device) / Light / Dark |
| 2 | Reading comfort > Text size: Small / Medium / Large / XL | Look > Text size: Small / Medium / Large / Extra large |
| 3 | Speak replies (switch) | Read answers out loud |
| 4 | Voice picker: Arthur (English, male), Nora (English, female) | Voice: Arthur (male) / Nora (female) |
| 5 | Speed: slider speaking speed 1.00x + 0.75, 1, 1.25, 1.5, 2 | Speaking speed: Slower / Normal / Faster, Fine tune |
| 6 | Live dictation + On-device badge | Talking to Zivo (info row): Your voice stays on this device |
| 7 | Interface language | Zivo's language (menus and labels) |
| 8 | Language practice: target language | I am learning |
| 9 | Language practice level | My level: Beginner / Intermediate / Advanced |
| 10 | Voice language | Spoken language |
| 11 | Thinking depth: Auto / Low (Quick replies) / High (Balanced depth) / Max | How much Zivo thinks: Auto / Quick / Balanced / Deepest |
| 12 | Language model: plan + model + "key missing" | Answer engine: Standard / Fast / Most careful |
| 13 | How I learn: Reading level, Explanation style, Tone, Answer length, Diagram style | How Zivo explains: same five fields, plainer options (Example first, Big picture, Short, Full, Cartoon) |
| 14 | Your data & backups: Create backup now, Rescan backups, Export JSON ("JSON is lossless"), Restore from a file | Your data: Download a copy, Back up now, Restore (advanced nested) |
| 15 | Delete all chats / Delete everything | Danger zone: Delete my chats / Delete all my data (with backup-first step and backup caveat) |
| 16 | Privacy: PostgreSQL, TinyASR WebAssembly, NeuTTS Mini 1, Pi bullets | What stays private: three plain sentences, no product or engine names |

## Quick wins (exact locations)

1. **Fix nav order, dead entry and stale active state.** `web/features/simple_study.js:2140-2145` (`SETTINGS_NAV_GROUPS`, drop `'Profile & memory'`), `2162-2202` (`buildSettingsNav`): build items in `.set-grid > .pg-card` DOM order and add a scroll listener to set `.is-active`; re-apply after re-render.
2. **Stop the full page wipe on language saves.** `web/index.html:20123` and `20139`: pass `{rerender:false}` to `saveProfilePrefs` / `applyUILanguage(..., {persist:true, rerender:false})`; move the toast into `.then(ok)` so success is not announced early. `saveProfilePrefs` is at 19953-19965.
3. **Make the Language card consistent.** `web/index.html:20115-20161` (`renderSettingsLanguageCard`): autosave target language and level on change/blur like the other two selects, delete the "Save language practice" button (`settingLanguagePracticeSave`, 20137-20140).
4. **Promote Text size to Appearance.** Add a 4-button row in `web/index.html:18411-18423` calling `window.ZivoReading.setPref('size', val)` (`web/features/reading_comfort.js:707-719`) and sync selection in `syncSettingsPage` (`web/index.html:17998-18027`); wrap remaining groups from `web/features/reading_comfort.js:59-67` in a collapsed disclosure inside `buildSettingsCard` (538-581).
5. **Replace technical copy on the Settings surface.** `web/index.html:18532-18538` (Privacy bullets), `24763` (PostgreSQL/schema meta), `24835` (`.zivo.tar.gz`), `24841` ("JSON is lossless"), `24855-24858` (temp file bullets), `24868` (TinyASR/NeuTTS/Pi); `web/features/simple_study.js:2261-2264` (TinyASR/On-device); `web/features/tokens.js:625-627, 647-663` (HMAC, n8n, event ids); `web/features/learning_chat.js:58-69`. Move raw details into the Advanced disclosure.
6. **Surface Learning settings and fix the Fair Check dead end.** `web/features/learning_chat.js:1968-2049` (`openSettingsModal`; expose it on `window` or dispatch an event), add a Settings button or card in the Advanced tier that opens it, and make `web/features/learning_access.js:2772` point at that control instead of "Learning settings".
7. **Remove duplicates and dead DOM.** Delete or convert the Quick actions card (`web/index.html:18511-18526`) to one Shortcuts link; remove Goal spaces from `buildHowILearnCard` (`24694-24707`, duplicate of Profile page `27238-27272`); stop building legacy voice rows (`18430-18450`, already hidden by `simple_study.js:2236-2240`); add "See usage and limits" link in the Account card (`18501-18509`) to `navigatePage('account')`; make `ppStyleSettingsBtn` / "Open learning settings" (`27201`) scroll to `#howILearnCard`.
8. **Contain and explain destructive actions.** `web/index.html:24897-24916` (`renderDataCard` delete blocks), `24792-24836` (restore replace), `24880-24895` (retention/prune): wrap in collapsed `<details>` with a "Back up first" button, rename buttons as above, and state that backup archives survive "Delete everything" (24915) and that deleting chats removes review cards, quiz packs and plan items (24907).
9. **Be honest about translations or finish them.** `web/index.html:20119-20124` lists Hindi/Marathi/Spanish, but `web/i18n.js` has 69 keys and `web/features/*.js` has zero `data-i18n`. Either call `ZivoI18n.apply(host)` after `renderSettingsPage` and add keys for Settings + `simple_study.js` sidebar (151-160), or label the option "Menus (English only for now)" and move it under Advanced.
10. **Make persistence explicit.** Device-local keys: `zivo-theme` (index.html:9756), `zivo-voice-speed` (9713), `zivo-reasoning` (9743), `zivo-hands-free` (22686), `zivo-speak-replies` (simple_study.js:14); server-synced: reading comfort (`reading_comfort.js:300-315`) and language prefs (`index.html:19953`). Either store the local ones in `/api/profile` prefs too or show "On this device" beside them.

## Verification

1. `python qa_text_policy.py` and `python -m pytest test_text_policy.py -q` must report zero em/en dashes (this file included).
2. `node qa_simple_study.js`: update the nav-order assertion at `qa_simple_study.js:468-473` to the new order; keep the 390px settings fit check (564-578) and the Speak replies sync check (489-498) green.
3. In Chrome at 1440x900 (Light and Dark), 390x844 and 280px fold:
   - Open Settings from sidebar. Everyday shows 5 cards and at most ~24 controls; Advanced is closed; no horizontal overflow.
   - Tab order: every control reachable with a visible focus ring; the Speak replies switch keyboard toggles.
   - Nav: each button reaches its card; nav order equals visual card order; active state follows scroll and survives a page re-render.
   - Theme: click Light then Dark; pressed state changes in same frame, reload keeps choice, Auto follows OS.
   - Text size: change in Look; reading text resizes live, survives reload and appears on a second browser profile (server-synced).
   - Language: change Zivo's language and I am learning; page does not jump to top, focus stays, one success message, values persist after reload.
   - Speak replies: toggle Settings then topbar, and topbar then Settings; `aria-checked`, `aria-pressed` and `zivo-speak-replies` match; reload keeps state; second device shows whichever policy was chosen in quick win 10.
   - Fair Check: follow the quiz hint and reach the toggle in at most 2 clicks from Settings.
   - Danger zone: "Delete all my data" disabled until exact phrase typed, "Back up first" is offered, copy says saved backups keep copies, no one-click delete.
   - Copy scan on Everyday view: none of PostgreSQL, TinyASR, NeuTTS, Pi, HMAC, webhook, schema, API key visible.
4. Regression: `python -m pytest test_simple_study_surface.py test_i18n_language.py test_guest_access.py -q`; check Account, Profile, Help and Shortcuts pages load with zero console errors and consistent privacy wording versus Account page (index.html:27505).
