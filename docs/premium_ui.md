# Zivo Premium workspace refresh (2026-12-23)

The workspace moves to a calmer, premium chat-product feel in the spirit of ChatGPT without copying its brand or layout.

![Premium home Light](screenshots/premium-home-light.png)
![Premium home Dark](screenshots/premium-home-dark.png)

## Direction

- **Neutral palette**: pure white canvas in Light and `#212121` in Dark, a quiet `#f9f9f9` / `#171717` sidebar, soft gray lines and monochrome primary actions. Brand blue is reserved for the small voice orb and focus cues.
- **Quiet sidebar**: 260 px, refined lowercase `zivo.` wordmark (20 px, 650 weight, open tracking and a crisp miniature orb period on the baseline) in the sidebar header and mobile topbar, ghost New chat row, compact text-only Saved / Review / Files shortcuts, muted workspace navigation with a gray active row, minimal search, title-only chat history, and a borderless account prompt. The account row and profile prompt sit in a fixed `.sidebar-foot` pinned to the bottom of the sidebar on desktop and drawer layouts; only the chat history list scrolls, and the footer stays in place even when the history list is short or hidden by the More tools menu.
- **Calm welcome**: small 64 px voice orb (52 px mobile), a system sans headline (`What can I help you learn?`), one concise subline and four clean suggestion cards in a 2 x 2 grid. The previous oversized orb, serif italic headline, blue halo and pill chips are removed.
- **Orb-only audio with silent text mode**: every load starts with Voice off and clears any old stored opt-in. Typed text stays silent and immediate: `/api/chat` sends `speak:false`, returned audio is ignored, the full reply appears without word-by-word delay, and the topbar speaker, speed pill, Listen/Queue, selection Listen and Play answer stay hidden. Tapping either welcome or composer orb opens the full voice session with microphone, spoken replies, synced reveal, speed controls, Listen queue and Play answer; leaving voice mode closes all audio and returns to silent text.
- **Premium composer**: single white / `#2f2f2f` rounded 28 px field with soft shadow, borderless 36 px attach button, borderless reasoning/style/speed ghost controls, monochrome 34 px send button, smaller voice orb without blue rings and a centered quiet meta row. A highlighted excerpt waiting to send sits in a muted ChatGPT-style panel across the top of this card with a reply arrow, two-line excerpt in secondary ink, a subtle divider and a plain close control; the source kicker stays in the DOM as screen-reader provenance only, and the old blue-bordered chip is gone.
- **Conversation-first chat**: assistant messages are full-width text with no avatar or name header; user messages are soft gray fully rounded bubbles at 72 percent max width; cards are subtle `#f9f9f9` / `#2a2a2a` surfaces with neutral uppercase labels; reply actions are ghost text buttons; explanations lead in primary ink at 17 px (16 px mobile) above their diagram and study cards, with normal explanations shown in full and only genuinely long ones using a flat Show explanation control; the thinking view is a quiet collapsed **Thinking** disclosure with an on-demand flat reasoning panel and a **Thought for Xs** summary inside the reply.
- **Consistent workspace**: workspace pages, Settings, library, review and study surfaces inherit the same neutral cards, monochrome primary buttons and sans headings. Provider modals, menus, toasts, overlays and the starter guide use neutral surfaces, no backdrop blur, and monochrome primary actions. Guest preview state uses a quiet sidebar account row and a neutral **Sign in to continue** dialog when the preview ends.
- **Public landing page**: `/site/` now shares the same premium neutral system instead of the old cobalt hero. The floating pill nav, centered welcome with a 64 px orb, silent vertical rhythm, monochrome "Try Zivo free" actions, interactive sample lesson window, five-card bento, numbered Learn cards, free plan card, FAQ accordion, quiet orb close and soft footer all follow the white / `#212121` canvas, `#f9f9f9` / `#171717` bands, system sans headings and restrained semantic colors. The sample lesson and illustrations adapt to Light and Dark, the hero and section copy lead with typing and the optional orb, and the 280 px fold through 1440 px desktop layouts stay centered and overflow free. Details and captures: [docs/landing_page.md](landing_page.md).

## Final polish layer

A second final CSS layer (`#zivoPremiumPolish`, with its extended tail in `web/index.html`) and small module updates finish the secondary surfaces:

- **Menus and dialogs**: theme, reasoning, teaching style and voice speed panels use neutral selected rows, monochrome theme swatches, no selected-ring halos, monochrome sliders and check marks. The starter guide, profile modal, command palette and confirmation dialogs match.
- **Conversation details**: quiz markers, study blocks (timeline, steps, flashcards, terms, compare tables), reply actions, working trace, live dictation bubble, status dots, voice mode and study check controls are neutralized. Correct / incorrect and flashcard confidence states keep restrained semantic colors only where they carry meaning.
- **Workspace pages**: Today, Explore, Review (including Learning map and the Review room ledger calibration cells), Progress, Plan, Vocabulary, Practice (question bank, quiz pack wizard, mock exams, SQL lab, Anki import), Library, Sources, Notes studio, Diagrams studio, Account and Settings all use neutral cards, monochrome tabs/pills and quiet inputs. The Reading comfort card uses monochrome text size and line height controls. Settings > How I learn adds a **Diagram style** choice (Clean or Cartoon) for Tutor inline diagrams, and Diagrams studio offers a Cartoon explainer path with the same neutral card, toolbar and saved library. The Diagrams studio composer uses compact Structure and Style disclosure rows, plain-language copy with no visible vendor jargon, a single solid Ask Zivo action, a neutral empty state and a clean saved-diagrams section; the Cartoon viewer uses the same neutral light and dark stages. Details: [cartoon_diagrams.md](cartoon_diagrams.md).
- **Overlays and tools**: Saved excerpts, Files, Writing coach, Dictation speed log, Spoken review, Listen transcript rows, Notes/Diagrams empty canvases and preview stages, upload chips, source filters, personalization memory controls and safety confirmation dialogs lose legacy navy panels and bright blue selections.
- **Small-screen fix**: the backup restore file control now shrinks inside its row so Settings no longer widens the 280 px viewport.

## Files

- `web/index.html`: final `<style id="zivoPremium">` redesign layer, `<style id="zivoPremiumPolish">` finishing layer and updated welcome headline/subline copy. All existing IDs, controls, shortcuts, feature modules, API contracts and theme persistence remain unchanged.
- `web/features/reading_comfort.js`: neutral selected pills and switches for the Reading comfort card.
- `web/features/mcq_studio.css`: monochrome wizard step, profile card and progress accents.
- `site/index.html`, `site/assets/landing.css`: premium neutral landing markup and full design system; copy leads with typing and the optional orb; structured data and all six study-intent CTA links remain.

## Verification

- Headless Chrome state audit in Light and Dark across the home, rich chat, all workspace pages, menus, starter guide, profile, command palette, review room, saved, files, writing, dictation, spoken review, sources shelf and every Practice tab: zero bright blue backgrounds, text, borders, SVG strokes or shadows, and zero tinted navy dark surfaces outside intentional preview swatches and the voice orb. Zero console errors.
- Headless Chrome layout audit across 1440x900, 1280x800, 1024x768, 768x1024, 390x844, 320x568, 280x653 and 568x320 in Light and Dark: zero horizontal overflow, composer and meta row inside viewport, topbar controls contained, welcome content clear of the composer, mobile chat and drawer inside the phone width, and all workspace pages including Settings at 280 px without horizontal expansion.
- Orb-only audio browser audit (`qa_orb_voice_gate.js` 15/15): a fresh device or reload with an old `zivo-voice=on` value still loads silent with Voice off, the stored key cleared, welcome and composer orbs visible, topbar speaker hidden, hint `Text first · tap the orb to talk`, and typing-first subline. A typed reply sends `speak:false`, ignores returned audio, renders completely at once, and shows only Copy/Download without visible Listen/Queue/Play controls. Selecting the hero orb opens the full voice session with mic/end controls, floating orb, topbar speaker, speed pill, spoken auto-play, Play answer, Listen and Queue; leaving via Type closes Listen, pauses audio and restores silent text with the old reply audio controls hidden again. Zero console errors and failed requests.
- Headless landing audit across 1440x1000, 1280x900, 1024x768, 768x1024, 390x844, 320x568, 280x653 and 844x390 in Light and Dark: zero horizontal overflow, zero bright blue accents outside the orb and focus states, quiz feedback, flashcard flip, single-open FAQ accordion, nav scroll state, six study-intent links and zero console errors.
- Full unit suite (976 tests), `test_public_site.py` (16 tests) and text policy pass.
- Screenshots captured from the live local app with the test database.

| Surface | Light | Dark |
|---|---|---|
| Home | [premium-home-light.png](screenshots/premium-home-light.png) | [premium-home-dark.png](screenshots/premium-home-dark.png) |
| Chat | [premium-chat-light.png](screenshots/premium-chat-light.png) | [premium-chat-dark.png](screenshots/premium-chat-dark.png) |
| Study blocks | [premium-study-light.png](screenshots/premium-study-light.png) | [premium-study-dark.png](screenshots/premium-study-dark.png) |
| Settings | [premium-settings-light.png](screenshots/premium-settings-light.png) | [premium-settings-dark.png](screenshots/premium-settings-dark.png) |
| Review | | [premium-review-dark.png](screenshots/premium-review-dark.png) |
| Library | | [premium-library-dark.png](screenshots/premium-library-dark.png) |
| Mobile | [premium-home-mobile.png](screenshots/premium-home-mobile.png), [premium-chat-mobile.png](screenshots/premium-chat-mobile.png) | |
| Landing hero | [clarity-landing.png](screenshots/clarity-landing.png), [landing-mobile-top.png](screenshots/landing-mobile-top.png) | [landing-dark.png](screenshots/landing-dark.png), [landing-mobile-dark.png](screenshots/landing-mobile-dark.png) |
