#!/usr/bin/env python3
"""Cryptographic signing, canonical digests, attempt hash chaining, and FSRS decay
for Zivo's verifiable Proof of Human Understanding layer.

Uses Ed25519 (RFC 8037 EdDSA JWS) via the installed `cryptography` library.
Signing key resolution order:
  1. ZIVO_PROOF_ED25519_PEM (PEM-encoded Ed25519 private key)
  2. ZIVO_PROOF_KEY_FILE (path to PEM file)
  3. Process-local ephemeral key (dev/test fallback; logged once, never persisted)
"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

_KEY_LOCK = threading.Lock()
_CACHED_KEY: Optional[Tuple[str, Ed25519PrivateKey, bool]] = None


def _b64u_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64u_decode(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode((text + pad).encode("ascii"))


def canonical_json(obj: Any) -> bytes:
    """Deterministic UTF-8 canonical JSON serialization."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def sha256_hex(obj: Any) -> str:
    raw = obj if isinstance(obj, (bytes, bytearray)) else canonical_json(obj)
    return hashlib.sha256(bytes(raw)).hexdigest()


def _key_id(pub: Ed25519PublicKey) -> str:
    raw_pub = pub.public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    return "ed25519-" + hashlib.sha256(raw_pub).hexdigest()[:16]


def _load_or_create_db_signing_key() -> Optional[str]:
    """Persist one shared signing key in Postgres so all web/worker pods sign alike."""
    try:
        import history_db

        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute("SELECT pg_advisory_xact_lock(%s)", (774298555,))
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS public.proof_signing_keys ("
                    "slot TEXT PRIMARY KEY, "
                    "private_pem TEXT NOT NULL, "
                    "created_at TIMESTAMPTZ NOT NULL DEFAULT now())"
                )
                row = conn.execute(
                    "SELECT private_pem FROM public.proof_signing_keys WHERE slot = 'active'"
                ).fetchone()
                if row and row.get("private_pem"):
                    return str(row.get("private_pem"))
                key = Ed25519PrivateKey.generate()
                pem = key.private_bytes(
                    encoding=serialization.Encoding.PEM,
                    format=serialization.PrivateFormat.PKCS8,
                    encryption_algorithm=serialization.NoEncryption(),
                ).decode("utf-8")
                conn.execute(
                    "INSERT INTO public.proof_signing_keys (slot, private_pem) VALUES ('active', %s)",
                    (pem,),
                )
                return pem
    except Exception:
        return None


def load_signing_key(*, force_reload: bool = False) -> Tuple[str, Ed25519PrivateKey, bool]:
    """Return (kid, private_key, is_persistent)."""
    global _CACHED_KEY
    with _KEY_LOCK:
        if _CACHED_KEY is not None and not force_reload:
            return _CACHED_KEY
        pem_env = os.environ.get("ZIVO_PROOF_ED25519_PEM", "").strip()
        key_file = os.environ.get("ZIVO_PROOF_KEY_FILE", "").strip()
        key: Optional[Ed25519PrivateKey] = None
        persistent = False
        if pem_env:
            pem_bytes = pem_env.replace("\\n", "\n").encode("utf-8")
            loaded = serialization.load_pem_private_key(pem_bytes, password=None)
            if not isinstance(loaded, Ed25519PrivateKey):
                raise ValueError("ZIVO_PROOF_ED25519_PEM must be an Ed25519 private key")
            key = loaded
            persistent = True
        elif key_file:
            p = Path(key_file)
            if p.is_file():
                loaded = serialization.load_pem_private_key(p.read_bytes(), password=None)
                if not isinstance(loaded, Ed25519PrivateKey):
                    raise ValueError("ZIVO_PROOF_KEY_FILE must contain an Ed25519 private key")
                key = loaded
                persistent = True
        if key is None:
            db_pem = _load_or_create_db_signing_key()
            if db_pem:
                loaded = serialization.load_pem_private_key(db_pem.encode("utf-8"), password=None)
                if isinstance(loaded, Ed25519PrivateKey):
                    key = loaded
                    persistent = True
        if key is None:
            key = Ed25519PrivateKey.generate()
            persistent = False
        kid = _key_id(key.public_key())
        _CACHED_KEY = (kid, key, persistent)
        return _CACHED_KEY


def reset_key_cache() -> None:
    global _CACHED_KEY
    with _KEY_LOCK:
        _CACHED_KEY = None


def jwk_public(pub: Optional[Ed25519PublicKey] = None, kid: Optional[str] = None) -> Dict[str, Any]:
    if pub is None:
        ckid, priv, _ = load_signing_key()
        pub = priv.public_key()
        kid = kid or ckid
    raw_pub = pub.public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    return {
        "kty": "OKP",
        "crv": "Ed25519",
        "use": "sig",
        "alg": "EdDSA",
        "kid": kid or _key_id(pub),
        "x": _b64u_encode(raw_pub),
    }


def jwks() -> Dict[str, Any]:
    """Return JWKS document for /.well-known/jwks.json."""
    kid, priv, persistent = load_signing_key()
    return {
        "keys": [jwk_public(priv.public_key(), kid=kid)],
        "persistent": bool(persistent),
    }


def sign_jws(payload: Dict[str, Any], *, priv: Optional[Ed25519PrivateKey] = None,
             kid: Optional[str] = None) -> Tuple[str, str]:
    """Sign payload dict as compact EdDSA JWS. Returns (jws, kid)."""
    if priv is None:
        ckid, priv, _ = load_signing_key()
        kid = kid or ckid
    else:
        kid = kid or _key_id(priv.public_key())
    header = {"alg": "EdDSA", "typ": "zivo.proof+jwt", "kid": kid}
    signing_input = (_b64u_encode(canonical_json(header)) + "." + _b64u_encode(canonical_json(payload))).encode("ascii")
    sig = priv.sign(signing_input)
    token = signing_input.decode("ascii") + "." + _b64u_encode(sig)
    return token, kid


def verify_jws(token: str, *, pub: Optional[Ed25519PublicKey] = None) -> Tuple[bool, Optional[Dict[str, Any]], str]:
    """Verify compact EdDSA JWS. Returns (ok, payload_dict, reason)."""
    if not isinstance(token, str):
        return False, None, "token must be string"
    parts = token.strip().split(".")
    if len(parts) != 3:
        return False, None, "malformed JWS"
    try:
        header = json.loads(_b64u_decode(parts[0]).decode("utf-8"))
        if not isinstance(header, dict) or header.get("alg") != "EdDSA":
            return False, None, "unsupported alg"
        sig = _b64u_decode(parts[2])
        if pub is None:
            _, priv, _ = load_signing_key()
            pub = priv.public_key()
        signing_input = (parts[0] + "." + parts[1]).encode("ascii")
        pub.verify(sig, signing_input)
        payload = json.loads(_b64u_decode(parts[1]).decode("utf-8"))
        if not isinstance(payload, dict):
            return False, None, "payload must be object"
        return True, payload, "ok"
    except InvalidSignature:
        return False, None, "invalid signature"
    except Exception as exc:
        return False, None, str(exc)


def verify_jws_with_jwks(token: str, jwks_doc: Dict[str, Any]) -> Tuple[bool, Optional[Dict[str, Any]], str]:
    """Verify a compact EdDSA JWS using only a published /.well-known/jwks.json document.

    Enables third parties (employers, teachers, verifiers) to validate proofs with zero secrets.
    """
    if not isinstance(token, str) or not isinstance(jwks_doc, dict):
        return False, None, "invalid input"
    parts = token.strip().split(".")
    if len(parts) != 3:
        return False, None, "malformed JWS"
    try:
        header = json.loads(_b64u_decode(parts[0]).decode("utf-8"))
        kid = str(header.get("kid") or "")
        if header.get("alg") != "EdDSA" or not kid:
            return False, None, "unsupported alg or missing kid"
        keys = jwks_doc.get("keys")
        if not isinstance(keys, list):
            return False, None, "jwks missing keys"
        match = next(
            (k for k in keys if isinstance(k, dict) and k.get("kid") == kid and k.get("crv") == "Ed25519"),
            None,
        )
        if not match or not match.get("x"):
            return False, None, "signing kid not found in jwks"
        pub = Ed25519PublicKey.from_public_bytes(_b64u_decode(str(match["x"])))
        return verify_jws(token, pub=pub)
    except Exception as exc:
        return False, None, str(exc)


def compute_attempt_hash(
    prev_hash: str,
    *,
    item_id: int,
    origin: str,
    is_correct: bool,
    grade: str,
    confidence: Optional[str],
    grader_type: str,
    rubric_hash: str,
    evidence_hash: str,
    reviewed_at_iso: str,
) -> str:
    """Compute SHA-256 chain hash for an immutable review_attempts record."""
    body = {
        "prev_hash": str(prev_hash or ""),
        "item_id": int(item_id),
        "origin": str(origin or ""),
        "is_correct": bool(is_correct),
        "grade": str(grade or ""),
        "confidence": str(confidence) if confidence is not None else "",
        "grader_type": str(grader_type or ""),
        "rubric_hash": str(rubric_hash or ""),
        "evidence_hash": str(evidence_hash or ""),
        "reviewed_at": str(reviewed_at_iso or ""),
    }
    return sha256_hex(body)


def verify_attempt_chain(records: List[Dict[str, Any]]) -> Tuple[bool, Optional[int]]:
    """Verify sequential prev_hash -> attempt_hash integrity across ordered records."""
    prev = ""
    for idx, rec in enumerate(records):
        if str(rec.get("prev_hash") or "") != prev:
            return False, idx
        expected = compute_attempt_hash(
            prev,
            item_id=int(rec.get("item_id") or 0),
            origin=str(rec.get("origin") or ""),
            is_correct=bool(rec.get("is_correct")),
            grade=str(rec.get("grade") or ""),
            confidence=rec.get("confidence"),
            grader_type=str(rec.get("grader_type") or ""),
            rubric_hash=str(rec.get("rubric_hash") or ""),
            evidence_hash=str(rec.get("evidence_hash") or ""),
            reviewed_at_iso=str(rec.get("reviewed_at") or ""),
        )
        if str(rec.get("attempt_hash") or "") != expected:
            return False, idx
        prev = expected
    return True, None


# FSRS-4.5 power-law forgetting curve: R(t, S) = (1 + (19/81) * t / S)^(-0.5)
_FSRS_FACTOR = 19.0 / 81.0
_FSRS_DECAY = -0.5


def fsrs_retrievability(elapsed_days: float, stability_days: float) -> float:
    """Return estimated recall probability in [0, 1]."""
    t = max(0.0, float(elapsed_days or 0.0))
    s = max(0.25, float(stability_days or 1.0))
    return round(max(0.0, min(1.0, (1.0 + _FSRS_FACTOR * (t / s)) ** _FSRS_DECAY)), 4)


def fsrs_next_stability(
    prev_stability: Optional[float],
    grade: str,
    interval_days: float = 1.0,
) -> float:
    """Lightweight FSRS-compatible stability update derived from SM-2 grade + interval."""
    g = str(grade or "good").strip().lower()
    s = max(0.5, float(prev_stability or interval_days or 1.0))
    if g == "again":
        return round(max(0.5, s * 0.45), 2)
    if g == "hard":
        return round(min(3650.0, max(1.0, s * 1.25)), 2)
    if g == "easy":
        return round(min(3650.0, max(3.0, s * 2.4)), 2)
    # good
    return round(min(3650.0, max(1.5, s * 1.8)), 2)


def proof_freshness(
    stability_days: Optional[float],
    last_verified_at: Optional[datetime],
    *,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Compute live retrievability & human badge label for a proof."""
    ref_now = now or datetime.now(timezone.utc)
    if last_verified_at is None:
        return {"retrievability": None, "status": "unknown", "elapsed_days": None}
    if last_verified_at.tzinfo is None:
        last_verified_at = last_verified_at.replace(tzinfo=timezone.utc)
    elapsed = max(0.0, (ref_now - last_verified_at).total_seconds() / 86400.0)
    s = max(0.5, float(stability_days or 3.0))
    r = fsrs_retrievability(elapsed, s)
    if r >= 0.85:
        status = "fresh"
    elif r >= 0.65:
        status = "needs_refresh"
    else:
        status = "stale"
    return {
        "retrievability": r,
        "status": status,
        "elapsed_days": round(elapsed, 2),
        "stability_days": round(s, 2),
    }


def redact_free_text(text: str, limit: int = 240) -> str:
    """Best-effort scrub of emails, URLs, phones and long tokens before freezing public snapshots."""
    import re
    s = str(text or "").strip()
    s = re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", "[email]", s)
    s = re.sub(r"https?://\S+", "[link]", s)
    s = re.sub(r"\b(?:\+?\d[\d\s\-()]{7,}\d)\b", "[number]", s)
    s = re.sub(r"\b(?:sk|zvp|ghp|AIza)[A-Za-z0-9_\-]{12,}\b", "[redacted]", s)
    return s[:limit]
