#!/usr/bin/env python3
"""Render the standalone Zivo File share product surface at ``/file-share/``.

File share is its own product in the Zivo family, with one address:

* ``/file-share/`` serves a public editorial landing page (anonymous file
  sharing, limits, how it works, privacy and FAQ). It is indexable.
* ``/file-share/app/`` serves the standalone uploader shell. The uploader
  itself is the same ``file_share.js`` / ``file_share.css`` widget used by the
  recipient and error pages, mounted without workspace chrome.
* ``/file-share/<token>`` is the per-share recipient page. It stays
  ``noindex`` and is never cached.

The module is intentionally free of request state: the render functions accept
plain values so tests and the HTTP handler can call them.
"""
from __future__ import annotations

import html
from pathlib import Path
from typing import Any, Dict, Tuple

import file_share

ROOT = Path(__file__).resolve().parent
WEB_DIR = ROOT / "web" / "file-share"
ASSET_DIR = WEB_DIR / "assets"

PUBLIC_PAGE_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; font-src 'self'; connect-src 'self'; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
X_ROBOTS_TAG = "noindex, nofollow, noarchive"

# Public static files under /file-share/assets/. Keys are URL paths, values are
# (filename under web/file-share/assets, content type).
FILE_SHARE_ASSETS: Dict[str, Tuple[str, str]] = {
    "/file-share/assets/file-share-landing.css": ("file-share-landing.css", "text/css; charset=utf-8"),
    "/file-share/assets/file-share-app.css": ("file-share-app.css", "text/css; charset=utf-8"),
    "/file-share/assets/file-share-surface.js": ("file-share-surface.js", "application/javascript; charset=utf-8"),
}


def _plain_attr(value: Any) -> str:
    return html.escape(str(value or ""), quote=True)


def _render(template_name: str, replacements: Dict[str, str]) -> str:
    template = (WEB_DIR / template_name).read_text(encoding="utf-8")
    for key, value in replacements.items():
        template = template.replace(key, value)
    return template


def render_landing(*, app_base: str, site_base: str) -> str:
    """Render the public landing page for /file-share/."""
    return _render("landing.html", {
        "{{APP_BASE}}": _plain_attr(app_base),
        "{{SITE_BASE}}": _plain_attr(site_base),
    })


def render_app(*, app_base: str, site_base: str) -> str:
    """Render the standalone uploader shell at /file-share/app/."""
    return _render("app.html", {
        "{{APP_BASE}}": _plain_attr(app_base),
        "{{SITE_BASE}}": _plain_attr(site_base),
        "{{MAX_TOTAL_BYTES}}": str(file_share.MAX_TOTAL_BYTES),
        "{{TTL_SECONDS}}": str(file_share.SHARE_TTL_SECONDS),
    })


def _esc(value: Any) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def _product_top(active: str = "") -> str:
    def link(href: str, label: str, key: str) -> str:
        current = ' class="is-current" aria-current="page"' if active == key else ""
        return '<a href="%s"%s>%s</a>' % (href, current, label)

    return (
        '<header class="fs-product-top">\n'
        '  <div class="fs-product-top-in">\n'
        '    <button class="fs-menu-btn" type="button" data-file-share-menu-toggle aria-label="Open menu" aria-expanded="false" aria-controls="fileShareNav">'
        '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><path d="M5 8.5h14M5 12h14M5 15.5h9"/></svg></button>\n'
        '    <a class="fs-product-brand" href="/file-share/" aria-label="Zivo File share home">'
        '<span class="fs-product-brand-mark" aria-hidden="true"><img src="/site/assets/favicon.svg" alt="" width="22" height="22"></span>'
        '<span class="fs-product-brand-zivo">zivo<i>.</i></span>'
        '<span class="fs-product-brand-prod">FILE SHARE</span></a>\n'
        '    <nav class="fs-product-nav" id="fileShareNav" aria-label="Zivo File share">\n'
        '      ' + link("/file-share/", "File share", "home") + '\n'
        '      ' + link("/file-share/app/", "Upload files", "app") + '\n'
        '      <a href="/notes/">Zivo Notes</a>\n'
        '      <a href="/mcq/">Zivo MCQ</a>\n'
        '      <a href="/">Zivo workspace</a>\n'
        '      <a href="/site/">Zivo</a>\n'
        '    </nav>\n'
        '    <div class="fs-product-actions">\n'
        '      <button class="fs-theme-btn" type="button" data-file-share-theme-toggle aria-label="Appearance: Auto" title="Appearance: Auto">'
        '<svg class="fs-glyph fs-glyph-sun" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><circle cx="12" cy="12" r="3.6"/><path d="M12 3.2v2.2M12 18.6v2.2M3.2 12h2.2M18.6 12h2.2M5.8 5.8l1.6 1.6M16.6 16.6l1.6 1.6M18.2 5.8l-1.6 1.6M7.4 16.6l-1.6 1.6"/></svg>'
        '<svg class="fs-glyph fs-glyph-moon" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M19.2 14.4A7.6 7.6 0 0 1 9.6 4.8a7.8 7.8 0 1 0 9.6 9.6Z"/></svg>'
        '<span data-file-share-theme-label>Auto</span></button>\n'
        '    </div>\n'
        '  </div>\n'
        '</header>\n'
    )


def _product_foot() -> str:
    return (
        '<footer class="fs-product-foot">\n'
        '  <div class="fs-product-foot-in">\n'
        '    <div class="fs-product-foot-brand">\n'
        '      <span class="fs-product-foot-lockup"><img src="/site/assets/favicon.svg" alt="" width="20" height="20"><span>zivo<i>.</i></span> <b>/</b> FILE SHARE</span>\n'
        '      <p>Any file. One link. Gone in 2 hours.</p>\n'
        '    </div>\n'
        '    <nav class="fs-product-foot-links" aria-label="Zivo File share footer">\n'
        '      <a href="/file-share/">File share</a>\n'
        '      <a href="/notes/">Zivo Notes</a>\n'
        '      <a href="/mcq/">Zivo MCQ</a>\n'
        '      <a href="/site/">Zivo</a>\n'
        '      <a href="/site/blog/">Blog</a>\n'
        '      <a href="/site/privacy/">Privacy</a>\n'
        '      <a href="/site/terms/">Terms</a>\n'
        '    </nav>\n'
        '    <span class="fs-product-foot-note">A Zivo tool</span>\n'
        '  </div>\n'
        '</footer>\n'
    )


def _render_file_row(token: str, meta: Dict[str, Any]) -> str:
    name = _esc(meta["name"])
    size = _esc(file_share.format_bytes(meta["size"]))
    mime = _esc(meta["mime"])
    meta_bits = size
    if meta["mime"] and meta["mime"] != "application/octet-stream":
        meta_bits += " &middot; " + mime
    href = "/file-share/%s/download/%s" % (_esc(token), _esc(meta["id"]))
    return (
        '<li class="fs-list-item fs-download-item">'
        '<span class="fs-file-ico" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M6 4.5h8l4 4V19a1.5 1.5 0 0 1-1.5 1.5h-10A1.5 1.5 0 0 1 5 19V6a1.5 1.5 0 0 1 1-1.5Z"/>'
        '<path d="M14 4.5V9h4"/></svg></span>'
        '<span class="fs-file-main"><span class="fs-file-name">%s</span><span class="fs-file-meta">%s</span></span>'
        '<a class="fs-btn fs-btn-small fs-download-btn" href="%s" download="%s" aria-label="Download %s">Download</a>'
        '</li>'
    ) % (name, meta_bits, href, name, name)


def render_share_page(token: str, share: Dict[str, Any]) -> str:
    files = share.get("files") or []
    expires_ms = int(float(share["expires_at"]) * 1000)
    total_bytes = int(share.get("used_bytes") or 0)
    count = len(files)
    title_count = "%d file%s" % (count, "" if count == 1 else "s")
    if files:
        rows = "".join(_render_file_row(token, meta) for meta in files)
        list_html = '<ul class="fs-list fs-download-list" aria-label="Shared files">%s</ul>' % rows
    else:
        list_html = '<p class="fs-empty">No files have been added to this link yet.</p>'
    return (
        '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '<meta name="color-scheme" content="light dark">\n'
        '<meta name="robots" content="noindex,nofollow">\n'
        '<title>Files shared with you | Zivo File share</title>\n'
        '<link rel="icon" href="/site/assets/favicon.svg" type="image/svg+xml">\n'
        '<link rel="icon" href="/site/assets/favicon.ico" sizes="any">\n'
        '<link rel="apple-touch-icon" href="/site/assets/apple-touch-icon.png">\n'
        '<link rel="stylesheet" href="/features/file_share.css">\n'
        '<link rel="stylesheet" href="/file-share/assets/file-share-app.css">\n'
        '<script src="/file-share/assets/file-share-surface.js"></script>\n'
        '</head>\n'
        '<body class="fs-page fs-surface" data-page="file-share" data-zivo-file-share="view" data-expires-at="__EXPIRES_MS__">\n'
        '<a class="fs-skip" href="#main">Skip to content</a>\n'
        + _product_top("") +
        '<main class="fs-main" id="main">\n'
        '  <section class="fs-hero fs-hero-small">\n'
        '    <p class="fs-kicker">Shared with you</p>\n'
        '    <h1>Files from a Zivo link</h1>\n'
        '    <p class="fs-lead">Download any file below. This link expires in <strong id="fsCountdown">2 hours</strong>, then the files are deleted automatically.</p>\n'
        '  </section>\n'
        '  <section class="fs-card" aria-labelledby="fsFilesTitle">\n'
        '    <div class="fs-share-head">\n'
        '      <h2 id="fsFilesTitle" class="fs-card-title">__TITLE_COUNT__</h2>\n'
        '      <span class="fs-share-size">__TOTAL_SIZE__ total</span>\n'
        '    </div>\n'
        '    __LIST__\n'
        '    <p id="fsViewNotice" class="fs-message is-error fs-expired-notice" role="status" aria-live="polite" hidden>This link has expired. Its files were deleted automatically after 2 hours.</p>\n'
        '    <div class="fs-share-foot">\n'
        '      <p id="fsExpiryText" class="fs-hint">Share links stay active for 2 hours. Files are deleted automatically when the link expires.</p>\n'
        '    </div>\n'
        '  </section>\n'
        '</main>\n'
        + _product_foot() +
        '<script src="/features/file_share.js" defer></script>\n'
        '</body>\n</html>\n'
    ).replace("__EXPIRES_MS__", str(expires_ms)) \
     .replace("__TITLE_COUNT__", _esc(title_count)) \
     .replace("__TOTAL_SIZE__", _esc(file_share.format_bytes(total_bytes))) \
     .replace("__LIST__", list_html)


def render_error_page(title: str, message: str, *, code: str = "Link unavailable") -> str:
    return (
        '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '<meta name="color-scheme" content="light dark">\n'
        '<meta name="robots" content="noindex,nofollow">\n'
        '<title>__TITLE__ | Zivo File share</title>\n'
        '<link rel="icon" href="/site/assets/favicon.svg" type="image/svg+xml">\n'
        '<link rel="icon" href="/site/assets/favicon.ico" sizes="any">\n'
        '<link rel="apple-touch-icon" href="/site/assets/apple-touch-icon.png">\n'
        '<link rel="stylesheet" href="/features/file_share.css">\n'
        '<link rel="stylesheet" href="/file-share/assets/file-share-app.css">\n'
        '<script src="/file-share/assets/file-share-surface.js"></script>\n'
        '</head>\n'
        '<body class="fs-page fs-surface" data-page="file-share">\n'
        '<a class="fs-skip" href="#main">Skip to content</a>\n'
        + _product_top("") +
        '<main class="fs-main" id="main">\n'
        '  <section class="fs-card fs-error-card">\n'
        '    <p class="fs-kicker">__CODE__</p>\n'
        '    <h1 class="fs-card-title">__TITLE__</h1>\n'
        '    <p class="fs-lead">__MESSAGE__</p>\n'
        '    <div class="fs-actions">\n'
        '      <a class="fs-btn fs-btn-primary" href="/file-share/app/">Share new files</a>\n'
        '      <a class="fs-btn" href="/file-share/">About File share</a>\n'
        '    </div>\n'
        '  </section>\n'
        '</main>\n'
        + _product_foot() +
        '</body>\n</html>\n'
    ).replace("__TITLE__", _esc(title)) \
     .replace("__MESSAGE__", _esc(message)) \
     .replace("__CODE__", _esc(code))


if __name__ == "__main__":
    print(render_landing(app_base="https://zivo.fyi", site_base="https://zivo.fyi/site"))
