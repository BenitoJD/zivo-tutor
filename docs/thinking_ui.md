# ChatGPT-style thinking UI (2026-12-24)

The tutor thinking view is now a calm, ChatGPT-style disclosure instead of a large raw reasoning card. The working row is a single muted shimmering **Thinking** label aligned with the answer column: no avatar seal, dot, timer, phase metadata or collapsed chevron. Expanded surfaces stay flat and readable, and the finished **Thought for Xs** row is a plain muted line with a chevron.

![Collapsed Thinking row in Light](screenshots/thinking-collapsed-light.png)
![Expanded live reasoning panel in Dark](screenshots/thinking-open-dark.png)
![Finished Thought for Xs summary above the reply](screenshots/thinking-summary-light.png)

## While Zivo works

- **Collapsed by default:** the working row matches ChatGPT: no assistant avatar, no dot, no timer, no phase line and no chevron while collapsed. It is a compact 28 px row with a single muted **Thinking** label aligned with the answer column. The label uses a quiet moving highlight clipped to the text (muted to ink and back) instead of a pulsing dot.
- **Real phase and effort updates:** `/api/progress` still feeds phases, research lines, compaction lines and effort values into the hidden trace data and reasoning text, while the visible title stays **Thinking** so progress does not add clutter to the row.
- **Reduced motion:** the shimmer animation and gradient are disabled, leaving a plain muted **Thinking** label. Shadows, filters and backdrop blur remain absent.

## On-demand live reasoning

- **Open the disclosure:** click the Thinking label or press Enter/Space while it is focused. `role="button"`, `tabindex="0"`, `aria-expanded`, and `aria-controls` point at the hidden reasoning panel. Opening sets `is-expanded`, reveals and flips the chevron, unhides the flat `var(--surface-2)` panel and scrolls the trace to the latest line.
- **Live trace:** the expanded panel is a 180 px (150 px mobile) scrollable region with optional `Latest` chevron when the reader scrolls up. Reasoning streams through the existing `text_delta` / thinking / tool progress path; markdown and LaTeX are stripped to readable plain text before display. Wheel, touch, scrollbar and keys pause auto-follow and keep the reader's position while new reasoning arrives; `Latest` glides back to the newest line and resumes follow. Each new reasoning render while pinned snaps the trace to the newest line immediately, then confirms on the next frame, so a chunk arriving just as the panel reopens never leaves the trace behind at the bottom. The old blue progress beam is removed.
- **Collapse:** clicking the row or pressing Enter/Space hides the panel again (`hidden`, `aria-expanded="false"`, `data-open="false"`). Reasoning keeps accumulating in the DOM while hidden, so reopening shows the latest stream.

## Finished turn: Thought for Xs

When the reply lands, the working row is replaced by the answer, and a compact **Thought for 4s** row appears inside the assistant reply directly above the answer text. The label reads `Thought for Xs`, `Thought for Xm Ys` or `Thought for a moment`; the elapsed time is stored in `data-thought-seconds`.

- The summary is a real disclosure with a plain muted label and chevron, with no dot or avatar. It starts collapsed.
- Clicking it or pressing Enter/Space expands the captured reasoning details in a flat `var(--surface-2)` panel with a 280 px max height (220 px mobile) and starts at the top so the learner can read them in order.
- The summary lives inside the assistant message row rather than creating a second `.msg.ai` row. History reload keeps the answer; the reasoning transcript itself is not persisted to Postgres and is available for the live turn only.
- If a very fast low-reasoning turn finishes in under one second with no captured reasoning text, no empty Thought row is added.

## Accessibility and theme behavior

- The row and the finished summary are keyboard focusable buttons (`role="button"`, `tabindex="0"`), toggle on Enter/Space, and expose `aria-expanded`; the reasoning region is a focusable `role="region"` with an `aria-label` naming the thought duration.
- The Thinking title updates are visual only; reason depth remains in the trace metadata and the finished reply reason tag.
- Light uses `#f9f9f9` reasoning panels with `#6b6b6b` text; Dark uses `#2a2a2a` panels with `#b4b4b4` text. The working label shimmers between `var(--muted)` and `var(--ink)` clipped to text, panels keep solid fills with no shadow, filter, mask or backdrop blur, and reduced motion removes the shimmer.
- The disclosure works at 1440, 390 and 280 px; the panel and chevron stay inside the thread column with no horizontal overflow. Voice mode, Stop, timeout recovery, study blocks, diagrams, sources and quiz cards are unchanged.

## Files

- `web/index.html`: new thinking disclosure CSS, `addThinking()` collapse/expand behavior, `finalize()` Thought for Xs summary builder, `doChat()` capture and `addAssistant()` insertion of `opts.thought` above the reply text.
- `qa_thinking_ui.js`: 19 checks covering the ChatGPT-style no-avatar/no-dot/no-timer working row, shimmer label, click and keyboard disclosure, live stream, pause/Latest scroll, hidden updates, final Thought for Xs summary, expand/collapse, Light/Dark surfaces, 390 px mobile and reduced motion.
- `qa_live_trace.js`, `qa_compaction.js`, `qa_research.js`, `qa_avatar.js`: updated for the Thinking title and expanded disclosure path.
- `.github/workflows/ci-cd.yml`: runs `qa_thinking_ui.js` in the browser job.

## Verification

- `qa_thinking_ui.js`: **19/19** checks passed.
- `qa_live_trace.js`: **9/9**.
- `qa_compaction.js`: **6/6**.
- `qa_chat_stall.js`: **9/9**.
- `qa_thinking_ui.js` and the browser job run with zero page exceptions, console errors or same-origin failed requests.
