#!/usr/bin/env python3
"""Render the standalone Zivo Notes product surface at ``/notes/``.

Notes studio is its own product in the Zivo family, with one address:

* ``/notes/`` serves a public editorial landing page to signed-out visitors
  (how handwritten notes work, the four study formats and FAQ) and the full
  standalone notes studio to signed-in users and guests.
* ``web/notes/app.html`` + ``web/notes/assets/*`` provide the standalone shell.
  The studio itself is the same ``notes.js`` / ``notes.css`` sheet used in the
  workspace, mounted without any sidebar or tutor chat chrome.
* Handwritten pages and PDF export are client-side and work in the standalone
  shell without a chat workspace.

The module is intentionally free of request state: ``render_landing`` and
``render_app`` accept plain values so tests and the HTTP handler can call them.
"""
from __future__ import annotations

import html
from pathlib import Path
from typing import Dict, Tuple

ROOT = Path(__file__).resolve().parent
WEB_DIR = ROOT / "web" / "notes"
ASSET_DIR = WEB_DIR / "assets"

# Public static files under /notes/assets/. Keys are URL paths, values are
# (filename under web/notes/assets, content type).
NOTES_ASSETS: Dict[str, Tuple[str, str]] = {
    "/notes/assets/notes-landing.css": ("notes-landing.css", "text/css; charset=utf-8"),
    "/notes/assets/notes-app.css": ("notes-app.css", "text/css; charset=utf-8"),
    "/notes/assets/notes-surface.js": ("notes-surface.js", "application/javascript; charset=utf-8"),
}


def surface_for(*, authenticated: bool, guest: bool, auth_enabled: bool,
                auth_unconfigured: bool, force_landing: bool = False) -> str:
    """Pick the page served at /notes/: the standalone app or the public landing."""
    if force_landing:
        return "landing"
    if not auth_enabled:
        return "landing" if auth_unconfigured else "app"
    if authenticated or guest:
        return "app"
    return "landing"


def start_url_for(*, auth_enabled: bool, guest_enabled: bool, auth_unconfigured: bool,
                  next_path: str = "/notes/") -> str:
    """Where Start goes for a signed-out visitor."""
    from urllib.parse import quote
    target = quote(str(next_path or "/notes/"), safe="")
    if auth_enabled and guest_enabled and not auth_unconfigured:
        return "/auth/guest?next=" + target
    return "/login?next=" + target


def sign_in_url() -> str:
    return "/login?next=%2Fnotes%2F"


def _plain_attr(value: str) -> str:
    return html.escape(str(value or ""), quote=True)


def _render(template_name: str, replacements: Dict[str, str]) -> str:
    template = (WEB_DIR / template_name).read_text(encoding="utf-8")
    for key, value in replacements.items():
        template = template.replace(key, value)
    return template


def render_landing(*, app_base: str, site_base: str, start_url: str | None = None,
                   sign_in: str | None = None) -> str:
    """Render the public landing page for /notes/."""
    start = start_url or start_url_for(
        auth_enabled=True, guest_enabled=True, auth_unconfigured=False,
    )
    signin = sign_in or sign_in_url()
    return _render("landing.html", {
        "{{APP_BASE}}": _plain_attr(app_base),
        "{{SITE_BASE}}": _plain_attr(site_base),
        "{{NOTES_START_URL}}": _plain_attr(start),
        "{{NOTES_SIGNIN_URL}}": _plain_attr(signin),
    })


def render_app(*, app_base: str, site_base: str) -> str:
    """Render the standalone notes studio shell (mounts notes.js / notes.css)."""
    return _render("app.html", {
        "{{APP_BASE}}": _plain_attr(app_base),
        "{{SITE_BASE}}": _plain_attr(site_base),
    })


if __name__ == "__main__":
    print(render_landing(app_base="https://zivo.fyi", site_base="https://zivo.fyi/site"))
