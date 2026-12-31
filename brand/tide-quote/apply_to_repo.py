#!/usr/bin/env python3
"""Apply the Tide Quote mark to every logo surface in the Zivo repo.

The same transformation is used on working-tree files and can be reused later
to build clean index blobs for files that also contain unrelated local edits.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent.parent
URI = (ROOT / "favicon-data-uri.txt").read_text(encoding="utf-8").strip()


def sub_once(text: str, old: str, new: str, label: str) -> str:
    if old not in text:
        raise AssertionError(f"missing: {label}")
    if text.count(old) != 1:
        raise AssertionError(f"ambiguous ({text.count(old)}): {label}")
    return text.replace(old, new)


def sub_re(text: str, pattern: str, new: str, label: str, flags=0) -> str:
    out, n = re.subn(pattern, new, text, count=1, flags=flags)
    if n != 1:
        raise AssertionError(f"regex missing: {label}")
    return out


def transform(rel: str, text: str) -> str:
    if rel == "site/assets/site.css":
        old = '.brand::before{content:"";width:22px;height:22px;flex:0 0 22px;margin-right:6px;border-radius:50%;background:radial-gradient(circle at 32% 26%,#ffffff 0%,#9cc6ff 16%,#3c74ee 46%,#0a2a86 100%);box-shadow:0 5px 12px -4px rgba(20,70,200,.65), inset 0 1px 2px rgba(255,255,255,.55)}'
        new = '.brand::before{content:"";width:22px;height:22px;flex:0 0 22px;margin-right:6px;border-radius:6px;background:#0B0D12 url("' + URI + '") center/cover no-repeat;box-shadow:none}'
        return sub_once(text, old, new, rel + " brand before")

    if rel == "site/assets/clarity.css":
        new_block = f""".brand::before {{
  content: "";
  width: 24px;
  height: 24px;
  flex: 0 0 24px;
  margin-right: 9px;
  border-radius: 7px;
  background: #0B0D12 url("{URI}") center/cover no-repeat;
  border: 0;
  box-shadow: none;
}}"""
        return sub_re(text, r"\.brand::before \{[^}]*\}", new_block, rel + " brand before", re.S)

    if rel == "site/assets/mcq.css":
        old = """body.mcq-public .brand::before {
  width: 18px; height: 18px; flex: 0 0 18px;
  background: radial-gradient(circle at 34% 30%, #ffe0cc 0%, #e07a4f 38%, #a8542c 100%);
  border: 0; box-shadow: 0 4px 10px rgba(168, 84, 44, .35);
}"""
        new = f"""body.mcq-public .brand::before {{
  width: 20px; height: 20px; flex: 0 0 20px;
  margin-right: 8px;
  border-radius: 6px;
  background: #0B0D12 url("{URI}") center/cover no-repeat;
  border: 0; box-shadow: none;
}}
body.mcq-public .site-foot .brand::before {{
  box-shadow: inset 0 0 0 1px rgba(255, 255, 255, .18);
}}"""
        return sub_once(text, old, new, rel + " mcq brand")

    if rel == "web/features/studio_theme.css":
        new_block = f""".brand::before {{
  content: "";
  width: 26px;
  height: 26px;
  flex: 0 0 26px;
  margin-right: 9px;
  border-radius: 7px;
  background: #0B0D12 url("{URI}") center/cover no-repeat;
  box-shadow: inset 0 0 0 1px rgba(255, 255, 255, .10);
}}"""
        text = sub_re(text, r"\.brand::before \{[^}]*\}", new_block, rel + " brand block", re.S)
        old_dark = """html[data-theme="dark"] .brand::before {
  background-color: #2c3528;
  box-shadow: inset 0 0 0 1px rgba(255, 255, 255, 0.14);
}"""
        new_dark = """html[data-theme="dark"] .brand::before {
  box-shadow: inset 0 0 0 1px rgba(255, 255, 255, 0.16);
}"""
        return sub_once(text, old_dark, new_dark, rel + " dark brand")

    if rel == "site/assets/landing.css":
        text = sub_once(
            text,
            ".zv-notch-brand svg { width: 19px; height: 19px; }",
            ".zv-notch-brand img { width: 24px; height: 24px; display: block; border-radius: 6px; }",
            rel + " notch desktop",
        )
        text = sub_once(
            text,
            ".zv-foot-brand .zv-foot-mark svg { width: 32px; height: 32px; }",
            ".zv-foot-brand .zv-foot-mark img { width: 32px; height: 32px; display: block; border-radius: 8px; }",
            rel + " foot mark",
        )
        text = sub_once(
            text,
            ".zv-notch-brand svg { width: 15px; height: 15px; }",
            ".zv-notch-brand img { width: 19px; height: 19px; }",
            rel + " notch 680",
        )
        text = sub_once(
            text,
            ".zv-notch-brand svg { width: 16px; height: 16px; }",
            ".zv-notch-brand img { width: 20px; height: 20px; }",
            rel + " notch 390",
        )
        return text

    if rel == "site/index.html":
        text = sub_re(
            text,
            r'(<a class="zv-notch-brand" href="\./" aria-label="Zivo home">\s*)<svg.*?</svg>',
            r'\1<img src="assets/favicon.svg" alt="" width="24" height="24">',
            rel + " notch mark",
            re.S,
        )
        text = sub_re(
            text,
            r'(<a class="zv-foot-mark" href="\./" aria-label="Zivo home">\s*)<svg.*?</svg>',
            r'\1<img src="assets/favicon.svg" alt="" width="32" height="32">',
            rel + " footer mark",
            re.S,
        )
        return text

    if rel == "web/login.html":
        text = sub_once(
            text,
            "  .brand svg { width: 28px; height: 28px; }",
            "  .brand img { width: 28px; height: 28px; display: block; border-radius: 7px; }",
            rel + " gallery brand css",
        )
        old_badge = """  .brand-badge {
    width: 46px;
    height: 46px;
    border-radius: 14px;
    background: #172317;
    color: #ffffff;
    display: grid;
    place-items: center;
    margin-bottom: 22px;
  }
  html[data-theme="dark"] .brand-badge { background: #f2f1ea; color: #172317; }
  .brand-badge svg { width: 26px; height: 26px; }"""
        new_badge = """  .brand-badge {
    width: 50px;
    height: 50px;
    border-radius: 13px;
    background: transparent;
    display: block;
    margin-bottom: 22px;
    box-shadow: 0 12px 24px -14px rgba(11, 13, 18, .45);
  }
  html[data-theme="dark"] .brand-badge { background: transparent; box-shadow: 0 0 0 1px rgba(255, 255, 255, .14), 0 12px 24px -14px rgba(0, 0, 0, .6); }
  .brand-badge img { width: 50px; height: 50px; display: block; border-radius: 13px; }"""
        text = sub_once(text, old_badge, new_badge, rel + " badge css")
        text = sub_re(
            text,
            r'(<a class="brand" href="/site/" aria-label="Zivo home">\s*)<svg.*?</svg>',
            r'\1<img src="/site/assets/favicon.svg" alt="" width="28" height="28">',
            rel + " gallery brand",
            re.S,
        )
        text = sub_re(
            text,
            r'(<div class="brand-badge auth-reveal" aria-hidden="true">\s*)<svg.*?</svg>(\s*</div>)',
            r'\1<img src="/site/assets/favicon.svg" alt="" width="50" height="50">\2',
            rel + " auth badge",
            re.S,
        )
        return text

    if rel == "web/mcq/app.html":
        text = sub_re(
            text,
            r'<span class="mcq-brand-mark" aria-hidden="true"><svg.*?</svg></span>',
            '<span class="mcq-brand-mark" aria-hidden="true"><img src="/site/assets/favicon.svg" alt="" width="22" height="22"></span>',
            rel + " brand mark",
            re.S,
        )
        text = sub_once(
            text,
            '<span class="mcq-foot-lockup">zivo<i>.</i> <b>/</b> MCQ</span>',
            '<span class="mcq-foot-lockup"><img src="/site/assets/favicon.svg" alt="" width="20" height="20"><span>zivo<i>.</i></span> <b>/</b> MCQ</span>',
            rel + " foot mark",
        )
        return text

    if rel == "web/mcq/assets/mcq-app.css":
        text = sub_once(
            text,
            ".mcq-brand-mark { display: inline-flex; width: 17px; height: 17px; color: var(--clay); }\n.mcq-brand-mark svg { width: 100%; height: 100%; display: block; }",
            ".mcq-brand-mark { display: inline-flex; width: 22px; height: 22px; }\n.mcq-brand-mark svg, .mcq-brand-mark img { width: 100%; height: 100%; display: block; }",
            rel + " mark",
        )
        text = sub_once(
            text,
            ".mcq-brand-mark { width: 15px; height: 15px; }",
            ".mcq-brand-mark { width: 19px; height: 19px; }",
            rel + " mark mobile",
        )
        text = sub_once(
            text,
            ".mcq-foot-lockup { font-size: 18px; font-weight: 620; letter-spacing: -.045em; color: #fff; white-space: nowrap; }",
            ".mcq-foot-lockup { display: inline-flex; align-items: center; gap: 7px; font-size: 18px; font-weight: 620; letter-spacing: -.045em; color: #fff; white-space: nowrap; }\n.mcq-foot-lockup img { width: 20px; height: 20px; border-radius: 5px; display: block; box-shadow: inset 0 0 0 1px rgba(255, 255, 255, .16); }",
            rel + " foot lockup",
        )
        return text

    if rel == "web/mcq/landing.html":
        return sub_re(
            text,
            r'<span class="m-brand-mark" aria-hidden="true"><svg.*?</svg></span>',
            '<span class="m-brand-mark" aria-hidden="true"><img src="/site/assets/favicon.svg" alt="" width="24" height="24"></span>',
            rel + " brand mark",
            re.S,
        )

    if rel == "web/mcq/assets/mcq-landing.css":
        text = sub_once(
            text,
            ".m-brand-mark { display: inline-flex; width: 19px; height: 19px; color: var(--clay); }\n.m-brand-mark svg { width: 100%; height: 100%; display: block; }",
            ".m-brand-mark { display: inline-flex; width: 24px; height: 24px; }\n.m-brand-mark svg, .m-brand-mark img { width: 100%; height: 100%; display: block; }",
            rel + " mark",
        )
        text = sub_once(
            text,
            ".m-brand-mark { width: 16px; height: 16px; }",
            ".m-brand-mark { width: 21px; height: 21px; }",
            rel + " mark mobile",
        )
        return text

    if rel == "web/manifest.webmanifest":
        return sub_once(text, '"theme_color": "#172317"', '"theme_color": "#0b0d12"', rel + " theme color")

    raise KeyError(rel)


FILES = [
    "site/assets/site.css",
    "site/assets/clarity.css",
    "site/assets/mcq.css",
    "site/assets/landing.css",
    "web/features/studio_theme.css",
    "site/index.html",
    "web/login.html",
    "web/mcq/app.html",
    "web/mcq/assets/mcq-app.css",
    "web/mcq/landing.html",
    "web/mcq/assets/mcq-landing.css",
    "web/manifest.webmanifest",
]


def main():
    for rel in FILES:
        p = REPO / rel
        text = p.read_text(encoding="utf-8")
        try:
            new = transform(rel, text)
        except AssertionError as exc:
            if rel in ("web/features/studio_theme.css", "web/mcq/app.html"):
                print(f"skip already-applied or conflicting: {rel}: {exc}")
                continue
            raise
        if new != text:
            p.write_text(new, encoding="utf-8")
            print("updated", rel)
        else:
            print("unchanged", rel)


if __name__ == "__main__":
    main()
