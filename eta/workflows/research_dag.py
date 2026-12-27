"""Native ETA IO DAG for deep web research: fetch (fan-out) -> summarize -> save."""
from __future__ import annotations

import hashlib
import re
from typing import Any, Callable, Dict, List, Optional, Sequence

import history_db
import web_research
from eta.context import get_parent_results
from eta.executions import submit_dag
from eta.models import EtaExecution, JobPriority, JobWorkload
from eta.spec import EtaDagEdge, EtaDagNode, EtaDagSpec

NODE_FETCH = "zivo.dag.research.fetch_io"
NODE_SUMMARIZE = "zivo.dag.research.summarize_io"
NODE_SAVE = "zivo.dag.research.save_io"


def _clean_query(query: Any) -> str:
    return re.sub(r"\s+", " ", web_research._fix_dashes(str(query or ""))).strip()[:500]


def _clamp_pages(max_pages: Any) -> int:
    try:
        n = int(max_pages or web_research.DEFAULT_MAX_PAGES)
    except (TypeError, ValueError):
        n = web_research.DEFAULT_MAX_PAGES
    return max(1, min(n, web_research.MAX_PAGES_LIMIT))


def _clamp_chars(total_chars: Any) -> int:
    try:
        n = int(total_chars or web_research.DEFAULT_TOTAL_CHARS)
    except (TypeError, ValueError):
        n = web_research.DEFAULT_TOTAL_CHARS
    return max(4000, min(n, 46000))


def _collect_candidates(
    query: str,
    urls: Optional[Sequence[str]],
    max_pages: int,
    search_fn: Optional[Callable[..., Any]] = None,
) -> tuple[List[Dict[str, Any]], str, List[str]]:
    seen = set()
    candidates: List[Dict[str, Any]] = []
    for raw_url in urls or []:
        cleaned = web_research._clean_result_url(raw_url)
        if not cleaned:
            continue
        key = web_research._dedupe_key(cleaned)
        if not key or key in seen:
            continue
        seen.add(key)
        candidates.append({"url": cleaned, "title": "", "snippet": "", "origin": "direct"})

    engine = "direct"
    search_errors: List[str] = []
    if query:
        fn = search_fn or web_research.search_web
        results, engine, search_errors = fn(query, count=max(web_research.SEARCH_COUNT, 12))
        per_domain: Dict[str, int] = {}
        for item in results or []:
            url = str(item.get("url") or "").strip()
            if not url:
                continue
            key = web_research._dedupe_key(url)
            if not key or key in seen:
                continue
            dom = web_research._site_of(url)
            if dom and per_domain.get(dom, 0) >= 2:
                continue
            if dom:
                per_domain[dom] = per_domain.get(dom, 0) + 1
            seen.add(key)
            candidates.append({
                "url": url,
                "title": str(item.get("title") or ""),
                "snippet": str(item.get("snippet") or ""),
                "origin": str(item.get("source") or engine),
            })

    pool = candidates[: max_pages + web_research.CANDIDATE_EXTRA]
    return pool, engine, list(search_errors or [])


def handle_research_fetch_io(payload: Dict[str, Any]) -> Dict[str, Any]:
    url = str(payload.get("url") or "").strip()
    query = _clean_query(payload.get("query") or "")
    idx = int(payload.get("index") or 0)
    max_chars = max(1000, min(int(payload.get("max_chars") or 180000), 180000))
    res = web_research.fetch_url(url, query=query, max_chars=max_chars)
    out = dict(res)
    out["index"] = idx
    out["candidate_title"] = str(payload.get("title") or "")
    out["snippet"] = str(payload.get("snippet") or "")
    out["origin"] = str(payload.get("origin") or "")
    if out.get("ok") and (not out.get("title") or len(str(out.get("title"))) < 3):
        out["title"] = out["candidate_title"] or out.get("site") or "Source"
    return out


def handle_research_summarize_io(payload: Dict[str, Any]) -> Dict[str, Any]:
    query = _clean_query(payload.get("query") or "")
    engine = str(payload.get("engine") or "direct")
    max_pages = _clamp_pages(payload.get("max_pages"))
    total_chars = _clamp_chars(payload.get("total_chars"))
    search_errors = list(payload.get("search_errors") or [])

    parents = get_parent_results()
    rows: List[Dict[str, Any]] = []
    for info in parents.values():
        res = info.get("result")
        if isinstance(res, dict):
            rows.append(res)
    rows.sort(key=lambda r: int(r.get("index") or 0))

    fetched: List[Dict[str, Any]] = []
    fetch_errors: List[str] = []
    for row in rows:
        if row.get("ok") and row.get("text"):
            fetched.append(row)
            if len(fetched) >= max_pages:
                break
        else:
            fetch_errors.append(f"{row.get('url') or '?'}: {row.get('error') or 'failed'}")

    if not fetched:
        snippet_lines: List[str] = []
        sources: List[Dict[str, Any]] = []
        for cand in rows[:max_pages]:
            title = str(cand.get("candidate_title") or cand.get("title") or "")
            snippet = str(cand.get("snippet") or "")
            url = str(cand.get("url") or "")
            if not (title or snippet):
                continue
            n = len(sources) + 1
            site = web_research._site_of(url)
            sources.append({
                "n": n,
                "title": title or site or "Source",
                "url": url,
                "site": site,
                "published": "",
                "fetched": False,
                "chars": len(snippet),
            })
            snippet_lines.append(
                f"[Source {n}] {title or 'Source'}\nURL: {url}\nSite: {site}\n"
                f"Search snippet: {snippet or '(no snippet)'}"
            )
        if not snippet_lines:
            return {
                "ok": False,
                "query": query,
                "engine": engine,
                "sources": [],
                "context": "",
                "pages_read": 0,
                "snippets_only": False,
                "errors": (search_errors + fetch_errors)[:6],
            }
        header = (
            f'Web research for: "{query}"\n'
            f"Search: {engine} | Today: {web_research.TODAY()} | Pages read: 0 "
            "(pages blocked; only search snippets are available)\n"
            "Use these snippets as leads and be explicit about uncertainty; "
            "do not invent details beyond them.\n"
        )
        context = (header + "\n" + "\n\n".join(snippet_lines))[:total_chars]
        return {
            "ok": True,
            "query": query,
            "engine": engine,
            "sources": sources,
            "context": web_research._fix_dashes(context),
            "pages_read": 0,
            "snippets_only": True,
            "errors": (search_errors + fetch_errors)[:6],
        }

    def _make_header(n_pages: int) -> str:
        plural = "" if n_pages == 1 else "s"
        label = query or "(direct URLs)"
        return (
            f'Web research for: "{label}"\n'
            f"Search: {engine} | Today: {web_research.TODAY()} | Read {n_pages} web page{plural}.\n"
            "Use this evidence first for factual claims; refer to sources by name or [number], "
            "and never invent facts or URLs that are not supported above.\n"
        )

    header = _make_header(len(fetched))
    fixed = len(header) + 20
    per_page = min(web_research.PER_PAGE_CHARS, max(1200, (total_chars - fixed) // max(1, len(fetched))))
    blocks: List[str] = []
    sources = []
    used = fixed
    for i, page in enumerate(fetched, 1):
        remaining = total_chars - used
        if remaining < 500 and blocks:
            break
        budget = max(400, min(per_page, remaining - 360))
        excerpt, excerpted = web_research._page_excerpt(query, str(page.get("text") or ""), budget)
        final_url = str(page.get("final_url") or page.get("url") or "")
        site = str(page.get("site") or web_research._site_of(final_url))
        published = str(page.get("published") or "unknown")
        fmt = str(page.get("format") or "html")
        title = str(page.get("title") or site or "Source")
        block = f"[Source {i}] {title}\nURL: {final_url}\nSite: {site} | Published: {published} | format: {fmt}\n{excerpt}"
        if len(block) > remaining:
            block = block[: max(0, remaining - 1)].rstrip()
        if len(block) < 120:
            break
        blocks.append(block)
        used += len(block) + 2
        sources.append({
            "n": i,
            "title": title,
            "url": final_url,
            "site": site,
            "published": str(page.get("published") or ""),
            "fetched": True,
            "chars": int(page.get("chars") or len(str(page.get("text") or ""))),
            "excerpted": bool(excerpted),
        })
    if len(sources) != len(fetched):
        header = _make_header(len(sources))
    context = web_research._fix_dashes((header + "\n" + "\n\n".join(blocks)).strip())
    return {
        "ok": True,
        "query": query,
        "engine": engine,
        "sources": sources,
        "context": context,
        "pages_read": len(sources),
        "snippets_only": False,
        "errors": (search_errors + fetch_errors)[:6],
    }


def handle_research_save_io(payload: Dict[str, Any]) -> Dict[str, Any]:
    save = bool(payload.get("save", True))
    parents = get_parent_results()
    summary = {}
    for info in parents.values():
        res = info.get("result")
        if isinstance(res, dict):
            summary = res
            break
    out = dict(summary)
    out["document_id"] = None
    out["deduped"] = False
    if not save or not summary.get("ok") or not str(summary.get("context") or "").strip():
        return out
    body = str(summary["context"])
    digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
    query = str(summary.get("query") or payload.get("query") or "web-research").strip()
    filename = re.sub(r"[^A-Za-z0-9._ -]+", " ", query).strip()[:160] or "web-research"
    if not filename.lower().endswith(".txt"):
        filename += ".txt"
    saved = history_db.save_document(
        filename,
        "text",
        body,
        sha256=digest,
        bytes_len=len(body.encode("utf-8")),
        mime="text/plain; charset=utf-8",
        source="research",
        meta={
            "query": query,
            "engine": summary.get("engine") or "",
            "pages_read": int(summary.get("pages_read") or 0),
            "snippets_only": bool(summary.get("snippets_only")),
            "sources": list(summary.get("sources") or []),
        },
    )
    doc = saved.get("document") if isinstance(saved, dict) else None
    out["document_id"] = (doc or {}).get("id")
    out["deduped"] = bool((saved or {}).get("deduped"))
    return out


def submit_deep_research_dag(
    *,
    query: str = "",
    urls: Optional[Sequence[str]] = None,
    max_pages: int = web_research.DEFAULT_MAX_PAGES,
    total_chars: int = web_research.DEFAULT_TOTAL_CHARS,
    save: bool = True,
    schema_name: Optional[str] = None,
    user_id: Optional[str] = None,
    priority: JobPriority = JobPriority.MEDIUM,
    search_fn: Optional[Callable[..., Any]] = None,
) -> EtaExecution:
    import eta.handlers  # noqa: F401

    q = _clean_query(query)
    if not q and not (urls and any(str(u or "").strip() for u in urls)):
        raise ValueError("query or urls is required")
    pages = _clamp_pages(max_pages)
    budget = _clamp_chars(total_chars)
    pool, engine, search_errors = _collect_candidates(q, urls, pages, search_fn=search_fn)
    if not pool:
        detail = f" ({'; '.join(search_errors[:3])})" if search_errors else ""
        raise ValueError("No web results found" + detail)

    nodes: List[EtaDagNode] = []
    edges: List[EtaDagEdge] = []
    for idx, cand in enumerate(pool):
        key = f"fetch-{idx}"
        nodes.append(
            EtaDagNode(
                key=key,
                name=NODE_FETCH,
                workload=JobWorkload.io,
                priority=priority,
                max_attempts=2,
                payload={
                    "index": idx,
                    "query": q,
                    "url": cand["url"],
                    "title": cand["title"],
                    "snippet": cand["snippet"],
                    "origin": cand["origin"],
                },
            )
        )
        edges.append(EtaDagEdge(key, "summarize"))

    nodes.append(
        EtaDagNode(
            key="summarize",
            name=NODE_SUMMARIZE,
            workload=JobWorkload.io,
            priority=priority,
            max_attempts=2,
            payload={
                "query": q,
                "engine": engine,
                "max_pages": pages,
                "total_chars": budget,
                "search_errors": search_errors,
            },
        )
    )
    nodes.append(
        EtaDagNode(
            key="save",
            name=NODE_SAVE,
            workload=JobWorkload.io,
            priority=priority,
            max_attempts=2,
            payload={"query": q, "save": bool(save)},
        )
    )
    edges.append(EtaDagEdge("summarize", "save"))

    spec = EtaDagSpec(name="zivo.research.deep", nodes=nodes, edges=edges, priority=priority)
    return submit_dag(spec=spec, schema_name=schema_name, user_id=user_id)
