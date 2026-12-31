# UX Audit 03: Navigation, Sidebar, Information Architecture and Tools Discovery

Auditor: subagent 3 of 10. Read-only audit of the learner shell (`body[data-zs-simple="1"]`); no application code changed.

Evidence: `web/index.html`, `web/features/simple_study.js`, `web/features/simple_study.css`, `web/features/studio_theme.css`; live captures in `/private/tmp/zivo_simple_study_qa/`, `/private/tmp/zivo_pages/`, `/private/tmp/zivo_review/`. Most `docs/screenshots/` predate the simple shell, and the `/private/tmp` captures predate the final tool-gallery script (`index.html:28938-29202`), so code and line numbers below are the source of truth.

## 1. Current navigation surface map

| Surface | Reachable today | Notes |
|---|---|---|
| Sidebar (persistent at >=1200px, drawer below 1200px) | New chat, Review (modal), Tools, Settings, Search chats, chat history, account row | Built in `simple_study.js:118-176`. Legacy `#sideNav`, Saved/Files buttons, palette button and mobile strip are hidden (`simple_study.css:4-49`). No Chat/Home row. |
| Topbar | Hamburger (`#historyToggle`), static title (`#topbarTitle`), MCQ link, Speak replies switch | Title is chat title or page name and is not clickable. `#zsMcqLink` is an `<a href="/mcq/">` that leaves the app (`simple_study.js:182-190`). Speak replies is hidden on most sub-pages (`studio_theme.css:1260`). |
| Mobile bottom bar (`#zsMobileTabBar`, <=768px) | Tutor, Review, Library, Tools | Only rendered off Tutor (`studio_theme.css:1301-1330`), hidden in short landscape (`1737`). At 769-1199px the sidebar is still a drawer (`isDesktopSidebar`, `index.html:14112`) and there is no bottom bar. `#mobilePageStrip` is still built and synced (`index.html:25319-25365`) but hidden (`simple_study.css:8`). |
| Tools gallery (`#pageTools`, `?page=tools`) | Back to Tutor button, Tutor card, Quick access (5 chips), Core learning (9), Studios & coaches (7), Utilities & account (7) | 23 cards + 5 chips, no search or filter. Sections at `index.html:28968-28971`; cards reuse the original sidebar buttons (`29006-29117`); Quick access at `simple_study.js:2114-2138`. |
| Command palette (`#commandPalette`, Cmd/Ctrl+K) | 23 Pages + ~18 Actions + Appearance/Help; `?term` searches every message | `openCmdk` at `index.html:19717`, items at `19250-19306`. The visible quick button `#cmdkQuickBtn` is hidden (`simple_study.css:7`); touch users can only reach it via Settings > Quick actions (`18518`) or Shortcuts (`18611`). |
| Keyboard chords | G + 22 letters, `?`, Cmd+K, Cmd+\, Cmd+/, Esc = back to Tutor from any page | `CHORD_ROUTES` at `index.html:19753`; chord hint dumps all 23 entries for 1.9s (`19759-19769`); Esc return at `16000`. |
| Deep links and browser history | `?page=<id>` for 24 `PAGE_META` pages, `#chat=<id>` | `PAGE_META` at `index.html:16655-16681`; `popstate` only reacts to `?page=` (`27756-27762`); boot skips `?page=` when a chat hash is present (`28941-28952`). Gallery jumps off-app to `/mcq/` and `/file-share`. |

Total: 23 app destinations (`tutor, today, explore, review, notes, audiobooks, diagrams, numbers, library, sources, practice, plan, progress, jobs, vocabulary, fileshare, writing, speaking, profile, account, settings, help, shortcuts`), plus the Tools page itself, 5 quick-access actions, 2 external jumps (`/mcq/`, `/file-share`), 4 home suggestion cards (send prompts), and the reply rail (`Quick check`, `Flashcards`, `Diagram`, `More` -> `Notes`, `Listen`, `All tools`).

## 2. Findings (prioritized)

### P0: users get trapped or see a different product

1. **No non-destructive way back to chat from a tool page on desktop and tablet.** The sidebar has no Chat row. Its top CTA, "New chat", calls `newChat()` (`index.html:14470`), which clears `#thread`, mints a new session and drops `#chat=`. "Back to Tutor" exists only on the Tools gallery (`index.html:29036-29047`). From Notes, Diagrams, Library, Settings or any other page the remaining paths are browser Back, `Esc` (undiscoverable; shown only on Shortcuts), Cmd+K then "Tutor", or finding the active chat in history. At 769-1199px, where the sidebar is a drawer and there is no bottom bar, none of the primary nav is visible at all. The naming makes it worse: the chat, the page title and the back button are all called "Tutor".
2. **Review is two different interfaces depending on where you click.** Sidebar Review (`#reviewOpenBtn`, `index.html:19214-19220`) and palette "Open review room" (`19290`) open the calm modal `#reviewOverlay`. The Tools gallery "Review" card (`data-page-link="review"`), the mobile Review tab (`simple_study.js:2403, 2410`), palette "Review" (`19255`) and `G V` all call `navigatePage('review')`, which renders the legacy `pageReview` (`index.html:26443-26620`): four stat tiles, due queue, recent attempts and five header buttons (Start review, Weak spots, Smart order, Learning map, Refresh). Mobile users get the heavy page; sidebar users get the modal.
3. **The Tools gallery is a 28-target junk drawer.** One unsorted scroll holds 23 cards plus 5 Quick access chips plus Back; Quick access is injected above every real tool (`simple_study.js:2137`), pushing the first real cards below the fold on a 390px phone. There is no search, no recents and no "most used". Child-simple learning tools (Tutor, Today, Review, Library) sit beside niche or back-office ones (Number memory peg system, File share anonymous 1GB links, Jobs background queue, Signed proofs, Check the AI, Dictation speed log). Section labels changed between captures ("Study 15 / Tools and coaches 3") and code ("Core learning 9 / Studios & coaches 7 / Utilities & account 7") and neither tells a novice where to go.

### P1: overload, duplication and jargon

4. **Mobile home shows no navigation at all.** `#zsMobileTabBar` is `display:none` on Tutor (`studio_theme.css:1329`). The only entry is the top-left icon labelled "Open chat history" (`index.html:9189`, `14123`). Everything (Review, Tools, Settings, search, history) is inside a drawer named after chat history. The 4-tab bar only appears after the user has already left home, and disappears again on return.
5. **The command palette is the best map in the product and is keyboard-only.** `#cmdkQuickBtn` is hidden (`simple_study.css:7`). On a phone or tablet there is no visible way to open the palette from home or the drawer, and the `?term` message-search syntax is only explained inside the palette hint (`index.html:19299`). The palette also duplicates every destination with an action list and lists both "Review" (page) and "Open review room" (modal).
6. **Keyboard model is alphabet soup, and one chord is broken.** 22 G-chords use arbitrary letters (V=Review, J=Notes, B=Audiobooks, Q=Jobs, U=Vocabulary, D=Speaking, I=Help, G then G=Diagrams). `G then N` is advertised as "New chat" in the chord hint (`index.html:19760`), Settings Quick actions (`18517`), Shortcuts (`18558-18635`) and the palette (`19277`), but `CHORD_ROUTES` maps `n: 'numbers'` (`19753`), so `runChordKey` (`19766-19771`) opens Number memory and the `if (key === 'n')` new-chat branch is dead. The Shortcuts page omits Audiobooks (`G B`) entirely and lists Jobs under Quick actions while Review is listed as a page.
7. **Labels a child or newcomer cannot decode, and several names collide.** "Tutor" (chat/AI), "MCQ" (topbar pill on every screen, leads to a separate exam app), "Jobs" (background tasks), "Dictation speed log" (speaking speed), "Signed proofs", "Check the AI", "Number memory", "File share", "Notes studio", "Explore", "Today". Same idea, different names: "Study library" vs "Library" tab vs "Saved excerpts" vs "Saved"; "Sources" vs "Files & uploads" vs "Files" vs "File share"; "Profile and memory" vs "Profile & memory" vs "About you & memory"; "Dictation speed log" vs "Speech speed"; "Shortcuts" vs "Keyboard shortcuts"; "Help" vs "Help & status". "Start MCQs" is the primary button on Today (`index.html:25487`).
8. **Topbar is inconsistent and leaks out of the app.** The MCQ pill sits on every screen including Tools and Settings and performs a full navigation to `/mcq/` (`simple_study.js:182-190`, no SPA route, so browser Back is the only in-app return). Speak replies appears on Chat plus only Notes, Speaking, Review and Audiobooks, then vanishes elsewhere (`studio_theme.css:1260`). The page title looks like a link but does nothing.

### P2: edge cases and dead surface

9. **Deep-link and history quirks.** Boot ignores `?page=` whenever `#chat=` is present (`index.html:28941-28952`). `popstate` ignores hash-only changes (`27756-27762`). Opening a chat from history does `navigatePage('tutor')` then `replaceState('#chat=...')`, so `?page=` is dropped as expected, but refreshing a `?page=notes#chat=x` link silently lands on chat. Drawer open/close pushes no history, so Android Back leaves the app instead of closing the drawer (also in audit 07).
10. **Dead navigation code.** `#mobilePageStrip` render/sync (`index.html:25319-25365`, called at `27750`) is hidden by `simple_study.css:8` yet still runs on every `navigatePage`. The `zivo-nav-page` listener (`simple_study.js:2535`) is never dispatched; `simple_study.js` wraps `navigatePage` instead. `#sideNav` is emptied into `#pageTools` (`index.html:29119`) but keeps its hidden CSS and `.side-nav-item` naming.

## 3. Simplest possible IA (target)

One rule: **Chat is home; every other screen has one visible, non-destructive Back to chat.**

- **Desktop sidebar:** New chat (primary) / Chat (Back to chat; active on Chat) / Review (badge) / Library / Tools / Settings. Search chats, history and account stay below. Nothing else.
- **Topbar:** menu button (drawer), title (chat title on Chat, page name elsewhere), and a `<- Back to chat` button whenever the page is not Chat. Speak replies only on Chat. No MCQ pill.
- **Mobile/tablet (<=1199px):** bottom bar on every page including Chat: Chat / Review / Library / Tools (48px targets, audit 07). Drawer keeps New chat, Settings, search, history, account. Rename the drawer trigger "Menu" and use a menu icon. 769-1199px gets the same bar (or at minimum the topbar Back to chat button).
- **Tools page becomes the one "More" place:** a search box ("What do you want to do?") filters cards; first screen shows 8 big picture tiles with plain verbs: Make notes, Draw a diagram, Listen to a book, Quiz me, My files, My progress, Check my writing, Practice speaking. Below, one collapsed "More tools" group hides (not deletes) niche and account items: Number memory, File share, Background tasks, Check an answer, Proofs, Speaking speed, Plan, Today, Ideas, Profile, Account, Settings, Help, Shortcuts. Routes, `?page=` deep links, APIs and palette entries stay intact.
- **Kill Quick access:** Saved excerpts and Files & uploads become two tabs inside Library / My files; Speaking speed goes under More; Check the AI and Signed proofs go under More; the Tutor card is removed (Back to chat is the single return).
- **One Review:** modal only. Sidebar, Tools card, mobile tab, palette and G V all call `openReviewOverlay('review')`. `pageReview` is never rendered on the learner shell.
- **Keyboard and palette:** keep the palette for power users and add one visible "Search or jump" row in the sidebar (or un-hide `#cmdkQuickBtn`). Fix G N. Advertise at most five chords (G H Chat, G V Review, G L Library, G T Tools once Today moves to More, ? Shortcuts) and drop the 23-item chord toast.

Naming (old -> new, in `PAGE_META` and card labels):

| Old | New |
|---|---|
| Tutor (page, back button) | Chat / Back to chat |
| MCQ (topbar) | Exam practice (Tools card only) |
| Jobs | Background tasks |
| Notes studio / Study library / Sources | Notes / Library / Files |
| Dictation speed log / Speaking lab | Speaking speed / Speaking practice |
| Number memory / File share / Profile & memory | Remember numbers / Send a file / About me (all under More) |
| Signed proofs / Check the AI / Explore | Proofs / Check an answer / Ideas (all under More) |

## 4. Quick wins (exact locations)

1. **Fix the G N collision:** remove `n: 'numbers'` from `CHORD_ROUTES` (`web/index.html:19753`) or remap Number memory to another key, and delete the dead `if (key === 'n')` branch (`19770`) after confirming `runChordKey('n')` calls `newChat()`. Align the hint (`19760`), Settings (`18517`), Shortcuts (`18558-18635`) and palette (`19277`, `19281`).
2. **Always-available Back to chat:** in `buildTopbar()` (`web/features/simple_study.js:176-215`) add `#zsBackToChat` in `.topbar-left`, shown when `document.body.dataset.page !== 'tutor'`, onclick `navigatePage('tutor')`; toggle it in the `navigatePage` wrapper (`2543-2552`). Style beside `#topbarTitle` (`web/features/simple_study.css:327-342`). Add a "Chat" row in `buildSidebar()` right after New chat (`simple_study.js:118-176`) calling `goPage('tutor')`; keep "New chat" as the only destructive action.
3. **One Review surface:** in `buildMobileTabBar()` (`simple_study.js:2399-2418`) route `id === 'review'` to `openReviewOverlay('review')`; in the gallery build (`index.html:29090-29117`) point the Review card at `openReviewOverlay('review')`, or special-case `page === 'review'` in the `navigatePage` wrapper (`29185-29193`); change palette `page-review` (`19255`) and chord `v` (`19753`) to the modal. Keep `pageReview` code only as a redirect.
4. **De-clutter Tools:** in `enhanceToolsArea()` (`simple_study.js:2114-2138`) replace the `host.insertBefore(extra, ...)` at line 2137 with `host.appendChild(extra)` (or delete Quick access once merged), reorder `sections` (`index.html:28968-28971`) so 8 primary tiles come first and wrap `['numbers','fileshare','jobs','shortcuts','help']` in a collapsed `<details>` "More tools", and add a filter input to the gallery header (`index.html:29010-29036`). Note: `qa_simple_study.js:364` currently asserts 23 cards and no filter, so update that check in the same change.
5. **Remove MCQ from the learner topbar:** delete the `#zsMcqLink` block in `buildTopbar()` (`simple_study.js:182-190`) and add one "Exam practice" card (or link row under More) in the gallery (`index.html:29006-29117`); clean up `.zs-mcq-link` rules (`simple_study.css:1222-1265`) and `test` selectors that expect the pill.
6. **Touch route to the palette:** add a "Search or jump" row in `buildSidebar()` (`simple_study.js:118-176`) calling `openCmdk()`, or stop hiding `#cmdkQuickBtn` (`simple_study.css:7`) and style it inside the sidebar search row (`simple_study.css:298-325`). Label it "Search or jump to anything" and keep the `?` search hint visible in the palette placeholder.
7. **Mobile navigation:** remove `body[data-page="tutor"]` from the hide rule at `web/features/studio_theme.css:1327-1330` and reserve bottom space for composer/welcome (verify with audit 07); rename the trigger label and title to "Menu" in `index.html:9189` and `14121-14124`; rename the tab labels (`simple_study.js:2400-2405`) to Chat, Review, Library, Tools and keep `syncMobileTabBar` (`2420-2431`) mapping in sync.
8. **Trim chords and clean dead surface:** shorten or remove `showChordHint()` (`index.html:19759-19765`); stop calling `renderMobilePageStrip()` / drop the hidden strip (`index.html:25319-25365`, `27750`, `simple_study.css:8`); move the boot `?page=` check out of the no-hash branch (`index.html:28941-28952`); rename `PAGE_META` labels (`16655-16681`) to the table above.

## 5. Verification

- Text policy: `python -m unittest test_text_policy.py` and `python qa_text_policy.py` must PASS (only ASCII hyphens in new copy).
- Shell regression: `node qa_simple_study.js` (update checks at lines 50-66, 58-68 and 357-364 for renamed rows and the new Tools grouping), `node qa_responsive.js`, `node qa_workspace_pages.js`, `node qa_btn_shell.js`, and `python -m pytest test_simple_study_surface.py -q`.
- Back to chat: open Tools > Notes, Diagrams and Settings; one click on `#zsBackToChat` returns to the same thread with the same `#chat=` and scroll position. Repeat at 1440x900, 1024x768, 390x844, 320x568; at 1024x768 confirm the back control is visible even though the sidebar is a drawer. Confirm sidebar "Chat" and "New chat" do different things (return vs fresh thread).
- One Review: sidebar Review, Tools > Review card, mobile Review tab, palette Review and `g` `v` all open `#reviewOverlay`; `#pageReview` is never visible; closing returns to the previous page; due badge is identical in sidebar and card.
- Chords: from Chat and from a sub-page press `g` then `n` outside an input: land on a fresh Chat. `g` `n` inside the composer is ignored. Number memory is still reachable from Tools and the palette. `?` opens Shortcuts; Esc on a sub-page returns to Chat; chord hint shows only the advertised chords.
- Mobile: at 390x844 and 320x568 the bottom bar is visible on Chat, Tools, Notes and Review with 4 tabs; no overlap with the composer (`document.elementFromPoint` near the bottom edge hits a tab, not the composer); no horizontal scroll (`document.documentElement.scrollWidth <= innerWidth + 1`); at 844x390 landscape the bar hides and the topbar back control remains; drawer button reads "Menu".
- Tools page: at 1440x900 and 390x844 the first viewport shows the search box and the 8 primary tiles; "More tools" is collapsed by default and opens on tap/Enter; typing "notes" or "diagram" filters cards; every card opens its page; Back to chat works; zero console errors.
- Deep links and history: `/?page=tools`, `/?page=notes`, refresh on each; Chat > Tools > Notes > Back > Back lands on Chat; `?page=bogus` falls back to Chat; `/?page=notes#chat=<id>` respects the page parameter; palette Pages, sidebar and Tools cards use the same names as the topbar titles.
- Touch palette: with no keyboard, open the palette from the sidebar row, move with arrow keys or taps, press Enter, and run a `?ice` message search.
- Captures: update Light and Dark screenshots for home, mobile drawer, Tools (top and expanded More), Notes with Back to chat, Review modal and Settings at 1440x900 and 390x844; do not reuse the stale "Study 15" gallery captures.

## Top 5 findings

1. Desktop and tablet users have no safe way back to chat from a tool page: the sidebar has no Chat row, "New chat" wipes the thread, and "Back to Tutor" exists only on the Tools page.
2. Review has two UIs: the sidebar and palette open the modal, while the Tools card, mobile Review tab and G V open the legacy full Review page.
3. The Tools gallery is a 28-target junk drawer (23 cards + 5 Quick access chips, no search) with niche tools mixed into the primary grid and Quick access placed above everything.
4. Mobile home hides the tab bar and labels its only menu trigger "Open chat history"; the command palette is hidden from touch users entirely.
5. `G then N` is advertised everywhere as New chat but opens Number memory (`CHORD_ROUTES.n = 'numbers'`), inside an unmemorable 22-chord system with a stale Shortcuts page.
