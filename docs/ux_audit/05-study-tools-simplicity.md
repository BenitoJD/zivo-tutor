# UX audit 05: Study tools beyond chat

Slice: every learner tool outside chat (Review modal, Tools gallery, Practice, Notes studio, Diagrams studio, Library, Sources, Vocabulary, Plan, Progress, Today, Speaking lab, Writing coach, Audiobooks, Number memory, Jobs, Help, Explore).
Method: read the render functions that draw each first screen (`web/index.html`, `web/notes.js`, `web/diagrams.js`, `web/audiobooks.js`, `web/numbers.js`, `web/features/practice_tools.js`, `web/features/listen_pipeline.js`, `web/features/simple_study.js`, `web/features/simple_study.css`, `web/features/mcq_studio.js`), counted controls and copy, and checked `docs/screenshots/`. The `workspace-*.png` shots predate the current render functions (they still show "Find your natural pace." and "Your learning pulse."); re-capture after fixes. No app code changed.

**Root cause:** the simple shell calms chat and Settings only. `simple_study.css` styles `#pageSettings` and leaves every other tool page untouched, so the learner meets the old workspace the moment they tap Tools. 12 tool pages still put a "Refresh" button in the header; the Tools page offers 28 destinations; the three hardest tools show 12 to 26 controls before any value or a usable empty state.

## 1. First-screen survey

| Tool (source) | What loads first | Jargon, sub-features, dead controls | Single job |
|---|---|---|---|
| Speaking lab (`index.html` 17560, 17426; `listen_pipeline.js` 2311) | 2 header buttons, then 7 tool cards (~20 controls: voice quiz, reading coach, recap, dictation vocab, spoken review, language drills, audio lessons) | Own data and "No spoken turns yet" empty state sit below all 7 cards (17570 vs 17579). Jargon: wpm, TinyASR, "Pi coaching note", "Voice-only quiz mode", "Dictation vocabulary" | Talk 30 seconds, see my pace |
| Practice hub (`index.html` 23906, 24606; `practice_tools.js` 882, 1021, 1145; `mcq_studio.js` 654) | 6 tabs (5 + injected SQL lab), 3 header actions, 3 kind chips, search, Quick 5 / Random 5 / Weakest 5, length select, disabled "Start practice exam (0 selected)", Saved questions, "Import Anki or TSV" card | Dead controls on an empty bank. Quiz packs tab is a 5-step wizard (Source, Scope, Exam profile, Count, Generate). Jargon: Anki, .apkg, TSV, MCQ, LMS, SQL lab, cloze | Answer 5 questions |
| Notes studio (`notes.js` 834-1170) | 2 header buttons, 3 source tabs, link/paste/select, optional focus, 4 outputs x 3 modes x 10 styles x 8 papers (960 combos), Customize disclosure, Generate, 6 disabled toolbar buttons (Copy, PNG, PDF, Add section, Quiz me, Flashcards) | Empty paper copy tells users to pick mode, style and paper that are hidden inside closed Customize (1058-1074 vs 1158-1165). Jargon: "Handwriting style", "Paper layout", "Cornell", "Kraft", "Study mode" | Turn my material into notes |
| Diagrams studio (`diagrams.js` 553-870) | 2 header buttons, 3 source tabs, prompt box, Structure (10 types), Style (9 presets), Create diagram | Types include ERD, Waterfall, Sequence, Dataflow, Lifecycle, Class; Architecture is the default for any prompt. Disabled Refine input is hidden until a diagram exists (fine) | Draw this idea |
| Tools gallery (`index.html` 28968-28999; `simple_study.js` 2114) | Back button, "Quick access" row (5 buttons), 3 sections of 23 tiles = 28 destinations | Quick access leads with dev items: Saved excerpts, Files & uploads, Check the AI, Signed proofs, Dictation speed log. Hints: "Spaced recall due now", "Anonymous file sharing, 1 GB, 2-hour links", "Number pegs, stories and drills" | Open the one tool I need |
| Progress (`index.html` 17848, 17903-17908, 23029-23500) | Refresh, 4 stats, 8 cards: Your day at a glance, Progress report, Study rhythm and reminders, Weekly review, Last 7 days, Practice next, Study mix, Recent chats | 20+ controls: 7/30/90 days, Print, HTML, CSV, goal space select, confidence, reflection, "Also refresh next week's study plan", Use suggested timing. Jargon: "honest denominators", digest, plan start hour | Show one win and the next step |
| Vocabulary (`index.html` 26985; `listen_pipeline.js` 2344) | 3 header buttons (Refresh, Study library, Spoken review), 4 stats, add form, Devanagari helper, search, Review due toggle, rows of Again/Good/Easy/Delete, "Make words stick" essay card | Jargon: Devanagari, spaced review, gloss, "Grades adjust the next due date". Duplicates the notebook card embedded in Library | Save a word |
| Library (`index.html` 17751-17809, 20291) | 3 header buttons (Vocabulary, Refresh, New chat), full "Vocabulary notebook" card (2 inputs, Save word, Devanagari, Review due, grade buttons), then library search, up to 15 filter pills, cards with Open chat + Quiz me | Two empty states and two jobs on one screen. Copy says "SM-2 rhythm" and "Learning Ledger". Filter labels: Cloze, Worked solutions, Code review, Compare tables, Number memory, Quick checks | Find something I saved |
| Number memory (`numbers.js` 206-300) | Refresh, "Secret code" strip (10 digit chips), 3 tabs with sub-labels, default Peg table (set select, New set, Rename, Reset, Delete, import, search, 100-peg grid) | Jargon everywhere: "00-99 character and action pegs", "Peg set", "Secret code", "slot, initials, character or action". The user must learn a system before remembering one number | Remember this number |
| Today (`index.html` 25465-25640) | 3 header actions (Start MCQs, Ask Zivo, Review N due), 4 stats, Today's focus (Next step, Today's three with 3 rows + Re-pick + Ask Zivo, Loose ends, 25/50 min focus, Open Plan), Last 7 days, Continue a chat, Quick starts (6 buttons), Study jobs | Hidden from the simple sidebar, still reachable via Tools. Jargon: MCQs, "Today's three", "Loose ends to tidy", focus sprints. 30+ controls | Tell me what to do next |
| Help & status (`index.html` 27595-27690; `growth.js` 631) | 2 header buttons, service status card (subsystem rows, "Database: ... runner: ..."), 15-link "Where things live" map, 10 public guide links, 2 injected growth buttons | Jargon: subsystem, readiness, runner, Pi tutor, trust. 25 links plus 4 buttons, and no answer to "how do I...?" | Answer my how-to question |
| Jobs (`index.html` 25943-26215) | Refresh, live bar, summary, 4 filter tabs, search, type select (10 kinds), job rows | Infra concept shown as a top-level tool: "Background jobs", "Cancel all". Jargon: job kinds, Queued/Working/Ready | Is my thing done? |
| Audiobooks (`audiobooks.js` 334-690) | Refresh, 3 source tabs, title, Customize (2 narration styles, language, voice, AI clean-up), estimate, Create audiobook, Your audiobooks | Best-structured studio; long AI clean-up copy, "From Sources", "Your shelf", "Study edition" | Listen to my document |
| Writing coach (`index.html` 16979-17048) | 1 header button, overall feedback, stats, per-message cards | Empty state is clean. First-run button reads "Try again" (16985) before anything was tried | Check my writing |
| Review room (`index.html` 18861-19060, 18848-18858; `simple_study.css` 1004) | Title, sub, close, Review tab, injected Spoken review button, counts, key hint, one card | Calm, with leaks: "Open learning map" buttons remain (18855, 18881) although `#reviewTabMap` is hidden; "learning ledger" copy (18852, 18875); Spoken review competes with Review | Show the next card, grade it |
| Explore (`index.html` 26397) | 2 header buttons, search, 7 category pills, 21 prompt cards with "Use prompt" | Duplicates the four home suggestions and the chat composer; sub says "Tutor composer" | Give me something to ask |

Also: Plan (`index.html` 26675) repeats the Practice > Study plan tab (headers "Generate 7-day plan", "Refresh", then Study plan, Upcoming deadlines, Add a plan item with 5 fields, Generate a study plan). Sources (`index.html` 20781) is reasonably calm but says "Source shelf", "Collections", "Done organising".

## 2. Ranking and verdict

| Rank | Tool | Why it hurts | Single primary job | Verdict |
|---|---|---|---|---|
| 1 | Speaking lab | 7 tool cards before the user's own result or empty state; 20 controls | Talk 30 seconds, see my pace | Simplify: report/empty first; tuck 6 extras under "More speaking tools" |
| 2 | Practice hub | 6 tabs, dead controls on an empty bank, 5-step quiz wizard | Answer 5 questions | Simplify: 3 tabs max; tuck exam builder, Anki import, worksheet, SQL lab behind "More" |
| 3 | Notes studio | 960 style combos, 6 disabled buttons, copy pointing at closed options | Turn material into notes | Simplify: source + Make notes first; Customize closed; style/paper behind More |
| 4 | Tools gallery | 28 flat destinations led by dev tools | Open the one tool I need | Simplify: 4 big tiles + "More tools"; delete Quick access row |
| 5 | Progress | 8 cards, 20+ controls, report exports | One win this week | Tuck report, rhythm, weekly review behind "More about my week" |
| 6 | Vocabulary | Duplicated in Library, 3 header buttons, essay card | Save a word, review it | Simplify; make it the only vocabulary surface; tuck helpers and Devanagari |
| 7 | Library | Embedded vocabulary notebook, 15 filter pills | Find a saved item | Simplify: remove notebook, 5 pills + More |
| 8 | Number memory | Secret code and 100-peg table before any number | Remember this number | Simplify: default to one number field and a story; tuck peg table |
| 9 | Today | 30+ controls, 6 quick starts, hidden from nav | Next thing to do | Merge into Tutor/Review or cut to one focus card; tuck stats and quick starts |
| 10 | Help & status | Internal status, 25 links | How do I...? | Simplify; move status behind "System status" |
| 11 | Diagrams studio | 10 structures + 9 styles before Create | Draw this idea | Tuck Structure and Style under "More options" |
| 12 | Plan | Third copy of plan (Practice tab, Today card, Plan page) | What to study this week | Merge into Practice > Plan; tuck feeds and generator options |
| 13 | Jobs | Infra concept with its own page | Is it done? | Tuck: show a badge/row only while a job runs |
| 14 | Explore | 21 cards duplicate home suggestions | Something to ask | Merge into home "More prompts" |
| 15 | Audiobooks | Long copy, already organized | Listen to my document | Keep; shorten AI clean-up and shelf copy |
| 16 | Writing coach | Clean; one wrong button label | Check my writing | Keep; rename first-run button |

## 3. Page template and exact copy for the worst 4

Template rules:
- One headline (1-3 plain words), one short subline, no kicker, no art, no Refresh. At most one solid primary button per screen.
- Max 5 controls above the fold and max 3 blocks; the first block is the primary action or a friendly empty state.
- Empty state: bold one-liner, one sentence of why, one primary button. No disabled toolbars, no read-only forms, no second empty state.
- Labels use learner words (talk, check, notes, save word). Never internal names (ledger, shelf, SM-2, pegs, wpm, Anki, TinyASR, Pi, LMS, ERD, cloze, Devanagari).
- Advanced options live in one closed "More options" disclosure with good defaults.

**Speaking lab**
- H1 "Speaking lab"; sub "See how clearly you speak."
- Primary: "Start talking". Empty: "No recordings yet" / "Tap Start talking and say one sentence. We'll show your pace and any words we missed." / [Start talking].
- Closed disclosure "More speaking tools": Voice quiz ("Answer questions out loud"), Read aloud ("Read a passage and get scored"), Spoken recap ("Turn a voice note into notes"), Saved words, Spoken review, Language drills, Audio lessons.
- Stats in plain words: "164 words a minute", not "164 wpm".

**Practice**
- H1 "Practice"; sub "Answer a few questions. Every answer comes with an explanation."
- Primary: "Answer 5 questions".
- Empty: "No questions yet" / "Ask Zivo something in chat, then tap Quick check under the answer. Questions you answer show up here." / [Ask Zivo a question] [Make a quiz from my notes].
- Tabs: "Practice", "My quizzes", "More" (closed: Tests, Import, Print worksheet, SQL practice).
- Quiz maker: H2 "Make a quiz"; "1. Pick what to quiz me on" then "2. How many? 5 / 10 / 20" then [Make quiz]. Move "Exam style", "Page range" and the 300 limit behind "More options".

**Notes studio**
- H1 "Notes"; sub "Turn a lesson, file or pasted text into notes you can edit."
- Source tabs: "Link", "Paste text", "My files". Placeholders: "Paste a YouTube link" / "Paste notes, an article or anything you want to learn".
- Output chips: "Notes", "Revision sheet", "Flashcards", "Quiz". Primary follows: "Make notes", "Make revision sheet", "Make flashcards", "Make quiz".
- Closed "Style options" (Mode, Handwriting, Paper), defaults Detailed, Student, Ruled.
- Empty preview: "Your notes will show up here" / "Add a link, a file or some text on the left, then press Make notes." / [Try a sample]. No toolbar until a sheet exists.

**Tools gallery**
- H1 "Tools"; sub "Pick one thing to do."
- Four big tiles: "Review" ("Cards that are due now", primary when the due badge is above zero), "Notes" ("Turn a lesson or file into notes"), "Diagrams" ("Draw an idea"), "Practice" ("Answer a few questions").
- Second row text links: Library, Files, Vocabulary, Progress.
- Closed "More tools": Audiobooks, Number memory, Writing coach, Speaking lab, Plan, Jobs, Help, Account, Settings, Shortcuts, Check the AI, Signed proofs, Dictation speed log. Move Saved excerpts and Files & uploads next to Library and Files. Delete the "Quick access" heading.

## 4. Quick wins (file, selector or function, line)

1. **Speaking lab: put the user's own result first.** `web/index.html` `renderSpeakingPage()` 17560: move `host.appendChild(renderVoiceLabExtras())` (17570) below the `entries.length` block (17579-17584). Wrap `renderVoiceLabExtras()` (17426-17557) plus `listen_pipeline.js` `enhanceSpeakingLab()` (2311-2331) in a closed `<details>` "More speaking tools".
2. **Tools gallery: 4 tiles + More.** `web/features/simple_study.js` `enhanceToolsArea()` 2114-2139: drop the 5-button Quick access row (2122-2136) into the More disclosure. `web/index.html` `sections` 28968-28972 and `hints` 28974-28999. CSS near `.zs-tools-extra` in `simple_study.css` 982-1000. Update `qa_simple_study.js` 360-369, which asserts 23 cards plus the 5 extras.
3. **Library: one job per screen.** `web/index.html` 17760 remove `renderVocabularyCard()`; keep the header Vocabulary link (17756) or drop it. Cap pills at 17786-17802 to top 5 + "More"; shorten `LIBRARY_TYPE_LABELS` at 16703 (Code review -> Code, Worked solutions -> Solutions, Compare tables -> Compare, Quick checks -> Quizzes, Number memory -> Numbers). Keep `libraryRefreshBtn` in the DOM because `qa_workspace_pages.js` 575-577 clicks it.
4. **Review room: close the leaks.** `web/index.html` 18855 (`reviewCompletionBox`) and 18881 (caught-up state): skip the "Open learning map" button when `#reviewTabMap` is hidden (`simple_study.css` 1004). Rewrite "Every rating updated your learning ledger." (18852) to "Every rating sets when you see it again." Move the "Spoken review" tab button (`listen_pipeline.js` 2337-2341) into the room as a small "Answer by voice" link.
5. **Number memory: lead with the number.** `web/numbers.js` line 17 `tab: 'pegs'` -> `'encode'`; move the "Secret code" strip (252-264) inside `buildPegsTab()`; relabel tabs at 269 to "Remember a number", "My number pictures", "Practice" (drop sub-labels); rewrite header sub at 240-242 to "Turn any number into a picture and a story you can remember."
6. **Practice: clean empty bank.** `web/index.html` `prBuildBank()` 24165-24219: render the left "Practice from your bank" card (24170-24197) only when `b.total > 0 || b.q || b.kind !== 'all'`; otherwise show one empty card with the two copy buttons above. Move Anki import (`practice_tools.js` `buildImportCard()` 1021, mounted 1145-1152), SQL tab (`ensureSqlTab()` 882-901, called 1100) and Print worksheet (1145-1148) behind a "More" disclosure.
7. **Notes studio: no dead toolbar.** `web/notes.js` 1113-1117 and 1137-1139: render the preview toolbar only when `has` is true. Rewrite empty copy 1158-1165 to "Add a link, a file or some text on the left, then press Make notes." so it stops naming mode, style and paper hidden in Customize (1058-1074). Keep "Try a sample" (1168).
8. **Progress: two cards, not ten.** `web/index.html` `_renderProgressPageInner()` 17903-17908 (also error and empty branches 17863-17864, 17877-17878): drop `renderTodayCard()` (Today already exists) and wrap `renderReportCard()`, `renderRhythmCard()`, `renderWeeklyReviewCard()` in a closed "More about my week" `<details>`. Drop header Refresh at 17849.
9. **Writing label and Help cleanup.** `web/index.html` 16985: use "Check my writing" when `writingReview` is empty instead of "Try again". `renderHelpPage()` 27595-27690: move service rows (27610-27645) and `growth.js` `injectHelpButtons()` (631-643) behind a "System status" `<details>`; delete the "Pi tutor" and "runner" line (27644); cut "Where things live" (27649-27680) to 4 links: Review, Notes, Practice, Library.
10. **Hide header Refresh in the simple shell.** Append to `web/features/simple_study.css` near 982: `body[data-zs-simple="1"] .page-head .page-actions .pg-btn[id*="Refresh"] { display: none !important; }`. Covers 12 buttons: 17567, 17757, 17849, 20792, 24617, 25972, 26689, 26997 in `index.html`; `notes.js` 839; `diagrams.js` 594; `numbers.js` 243; `audiobooks.js` 367. Nodes stay for QA clicks; remove the actions for real later.

## 5. Verification

1. Static gates: `python qa_text_policy.py` (PASS, no long dashes) and `.venv/bin/pytest -q test_simple_study_surface.py` (update static expectations if Tools or Review hooks change).
2. Browser QA on the local stack (Postgres + web + ETA, headless Chrome): `node qa_simple_study.js`, `qa_workspace_pages.js`, `qa_review.js`, `qa_notes_studio.js`, `qa_diagrams_studio.js`, `qa_numbers.js`, `qa_audiobooks.js`, `qa_prep.js`. Update `qa_simple_study.js` 360-369 to the new Tools layout first.
3. New first-screen checks on a fresh account at 1440x900 and 390x844 for `/?page=speaking|practice|notes|diagrams|tools|library|vocabulary|progress|numbers|help`: visible enabled controls above the fold excluding nav is 5 or fewer; the primary action is visible without scrolling; zero visible disabled buttons; zero Refresh buttons; forbidden words absent from visible text (wpm, pegs, SM-2, ledger, Anki, TSV, SQL, TinyASR, shelf, studio, hub, Devanagari, LMS, ERD, cloze, spaced review).
4. Position and count checks: `#pageSpeaking .pg-empty` (or "No recordings yet") top is under one viewport height; visible top-level tiles on `#pageTools` is 8 or fewer with "More tools" closed; `#pageLibrary` has zero add-word forms; `#pageProgress .pg-card` visible count on first screen is 2 or fewer.
5. Review modal: with nothing due and after the last card, `#reviewTabMap` is `display:none` and no visible button calls `setReviewTab('map')`.
6. Human check: 5-second test with two first-time users per top-4 tool (can they name the next tap without scrolling or asking?), then re-capture `docs/screenshots/workspace-*.png` and add new shots for Speaking lab, Practice, Notes, Tools in light, dark and 390 px.

## Top 5 findings

1. Speaking lab hides the user's own report and "No spoken turns yet" below 7 tool cards; move the report first and fold the extras into "More speaking tools".
2. Tools is a 28-button wall led by dev tools; replace with 4 big tiles plus a closed "More tools" and drop Quick access.
3. Practice, Notes and Number memory lead with dead or expert controls (disabled exam/toolbar buttons, 960 style combos, secret code and peg table); each needs one input and one primary button first.
4. Library embeds a second full Vocabulary notebook while Vocabulary has its own page and three header buttons; keep one vocabulary surface and one job per screen.
5. The Review modal is calm but leaks a hidden Learning map button and ledger jargon, and 12 tool pages still show Refresh as a top-level action.
