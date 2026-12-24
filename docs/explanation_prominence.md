# Explanation prominence (2026-12-24)

The main tutor explanation is again the most prominent part of a substantive reply, instead of a muted small caption under the visual cards.

![Explanation first in Light](screenshots/explanation-light.png)
![Explanation first in Dark](screenshots/explanation-dark.png)
![Long explanation compact preview with Show explanation before the cards](screenshots/explanation-long-compact-light.png)
![390 px mobile explanation in Dark](screenshots/explanation-mobile-dark.png)

## What changed

- **Primary ink typography:** `.msg.ai.visual-answer .ai-text` now uses `var(--ink)` in Light (`#0d0d0d`) and Dark (`#ececec`) instead of muted `var(--muted)`, at **17 px** desktop and **16 px** mobile, font-weight **450**, line-height **1.68** (1.66 mobile), and normal letter spacing. Bold emphasis inside it uses weight 650 in the same ink.
- **Normal explanations are fully visible:** a visual or quiz answer only collapses when the explanation exceeds **420 characters** (plain replies over **480**). The screenshot-sized four-sentence explanation around 280 characters stays entirely expanded with no `Show explanation` control at all.
- **Explanation leads the answer:** visual-answer layout order is now the explanation first, then its optional Show/Hide disclosure, then the diagram, then the study cards, then the quiz, sources and reply actions. The previous muted caption under the cards is gone; supporting visuals follow underneath as backup instead of leading ahead of the explanation.
- **Long explanations stay substantial and primary:** when a very long explanation does collapse, the compact preview is `5.8em` (about 3.5 lines) at the new 17 px size (`5.6em` mobile), stays primary ink, and puts the flat `Show explanation` toggle directly under the text and before the diagram or study cards. Expanding flips it to `Hide explanation` with `aria-expanded="true"`; collapsing restores the preview.
- **Flat and accessible:** the toggle keeps the same flat 1 px border pill, no shadow or gradient; Light and Dark panels, cards, quiz and sources stay flat. DOM order remains text before visual blocks, matching the visible hierarchy for assistive tech.

## Files

- `web/index.html`: final explanation-prominence CSS block and `shouldCompact` thresholds (`420` visual/quiz, `480` plain).
- `qa_explanation_prominence.js`: 12 checks for primary ink size/weight, full normal explanation, explanation before diagram and cards, long compact disclosure + toggle before visuals, Light/Dark, 390 px mobile and zero console errors.
- `.github/workflows/ci-cd.yml`: browser job runs `qa_explanation_prominence.js`.

## Verification

- `qa_explanation_prominence.js`: **12/12** checks passed.
- Full unit suite: **1007 tests OK**, `qa_text_policy.py` PASS.
