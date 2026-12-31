# Zivo brand mark: Tide Quote

The selected Zivo logo direction from Round 02: two oversized quotation marks, one sapphire and one apricot, with the lowercase **zivo** wordmark.

- **Idea:** two voices in conversation. Zivo asks, you answer. Learning happens out loud.
- **Mark:** sapphire quote + apricot quote on a deep ink app tile.
- **Wordmark:** lowercase "zivo" in a tight modern sans, with a small round dot.
- **Palette:** Ink `#0B0D12`, Cobalt `#2463EB`, Azure `#38BDF8`, Apricot `#FFB347` to `#FF6B45`, Paper `#F6F5F0`.

## Files

- `mark.svg` - standalone Tide Quote mark on a transparent background (200 x 160 viewBox).
- `favicon.svg` - rounded ink tile with the mark (64 x 64 viewBox).
- `app-icon.svg` - rounded 512 app icon with transparent corners.
- `app-icon-maskable.svg` - full-bleed 512 maskable icon with a safe centre.
- `og-image.png` - 1200 x 630 social share card.
- `exports/` - ready PNG and ICO exports:
  - `icon-192.png`, `icon-512.png`
  - `maskable-512.png`
  - `favicon-32.png`, `favicon.ico`
  - `apple-touch-icon-180.png`, `apple-touch-icon.png`
  - `logo-512.png`, `og-image.png`
- `build_assets.py` - regenerates every icon, favicon, OG image and export; writes the production assets into `site/assets/` and `web/icons/`.
- `apply_to_repo.py` - applies the mark to every HTML/CSS logo surface in the repo.
- `favicon-data-uri.txt` - inline SVG data URI used by the CSS brand marks.

## Where the mark lives in the product

- `site/assets/favicon.svg`, `favicon.ico`, `apple-touch-icon.png`, `logo-512.png`, `og-image.png`
- `web/icons/icon-192.png`, `icon-512.png`, `maskable-512.png`, `favicon-32.png`, `apple-touch-icon-180.png`
- `web/manifest.webmanifest` (theme colour now `#0b0d12`)
- Public site header and footer brand marks via `site/assets/clarity.css` (and the base `site.css` / `mcq.css` overrides)
- Landing page notch brand and footer mark in `site/index.html` + `site/assets/landing.css`
- App brand mark via `web/features/studio_theme.css` (all `.brand` elements in `web/index.html`)
- Login page header and sign-in badge in `web/login.html`
- MCQ landing and practice app marks in `web/mcq/landing.html`, `web/mcq/app.html`, `web/mcq/assets/mcq-landing.css`, `web/mcq/assets/mcq-app.css`

## Rebuild

```bash
cd brand/tide-quote
python3 build_assets.py
```

Requires macOS with Google Chrome at `/Applications/Google Chrome.app`, Pillow, and the Instrument Serif font files in `site/assets/fonts/` for the OG card. `apply_to_repo.py` is a one-time migration helper for the existing HTML/CSS surfaces; the CSS changes are already applied in the repo.

## Tiny usage rules

- Keep clear space around the tile equal to at least one quarter of its width.
- Minimum icon size: 16 px. Minimum wordmark size: 14 px tall with icon, 18 px alone.
- Do not recolour one quote separately, outline the mark, or place the tile on a mid-tone blue background without a paper plate.
- On dark UI, keep the subtle 1 px light inset ring visible so the ink tile separates from near-black surfaces.
