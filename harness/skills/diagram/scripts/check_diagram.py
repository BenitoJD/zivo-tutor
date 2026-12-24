#!/usr/bin/env python3
"""check_diagram.py - structural + rendered-geometry quality gate for Zivo SVGs.

Usage:
    python3 check_diagram.py diagram.svg
    python3 check_diagram.py diagram.svg --png preview.png
    python3 check_diagram.py diagram.svg --json

Exit codes: 0 = pass (warnings allowed), 1 = diagram issues, 2 = could not check
(usage, file IO, missing Chrome, or the 25 s timeout).

Two stages:
  1. Structure - learning_blocks.validate_diagram() (the app's real gate) plus the
     root contract from Zivo's prompt (role="img", an accessible name, <title> then
     <desc> as the first element children, a landscape viewBox) and reference hygiene.
  2. Rendered geometry - the validated SVG is put in a 1000px-wide white HTML page and
     measured in headless Chrome. Every rendered <text>, <rect> and shape gets its
     real getBoundingClientRect(), mapped back to viewBox units. The checker flags
     text that is too small, text inside the viewBox edge margin, text/text overlap,
     text that straddles a <rect> edge, text crossed by a connector line or path
     stroke, and shapes outside the viewBox.

--png screenshots the same 1000px-wide white page to the given path. The Pi diagram
illustrator should inspect that PNG with its read tool before finishing.

Thresholds (override on the command line):
  * minimum font size: 13.5 viewBox units at a 320-wide viewBox, scaled to the
    actual width - 20.25u for the standard 480x300 viewBox (--min-font).
  * text edge margin: 8 viewBox units (--margin).
  * shape overflow tolerance: 0.5u; text may overhang a rect edge by 0.5u.
  * whole run timeout: 25 s (--timeout) for the headless-Chrome work.
"""
from __future__ import annotations

import argparse
import base64
import json
import math
import os
import re
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

VERSION = "1.1"
SVG_NS = "http://www.w3.org/2000/svg"
DEFAULT_CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
DEFAULT_MIN_FONT_REF = 13.5  # viewBox units at a 320-wide reference viewBox
DEFAULT_REF_WIDTH = 320.0
CARD_WIDTH = 300.0  # Zivo's inline diagram card is roughly this wide on a phone
DEFAULT_MARGIN = 8.0
SHAPE_TOL = 0.5  # viewBox units a shape may exceed the viewBox before we flag it
INSIDE_TOL = 0.5  # text may overhang a rect edge by this much and still count as inside
OVERLAP_MIN_DIM = 0.5
OVERLAP_MIN_AREA = 1.0
PAGE_WIDTH = 1000
PAGE_PAD = 20
SVG_DISPLAY_WIDTH = PAGE_WIDTH - 2 * PAGE_PAD  # 960
DEFAULT_TIMEOUT = 25.0

SCRIPT_DIR = Path(__file__).resolve().parent


class CheckError(RuntimeError):
    """A problem with the check itself (not with the diagram)."""


class ChromeError(CheckError):
    pass


def _issue(code: str, severity: str, message: str, **details: Any) -> Dict[str, Any]:
    out: Dict[str, Any] = {"code": code, "severity": severity, "message": message}
    out.update(details)
    return out


def _n(value: Any, digits: int = 2) -> str:
    """Compact number formatting for reports (up to 'digits' decimals)."""
    try:
        x = float(value)
    except (TypeError, ValueError):
        return str(value)
    if not math.isfinite(x):
        return str(value)
    s = f"{x:.{digits}f}"
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    if s in ("", "-0"):
        s = "0"
    return s


def _quoted(text: Any, limit: int = 48) -> str:
    s = " ".join(str(text or "").split())
    if len(s) > limit:
        s = s[: limit - 1].rstrip() + "…"
    return json.dumps(s, ensure_ascii=False)


def _bbox_text(bb: Dict[str, float]) -> str:
    return f"x {_n(bb['x'])}..{_n(bb['x'] + bb['w'])}, y {_n(bb['y'])}..{_n(bb['y'] + bb['h'])}"


def _intersect(a: Dict[str, float], b: Dict[str, float]) -> Dict[str, float]:
    x1 = max(a["x"], b["x"])
    y1 = max(a["y"], b["y"])
    x2 = min(a["x"] + a["w"], b["x"] + b["w"])
    y2 = min(a["y"] + a["h"], b["y"] + b["h"])
    return {"x": x1, "y": y1, "w": max(0.0, x2 - x1), "h": max(0.0, y2 - y1)}


def _local_name(tag: Any) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1].rsplit(":", 1)[-1].lower()


def _element_children(el: ET.Element) -> List[ET.Element]:
    return [c for c in list(el) if isinstance(c.tag, str)]


def _plain_text(el: ET.Element) -> str:
    return " ".join("".join(el.itertext()).split())


def _parse_viewbox(root: ET.Element) -> Optional[List[float]]:
    raw = root.attrib.get("viewBox")
    if raw is None:
        return None
    nums = [p for p in re.split(r"[\s,]+", raw.strip()) if p]
    if len(nums) != 4:
        return None
    try:
        vals = [float(n) for n in nums]
    except ValueError:
        return None
    if not all(math.isfinite(v) for v in vals) or vals[2] <= 0 or vals[3] <= 0:
        return None
    return vals


def _find_tutor_root() -> Optional[Path]:
    """Locate the zivo-tutor checkout that holds learning_blocks.py."""
    starts: List[Path] = []
    env = os.environ.get("ZIVO_TUTOR_ROOT")
    if env:
        starts.append(Path(env).expanduser())
    starts.extend([SCRIPT_DIR, Path.cwd()])
    for start in starts:
        try:
            base = start.resolve()
        except OSError:
            continue
        for p in [base] + list(base.parents):
            try:
                if (p / "learning_blocks.py").is_file():
                    return p
            except OSError:
                continue
    return None


def _load_validate_diagram() -> Tuple[Any, Path]:
    """Import the app's real validator (learning_blocks.validate_diagram)."""
    root = _find_tutor_root()
    if root is None:
        raise CheckError(
            "could not locate learning_blocks.py by walking up from the script or cwd; "
            "set ZIVO_TUTOR_ROOT to the zivo-tutor checkout"
        )
    root_s = str(root)
    if root_s not in sys.path:
        sys.path.insert(0, root_s)
    try:
        import learning_blocks  # type: ignore
    except Exception as exc:  # pragma: no cover - environment problem
        raise CheckError(f"could not import learning_blocks from {root}: {exc}") from exc
    fn = getattr(learning_blocks, "validate_diagram", None)
    if not callable(fn):
        raise CheckError(f"learning_blocks.validate_diagram() not found in {root}")
    return fn, root



def check_structure(svg: str) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Root-contract + reference-hygiene checks that go beyond validate_diagram()."""
    issues: List[Dict[str, Any]] = []
    info: Dict[str, Any] = {"viewBox": None, "aspect": None, "landscape": None,
                            "ariaName": None, "canRender": True}
    try:
        root = ET.fromstring(svg)
    except ET.ParseError as exc:
        issues.append(_issue("invalid_svg", "error", f"could not parse SVG XML: {exc}"))
        info["canRender"] = False
        return issues, info

    tag = root.tag if isinstance(root.tag, str) else ""
    if tag.startswith("{"):
        ns = tag[1:].split("}", 1)[0]
        if ns != SVG_NS:
            issues.append(_issue(
                "invalid_svg_namespace", "error",
                f'root <svg> namespace is "{ns}"; the frontend sanitizer accepts only the SVG namespace. '
                f'Add xmlns="{SVG_NS}".'))
            info["canRender"] = False
    else:
        issues.append(_issue(
            "missing_xmlns", "warning",
            f'root <svg> has no xmlns="{SVG_NS}"; the frontend patches it, but add xmlns so the SVG is self-contained.'))

    vb = _parse_viewbox(root)
    if vb is not None:
        info["viewBox"] = vb
        info["aspect"] = round(vb[2] / vb[3], 3)
        info["landscape"] = vb[2] > vb[3]
        if vb[2] <= vb[3]:
            issues.append(_issue(
                "viewbox_not_landscape", "warning",
                f"viewBox {' '.join(_n(x) for x in vb)} is not landscape "
                f"({_n(vb[2])}x{_n(vb[3])}); Zivo's diagram card expects a landscape viewBox such as 0 0 480 300."))

    ids: Dict[str, List[ET.Element]] = {}
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        ident = el.attrib.get("id")
        if ident:
            ids.setdefault(ident, []).append(el)

    role = (root.attrib.get("role") or "").strip()
    if not role:
        issues.append(_issue("root_missing_role", "error",
                             'root <svg> is missing role="img"; add role="img" next to viewBox.'))
    elif role.lower() != "img":
        issues.append(_issue("root_bad_role", "error",
                             f'root <svg> has role="{role}"; set role="img".'))

    aria_label = (root.attrib.get("aria-label") or "").strip()
    aria_labelledby = (root.attrib.get("aria-labelledby") or "").strip()
    if aria_label:
        info["ariaName"] = "aria-label"
    elif aria_labelledby:
        refs = aria_labelledby.split()
        missing = [r for r in refs if r not in ids]
        if refs and not missing:
            info["ariaName"] = "aria-labelledby"
        else:
            issues.append(_issue(
                "root_missing_aria_label", "error",
                f"root aria-labelledby points to missing id(s): {', '.join(missing) or aria_labelledby}; "
                "add the target or set aria-label=... on <svg>."))
    else:
        issues.append(_issue(
            "root_missing_aria_label", "error",
            'root <svg> has no accessible name; add aria-label="..." (a short description of the diagram).'))

    kids = _element_children(root)
    tags = [_local_name(k.tag) for k in kids]
    if "title" not in tags:
        issues.append(_issue(
            "root_missing_title", "error",
            "root <svg> needs a direct <title> as its first child element (before <defs>/<rect>/<text>)."))
    else:
        ti = tags.index("title")
        if ti != 0:
            issues.append(_issue(
                "root_title_order", "error",
                f"<title> is at element-child position {ti + 1}; move it to position 1 (first element child)."))
        if not _plain_text(kids[ti]):
            issues.append(_issue("root_missing_title", "error",
                                 "root <title> is empty; give the diagram a short title."))
    if "desc" not in tags:
        issues.append(_issue(
            "root_missing_desc", "error",
            "root <svg> needs a direct <desc> as its second child element, directly after <title>."))
    else:
        di = tags.index("desc")
        if di != 1:
            issues.append(_issue(
                "root_desc_order", "error",
                f"<desc> is at element-child position {di + 1}; move it to position 2, directly after <title>."))
        if not _plain_text(kids[di]):
            issues.append(_issue("root_missing_desc", "error",
                                 "root <desc> is empty; add a one-line takeaway."))

    if root.attrib.get("width") is not None or root.attrib.get("height") is not None:
        wa = root.attrib.get("width", "(unset)")
        ha = root.attrib.get("height", "(unset)")
        issues.append(_issue(
            "root_fixed_size", "warning",
            f'root <svg> has width/height attributes (width="{wa}", height="{ha}"); the frontend strips them. '
            "Remove them and rely on the viewBox."))

    for ident, els in ids.items():
        if len(els) > 1:
            where = ", ".join("<" + _local_name(e.tag) + ">" for e in els[:4])
            issues.append(_issue(
                "duplicate_id", "warning",
                f'duplicate id "{ident}" on {where}; url(#...) and href="#..." references may hit the wrong element.',
                id=ident))

    missing_refs: Dict[str, List[str]] = {}
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        for attr, val in el.attrib.items():
            alocal = _local_name(attr)
            for mm in re.finditer(r"url\s*\(\s*['\"]?#([^)'\"\s]+)", str(val), re.I):
                ref = mm.group(1).strip()
                if ref and ref not in ids:
                    missing_refs.setdefault(ref, []).append(f"{alocal} on <{_local_name(el.tag)}>")
            if alocal == "href":
                u = str(val).strip()
                if u.startswith("#") and len(u) > 1:
                    ref = u[1:].strip()
                    if ref and ref not in ids:
                        missing_refs.setdefault(ref, []).append(f"{alocal} on <{_local_name(el.tag)}>")
    for ref, places in missing_refs.items():
        issues.append(_issue(
            "unresolved_reference", "warning",
            f'reference "#{ref}" is used by {places[0]} but no element has id="{ref}"; add the def or fix the reference.',
            reference=ref))

    for el in root.iter():
        if _local_name(el.tag) != "use":
            continue
        href = ""
        for attr, val in el.attrib.items():
            if _local_name(attr) == "href":
                href = str(val).strip()
                break
        if not href.startswith("#") or len(href) < 2:
            continue
        target = ids.get(href[1:].strip(), [None])[0]
        if target is not None and any(
            _local_name(d.tag) == "text" for d in target.iter() if isinstance(d.tag, str)
        ):
            issues.append(_issue(
                "use_text_unmeasured", "warning",
                f'<use href="{href}"> instantiates <text> content; the geometry checker cannot measure text inside '
                "<use> shadows. Inline that <text> instead.", href=href))
            break

    for el in root.iter():
        if _local_name(el.tag) == "text" and not _plain_text(el):
            issues.append(_issue("empty_text", "warning",
                                 "a <text> element has no text content; remove it or add a label."))

    return issues, info



_PAGE_TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Zivo diagram check</title>
<style>
  html, body { margin: 0; padding: 0; background: #ffffff; }
  #stage { width: 1000px; padding: 20px; box-sizing: border-box; background: #ffffff; }
  #stage > svg { display: block !important; width: 960px !important; height: auto !important; max-width: none !important; margin: 0 auto; }
  #__diagram_result__ { display: none !important; }
</style>
</head>
<body>
<div id="stage"></div>
<pre id="__diagram_result__"></pre>
<script>
(function () {
  'use strict';
  var resultEl = document.getElementById('__diagram_result__');
  var out = { ok: false, error: null, data: null };
  var SVG_NS = 'http://www.w3.org/2000/svg';

  function encode64(text) {
    var bytes = new TextEncoder().encode(text);
    var bin = '';
    for (var i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
    return btoa(bin);
  }
  function normText(s) { return (s || '').replace(/\s+/g, ' ').trim(); }
  function r3(v) { return Math.round(v * 1000) / 1000; }
  function finish() {
    try { resultEl.textContent = encode64(JSON.stringify(out)); } catch (e) { resultEl.textContent = ''; }
  }
  function interArea(a, b) {
    var x1 = Math.max(a.x, b.x), y1 = Math.max(a.y, b.y);
    var x2 = Math.min(a.x + a.w, b.x + b.w), y2 = Math.min(a.y + a.h, b.y + b.h);
    return Math.max(0, x2 - x1) * Math.max(0, y2 - y1);
  }

  try {
    var raw = atob('__SVG_B64__');
    var bytes = new Uint8Array(raw.length);
    for (var bi = 0; bi < raw.length; bi++) bytes[bi] = raw.charCodeAt(bi);
    var svgText = new TextDecoder('utf-8').decode(bytes);

    var doc = new DOMParser().parseFromString(svgText, 'image/svg+xml');
    var needPatch = !doc || !doc.documentElement || doc.getElementsByTagName('parsererror').length > 0 || doc.documentElement.namespaceURI !== SVG_NS;
    if (needPatch) {
      var patchedText = svgText.replace(/<svg\b/i, '<svg xmlns="' + SVG_NS + '"');
      doc = new DOMParser().parseFromString(patchedText, 'image/svg+xml');
    }
    if (!doc || !doc.documentElement || doc.getElementsByTagName('parsererror').length > 0) throw new Error('Chrome could not parse the SVG as XML');
    if (doc.documentElement.namespaceURI !== SVG_NS) throw new Error('SVG root is not in the SVG namespace');
    var root = document.importNode(doc.documentElement, true);
    var stage = document.getElementById('stage');
    stage.appendChild(root);
    if (!root.getScreenCTM) throw new Error('document has no SVG rendering context');

    var vb = root.viewBox && root.viewBox.baseVal;
    if (!vb || !isFinite(vb.width) || !isFinite(vb.height) || vb.width <= 0 || vb.height <= 0) throw new Error('root has no usable viewBox');
    var rootRect = root.getBoundingClientRect();
    var ctm = root.getScreenCTM();
    if (!ctm) throw new Error('getScreenCTM() returned null');
    var det = ctm.a * ctm.d - ctm.b * ctm.c;
    var rootScale = Math.sqrt(Math.abs(det));
    if (!rootScale || !isFinite(rootScale)) throw new Error('root SVG has zero screen scale');
    var inv = ctm.inverse();

    function toVB(r) {
      var p1 = new DOMPoint(r.left, r.top).matrixTransform(inv);
      var p2 = new DOMPoint(r.right, r.bottom).matrixTransform(inv);
      return { x: r3(Math.min(p1.x, p2.x)), y: r3(Math.min(p1.y, p2.y)), w: r3(Math.abs(p2.x - p1.x)), h: r3(Math.abs(p2.y - p1.y)) };
    }

    var NONRENDER = { defs: 1, clippath: 1, mask: 1, pattern: 1, marker: 1, symbol: 1, lineargradient: 1, radialgradient: 1, filter: 1, title: 1, desc: 1, metadata: 1, style: 1, script: 1 };
    function inNonRendered(el) {
      for (var n = el; n && n !== root; n = n.parentElement) {
        if (NONRENDER[(n.localName || '').toLowerCase()]) return true;
      }
      return false;
    }
    function isRendered(el) {
      if (inNonRendered(el)) return false;
      var cs = getComputedStyle(el);
      if (cs.display === 'none' || cs.visibility === 'hidden' || cs.visibility === 'collapse') return false;
      if (parseFloat(cs.opacity) === 0) return false;
      return el.getClientRects().length > 0;
    }
    function effectiveFont(el) {
      var c = el.getScreenCTM();
      if (!c) return null;
      var s = Math.sqrt(Math.abs(c.a * c.d - c.b * c.c));
      var fs = parseFloat(getComputedStyle(el).fontSize);
      if (!isFinite(fs) || !isFinite(s) || !s) return null;
      return fs * s / rootScale;
    }

    var allText = root.querySelectorAll('text');
    var textEls = [];
    for (var ti = 0; ti < allText.length; ti++) {
      if (isRendered(allText[ti]) && normText(allText[ti].textContent)) textEls.push(allText[ti]);
    }

    var texts = [];
    for (var i = 0; i < textEls.length; i++) {
      var t = textEls[i];
      var bbox = toVB(t.getBoundingClientRect());
      var lines = [];
      try {
        var range = document.createRange();
        range.selectNodeContents(t);
        var rawRects = range.getClientRects();
        var seen = {};
        for (var k = 0; k < rawRects.length; k++) {
          var rr = rawRects[k];
          if (!(rr.width > 0.01 && rr.height > 0.01)) continue;
          var q = toVB(rr);
          var key = [Math.round(q.x * 10), Math.round(q.y * 10), Math.round(q.w * 10), Math.round(q.h * 10)].join('|');
          if (seen[key]) continue;
          seen[key] = 1;
          lines.push(q);
        }
        lines = lines.filter(function (q) { return interArea(q, bbox) > 0.05; });
      } catch (err) { lines = []; }
      if (!lines.length) lines = [{ x: bbox.x, y: bbox.y, w: bbox.w, h: bbox.h }];

      var fsEntries = [];
      var nodes = [t].concat(Array.prototype.slice.call(t.querySelectorAll('*')));
      for (var ni = 0; ni < nodes.length; ni++) {
        var e = nodes[ni];
        if (!normText(e.textContent)) continue;
        var ecs = getComputedStyle(e);
        if (ecs.display === 'none' || ecs.visibility === 'hidden') continue;
        var eff = effectiveFont(e);
        if (eff !== null && isFinite(eff)) fsEntries.push(r3(eff));
      }
      var minFs = fsEntries.length ? Math.min.apply(null, fsEntries) : null;

      var attrs = {};
      var attrNames = ['x', 'y', 'font-size', 'font-weight', 'text-anchor', 'transform', 'id', 'class'];
      for (var ai = 0; ai < attrNames.length; ai++) {
        if (t.hasAttribute(attrNames[ai])) attrs[attrNames[ai]] = String(t.getAttribute(attrNames[ai])).slice(0, 140);
      }
      texts.push({
        index: i, id: t.id || null, text: normText(t.textContent).slice(0, 200),
        bbox: bbox, lines: lines, fontSizeUnits: minFs, fontSizesUnits: fsEntries, attrs: attrs
      });
    }

    var SHAPES = { rect: 1, circle: 1, ellipse: 1, line: 1, polyline: 1, polygon: 1, path: 1, use: 1, image: 1 };
    var shapes = [];
    var rects = [];
    var allEls = root.querySelectorAll('*');
    for (var si = 0; si < allEls.length; si++) {
      var el = allEls[si];
      var ln = (el.localName || '').toLowerCase();
      if (!SHAPES[ln] || !isRendered(el)) continue;
      var bb = toVB(el.getBoundingClientRect());
      shapes.push({ index: shapes.length, tag: ln, id: el.id || null, bbox: bb });
      if (ln === 'rect') rects.push({ index: rects.length, id: el.id || null, bbox: bb, shapeIndex: shapes.length - 1 });
    }

    // Connector strokes (line, polyline, path) sampled in viewBox units so text
    // crossed by an arrow or leader can be flagged even when no rect is involved.
    var STROKED = { line: 1, polyline: 1, path: 1 };
    var strokes = [];
    function strokeUsable(el) {
      var cs = getComputedStyle(el);
      if (!cs) return false;
      if (!cs.stroke || cs.stroke === 'none' || cs.stroke === 'transparent') return false;
      if (!(parseFloat(cs.strokeWidth) > 0)) return false;
      var so = parseFloat(cs.strokeOpacity);
      if (isFinite(so) && so < 0.12) return false;
      return true;
    }
    function pointToVB(x, y, el) {
      try {
        var m = el.getScreenCTM();
        if (!m) return null;
        var q = new DOMPoint(x, y).matrixTransform(m).matrixTransform(inv);
        return { x: r3(q.x), y: r3(q.y) };
      } catch (e) { return null; }
    }
    function sampleCurve(el) {
      var len = 0;
      try { len = el.getTotalLength(); } catch (e) { len = 0; }
      if (!(len > 0.01)) return [];
      var n = Math.max(2, Math.min(200, Math.ceil(len / 4)));
      var out = [], prev = null;
      for (var k = 0; k <= n; k++) {
        var p = null;
        try { p = el.getPointAtLength(len * k / n); } catch (e) { p = null; }
        if (!p) continue;
        var q = pointToVB(p.x, p.y, el);
        if (!q) continue;
        if (prev) out.push([prev, q]);
        prev = q;
      }
      return out;
    }
    for (var sti = 0; sti < allEls.length; sti++) {
      var stEl = allEls[sti];
      var stLn = (stEl.localName || '').toLowerCase();
      if (!STROKED[stLn] || !isRendered(stEl) || !strokeUsable(stEl)) continue;
      var segs = [];
      if (stLn === 'line') {
        var x1 = parseFloat(stEl.getAttribute('x1') || '0'), y1 = parseFloat(stEl.getAttribute('y1') || '0');
        var x2 = parseFloat(stEl.getAttribute('x2') || '0'), y2 = parseFloat(stEl.getAttribute('y2') || '0');
        var pa = pointToVB(x1, y1, stEl), pb = pointToVB(x2, y2, stEl);
        if (pa && pb) segs.push([pa, pb]);
      } else {
        segs = sampleCurve(stEl);
      }
      if (segs.length) strokes.push({ tag: stLn, id: stEl.id || null, segments: segs });
    }

    out.data = {
      viewBox: { x: vb.x, y: vb.y, w: vb.width, h: vb.height },
      rootRect: { x: r3(rootRect.x), y: r3(rootRect.y), w: r3(rootRect.width), h: r3(rootRect.height) },
      rootScale: r3(rootScale),
      texts: texts, shapes: shapes, rects: rects, strokes: strokes,
      counts: { elements: allEls.length + 1, textEls: allText.length, textRendered: texts.length, shapes: shapes.length, rects: rects.length, strokes: strokes.length }
    };
    out.ok = true;
  } catch (err) {
    out.error = String((err && err.stack) || err);
  }
  finish();
})();
</script>
</body>
</html>
"""



def _tail(text: str, limit: int = 400) -> str:
    s = " ".join((text or "").split())
    return s[-limit:]


def _chrome_prefix(chrome: str, profile_dir: str) -> List[str]:
    args = [
        chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars",
        "--no-first-run", "--no-default-browser-check", "--disable-extensions",
        "--disable-background-networking", "--disable-sync", "--disable-default-apps",
        "--mute-audio", "--force-device-scale-factor=1", f"--user-data-dir={profile_dir}",
    ]
    if sys.platform.startswith("linux"):
        # Containers/root and small /dev/shm need these Chromium flags.
        args[1:1] = ["--no-sandbox", "--disable-dev-shm-usage"]
    return args


def _run_chrome_command(cmd: Sequence[str], timeout_s: float) -> Tuple[int, str, str]:
    if timeout_s <= 0.05:
        raise ChromeError("Chrome time budget exhausted (the --timeout budget is shared by measure + screenshot)")
    try:
        proc = subprocess.Popen(
            list(cmd), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", start_new_session=True,
        )
    except OSError as exc:
        raise ChromeError(f"could not start Chrome: {exc}") from exc
    try:
        stdout, stderr = proc.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except OSError:
            try:
                proc.kill()
            except OSError:
                pass
        try:
            stdout, stderr = proc.communicate(timeout=3)
        except subprocess.TimeoutExpired:
            stdout, stderr = "", ""
        raise ChromeError(f"headless Chrome timed out after {_n(timeout_s, 1)}s (process killed).")
    return proc.returncode, stdout, stderr


def _resolve_chrome(cli_value: Optional[str]) -> str:
    cand = cli_value or os.environ.get("ZIVO_CHROME") or os.environ.get("CHROME_PATH") or DEFAULT_CHROME
    p = Path(cand).expanduser()
    if p.is_file():
        return str(p)
    found = shutil.which(cand)
    if found:
        return found
    raise ChromeError(f"Chrome not found at {cand!r}. Pass --chrome PATH or set ZIVO_CHROME.")


def _extract_measurement(dump: str) -> Tuple[Optional[dict], Optional[str]]:
    m = re.search(r'<pre[^>]*id="__diagram_result__"[^>]*>([^<]*)</pre>', dump)
    if m is None:
        m = re.search(r'<pre[^>]*id=__diagram_result__[^>]*>([^<]*)</pre>', dump)
    if m is None:
        return None, "measurement page returned no result element (page JS did not run)"
    payload = m.group(1).strip()
    if not payload:
        return None, "measurement script produced an empty result"
    try:
        if len(payload) % 4:
            payload += "=" * (4 - len(payload) % 4)
        parsed = json.loads(base64.b64decode(payload).decode("utf-8"))
    except Exception as exc:
        return None, f"could not decode the measurement result: {exc}"
    if not isinstance(parsed, dict):
        return None, "measurement result is not an object"
    if not parsed.get("ok"):
        return None, "measurement script failed: " + str(parsed.get("error") or "unknown error")[:500]
    data = parsed.get("data")
    if not isinstance(data, dict):
        return None, "measurement result has no data"
    return data, None


def _png_dimensions(path: Path) -> Optional[Tuple[int, int]]:
    try:
        with open(path, "rb") as fh:
            head = fh.read(24)
    except OSError:
        return None
    if len(head) < 24 or head[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    w, h = struct.unpack(">II", head[16:24])
    return int(w), int(h)


def _page_height(vb: Sequence[float]) -> int:
    return max(120, int(math.ceil(2 * PAGE_PAD + SVG_DISPLAY_WIDTH * float(vb[3]) / float(vb[2]))))


def _build_page_html(safe_svg: str) -> str:
    b64 = base64.b64encode(safe_svg.encode("utf-8")).decode("ascii")
    return _PAGE_TEMPLATE.replace("__SVG_B64__", b64)


def _screenshot_svg(chrome: str, html_path: Path, png_arg: str, win_h: int, td: str,
                    timeout_s: float) -> Dict[str, Any]:
    out_png = Path(png_arg).expanduser().resolve()
    try:
        out_png.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ChromeError(f"cannot create PNG folder: {exc}") from exc
    profile = str(Path(td) / "profile-shot")
    cmd = _chrome_prefix(chrome, profile) + [
        f"--window-size={PAGE_WIDTH},{win_h}", f"--screenshot={out_png}", html_path.as_uri()
    ]
    rc, _out, err = _run_chrome_command(cmd, timeout_s)
    if rc != 0:
        raise ChromeError(f"Chrome --screenshot exited {rc}: {_tail(err)}")
    if not out_png.is_file():
        raise ChromeError(f"Chrome did not write the PNG to {out_png}: {_tail(err)}")
    size = _png_dimensions(out_png)
    if size is None:
        raise ChromeError(f"the screenshot at {out_png} is not a readable PNG")
    w, h = size
    return {"path": str(out_png), "width": w, "height": h, "bytes": out_png.stat().st_size}


def _segment_hits_rect(p: Sequence[float], q: Sequence[float], box: Dict[str, float]) -> bool:
    """Liang-Barsky segment/rect intersection for connector-vs-label detection."""
    x0, y0 = float(p[0]), float(p[1])
    x1, y1 = float(q[0]), float(q[1])
    dx, dy = x1 - x0, y1 - y0
    t0, t1 = 0.0, 1.0
    for pv, qv in ((-dx, x0 - box["x"]), (dx, box["x"] + box["w"] - x0),
                   (-dy, y0 - box["y"]), (dy, box["y"] + box["h"] - y0)):
        if abs(pv) < 1e-9:
            if qv < 0:
                return False
            continue
        t = qv / pv
        if pv < 0:
            if t > t1:
                return False
            if t > t0:
                t0 = t
        else:
            if t < t0:
                return False
            if t < t1:
                t1 = t
    return t0 <= t1


def analyze_geometry(data: Dict[str, Any], viewbox: Sequence[float], min_font_units: float,
                     margin: float) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Turn Chrome measurements (viewBox units) into actionable issues + metrics."""
    texts = data.get("texts") or []
    shapes = data.get("shapes") or []
    rects = data.get("rects") or []
    strokes = data.get("strokes") or []
    vx, vy, vw, vh = [float(v) for v in viewbox]
    issues: List[Dict[str, Any]] = []
    too_small = outside = overlaps = crossings = shapes_out = line_crossings = 0

    # 1. Type size (effective, transform-aware) against the viewBox-scaled floor.
    for i, t in enumerate(texts):
        fs = t.get("fontSizeUnits")
        if fs is None:
            continue
        try:
            fs = float(fs)
        except (TypeError, ValueError):
            continue
        if fs < min_font_units - 0.005:
            too_small += 1
            css = fs * CARD_WIDTH / vw
            msg = (f"text #{i + 1} {_quoted(t.get('text'))} is too small: effective font-size {_n(fs)}u "
                   f"< {_n(min_font_units)}u minimum for a {_n(vw)}-wide viewBox "
                   f"(={_n(css)} CSS px at 300px card width). Raise font-size to at least {_n(min_font_units)}u.")
            issues.append(_issue(
                "text_too_small", "error", msg, textIndex=i, text=t.get("text"), id=t.get("id"),
                bbox=t.get("bbox"), fontSizeUnits=round(fs, 2), minFontUnits=round(min_font_units, 2),
                fontSizeCssAt300=round(css, 2)))

    # 2. Text bbox inside the viewBox edge margin.
    for i, t in enumerate(texts):
        bb = t["bbox"]
        margins = {
            "left": bb["x"] - vx,
            "top": bb["y"] - vy,
            "right": vx + vw - (bb["x"] + bb["w"]),
            "bottom": vy + vh - (bb["y"] + bb["h"]),
        }
        bad = [(side, margins[side]) for side in ("left", "top", "right", "bottom")
               if margins[side] < margin - 0.005]
        if not bad:
            continue
        outside += 1
        bits = []
        for side, val in bad:
            if val < 0:
                bits.append(f"{side} edge is {_n(-val)}u outside the viewBox")
            else:
                bits.append(f"{side} edge is {_n(val)}u from the edge (min {_n(margin)}u)")
        msg = f"text #{i + 1} {_quoted(t.get('text'))} is outside the safe text margin: " + "; ".join(bits) + "."
        hbad = {s for s, _v in bad if s in ("left", "right")}
        vbad = {s for s, _v in bad if s in ("top", "bottom")}
        if "left" in hbad and "right" in hbad:
            msg += f" Shorten or wrap it: the bbox is wider than the usable {_n(vw - 2 * margin)}u."
        elif "left" in hbad:
            msg += f" Move it right by {_n(margin - margins['left'])}u."
        elif "right" in hbad:
            msg += f" Move it left by {_n(margin - margins['right'])}u."
        if "top" in vbad and "bottom" in vbad:
            msg += f" Reduce the font or line count: the bbox is taller than the usable {_n(vh - 2 * margin)}u."
        elif "top" in vbad:
            msg += f" Move it down by {_n(margin - margins['top'])}u."
        elif "bottom" in vbad:
            msg += f" Move it up by {_n(margin - margins['bottom'])}u."
        issues.append(_issue(
            "text_outside_margin", "error", msg, textIndex=i, text=t.get("text"), id=t.get("id"), bbox=bb,
            sides={k: round(v, 2) for k, v in margins.items()}, marginUnits=round(margin, 2)))

    # 3. Text/text overlap (line-level rects when Chrome gives them, bbox otherwise).
    for i in range(len(texts)):
        a = texts[i]
        ab = a["bbox"]
        alines = a.get("lines") or [ab]
        for j in range(i + 1, len(texts)):
            b = texts[j]
            bb = b["bbox"]
            pre = _intersect(ab, bb)
            if pre["w"] <= 0.01 or pre["h"] <= 0.01:
                continue
            best = None
            for la in alines:
                for lb in (b.get("lines") or [bb]):
                    q = _intersect(la, lb)
                    area = q["w"] * q["h"]
                    if q["w"] > OVERLAP_MIN_DIM and q["h"] > OVERLAP_MIN_DIM and area > OVERLAP_MIN_AREA:
                        if best is None or area > best["w"] * best["h"]:
                            best = q
            if best is None:
                continue
            overlaps += 1
            area = best["w"] * best["h"]
            msg = (f"text #{i + 1} {_quoted(a.get('text'))} and text #{j + 1} {_quoted(b.get('text'))} "
                   f"overlap {_n(best['w'])}x{_n(best['h'])}u (area {_n(area)} sq u) at {_bbox_text(best)}. "
                   "Move or shorten one so their glyph boxes do not intersect.")
            issues.append(_issue(
                "text_text_overlap", "error", msg, textIndices=[i, j],
                texts=[a.get("text"), b.get("text")], bboxA=ab, bboxB=bb, overlap=best,
                overlapArea=round(area, 2)))

    # 4. Text straddling a <rect> edge (fully-inside labels are fine).
    for i, t in enumerate(texts):
        tb = t["bbox"]
        for ri, r in enumerate(rects):
            rb = r["bbox"]
            if rb["w"] <= 0.01 or rb["h"] <= 0.01:
                continue
            inter = _intersect(tb, rb)
            if inter["w"] <= 0.01 or inter["h"] <= 0.01:
                continue
            inside = (tb["x"] >= rb["x"] - INSIDE_TOL and tb["y"] >= rb["y"] - INSIDE_TOL
                      and tb["x"] + tb["w"] <= rb["x"] + rb["w"] + INSIDE_TOL
                      and tb["y"] + tb["h"] <= rb["y"] + rb["h"] + INSIDE_TOL)
            if inside:
                continue
            if inter["w"] * inter["h"] < 1.0:
                continue
            over: Dict[str, float] = {}
            if tb["x"] < rb["x"] - INSIDE_TOL:
                over["left"] = rb["x"] - tb["x"]
            if tb["x"] + tb["w"] > rb["x"] + rb["w"] + INSIDE_TOL:
                over["right"] = tb["x"] + tb["w"] - rb["x"] - rb["w"]
            if tb["y"] < rb["y"] - INSIDE_TOL:
                over["top"] = rb["y"] - tb["y"]
            if tb["y"] + tb["h"] > rb["y"] + rb["h"] + INSIDE_TOL:
                over["bottom"] = tb["y"] + tb["h"] - rb["y"] - rb["h"]
            if not over:
                continue
            crossings += 1
            over_txt = ", ".join(f"{side} by {_n(v)}u" for side, v in over.items())
            rname = f"rect #{ri + 1}"
            if r.get("id"):
                rname += f" (id={r['id']})"
            msg = (f"text #{i + 1} {_quoted(t.get('text'))} straddles the edge of {rname} ({_bbox_text(rb)}): "
                   f"its bbox ({_bbox_text(tb)}) overlaps the rect by {_n(inter['w'])}x{_n(inter['h'])}u "
                   f"but extends {over_txt}. Move the text fully inside, widen the rect, or shorten the label.")
            issues.append(_issue(
                "text_crosses_rect_edge", "error", msg, textIndex=i, rectIndex=ri,
                rectId=r.get("id"), text=t.get("text"), bbox=tb, rectBbox=rb, overlap=inter,
                overhang={k: round(v, 2) for k, v in over.items()}))

    # 4b. Text crossed by a connector line, arrow, curve or callout leader.
    flat_segments = []
    for st in strokes:
        for seg in (st.get("segments") or []):
            if len(seg) >= 2:
                flat_segments.append((st.get("tag") or "line", st.get("id"), seg[0], seg[1]))
    if flat_segments:
        for i, t in enumerate(texts):
            tlines = t.get("lines") or [t["bbox"]]
            hit = None
            for tag, sid, a, b in flat_segments:
                for lb in tlines:
                    pad = 1.5
                    if lb["w"] <= 2 * pad or lb["h"] <= 2 * pad:
                        continue
                    shrunk = {"x": lb["x"] + pad, "y": lb["y"] + pad,
                              "w": lb["w"] - 2 * pad, "h": lb["h"] - 2 * pad}
                    if _segment_hits_rect((a["x"], a["y"]), (b["x"], b["y"]), shrunk):
                        hit = (tag, sid, a, b)
                        break
                if hit:
                    break
            if not hit:
                continue
            line_crossings += 1
            tag, sid, a, b = hit
            sname = "<" + tag + ">" + (f" (id={sid})" if sid else "")
            msg = (f"text #{i + 1} {_quoted(t.get('text'))} is crossed by a connector or stroke {sname} "
                   f"near ({_n(a['x'])}, {_n(a['y'])}) to ({_n(b['x'])}, {_n(b['y'])}). "
                   "Move the label or reroute the line so it never passes through glyphs.")
            issues.append(_issue(
                "text_line_overlap", "error", msg, textIndex=i, text=t.get("text"),
                strokeTag=tag, strokeId=sid, segmentA=a, segmentB=b))

    # 5. Shapes (including <use>) beyond the viewBox.
    for i, s in enumerate(shapes):
        bb = s["bbox"]
        over = {}
        if bb["x"] < vx - SHAPE_TOL:
            over["left"] = vx - bb["x"]
        if bb["y"] < vy - SHAPE_TOL:
            over["top"] = vy - bb["y"]
        if bb["x"] + bb["w"] > vx + vw + SHAPE_TOL:
            over["right"] = bb["x"] + bb["w"] - (vx + vw)
        if bb["y"] + bb["h"] > vy + vh + SHAPE_TOL:
            over["bottom"] = bb["y"] + bb["h"] - (vy + vh)
        if not over:
            continue
        shapes_out += 1
        ot = ", ".join(f"{side} by {_n(v)}u" for side, v in over.items())
        sid = f" (id={s['id']})" if s.get("id") else ""
        msg = (f"shape <{s['tag']}> #{i + 1}{sid} (bbox {_bbox_text(bb)}) extends outside the viewBox "
               f"({_n(vx)} {_n(vy)} {_n(vw)} {_n(vh)}): {ot}. Move or shrink it so its bbox stays inside.")
        issues.append(_issue(
            "shape_outside_viewbox", "error", msg, shapeIndex=i, tag=s["tag"], id=s.get("id"),
            bbox=bb, overhang={k: round(v, 2) for k, v in over.items()}))

    if not texts:
        issues.append(_issue(
            "no_rendered_text", "warning",
            "no rendered <text> elements found; a tutorial diagram usually needs labels "
            "(<title>/<desc> are not drawn)."))

    sizes = [float(t["fontSizeUnits"]) for t in texts if t.get("fontSizeUnits") is not None]
    min_fs = round(min(sizes), 2) if sizes else None
    max_fs = round(max(sizes), 2) if sizes else None
    margins_min: Optional[Dict[str, float]] = None
    if texts:
        margins_min = {
            "left": min(t["bbox"]["x"] - vx for t in texts),
            "top": min(t["bbox"]["y"] - vy for t in texts),
            "right": min(vx + vw - (t["bbox"]["x"] + t["bbox"]["w"]) for t in texts),
            "bottom": min(vy + vh - (t["bbox"]["y"] + t["bbox"]["h"]) for t in texts),
        }
    metrics: Dict[str, Any] = {
        "elements": data.get("counts", {}).get("elements"),
        "textCount": len(texts), "shapeCount": len(shapes), "rectCount": len(rects),
        "textsTooSmall": too_small, "textsOutsideMargin": outside,
        "textOverlapPairs": overlaps, "textRectCrossings": crossings, "textLineCrossings": line_crossings,
        "shapesOutsideViewBox": shapes_out,
        "minFontUnits": min_fs, "maxFontUnits": max_fs,
        "minFontCssAt300": round(min_fs * CARD_WIDTH / vw, 2) if min_fs is not None else None,
        "minFontAllowedUnits": round(min_font_units, 2),
        "minFontAllowedCssAt300": round(min_font_units * CARD_WIDTH / vw, 2),
        "minTextMargins": {k: round(v, 2) for k, v in margins_min.items()} if margins_min else None,
        "minTextMarginUnits": round(min(margins_min.values()), 2) if margins_min else None,
        "minTextMarginAllowedUnits": round(margin, 2),
        "fontSizesUnits": sorted({round(x, 1) for x in sizes}),
    }
    return issues, metrics



def format_human(report: Dict[str, Any]) -> str:
    status = report.get("status", "error")
    if status == "error":
        return f"ERROR  {report.get('file', '?')}\n  {report.get('error', 'unknown error')}"
    out: List[str] = []
    out.append(("PASS  " if status == "pass" else "FAIL  ") + str(report.get("file", "?")))
    vb = report.get("viewBox")
    m = report.get("metrics") or {}
    if vb:
        out.append(
            f"  viewBox {' '.join(_n(x) for x in vb)}  |  aspect {_n(report.get('aspect'), 3)}:1  |  "
            f"{m.get('textCount', 0)} text, {m.get('shapeCount', 0)} shapes ({m.get('rectCount', 0)} rect)"
        )
    if vb and m.get("textCount"):
        out.append(
            f"  text size: {_n(m.get('minFontUnits'))}-{_n(m.get('maxFontUnits'))}u  "
            f"(min allowed {_n(m.get('minFontAllowedUnits'))}u; smallest = {_n(m.get('minFontCssAt300'))} CSS px at a 300px card)"
        )
        mm = m.get("minTextMargins") or {}
        out.append(
            f"  text margins: L {_n(mm.get('left'))} / T {_n(mm.get('top'))} / R {_n(mm.get('right'))} / B {_n(mm.get('bottom'))}u  "
            f"(min allowed {_n(m.get('minTextMarginAllowedUnits'))}u)"
        )
    elif vb:
        out.append("  text size: no rendered <text> elements found")
    if m:
        out.append(
            f"  geometry: {m.get('textOverlapPairs', 0)} text/text overlaps · {m.get('textRectCrossings', 0)} text/rect edge crossings · "
            f"{m.get('textLineCrossings', 0)} text/line crossings · {m.get('shapesOutsideViewBox', 0)} shapes outside viewBox"
        )
    png = report.get("png")
    if png:
        out.append(f"  preview PNG: {png.get('path')} ({png.get('width')}x{png.get('height')}, {png.get('bytes')} bytes)")
    issues = report.get("issues") or []
    errs = [i for i in issues if i.get("severity") == "error"]
    warns = [i for i in issues if i.get("severity") == "warning"]
    if errs:
        out.append("")
        out.append(f"ERRORS ({len(errs)})")
        for it in errs:
            out.append(f"  [{it.get('code')}] {it.get('message')}")
    if warns:
        out.append("")
        out.append(f"WARNINGS ({len(warns)})")
        for it in warns:
            out.append(f"  [{it.get('code')}] {it.get('message')}")
    if status == "pass":
        out.append("")
        out.append("OK - structure and geometry pass." if not warns else "OK - no blocking issues (warnings above).")
    return "\n".join(out)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="check_diagram.py",
        description="Validate a Zivo inline SVG (structure + rendered geometry in headless Chrome).",
        epilog=(
            "examples:\n"
            "  check_diagram.py diagram.svg\n"
            "  check_diagram.py diagram.svg --png preview.png\n"
            "  check_diagram.py diagram.svg --json\n\n"
            "exit codes: 0 pass (warnings allowed), 1 diagram issues, 2 could not check\n"
            "headless Chrome is required (default: macOS Google Chrome; override with --chrome or ZIVO_CHROME)."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("svg", help="SVG file to check")
    p.add_argument("--png", metavar="OUT.png", default=None,
                   help="also screenshot a 1000px-wide white page (960px SVG + 20px padding) to this PNG")
    p.add_argument("--json", action="store_true", help="print a JSON report on stdout (default: human-readable report)")
    p.add_argument("--min-font", type=float, metavar="UNITS", default=None,
                   help="override the minimum effective font size in viewBox units "
                        "(default: 13.5 * viewBox width / 320, i.e. 20.25u for a 480-wide viewBox)")
    p.add_argument("--margin", type=float, metavar="UNITS", default=DEFAULT_MARGIN,
                   help="minimum text distance from every viewBox edge, in viewBox units (default: 8)")
    p.add_argument("--timeout", type=float, metavar="SECONDS", default=DEFAULT_TIMEOUT,
                   help="total headless-Chrome time budget in seconds (default: 25)")
    p.add_argument("--chrome", metavar="PATH", default=None,
                   help="headless Chrome binary (default: macOS Google Chrome, or ZIVO_CHROME)")
    p.add_argument("--version", action="version", version="check_diagram.py " + VERSION)
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    t0 = time.monotonic()
    path = Path(args.svg).expanduser()
    try:
        resolved = str(path.resolve())
    except OSError:
        resolved = str(path)
    report: Dict[str, Any] = {"tool": "check_diagram", "version": VERSION, "file": resolved}

    def emit(code: int) -> int:
        report["elapsedSeconds"] = round(time.monotonic() - t0, 2)
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            print(format_human(report))
        return code

    if args.timeout <= 0 or args.margin < 0 or (args.min_font is not None and args.min_font <= 0):
        report.update(status="error", ok=False,
                      error="--timeout and --min-font must be > 0; --margin must be >= 0")
        return emit(2)

    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        report.update(status="error", ok=False, error=f"cannot read SVG file: {exc}")
        return emit(2)

    try:
        validate_diagram, _tutor_root = _load_validate_diagram()
    except Exception as exc:
        report.update(status="error", ok=False, error=f"cannot load learning_blocks.validate_diagram: {exc}")
        return emit(2)

    report["validator"] = "learning_blocks.validate_diagram"
    try:
        safe_svg, verr = validate_diagram(text)
    except Exception as exc:
        safe_svg, verr = None, f"validator raised {type(exc).__name__}: {exc}"
    if not safe_svg or verr:
        issues = [_issue(
            "invalid_svg", "error",
            f"learning_blocks.validate_diagram rejected the SVG: {verr or 'unknown error'}")]
        report.update(status="fail", ok=False, issues=issues, errors=1, warnings=0)
        return emit(1)

    structure_issues, sinfo = check_structure(safe_svg)
    vb = sinfo.get("viewBox")
    if not vb:
        issues = structure_issues + [_issue(
            "invalid_viewbox", "error", "could not read a numeric, positive viewBox from the root <svg>.")]
        errs = sum(1 for i in issues if i.get("severity") == "error")
        report.update(status="fail", ok=False, issues=issues, errors=errs, warnings=len(issues) - errs)
        return emit(1)

    if args.min_font is not None:
        min_font_units = float(args.min_font)
        font_rule = "override (--min-font)"
    else:
        min_font_units = DEFAULT_MIN_FONT_REF * float(vb[2]) / DEFAULT_REF_WIDTH
        font_rule = "13.5 * viewBoxWidth / 320"
    margin = float(args.margin)
    report.update({
        "viewBox": [round(float(v), 4) for v in vb],
        "aspect": sinfo.get("aspect"),
        "landscape": sinfo.get("landscape"),
        "thresholds": {
            "minFontUnits": round(min_font_units, 3),
            "fontRule": font_rule,
            "minFontReferenceUnits": DEFAULT_MIN_FONT_REF,
            "referenceViewBoxWidth": DEFAULT_REF_WIDTH,
            "marginUnits": margin,
            "shapeToleranceUnits": SHAPE_TOL,
            "insideToleranceUnits": INSIDE_TOL,
            "cardWidthPx": CARD_WIDTH,
            "timeoutSeconds": args.timeout,
        },
    })

    if not sinfo.get("canRender", True):
        errs = sum(1 for i in structure_issues if i.get("severity") == "error")
        report.update(status="fail", ok=False, issues=structure_issues, errors=errs,
                      warnings=len(structure_issues) - errs)
        return emit(1)

    try:
        chrome = _resolve_chrome(args.chrome)
    except ChromeError as exc:
        report.update(status="error", ok=False, error=str(exc))
        return emit(2)

    td = tempfile.mkdtemp(prefix="zivo-diagram-check-")
    try:
        html_path = Path(td) / "page.html"
        html_path.write_text(_build_page_html(safe_svg), encoding="utf-8")
        win_h = _page_height(vb)
        deadline = t0 + float(args.timeout)

        profile = str(Path(td) / "profile-measure")
        cmd = _chrome_prefix(chrome, profile) + [
            f"--window-size={PAGE_WIDTH},{max(win_h, 800)}", "--dump-dom", html_path.as_uri()
        ]
        rc, out, err = _run_chrome_command(cmd, deadline - time.monotonic())
        if rc != 0:
            raise ChromeError(f"Chrome --dump-dom exited {rc}: {_tail(err)}")
        data, problem = _extract_measurement(out)
        if problem:
            suffix = f" (chrome stderr: {_tail(err, 200)})" if err.strip() else ""
            raise ChromeError(problem + suffix)

        geom_issues, metrics = analyze_geometry(data, vb, min_font_units, margin)
        report["metrics"] = metrics

        if args.png:
            report["png"] = _screenshot_svg(chrome, html_path, args.png, win_h, td,
                                            deadline - time.monotonic())

        issues = structure_issues + geom_issues
        errs = sum(1 for i in issues if i.get("severity") == "error")
        warns = len(issues) - errs
        report.update({
            "status": "fail" if errs else "pass",
            "ok": errs == 0,
            "issues": issues,
            "errors": errs,
            "warnings": warns,
            "elements": {
                "texts": data.get("texts", []),
                "shapes": data.get("shapes", []),
                "rects": data.get("rects", []),
            },
        })
        return emit(1 if errs else 0)
    except ChromeError as exc:
        report.update(status="error", ok=False, error=str(exc))
        return emit(2)
    finally:
        shutil.rmtree(td, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
