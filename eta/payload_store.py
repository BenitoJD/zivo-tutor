"""Stage large uploaded audio payloads in object storage instead of eta_jobs JSONB."""
from __future__ import annotations

import uuid
from typing import Any, Optional, Tuple


def stage_audio_payload(payload: Any, *, prefix: str, schema_name: str) -> Any:
    """Replace a top-level ``audio_b64`` with an object-store key when possible."""
    if not isinstance(payload, dict):
        return payload
    audio = payload.get("audio_b64")
    if not isinstance(audio, str) or not audio.strip():
        return payload
    try:
        import object_store

        key = f"eta-tmp/{prefix}/{schema_name}/{uuid.uuid4().hex}.b64"
        object_store.put_bytes(key, audio.encode("utf-8"), content_type="text/plain")
    except Exception as exc:
        print("[eta] audio staging failed, keeping payload inline: %r" % (exc,), flush=True)
        return payload
    out = dict(payload)
    out.pop("audio_b64", None)
    out["audio_object_key"] = key
    return out


def load_staged_audio(payload: Any) -> Tuple[Any, Optional[str]]:
    """Hydrate a staged ``audio_object_key`` back into ``audio_b64``."""
    if not isinstance(payload, dict):
        return payload, None
    key = str(payload.get("audio_object_key") or "").strip()
    if not key:
        return payload, None
    import object_store

    raw = object_store.get_bytes(key)
    if raw is None:
        raise RuntimeError("Staged audio payload was missing from object storage")
    out = dict(payload)
    out.pop("audio_object_key", None)
    out["audio_b64"] = raw.decode("utf-8", errors="replace")
    return out, key


def cleanup_staged_audio(key: Optional[str]) -> None:
    if not key:
        return
    try:
        import object_store

        object_store.delete(str(key))
    except Exception:
        pass
