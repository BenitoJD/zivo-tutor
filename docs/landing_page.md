# Zivo landing page (2026-12-23)

The public landing page at `/site/` is a calm, premium front door for Zivo. It shares the workspace's neutral Light and Dark system: pure white / `#212121` canvas, quiet `#f9f9f9` / `#171717` bands, system sans headings, muted monochrome actions and the orb as the one brand accent. The page stays editorial and clear, with a full-bleed welcome, an interactive sample lesson, a five-card feature bento, a two-column Learn block, a simple free plan card, FAQs and a quiet closing action.

![Zivo landing page hero](screenshots/clarity-landing.png)
![Zivo landing page hero in Dark](screenshots/landing-dark.png)

## Page structure

1. **Floating pill nav** - zivo wordmark with the Tide Lens orb bead, four quiet links (How it works, Learn, Pricing, FAQs) and one monochrome "Try Zivo free" button. On phones the links collapse and the CTA moves to the right.
2. **Calm hero** - centered on the canvas with a soft top glow, a 64 px voice orb, a quiet "Free early access · Talk or type" pill, a system sans headline ("Learn anything, *out loud.*" with muted emphasis), one plain subline, a monochrome primary CTA and a quiet secondary "See a sample lesson" action with a play bead. A short note below explains the guest preview and Google sign-in.
3. **Interactive sample lesson** - a hand-built browser window showing a real Zivo exchange about why ice floats: a neutral "Sample lesson" pill, the question, Zivo's plain explanation, a scientifically accurate liquid-water-versus-ice diagram, four working follow-up chips, a working quick check with friendly feedback, a flip card, and a "Try it yourself" link. The window follows the page theme in Light and Dark. The diagram shows the same 14 water parts in both states: tightly packed dots in liquid water and an open six-sided ice pattern joined by thin bonds that spans more room, with a FREEZES arrow and clear labels. Follow-up chips are real buttons: Keep it simple and Give me an example rewrite the answer with pressed state and polite live-region updates, Quiz me spotlights and focuses the quick check, and Make flashcards spotlights and opens the flashcard answer. The answer card keeps The big idea, In plain words and Everyday example badges, accessible pressed state, reduced-motion support and neutral Light/Dark fills.
4. **Trust strip** - "Everything you need to actually learn it" with five quiet chips on a soft band: Talk or type; Your notes and PDFs; Quick checks; Flashcards and tidy notes; Review that sticks.
5. **How it works bento** - five cards with custom CSS illustrations on soft neutral art panels and plain copy:
   - Talk or type: Ask out loud, or type it.
   - Uploads and notes: Bring your own notes.
   - Notes and flashcards: Turn any lesson into cards and tidy notes.
   - Quick checks: Check what stuck.
   - Review and progress: Come back and remember.
6. **Learn: What is Zivo?** - a two-column editorial block on the soft band. Two short paragraphs explain the product, followed by a numbered two-column grid of six linked cards: How Zivo teaches, Zivo vs other study tools, Pricing and daily limits, Questions and answers, Privacy and your notes, About Zivo. The whole landing page follows the Light and Dark palettes, with heading, card titles, descriptions and controls readable in both themes.
7. **Pricing** - a simple plan card. Big sans "Free" with "during early access", four included items with neutral check beads, one full-width monochrome "Start free" button and a link to the pricing page.
8. **FAQs** - "Good to know." with eight plain questions and answers in an accordion (one open at a time), plus direct links to the full FAQ page and the Compare page.
9. **Final CTA** - a quiet centered close with a small orb, "Start with your next question.", a monochrome "Open Zivo free" button and a quiet "See how it works" button.
10. **Soft footer** - brand orb and wordmark, one-line description, Study links, Zivo links and the honest closing note on the soft band. No developer links, no file dumps, no jargon.

## Plain-language rule

A scan of every visible string and accessibility label found no vendor names, product internals, protocol names, hosting terms, code or developer links. Visible copy avoids "AI", "voice-first", "spaced repetition", "workspace", "ledger", "browser", "server", "data" and similar words. Features are described the way a learner would say them: talk or type, upload your notes, quick checks, flashcards, tidy notes, review reminders, simple progress.

Copy is also text-first: typing leads, the orb is described as an optional way to talk, and Listen is named as the way to hear an answer aloud.

Only the required search metadata keeps the standard application category fields that the existing site tests assert.

## Interactions

- Quick check options give instant friendly feedback and let the learner try again.
- The flashcard flips between question and answer and updates its hint and expanded state.
- Sample follow-up chips are keyboard-accessible buttons. Keep it simple and Give me an example switch the answer view (clicking the active one restores The big idea), Quiz me highlights the quick check and moves focus to its first option, and Make flashcards reveals and highlights the flashcard answer. All four stay inside the answer card from 280 px upward.
- FAQ rows open one at a time; the first answer starts open; the list still works with JavaScript off because it uses native details elements.
- The floating nav gains a slightly stronger surface and shadow after scrolling.
- Motion is gentle: staggered hero entrance, a slow ring pulse on the orb illustration and quiet waveform bars. Everything stops under reduced-motion preferences.

## Files

- `site/index.html` - landing markup, plain-language copy, structured data, one H1, six study-intent links to the workspace, nav CTA and Ask Zivo pill.
- `site/assets/landing.css` - premium landing design system, theme tokens, card illustrations, sample lesson window and responsive rules.
- `site/assets/landing.js` - quick-check feedback, flashcard flip, interactive follow-up chips (answer views, quiz spotlight and focus, flashcard reveal), single-open FAQ and nav scroll state.
- `site/assets/clarity.css` - shared tokens and subpage styles.
- `site/assets/site.css` - still loaded first for base resets and the skip link.

## Responsive verification

Verified in headless Chrome at 1440x1000, 1280x900, 1024x768, 768x1024, 390x844, 320x568, 280x653 and 844x390 (landscape phone) in both Light and Dark:

- No horizontal overflow at any width from 280 px to 1440 px, and no element crosses the viewport edge.
- The pill nav stays on one line at every width; links hide below 860 px and the CTA aligns right.
- The hero switches to stacked full-width buttons below 640 px; the sample lesson stacks its answer and practice cards and keeps the diagram readable.
- Bento cards run two large cards plus three small cards on desktop, two columns on tablet, one column on phone.
- The Ask Zivo pill becomes an orb-only button on phones and is hidden on very short landscape viewports.
- The pricing card and FAQ rows fit 280 px and 320 px.

## Checks

- `qa_text_policy.py`: PASS, zero em/en dashes in text files.
- `test_public_site.py`: 18/18 PASS (metadata, one H1, structured data, canonical URLs, internal links, CTA intent, landing tokens, sample diagram particle parity and interactive chip contract, build script, assets).
- Headless audit: zero bright blue accents outside the orb and focus states, zero horizontal overflow, quiz feedback, flashcard flip, single-open FAQ accordion, nav scroll state, six study-intent links, one nav CTA, one Ask Zivo pill, one H1, zero console errors.
- `qa_landing_sample.js`: **14/14** checks for the same 14-particle diagram with bonded ice pattern, button chips with accessible pressed state, answer view rewrites, quiz spotlight and focus, quick-check wrong/correct feedback, flashcard reveal and flip back, Dark neutral palette with no stray blue, and 1440, 390 and 280 px fit with zero console errors.
- Full unit suite: 999 tests pass.

## Screenshots

| View | Capture |
|---|---|
| Desktop hero Light | [clarity-landing.png](screenshots/clarity-landing.png) |
| Desktop hero Dark | [landing-dark.png](screenshots/landing-dark.png) |
| Sample lesson Light | [landing-sample-light.png](screenshots/landing-sample-light.png) |
| Sample lesson Dark | [landing-sample-dark.png](screenshots/landing-sample-dark.png) |
| How it works | [landing-how-it-works.png](screenshots/landing-how-it-works.png) |
| Bento cards | [landing-cards.png](screenshots/landing-cards.png) |
| Learn section | [landing-learn.png](screenshots/landing-learn.png) |
| Pricing | [landing-pricing.png](screenshots/landing-pricing.png) |
| FAQs | [landing-faqs.png](screenshots/landing-faqs.png) |
| Final CTA | [landing-final.png](screenshots/landing-final.png) |
| Phone hero Light | [landing-mobile-top.png](screenshots/landing-mobile-top.png) |
| Phone hero Dark | [landing-mobile-dark.png](screenshots/landing-mobile-dark.png) |
| Phone cards | [landing-mobile-cards.png](screenshots/landing-mobile-cards.png) |
| Phone pricing | [landing-mobile-pricing.png](screenshots/landing-mobile-pricing.png) |
| Phone FAQs | [landing-mobile-faqs.png](screenshots/landing-mobile-faqs.png) |
