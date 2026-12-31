# Zivo UX master roadmap: "monkey-proof simple"

Synthesis of 10 parallel UX audits (2026-12-31). Individual reports live beside this file as `01-*.md` through `10-*.md`.
The bar: a first-time visitor, a child, or a distracted adult should always know the one next thing to tap, and nothing technical should ever appear on a beginner surface.

## The one-sentence diagnosis

Zivo now has a calm, simple chat shell on top of a much older, much louder workspace, and the seams show: the learner meets legacy pages the moment they open Tools, the voice layer has four competing controls, and the front door asks visitors to choose between a dozen paths.

## Cross-cutting themes (ranked)

1. **Two products in one.** The simple shell only styles chat, welcome, Review and Settings. Every other tool page falls back to the legacy workspace with 10 to 30 controls, Refresh headers, and expert jargon. Tools is a 28-destination wall led by dev items.
2. **No single obvious action.** Welcome competes with New chat, orb, orange MCQ pill and stock-photo suggestion cards. The landing page has 9 to 12 CTAs and runs 10 to 17 screens. Login has two equal buttons. Settings shows roughly 110 controls across 13 cards. Answers end with 9 visible controls plus 3 hidden.
3. **Voice is confusing and fragile.** Orb, mic, Speak replies and Listen use colliding words ("Speak" means both input and output). While dictating, nothing visibly says how to stop or send. Mic denials show raw browser errors. Zivo keeps talking while the mic records. The "+" button opens a 7-row junk drawer instead of the file picker. Listen is two taps deep.
4. **Dead, broken or misleading controls.** Regenerate is a dead button (`.regen-row` is `display:none !important`). Quick check shows its primary button before an answer exists and dead-ends on a grading error. Guest "Not now" loops back to an unsendable composer. Help has two buttons that open hidden overlays. Review leaks a hidden Learning map button. `G then N` opens Number memory instead of New chat. MCQ practice CTAs point at the static answer library instead of the practice app.
5. **Trust is overpromised.** Landing promises a "full guest preview" and 1 GB uploads, but guests get 6 turns, 20 minutes, 1 diagram and no uploads. Pricing says "no trial countdown". Settings privacy says no speech API is used while Account says cloud TTS characters are counted. Interface language is largely a placebo (69 keys, zero dynamic translations). "Delete everything" leaves backup archives.
6. **Jargon and readability.** "orb", "composer", "dictate", "make it stick", "MCQ", "learning ledger", "source shelf", "SM-2", "TinyASR", "NeuTTS", "WebAssembly", "PostgreSQL" all appear in beginner surfaces. Faint labels fail 4.5:1 contrast (3.7 to 4.16). Many labels are 10.5px uppercase, and many tap targets are 28 to 34px instead of 44px.
7. **The CSS cascade is the real design system.** Seven token blocks and 9,668 `!important` declarations decide the final look. Reduced motion is broken by component `!important` transitions. Mobile safe-area insets are set and then clobbered. Pages show their name twice. Loading and error states use four different patterns.

## The target experience

- **Entry:** one CTA ("Start learning free") everywhere, one click to a real streamed answer, guest limits stated up front, login has one primary action.
- **Welcome:** headline "What do you want to learn?", orb with a "Tap to talk" caption, composer directly under the headline, three plain text chips, nothing else until the first chat exists.
- **Composer:** one right-hand slot that is a mic when empty and a Send button when there is text. "+" always opens the file picker. One word per idea: "Talk" for input, "Read aloud" for output.
- **Answer:** the answer dominates. One clean action row: Copy, Regenerate, Listen, More. Make it stick and What next stay quiet below it. Every failure keeps partial text and offers Retry.
- **Navigation:** always-visible way back to Chat. Review, Tools, Settings only. Tools opens on four big tiles (Review, Notes, Diagrams, Practice) with everything else behind a closed "More tools".
- **Tools:** one headline, one primary action, at most five controls above the fold, advanced options in one closed "More options", no Refresh buttons, no dead or disabled controls on empty states.
- **Settings:** five Everyday cards (Look with text size, Voice, Language, About you, Account) and one collapsed "Advanced settings" containing everything else. No server vocabulary on the first view.
- **Mobile:** New chat reachable in one tap, safe areas respected, 16px inputs (no iOS zoom), 44px targets, listen bar anchored to the real composer height, no fixed bar collisions.
- **Visual system:** one token set, four radii, six type steps, readable muted color, one loading/error/empty pattern, reduced motion honored.
- **Front door:** 4 to 5 screens on desktop, honest guest copy, labelled buttons, MCQ practice intent routed to the real practice app.

## Phased plan

### Wave 0: stop the bleeding (small, low-risk patches)

1. Chat reliability: unhide Regenerate or remove it; keep partial answers on stream failure with a Retry card; move Quick check actions after an answer; add grading retry; stop stale overlay reopen; stop Listen when opening overlays or navigating.
2. Guest loop: remove "Not now"; render the limit as an inline composer card; no auto-popup on reload; add an upfront guest strip.
3. Broken routes and dead ends: `G then N` to new chat; MCQ practice CTAs to the app; remove Help dead buttons; hide Review learning-map buttons; remove dead `'Profile & memory'` nav entry.
4. Voice basics: visible Send/Stop state change during dictation; friendly inline mic error; `stopSpeaking()` before recording; stop mic and speech on navigation and tab hide; Listen visible on the answer row and toggles to Stop; "+" opens the file picker.
5. Mobile safety: restore safe-area insets, 16px form inputs, 44px touch targets, fix listen-bar and composer overlap.
6. Accessibility and contrast: fix `--faint` contrast, visible focus rings, focus trap and restore in tool overlays, remove timer churn from the live region, honor reduced motion.

### Wave 1: the actual simplification (the "monkey-proof" pass)

1. **Welcome rebuild** (report 01): hero-grouped composer, "What do you want to learn?", "Tap to talk", three text chips, hide empty-state chrome and topbar clutter until the first chat, remove stock-photo cards and the guest modal.
2. **Composer unification** (report 02): one right-hand mic/Send slot, direct upload, "Talk" vs "Read aloud" vocabulary, inline error card, one compact attachment chip.
3. **Tools and first screens** (report 05): Tools becomes 4 tiles plus More; Speaking lab shows the report first; Practice/Notes/Number memory lead with one input and one button; Library drops the duplicate vocabulary notebook; hide Refresh everywhere in the simple shell.
4. **Navigation** (report 03): visible Chat entry on desktop and tablet, one Review product, hide legacy `pageReview` route, simple naming, mobile bottom bar everywhere if it stays.
5. **Settings two-tier** (report 06): Everyday cards plus collapsed Advanced; nav order matches DOM and follows scroll; no full re-render on save; honest language option; consolidated privacy copy; danger zone contained.
6. **Front door** (report 10): trim landing to hero, sample, 3 steps, one honest free card, FAQ, CTA; one CTA label; login one primary button; guest budget visible from second zero; `?q=...&go=1` auto-sends a real question.
7. **Mobile polish** (report 07): one-thumb layout rules, persistent New chat on phones, safe areas, fixed-bar geometry tied to composer height, 44px targets, 16px inputs.

### Wave 2: one system, one language

1. Visual contract (report 08): collapse tokens into one set, remove dead override layers, six-step type scale, four radii, single loading/error/empty pattern, motion limits, static guard against new hex literals.
2. Copy glossary and i18n (reports 06 and 09): one plain term per concept, rewrite the 20 worst strings, fix contrast and 10.5px labels, make translations real or label them honestly.
3. QA contract: add a first-screen budget check (max 5 visible controls, no disabled controls, no jargon blocklist), a 44px target check at 390px, computed-style contrast check, keyboard-only overlay walkthrough, and a click-count check from `/site/` to first streamed answer.

## Key anchors for implementation

- Shell: `web/features/simple_study.js`, `web/features/simple_study.css`, welcome and topbar markup around `web/index.html:9337-9400`.
- Composer and voice: `simple_study.js:803-1250`, `1524-1605`, `web/features/learning_chat.js:1195-1239`, `web/upload.js:1010-1018`.
- Answer and chat errors: `web/index.html:13780-13870`, `simple_study.js:1508-1595`, `simple_study.css:475`.
- Tools and pages: `web/index.html:17426-17600` (Speaking), `23906-24700` (Practice), `web/notes.js:834-1170`, `web/numbers.js:206-300`.
- Settings: `web/index.html:18401-18555`, `19643-19686`, `19953-20161`, `24792-24916`, `simple_study.js:2140-2266`.
- Mobile: `web/features/responsive.css`, `simple_study.css:24`, `327-332`, `1015-1018`, `index.html:6435-6439`.
- Front door: `site/index.html:296-371`, `420-495`, `484`, `713-811`, `927-972`; `web/login.html:662-728`, `913`; `web/features/growth.js:647-666`.
- QA: `qa_simple_study.js`, `qa_stream_send.js`, `qa_inline_diagram.js`, `qa_listen_highlight.js`, `qa_workspace_pages.js`, `qa_review.js`, `qa_notes_studio.js`, `qa_diagrams_studio.js`, `qa_landing_sample.js`, `qa_login_ui.js`, `test_simple_study_surface.py`, `qa_text_policy.py`.

## Implementation status (2026-12-31)

Wave 0, Wave 1 and Wave 2 shipped. Follow-up pass added: deep page first screens for Progress, Today, Vocabulary and Help; plain review routing; real shell and Settings translation in English, Spanish, Hindi and Marathi (157 keys per locale); physical removal of the hidden landing sections (about 4.5 desktop and 7 mobile screens); and a rewritten `qa_simple_study.js` passing 26/26. See `docs/simplification_pass.md` for details and verification. Remaining known gaps: other legacy browser QA scripts still carry old shell assertions, advanced Settings cards keep technical copy inside their disclosure, and deep tool pages are not translated.

## Suggested acceptance test for Wave 1

A new visitor on a 390px phone:

1. Lands on `/site/`, sees one clear button, taps it.
2. Gets a real answer streaming with zero typing and zero sign-in.
3. Taps the orb, speaks, sees "Stop", taps it, sees their words, taps Send.
4. Taps "Read aloud" on the answer, hears it, taps Stop.
5. Opens Tools, sees four plain tiles, gets back to Chat in one tap.
6. Opens Settings, sees five plain cards, changes theme and text size without scrolling past technical words.
7. Never encounters a modal that cannot be dismissed, a button that does nothing, or a word they have to ask an adult about.
