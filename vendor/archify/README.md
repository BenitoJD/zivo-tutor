# Vendored Archify runtime

This folder contains a minimal runtime subset of Archify 3.4.0 used by Zivo's
Diagrams studio to validate diagram JSON and render self-contained interactive
HTML pages.

- Upstream: https://github.com/tt-a1i/archify and https://archify.si
- Upstream commit: 35b223035dc0f99287838ed3d51f9ac373877ffe
- License: Apache 2.0 (see LICENSE, LICENSE-MIT and NOTICE in this folder)

Included folders:
- `renderers/`, `assets/`, `scripts/`, `locales/`, `story/`, `explainer/` are the
  runtime files needed by the ten diagram renderers.
- `guides/` contains compact type guides generated from the upstream
  `archify guide --draft <type>` output (type rules, shape example, JSON schema
  and selected common schema definitions) for Pi prompt context.

Local modifications:
- Long dash characters (figure, en, em and horizontal bar) were normalized to
  ASCII hyphens in text files to satisfy Zivo's text policy.
- The `guides/` files were added and trimmed to remove CLI-only workflow notes.
- Heavy folders such as `modules/code-analysis`, `docs`, `examples` and `bin`
  were intentionally left out.

Zivo renders diagrams by invoking `renderers/<type>/render-<type>.mjs` with the
local Node binary. The renderer does layout and HTML generation only; all model
calls stay in Zivo's Pi harness.
