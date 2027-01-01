#!/usr/bin/env python3
"""Render the standalone Zivo Audiobooks product surface at ``/audiobooks/``.

Zivo Audiobooks is its own product in the Zivo family, with one address:

* ``/audiobooks/`` serves a public editorial landing page to signed-out
  visitors (how audiobooks work, both narration modes, AI clean-up, player
  features, downloads and FAQ) and the standalone audiobooks studio to
  signed-in learners. ``?preview=landing`` forces the landing for previews.
* ``web/audiobooks/app.html`` + ``web/audiobooks/assets/*`` provide the
  standalone shell. The studio itself is the same ``audiobooks.js`` /
  ``audiobooks.css`` widget used in the workspace, mounted without any
  workspace sidebar or tutor chrome.

Audiobook narration is account-scoped and guests stay blocked from the
``/api/audiobooks`` routes, so guests see the public landing until they sign in.

The module is intentionally free of request state: ``render_landing`` and
``render_app`` accept plain values so tests and the HTTP handler can call them.
"""
from __future__ import annotations

import html
from pathlib import Path
from typing import Dict, Tuple
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent
WEB_DIR = ROOT / "web" / "audiobooks"
ASSET_DIR = WEB_DIR / "assets"

# Public static files under /audiobooks/assets/. Keys are URL paths, values are
# (filename under web/audiobooks/assets, content type).
AUDIOBOOKS_ASSETS: Dict[str, Tuple[str, str]] = {
    "/audiobooks/assets/audiobooks-landing.css": ("audiobooks-landing.css", "text/css; charset=utf-8"),
    "/audiobooks/assets/audiobooks-app.css": ("audiobooks-app.css", "text/css; charset=utf-8"),
    "/audiobooks/assets/audiobooks-surface.js": ("audiobooks-surface.js", "application/javascript; charset=utf-8"),
}


def surface_for(*, authenticated: bool, guest: bool = False, auth_enabled: bool,
                auth_unconfigured: bool, force_landing: bool = False) -> str:
    """Pick the page served at /audiobooks/: the standalone app or the public landing."""
    if force_landing:
        return "landing"
    if not auth_enabled:
        return "landing" if auth_unconfigured else "app"
    if authenticated:
        return "app"
    return "landing"


def start_url_for(*, auth_enabled: bool = True, guest_enabled: bool = False,
                  auth_unconfigured: bool = False, next_path: str = "/audiobooks/") -> str:
    """Where the landing CTA goes. Audiobooks requires a signed-in account."""
    target = quote(str(next_path or "/audiobooks/"), safe="")
    return "/login?next=" + target


def sign_in_url() -> str:
    return "/login?next=%2Faudiobooks%2F"


def _plain_attr(value: str) -> str:
    return html.escape(str(value or ""), quote=True)


def _render(template_name: str, replacements: Dict[str, str]) -> str:
    template = (WEB_DIR / template_name).read_text(encoding="utf-8")
    for key, value in replacements.items():
        template = template.replace(key, value)
    return template


def render_landing(*, app_base: str, site_base: str, start_url: str | None = None,
                   sign_in: str | None = None) -> str:
    """Render the public landing page for /audiobooks/."""
    start = start_url or start_url_for()
    signin = sign_in or sign_in_url()
    return _render("landing.html", {
        "{{APP_BASE}}": _plain_attr(app_base),
        "{{SITE_BASE}}": _plain_attr(site_base),
        "{{AUDIOBOOKS_START_URL}}": _plain_attr(start),
        "{{AUDIOBOOKS_SIGNIN_URL}}": _plain_attr(signin),
    })


def render_app(*, app_base: str, site_base: str) -> str:
    """Render the standalone audiobooks studio shell."""
    return _render("app.html", {
        "{{APP_BASE}}": _plain_attr(app_base),
        "{{SITE_BASE}}": _plain_attr(site_base),
    })


if __name__ == "__main__":
    print(render_landing(app_base="https://zivo.fyi", site_base="https://zivo.fyi/site"))
