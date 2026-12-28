#!/usr/bin/env python3
"""Service layer for Schema v29 verifiable Proof of Human Understanding.

Handles:
- Server-issued closed-book challenges (nonce + issued_at for server_latency_ms)
- Verifiable understanding proofs (Ed25519 JWS signed, PII-scrubbed, FSRS freshness)
- Frozen signed share links using the reserved share_links.kind='explain_back'
- Public verification endpoint (/verify/<token>) with revocation + audit logging
- Append-only attempt chain verification
- Shared PostgreSQL rate-limiting via public.rate_limits (with memory fallback)
"""
from __future__ import annotations

import hashlib
import html
import json
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import history_db
import proof_crypto
import sharing
import tenant

ALLOWED_DISCLOSURE = ("badge", "summary", "transcript")
VERIFIED_GRADERS = (
    "deterministic", "pi", "sympy", "sqlite_explain", "citation_match",
    "python_ast", "numeric_recompute", "clause_lint", "dag_validator",
)


def _utc_now(now: Optional[datetime] = None) -> datetime:
    dt = now or datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _iso(val: Any) -> Optional[str]:
    if isinstance(val, datetime):
        return _utc_now(val).isoformat()
    return str(val) if val else None


def _json_obj(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    return {}


def issue_challenge(
    item_id: Optional[int] = None,
    *,
    mode: str = "closed_book",
    prompt_text: str = "",
    ttl_sec: int = 600,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Issue a server-stamped challenge nonce for deriving true response latency."""
    history_db._ensure_schema()
    when = _utc_now(now)
    ttl = max(30, min(7200, int(ttl_sec or 600)))
    expires = when + timedelta(seconds=ttl)
    nonce = secrets.token_urlsafe(24)
    p_hash = proof_crypto.sha256_hex(prompt_text.encode("utf-8")) if prompt_text else ""
    mode_c = str(mode or "closed_book").strip().lower()[:32]
    with history_db._connect() as conn:
        with conn.transaction():
            row = conn.execute(
                "INSERT INTO review_challenges (item_id, mode, nonce, prompt_hash, issued_at, expires_at) "
                "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id, nonce, mode, issued_at, expires_at",
                (int(item_id) if item_id else None, mode_c, nonce, p_hash, when, expires),
            ).fetchone()
    return {
        "challenge_id": int(row["id"]),
        "nonce": str(row["nonce"]),
        "mode": str(row["mode"]),
        "issued_at": _iso(row["issued_at"]),
        "expires_at": _iso(row["expires_at"]),
        "prompt_hash": p_hash,
    }


def consume_challenge(nonce: str, *, now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    """Consume a challenge once and return server-derived latency_ms (None if expired/used)."""
    history_db._ensure_schema()
    tok = str(nonce or "").strip()
    if not tok:
        return None
    when = _utc_now(now)
    with history_db._connect() as conn:
        with conn.transaction():
            row = conn.execute(
                "SELECT * FROM review_challenges WHERE nonce = %s FOR UPDATE", (tok,),
            ).fetchone()
            if not row or row.get("consumed_at") is not None:
                return None
            exp = row.get("expires_at")
            if isinstance(exp, datetime) and _utc_now(exp) < when:
                return None
            conn.execute(
                "UPDATE review_challenges SET consumed_at = %s WHERE id = %s",
                (when, int(row["id"])),
            )
            issued = _utc_now(row["issued_at"])
            latency_ms = max(0, int(round((when - issued).total_seconds() * 1000.0)))
    return {
        "challenge_id": int(row["id"]),
        "item_id": row.get("item_id"),
        "prompt_hash": str(row.get("prompt_hash") or ""),
        "server_latency_ms": latency_ms,
        "consumed_at": when.isoformat(),
    }


def mint_understanding_proof(
    *,
    topic: str,
    title: str,
    claim_kind: str = "teachback",
    primary_attempt_id: Optional[int] = None,
    supporting_attempt_ids: Optional[List[int]] = None,
    rubric_hash: str = "",
    transcript_snapshot: str = "",
    score: Optional[float] = None,
    grader_type: str = "deterministic",
    grader_version: str = "1",
    stability_days: float = 7.0,
    expires_days: int = 180,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Mint a durable, Ed25519-signed understanding_proofs record.

    Rejects unverified self_report graders so only server-evaluated evidence enters this table.
    """
    gtype = str(grader_type or "").strip().lower()
    if gtype not in VERIFIED_GRADERS:
        raise ValueError("grader_type must be a verified grader: " + ", ".join(VERIFIED_GRADERS))
    history_db._ensure_schema()
    when = _utc_now(now)
    exp = when + timedelta(days=max(1, min(730, int(expires_days or 180))))
    topic_c = str(topic or "General").strip()[:100]
    title_c = str(title or topic_c).strip()[:140]
    kind_c = str(claim_kind or "teachback").strip().lower()[:40]
    clean_transcript = proof_crypto.redact_free_text(transcript_snapshot, 1200)
    uid = "prf_" + secrets.token_hex(12)
    score_val = None if score is None else round(max(0.0, min(100.0, float(score))), 2)
    stab = max(0.5, min(3650.0, float(stability_days or 7.0)))
    evidence_digest = proof_crypto.sha256_hex({
        "proof_uid": uid,
        "topic": topic_c,
        "title": title_c,
        "claim_kind": kind_c,
        "rubric_hash": str(rubric_hash or ""),
        "transcript": clean_transcript,
        "score": score_val,
        "grader_type": gtype,
        "primary_attempt_id": primary_attempt_id,
    })
    snapshot = {
        "schema": "zivo.proof.v1",
        "proof_uid": uid,
        "topic": topic_c,
        "title": title_c,
        "claim_kind": kind_c,
        "score": score_val,
        "grader_type": gtype,
        "grader_version": str(grader_version or "1")[:24],
        "rubric_hash": str(rubric_hash or "")[:64],
        "evidence_digest": evidence_digest,
        "stability_days": stab,
        "issued_at": when.isoformat(),
        "expires_at": exp.isoformat(),
    }
    jws, kid = proof_crypto.sign_jws(snapshot)
    sup_ids = [int(x) for x in (supporting_attempt_ids or []) if isinstance(x, int) and not isinstance(x, bool)]
    with history_db._connect() as conn:
        with conn.transaction():
            row = conn.execute(
                "INSERT INTO understanding_proofs ("
                "proof_uid, topic, title, claim_kind, status, primary_attempt_id, supporting_attempt_ids, "
                "rubric_hash, transcript_snapshot, evidence_digest, score, grader_type, grader_version, "
                "stability_days, issued_at, last_reverified_at, expires_at, snapshot_json, jws_signature, signing_kid"
                ") VALUES (%s,%s,%s,%s,'active',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
                (
                    uid, topic_c, title_c, kind_c,
                    int(primary_attempt_id) if primary_attempt_id else None,
                    history_db._jsonb(sup_ids),
                    str(rubric_hash or "")[:64],
                    clean_transcript,
                    evidence_digest,
                    score_val,
                    gtype,
                    str(grader_version or "1")[:24],
                    stab,
                    when, when, exp,
                    history_db._jsonb(snapshot),
                    jws, kid,
                ),
            ).fetchone()
    return _format_proof_row(row, now=when)


def _format_proof_row(row: Dict[str, Any], *, now: Optional[datetime] = None) -> Dict[str, Any]:
    freshness = proof_crypto.proof_freshness(
        row.get("stability_days"),
        row.get("last_reverified_at") or row.get("issued_at"),
        now=now,
    )
    return {
        "id": int(row["id"]),
        "proof_uid": str(row.get("proof_uid") or ""),
        "topic": str(row.get("topic") or ""),
        "title": str(row.get("title") or ""),
        "claim_kind": str(row.get("claim_kind") or ""),
        "status": str(row.get("status") or "active"),
        "primary_attempt_id": row.get("primary_attempt_id"),
        "score": float(row["score"]) if row.get("score") is not None else None,
        "grader_type": str(row.get("grader_type") or ""),
        "grader_version": str(row.get("grader_version") or ""),
        "rubric_hash": str(row.get("rubric_hash") or ""),
        "evidence_digest": str(row.get("evidence_digest") or ""),
        "stability_days": float(row.get("stability_days") or 3.0),
        "issued_at": _iso(row.get("issued_at")),
        "last_reverified_at": _iso(row.get("last_reverified_at")),
        "expires_at": _iso(row.get("expires_at")),
        "jws_signature": str(row.get("jws_signature") or ""),
        "signing_kid": str(row.get("signing_kid") or ""),
        "freshness": freshness,
        "verified": True,
        "trust_tier": "signed",
    }


def list_understanding_proofs(*, limit: int = 50, now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    history_db._ensure_schema()
    lim = max(1, min(200, int(limit or 50)))
    when = _utc_now(now)
    with history_db._connect() as conn:
        rows = conn.execute(
            "SELECT * FROM understanding_proofs ORDER BY issued_at DESC, id DESC LIMIT %s",
            (lim,),
        ).fetchall()
    return [_format_proof_row(r, now=when) for r in rows]


def _check_minor_consent() -> None:
    """Block external share creation for minor accounts without recorded parental consent."""
    user = tenant.current_user()
    user_sub = user.get("sub") if isinstance(user, dict) else None
    if not user_sub:
        return
    try:
        with history_db._raw_connect("public") as conn:
            row = conn.execute(
                "SELECT is_minor, parental_consent_at FROM public.auth_users WHERE google_sub = %s",
                (str(user_sub),),
            ).fetchone()
            if row and bool(row.get("is_minor")) and row.get("parental_consent_at") is None:
                raise PermissionError("Parental consent is required before creating a public verification link.")
    except PermissionError:
        raise
    except Exception:
        return


def create_proof_share(
    proof_id: int,
    *,
    expires_days: int = 90,
    disclosure_level: str = "summary",
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Freeze & Ed25519-sign a public verification link using reserved kind='explain_back'."""
    _check_minor_consent()
    history_db._ensure_schema()
    level = str(disclosure_level or "summary").strip().lower()
    if level not in ALLOWED_DISCLOSURE:
        raise ValueError("disclosure_level must be badge, summary, or transcript")
    when = _utc_now(now)
    days = max(1, min(sharing.MAX_LINK_EXPIRY_DAYS, int(expires_days or 90)))
    exp = when + timedelta(days=days)
    schema = tenant.current_schema()
    with history_db._connect() as conn:
        with conn.transaction():
            prow = conn.execute("SELECT * FROM understanding_proofs WHERE id = %s", (int(proof_id),)).fetchone()
            if not prow:
                raise LookupError("proof not found")
            snap = {
                "schema": "zivo.verify_envelope.v1",
                "proof_uid": str(prow["proof_uid"]),
                "topic": str(prow["topic"]),
                "title": str(prow["title"]),
                "claim_kind": str(prow["claim_kind"]),
                "disclosure_level": level,
                "issued_at": _iso(prow.get("issued_at")),
                "shared_at": when.isoformat(),
                "expires_at": exp.isoformat(),
                "stability_days": float(prow.get("stability_days") or 3.0),
                "last_reverified_at": _iso(prow.get("last_reverified_at") or prow.get("issued_at")),
            }
            if level in ("summary", "transcript"):
                snap["score"] = float(prow["score"]) if prow.get("score") is not None else None
                snap["grader_type"] = str(prow.get("grader_type") or "")
                snap["evidence_digest"] = str(prow.get("evidence_digest") or "")
            if level == "transcript":
                snap["transcript_snapshot"] = proof_crypto.redact_free_text(str(prow.get("transcript_snapshot") or ""), 1200)
            snap_sha = proof_crypto.sha256_hex(snap)
            snap["snapshot_sha256"] = snap_sha
            jws, kid = proof_crypto.sign_jws(snap)
            tok = sharing.generate_token()
            th = sharing.token_hash(tok)
            lrow = conn.execute(
                "INSERT INTO share_links ("
                "token_hash, kind, item_id, expires_at, "
                "snapshot_json, snapshot_sha256, jws_envelope, signing_kid, disclosure_level"
                ") VALUES (%s, 'explain_back', %s, %s, %s, %s, %s, %s, %s) RETURNING id",
                (th, int(proof_id), exp,
                 history_db._jsonb(snap), snap_sha, jws, kid, level),
            ).fetchone()
            link_id = int(lrow["id"])
    with history_db._raw_connect("public") as pconn:
        with pconn.transaction():
            pconn.execute(
                "INSERT INTO public.share_registry (token_hash, user_schema, kind, link_id, expires_at) "
                "VALUES (%s, %s, 'explain_back', %s, %s) "
                "ON CONFLICT (token_hash) DO UPDATE SET expires_at = EXCLUDED.expires_at, revoked_at = NULL",
                (th, schema, link_id, exp),
            )
    return {
        "id": link_id,
        "token": tok,
        "url": "/verify/" + tok,
        "kind": "explain_back",
        "disclosure_level": level,
        "snapshot_sha256": snap_sha,
        "signing_kid": kid,
        "jws_envelope": jws,
        "expires_at": exp.isoformat(),
    }


def _audit_verify(token_hash: str, result: str, client_ip: str = "") -> None:
    try:
        ip_h = hashlib.sha256((client_ip or "").encode("utf-8")).hexdigest()[:16] if client_ip else ""
        with history_db._raw_connect("public") as pconn:
            with pconn.transaction():
                pconn.execute(
                    "INSERT INTO public.verification_audit (token_hash, result, client_ip_hash) VALUES (%s, %s, %s)",
                    (token_hash, str(result or "unknown")[:32], ip_h),
                )
    except Exception:
        pass


def verify_public_token(token: str, *, client_ip: str = "", now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    """Resolve and cryptographically verify a public /verify/<token> envelope."""
    if not sharing.validate_token_format(token):
        return None
    when = _utc_now(now)
    th = sharing.token_hash(token)
    try:
        with history_db._raw_connect("public") as pconn:
            reg = pconn.execute(
                "SELECT * FROM public.share_registry WHERE token_hash = %s", (th,),
            ).fetchone()
    except Exception:
        return None
    if not reg:
        _audit_verify(th, "not_found", client_ip)
        return None
    if reg.get("revoked_at") is not None:
        _audit_verify(th, "revoked", client_ip)
        return {"valid": False, "status": "revoked", "revoked_at": _iso(reg.get("revoked_at"))}
    exp = reg.get("expires_at")
    if isinstance(exp, datetime) and _utc_now(exp) < when:
        _audit_verify(th, "expired", client_ip)
        return {"valid": False, "status": "expired", "expires_at": _iso(exp)}
    conn = sharing.open_tenant_readonly(reg.get("user_schema"))
    if conn is None:
        return None
    try:
        row = conn.execute(
            "SELECT * FROM share_links WHERE id = %s AND token_hash = %s",
            (int(reg["link_id"]), th),
        ).fetchone()
    finally:
        sharing._close_quietly(conn)
    if not row or row.get("revoked_at") is not None:
        _audit_verify(th, "revoked", client_ip)
        return {"valid": False, "status": "revoked"}
    snap = _json_obj(row.get("snapshot_json"))
    jws = str(row.get("jws_envelope") or "")
    sig_ok, payload, sig_reason = proof_crypto.verify_jws(jws) if jws else (False, None, "unsigned")
    last_ver = None
    if snap.get("last_reverified_at"):
        try:
            last_ver = datetime.fromisoformat(str(snap["last_reverified_at"]).replace("Z", "+00:00"))
        except Exception:
            last_ver = None
    freshness = proof_crypto.proof_freshness(snap.get("stability_days"), last_ver, now=when)
    result_code = "valid" if sig_ok else "invalid_signature"
    _audit_verify(th, result_code, client_ip)
    return {
        "valid": bool(sig_ok),
        "status": result_code,
        "signature_reason": sig_reason,
        "signing_kid": str(row.get("signing_kid") or ""),
        "snapshot_sha256": str(row.get("snapshot_sha256") or ""),
        "disclosure_level": str(row.get("disclosure_level") or "summary"),
        "snapshot": payload if isinstance(payload, dict) else snap,
        "jws_envelope": jws,
        "freshness": freshness,
        "checked_at": when.isoformat(),
    }


def render_verify_html(result: Dict[str, Any]) -> str:
    """Render flat, CSP-safe HTML verification page for /verify/<token>."""
    esc = html.escape
    valid = bool(result.get("valid"))
    snap = result.get("snapshot") if isinstance(result.get("snapshot"), dict) else {}
    fresh = result.get("freshness") if isinstance(result.get("freshness"), dict) else {}
    status_label = "Verified" if valid else ("Revoked" if result.get("status") == "revoked" else "Unverified")
    fresh_label = str(fresh.get("status") or "unknown").replace("_", " ").title()
    score = snap.get("score")
    score_html = ("<p><strong>Score:</strong> %s%%</p>" % esc(str(score))) if score is not None else ""
    transcript_html = ""
    if snap.get("transcript_snapshot"):
        transcript_html = "<p><strong>Defense excerpt:</strong> %s</p>" % esc(str(snap["transcript_snapshot"]))
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Zivo Proof Verification</title>"
        "<link rel='stylesheet' href='/share.css'></head><body><main class='share-card'>"
        "<p class='share-kicker'>Zivo Proof Verification</p>"
        "<h1>%s</h1>"
        "<p><strong>Status:</strong> %s &middot; <strong>Freshness:</strong> %s</p>"
        "<p><strong>Topic:</strong> %s</p>%s"
        "<p><strong>Grader:</strong> %s</p>"
        "<p><strong>Key ID:</strong> <code>%s</code></p>"
        "<p><strong>SHA-256:</strong> <code>%s</code></p>%s"
        "</main></body></html>"
    ) % (
        esc(str(snap.get("title") or "Verification record")),
        esc(status_label),
        esc(fresh_label),
        esc(str(snap.get("topic") or "General")),
        score_html,
        esc(str(snap.get("grader_type") or "unknown")),
        esc(str(result.get("signing_kid") or "none")),
        esc(str(result.get("snapshot_sha256") or "")[:32]),
        transcript_html,
    )


def db_rate_allow(bucket: str, scope_key: str, limit: int, window_sec: float) -> sharing.RateDecision:
    """PostgreSQL-backed sliding window limiter using public.rate_limits, with RAM fallback."""
    try:
        win = max(1, int(window_sec or 60))
        epoch = int(datetime.now(timezone.utc).timestamp())
        win_start = datetime.fromtimestamp((epoch // win) * win, tz=timezone.utc)
        with history_db._raw_connect("public") as pconn:
            with pconn.transaction():
                row = pconn.execute(
                    "INSERT INTO public.rate_limits (bucket, scope_key, window_start, hits) "
                    "VALUES (%s, %s, %s, 1) "
                    "ON CONFLICT (bucket, scope_key, window_start) "
                    "DO UPDATE SET hits = public.rate_limits.hits + 1 "
                    "RETURNING hits",
                    (str(bucket)[:60], str(scope_key or "anon")[:200], win_start),
                ).fetchone()
        hits = int((row or {}).get("hits") or 0)
        if hits <= int(limit):
            return sharing.RateDecision(True, 0)
        retry = max(1, win - (epoch % win))
        return sharing.RateDecision(False, retry)
    except Exception:
        return sharing.allow(bucket, scope_key, limit=limit, window_sec=window_sec)


def check_attempt_chain() -> Dict[str, Any]:
    """Verify hash-chain integrity across review_attempts rows that carry attempt_hash."""
    history_db._ensure_schema()
    with history_db._connect() as conn:
        rows = conn.execute(
            "SELECT item_id, origin, is_correct, grade, confidence, grader_type, rubric_hash, "
            "evidence_hash, reviewed_at, prev_hash, attempt_hash "
            "FROM review_attempts WHERE attempt_hash <> '' ORDER BY id ASC"
        ).fetchall()
    recs = [
        {
            "item_id": r["item_id"],
            "origin": r.get("origin") or "",
            "is_correct": r.get("is_correct"),
            "grade": r.get("grade") or "",
            "confidence": r.get("confidence"),
            "grader_type": r.get("grader_type") or "",
            "rubric_hash": r.get("rubric_hash") or "",
            "evidence_hash": r.get("evidence_hash") or "",
            "reviewed_at": _iso(r.get("reviewed_at")) or "",
            "prev_hash": r.get("prev_hash") or "",
            "attempt_hash": r.get("attempt_hash") or "",
        }
        for r in rows
    ]
    ok, broken_at = proof_crypto.verify_attempt_chain(recs)
    return {"ok": bool(ok), "checked": len(recs), "broken_at": broken_at}
