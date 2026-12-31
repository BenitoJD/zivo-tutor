#!/usr/bin/env python3
"""Final production brand kit for Zivo - the Tide Quote mark.

Generates vector icons, PNG app/PWA icons, favicons, the OG share card and
CSS/HTML snippets used across the app and public site.
"""
from __future__ import annotations

import base64
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent.parent
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

INK = "#0B0D12"
PAPER = "#F6F5F0"

QUOTE_PATH = (
    "M52 6 C77 6 94 24 94 49 C94 80 70 104 32 114 C27 115 24 111 26 106 "
    "C38 93 45 81 47 68 C37 72 24 68 16 58 C6 46 8 28 20 17 C29 10 40 6 52 6 Z"
)

MARK_DEFS = """<defs>
<linearGradient id="zqB" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#2463EB"/><stop offset="1" stop-color="#38BDF8"/></linearGradient>
<linearGradient id="zqW" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#FFB347"/><stop offset="1" stop-color="#FF6B45"/></linearGradient>
</defs>"""

MARK_GROUPS = f"""<g transform="translate(-3.7 17) scale(1.05)">
<path d="{QUOTE_PATH}" fill="url(#zqB)"/>
<circle cx="46" cy="30" r="14" fill="#fff" opacity=".16"/>
</g>
<g transform="translate(96.6 17) scale(1.05)">
<path d="{QUOTE_PATH}" fill="url(#zqW)"/>
<circle cx="46" cy="30" r="14" fill="#fff" opacity=".2"/>
</g>"""


def mark_svg(with_label: bool = True) -> str:
    label = ' role="img" aria-label="Zivo"' if with_label else ' aria-hidden="true"'
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 160"{label}>'
        f"{MARK_DEFS}{MARK_GROUPS}</svg>"
    )


def _nested_mark(x: float, y: float, w: float) -> str:
    h = w * 0.8
    return f'<svg x="{x:g}" y="{y:g}" width="{w:g}" height="{h:g}" viewBox="0 0 200 160">{MARK_DEFS}{MARK_GROUPS}</svg>'


def tile_svg(size: int, *, rounded: bool, mark_w: float, rx: float | None = None) -> str:
    """Icon tile with the Tide Quote mark centered."""
    if rx is None:
        rx = size * 0.21875
    mark_h = mark_w * 0.8
    x = (size - mark_w) / 2
    y = (size - mark_h) / 2
    r = f' rx="{rx:g}"' if rounded else ""
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" role="img" aria-label="Zivo">'
        f'<rect width="{size}" height="{size}"{r} fill="{INK}"/>'
        f"{_nested_mark(x, y, mark_w)}</svg>"
    )


def svg_data_uri(svg: str) -> str:
    """Compact data URI for CSS url()."""
    s = " ".join(svg.split())
    s = s.replace('%', '%25').replace('#', '%23').replace('<', '%3C').replace('>', '%3E').replace('"', "'")
    return "data:image/svg+xml," + s


# Production SVGs
MARK_SVG = mark_svg()
APP_ICON_SVG = tile_svg(512, rounded=True, mark_w=340, rx=112)
MASKABLE_SVG = tile_svg(512, rounded=False, mark_w=300)
SQUARE_SVG = tile_svg(512, rounded=False, mark_w=340)
FAVICON_SVG = tile_svg(64, rounded=True, mark_w=51, rx=14)


def render_html_to_png(html_path: Path, png_path: Path, width: int, height: int, *, transparent: bool = True):
    cmd = [
        CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars",
        f"--window-size={width},{height}", "--force-device-scale-factor=1",
        f"--screenshot={png_path}", html_path.as_uri(),
    ]
    if transparent:
        cmd.insert(-1, "--default-background-color=00000000")
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def build_icon_pngs(tmp: Path):
    from PIL import Image

    def render_svg(svg: str, name: str, px: int = 512) -> Image.Image:
        svg_path = tmp / f"{name}.svg"
        svg_path.write_text(svg, encoding="utf-8")
        html_path = tmp / f"{name}.html"
        html_path.write_text(
            f'<!doctype html><html><body style="margin:0;background:transparent;overflow:hidden">'
            f'<img src="{svg_path.name}" width="{px}" height="{px}" style="display:block"></body></html>',
            encoding="utf-8",
        )
        png_path = tmp / f"{name}.png"
        render_html_to_png(html_path, png_path, px, px, transparent=True)
        return Image.open(png_path).convert("RGBA")

    rounded = render_svg(APP_ICON_SVG, "app-rounded", 512)
    maskable = render_svg(MASKABLE_SVG, "app-maskable", 512)
    square = render_svg(SQUARE_SVG, "app-square", 512)

    web_icons = REPO / "web" / "icons"
    site_assets = REPO / "site" / "assets"
    web_icons.mkdir(parents=True, exist_ok=True)
    site_assets.mkdir(parents=True, exist_ok=True)

    rounded.save(web_icons / "icon-512.png")
    rounded.resize((192, 192), Image.Resampling.LANCZOS).save(web_icons / "icon-192.png")
    rounded.resize((32, 32), Image.Resampling.LANCZOS).save(web_icons / "favicon-32.png")
    maskable.save(web_icons / "maskable-512.png")
    rounded.save(site_assets / "logo-512.png")
    # Apple touch icons must be opaque full-bleed (iOS applies its own corner mask).
    apple = square.resize((180, 180), Image.Resampling.LANCZOS)
    apple.save(web_icons / "apple-touch-icon-180.png")
    apple.save(site_assets / "apple-touch-icon.png")

    # Multi-resolution favicon.ico from the 512 master.
    rounded.save(site_assets / "favicon.ico", format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64)])

    (site_assets / "favicon.svg").write_text(FAVICON_SVG + "\n", encoding="utf-8")
    (ROOT / "mark.svg").write_text(MARK_SVG + "\n", encoding="utf-8")
    (ROOT / "app-icon.svg").write_text(APP_ICON_SVG + "\n", encoding="utf-8")
    (ROOT / "app-icon-maskable.svg").write_text(MASKABLE_SVG + "\n", encoding="utf-8")
    (ROOT / "favicon.svg").write_text(FAVICON_SVG + "\n", encoding="utf-8")

    # Copies for the brand folder.
    exports = ROOT / "exports"
    exports.mkdir(exist_ok=True)
    for src in [
        web_icons / "icon-192.png", web_icons / "icon-512.png", web_icons / "maskable-512.png",
        web_icons / "favicon-32.png", web_icons / "apple-touch-icon-180.png",
        site_assets / "favicon.ico", site_assets / "logo-512.png", site_assets / "apple-touch-icon.png",
    ]:
        shutil.copy2(src, exports / src.name)


# ---------------------------------------------------------------------------
# Open Graph share card (1200x630)
# ---------------------------------------------------------------------------

def og_html(screenshot_b64: str) -> str:
    mark = mark_svg()
    icon_markup = tile_svg(512, rounded=True, mark_w=340, rx=112)
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
@font-face{{font-family:'Instrument Serif';font-style:normal;font-weight:400;src:url('file://{REPO}/site/assets/fonts/instrument-serif-normal.woff2') format('woff2');}}
@font-face{{font-family:'Instrument Serif';font-style:italic;font-weight:400;src:url('file://{REPO}/site/assets/fonts/instrument-serif-italic.woff2') format('woff2');}}
*{{box-sizing:border-box}}
html,body{{margin:0;padding:0;width:1200px;height:630px;overflow:hidden;background:#F6F5F0;font-family:'Avenir Next','Helvetica Neue',Arial,sans-serif;color:#0B0D12;-webkit-font-smoothing:antialiased}}
.og{{position:relative;width:1200px;height:630px;overflow:hidden;background:
  radial-gradient(620px 480px at 90% 12%, rgba(255,138,91,.17), transparent 70%),
  radial-gradient(700px 560px at 8% 96%, rgba(36,99,235,.10), transparent 72%),
  #F6F5F0;padding:46px 56px 42px;display:flex;flex-direction:column;justify-content:space-between}}
.topline{{display:flex;align-items:center;gap:12px;height:42px}}
.topline img{{width:39px;height:39px;display:block;border-radius:9px}}
.topline .word{{font-size:35px;font-weight:700;letter-spacing:-.055em;line-height:.9;display:flex;align-items:baseline}}
.topline .word i{{font-style:normal;width:7px;height:7px;border-radius:50%;background:#2463EB;display:inline-block;margin-left:3px;transform:translateY(-2px)}}
.topline .tag{{margin-left:8px;padding-left:14px;border-left:1px solid rgba(11,13,18,.16);font-size:11.5px;font-weight:700;letter-spacing:.17em;text-transform:uppercase;color:#5B6475}}
.topline .url{{margin-left:auto;font-size:13px;font-weight:600;color:#5B6475;letter-spacing:.01em}}
.body{{display:grid;grid-template-columns:540px 1fr;gap:24px;align-items:center;flex:1;padding:6px 0 2px}}
.eyebrow{{display:inline-flex;align-items:center;gap:8px;height:29px;padding:0 12px;border-radius:999px;border:1px solid rgba(36,99,235,.25);background:rgba(255,255,255,.66);color:#1C48B8;font-size:10.5px;font-weight:700;letter-spacing:.13em;text-transform:uppercase;margin-bottom:16px}}
.eyebrow i{{width:6px;height:6px;border-radius:50%;background:#FF8A5B}}
h1{{font-family:'Instrument Serif',Georgia,serif;font-weight:400;font-size:86px;line-height:.9;letter-spacing:-.028em;margin:0 0 16px;color:#0B0D12}}
h1 em{{font-style:italic;color:#2463EB}}
.sub{{font-size:18px;line-height:1.45;color:#4A5365;max-width:485px;margin:0}}
.cta{{display:flex;align-items:center;gap:10px;margin-top:21px}}
.pill{{display:inline-flex;align-items:center;height:40px;padding:0 18px;border-radius:999px;font-size:13px;font-weight:700;letter-spacing:-.005em}}
.pill.dark{{background:#0B0D12;color:#fff}}
.pill.light{{background:rgba(255,255,255,.72);border:1px solid rgba(11,13,18,.15);color:#0B0D12}}
.shotwrap{{position:relative;width:524px;height:382px;justify-self:end}}
.shot{{position:absolute;right:0;top:8px;width:512px;height:320px;border-radius:18px;overflow:hidden;border:1px solid rgba(11,13,18,.12);box-shadow:0 28px 54px -28px rgba(11,13,18,.42),0 2px 5px rgba(11,13,18,.06);background:#fff}}
.shot img{{display:block;width:100%;height:100%;object-fit:cover;object-position:50% 50%}}
.tile{{position:absolute;left:0;bottom:0;width:100px;height:100px;border-radius:25px;overflow:hidden;box-shadow:0 20px 34px -16px rgba(11,13,18,.5);background:#0B0D12}}
.tile svg{{display:block;width:100%;height:100%}}
.float{{position:absolute;left:116px;bottom:22px;display:flex;align-items:center;gap:8px;height:38px;padding:0 14px 0 12px;border-radius:999px;background:#fff;border:1px solid rgba(11,13,18,.11);box-shadow:0 12px 26px -14px rgba(11,13,18,.35);font-size:12px;font-weight:700;color:#0B0D12}}
.float i{{width:8px;height:8px;border-radius:50%;background:#FF8A5B;box-shadow:0 0 0 3px rgba(255,138,91,.2)}}
.foot{{display:flex;align-items:center;justify-content:space-between;color:#5B6475;font-size:12px;font-weight:600;letter-spacing:.02em}}
.foot b{{color:#0B0D12}}
</style></head><body>
<div class="og">
  <div class="topline">
    <img src="data:image/svg+xml;base64,{base64.b64encode(FAVICON_SVG.encode()).decode()}" alt="">
    <div class="word">zivo<i></i></div>
    <span class="tag">AI tutor</span>
    <span class="url">zivo.fyi</span>
  </div>
  <div class="body">
    <div>
      <div class="eyebrow"><i></i>Voice-first AI tutor at zivo.fyi</div>
      <h1>Learn anything,<br><em>out loud.</em></h1>
      <p class="sub">Ask by voice or text. Zivo explains clearly, checks what stuck and helps it stick.</p>
      <div class="cta"><span class="pill dark">Free early access</span><span class="pill light">Google sign-in</span></div>
    </div>
    <div class="shotwrap">
      <div class="shot"><img src="data:image/png;base64,{screenshot_b64}" alt=""></div>
      <div class="tile">{icon_markup}</div>
      <div class="float"><i></i>Voice or text · your notes first</div>
    </div>
  </div>
  <div class="foot"><span><b>Zivo</b> · study with a tutor that talks back</span><span>zivo.fyi</span></div>
</div></body></html>"""


def build_og(tmp: Path):
    from PIL import Image
    import io

    shot_path = REPO / "docs" / "screenshots" / "clarity-home-light.png"
    img = Image.open(shot_path).convert("RGB")
    # The screenshot is exactly 16:10, matching the browser card. The old wordmark
    # in the top-left of this historical capture is replaced with the new Tide Quote icon.
    shot = img.resize((1024, 640), Image.Resampling.LANCZOS)
    from PIL import ImageDraw
    draw = ImageDraw.Draw(shot)
    bg = shot.getpixel((200, 20))
    draw.rectangle([8, 8, 72, 36], fill=bg)
    tile = Image.open(REPO / "web" / "icons" / "icon-512.png").convert("RGBA").resize((26, 26), Image.Resampling.LANCZOS)
    shot.paste(tile, (12, 9), tile)
    buf = io.BytesIO()
    shot.save(buf, format="JPEG", quality=90, optimize=True)
    b64 = base64.b64encode(buf.getvalue()).decode()

    html_path = tmp / "og.html"
    html_path.write_text(og_html(b64), encoding="utf-8")
    png_path = REPO / "site" / "assets" / "og-image.png"
    render_html_to_png(html_path, png_path, 1200, 630, transparent=False)
    shutil.copy2(png_path, ROOT / "og-image.png")
    shutil.copy2(png_path, ROOT / "exports" / "og-image.png")


def write_snippets():
    css_uri = svg_data_uri(FAVICON_SVG)
    (ROOT / "favicon-data-uri.txt").write_text(css_uri, encoding="utf-8")
    (ROOT / "mark.svg").write_text(MARK_SVG + "\n", encoding="utf-8")


def main():
    work = ROOT / "_render"
    work.mkdir(exist_ok=True)
    build_icon_pngs(work)
    build_og(work)
    write_snippets()
    shutil.rmtree(work, ignore_errors=True)
    print("built final Tide Quote assets")


if __name__ == "__main__":
    main()
