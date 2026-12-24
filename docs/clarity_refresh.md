# Zivo Clarity refresh (2026-12-23)

The workspace and the public site now share one calm, legible product system. The refresh keeps every feature, route, keyboard shortcut, test hook and API contract, and replaces the crowded, low-contrast presentation with a clearer hierarchy built for daily study.

![Zivo Clarity home in Light](screenshots/clarity-home-light.png)

## What changed

### Workspace navigation
- The 19-link sidebar grid is replaced by **8 core destinations** in one column: Tutor, Today, Review, Study library, Notes studio, Diagrams, Practice and Progress.
- The remaining pages live in a single expandable **More tools** group (Study tools, Coaches, Account) that opens automatically when a page inside it is active and collapses when you return to a core page. Opening it hides the chat list so nothing is clipped or double-scrolled, and the sidebar search stays available.
- Sidebar rows are now 36 px with 13.5 px labels, 18 px icons and a clear blue-tinted active state. Labels moved from 10-11 px micro text to readable 12-13.5 px values with stronger contrast.
- Quick actions show their icons again (Saved, Review with due badge, Files) in a three-column rhythm that fits the 300 px sidebar at 320 px folds and 1440 px desktops.
- The mobile page strip is trimmed to the 8 core pages and scrolls horizontally; the full menu remains in the drawer.
- The topbar title defaults to **Tutor** instead of duplicating "New chat". Topbar icon controls are quiet ghost buttons grouped together, and dictation/writing icons are hidden below 720 px where the drawer and Writing coach page already expose them.

### Readability and hierarchy
- Shared tokens for Light and Dark: `#f6f7f9` canvas, `#ffffff` surfaces, `#101828` ink, `#566176` muted text, `#2463eb` cobalt, `#e4e7ec` rules; Dark uses `#0b0d12` canvas, `#12151c` surfaces, `#f2f5fa` ink and `#a3aec2` muted text.
- Body copy is larger and darker: answer text 16.5 px / 1.68 line height, labels 13-14.5 px, uppercase kickers 11 px with readable tracking, primary buttons 36-50 px tall.
- Cards use a consistent 16 px radius, 1 px rules and restrained shadows instead of stacked gradients and heavy elevation. The Tide Lens and Moon-tide orbs remain the only glass material.
- The welcome headline keeps the editorial serif, with a single soft cobalt halo, four balanced starter chips (one row on desktop, 2 x 2 on tablet and phone) and a rewritten subline that explains the product: "Ask by voice or text. Zivo explains clearly, checks what stuck, and helps you remember it."
- The composer is one generous 22 px card with a 42 px upload button, 16 px input, 42 px cobalt send button and the orb at the right. The raw usage pill is hidden until usage is genuinely tight (80 percent or more).
- The system notice (for example, cloud speech not configured) is now a quiet, compact strip with regular-weight text instead of a full-width bold warning that consumed a third of the phone screen.
- User bubbles use a calm blue-tinted fill instead of saturated solid blue, so long prompts stay comfortable to read in both themes.
- The first-run starter guide is redesigned as a focused modal with the orb kicker, serif title, 48 px input, cobalt primary action and separated skip row.

### Workspace pages, overlays and menus
- Today, Settings, Progress, Library, Review and the rest keep their content and actions while adopting the shared type scale, 16 px cards, 10 px buttons, clearer form inputs and stronger selected states.
- Appearance and Reasoning menus now keep dark text on their selected blue-tinted rows in Light and light text in Dark. Placeholder and secondary text in selected rows meets contrast.
- Overlays use a dimmed, lightly blurred backdrop and 14-20 px panels with a single consistent shadow; the toast, chord hint, file tracker and starter sheet share the same radii and surfaces.
- Short landscape phones, 280-340 px folds, tablets and 1440 px desktops fit without horizontal overflow. The welcome no longer produces phantom scrollbars when the notice strip is visible.

### Landing page as the front door
- In hosted mode (Google auth enabled), a signed-out visit to `/` now lands on the public landing page by redirecting to `/site/`, including when only tracking parameters such as `utm_source` are present.
- Root requests that carry app intent (`?q=`, `?page=`, `?capture=`) are not swallowed by the landing redirect: they go to `/login?next=...`, and the exact destination survives Google OAuth so a "Try Zivo free" click opens the workspace with the study prompt prefilled.
- Signed-in visitors to `/` still go straight to the workspace, and the app intent links on the site remain unchanged.
- Local single-user mode keeps `/` on the app for development and QA; the landing page preview is at `/site/`.
- The sign-in page was rebuilt in the current neutral Zivo system: a centered 1180 px split shell with a deep neutral showcase holding the Tide Lens orb, a system-sans "Learn anything, out loud." headline and three real icon feature rows; a calm Light/Dark sign-in pane with a 432 px white or `#212121` card, monochrome ink **Continue with Google** primary action (dark on Light, light on Dark), secondary guest button, readable helper copy, a compact Request access disclosure with inline error and success states, and footer links. It keeps every auth, guest, `next` and error route, respects saved `zivo-theme` plus Auto system preference, uses ink focus rings, and collapses to a flat mobile layout with a brand row at 390 px and 280 px folds.

### Public site
- The home page at `/site/` is now a new editorial landing page inspired by the structure and punch of meetribbon.app (studied online; no text or images copied). It has a floating pill nav, a full-bleed cobalt hero with an oversized serif headline ("Learn anything, *out loud.*"), one plain subline, a single primary CTA plus a secondary "See a sample lesson" action, a hand-built interactive sample lesson window, a five-card "How it works" bento, a two-column "What is Zivo?" Learn block, a simple free plan card, an eight-question FAQ accordion with FAQ and Compare links, a cobalt closing CTA and a compact dark footer. Details and captures: [landing_page.md](landing_page.md).
- The landing copy stays plain-language and jargon-free: no vendor names, product internals, protocol names, hosting terms, code words, or developer links in visible text or accessibility labels. The five real capabilities are told in everyday words: voice tutoring, uploads, tidy notes, flashcards, quick checks / MCQs and review reminders.
- Subpages (How it works, Pricing, Compare, FAQ, About, Privacy, Terms, Contact, 404) load `assets/clarity.css` for shared tokens, radii, buttons and contrast in Light and Dark. The old home block was removed from clarity.css so the new landing owns its own `body.landing` system.
- Older marketing screenshots (`landing-home.webp` and friends) remain in the assets folder for other pages and docs; the new landing uses hand-built CSS/SVG illustrations and interactions instead of cropped screenshots.

## Files

- `web/index.html`: clarity design layer (inline `<style id="zivoClarity">`), responsive rules, default topbar title, mobile strip list, "More tools" navigation script, starter modal overrides, menu selected-state fixes, welcome copy.
- `site/assets/clarity.css`: shared public subpage tokens (home block removed during the landing rebuild).
- `site/index.html`: new landing page markup and plain-language copy.
- `site/assets/landing.css`, `site/assets/landing.js`: landing design system, illustrations and interactions.
- `site/*/index.html`, `site/404.html`: link the clarity stylesheet.
- `docs/landing_page.md`: landing structure, plain-language check, responsive verification and captures.
- `docs/screenshots/clarity-*.png`, `docs/screenshots/landing-*.png`: workspace, chat, library, settings, landing and mobile captures.
- `docs/flat_ui.md`: marked as historical where it conflicts with the clarity system.
- `tutor_app.py`: signed-out root redirect to `/site/` with app-intent preservation through login; `test_security_hardening.py`: new root/landing/login test.
- `web/login.html`: rebuilt neutral sign-in page with orb showcase, monochrome Google action, guest button, access request disclosure and Auto theme support.
- `qa_login_ui.js`: headless Chrome QA for the login page in Light, Dark, Auto and 390 px/280 px mobile.
- `docs/screenshots/clarity-login.png`, `docs/screenshots/clarity-login-dark.png`: sign-in captures.

## Verification

- Layout audit in headless Chrome at 1440x900, 1280x800, 1024x768, 768x1024, 390x844, 320x568 and 844x390: no horizontal overflow, no clipped topbar controls, no phantom scroll on the welcome at standard viewports (320x568 short-fold content scrolls inside the page, no horizontal scroll).
- Functional smoke: theme menu switches and persists, `G` then `S` opens Settings with More tools expanded and active, returning to a primary page collapses it, composer send enables on input, upload and orb controls remain present, zero console errors.
- `qa_text_policy.py`: PASS, zero em/en dashes across 605 text files.
- `qa_login_ui.js`: **16/16** PASS on headless Chrome (Light and Dark desktop, Auto system preference, keyboard focus rings, access form open, validation, submit and confirmation, `?error=not_allowed&next=%2Fsettings` propagation, 390 px mobile Light/Dark, 280 px fold, zero console errors or failed requests). Captures: [Light](screenshots/clarity-login.png), [Dark](screenshots/clarity-login-dark.png).
- `test_public_site.py`: 13/13 PASS (includes build script, links, tokens, structured data and assets).
- `test_security_hardening.HttpAuthHardeningTests` and `test_google_auth`: all PASS, including the new signed-out root landing redirect, UTM passthrough, `q`/`page`/`capture` intent preservation through `/login?next=`, and signed-in root workspace serving.
- Full unit suite: 957 tests run, 956 pass. The single failure is pre-existing and unrelated to this refresh: `test_selection_features.test_schema_export_summary_and_backup_roundtrip` still asserts schema version 21 while `history_db.SCHEMA_VERSION` is 22.
- Browser QA suites that assert exact colors, shadows and box geometry from the previous flat/Ribbon design (`qa_flat.js`, `qa_themes.js`, `qa_wave_features.js` and related captures) describe the superseded visual contract and were not rewritten in this pass. Feature, layout, accessibility, theme persistence and navigation flows were checked through the smoke above.

## Screenshots

| Surface | Light | Dark |
|---|---|---|
| Home | [clarity-home-light.png](screenshots/clarity-home-light.png) | [clarity-home-dark.png](screenshots/clarity-home-dark.png) |
| Visual-first chat | [clarity-chat-light.png](screenshots/clarity-chat-light.png) | [clarity-chat-dark.png](screenshots/clarity-chat-dark.png) |
| Study library | [clarity-library-light.png](screenshots/clarity-library-light.png) | [clarity-library-dark.png](screenshots/clarity-library-dark.png) |
| Sign in | [clarity-login.png](screenshots/clarity-login.png) | [clarity-login-dark.png](screenshots/clarity-login-dark.png) |
| Mobile | [clarity-mobile-light.png](screenshots/clarity-mobile-light.png) | [clarity-mobile-dark.png](screenshots/clarity-mobile-dark.png) |

Additional captures: [Settings](screenshots/clarity-settings-light.png), [Today](screenshots/clarity-today-light.png), [public landing](screenshots/clarity-landing.png).
