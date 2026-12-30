"""Native ETA IO fan-out DAG for audio lessons: synth-i (IO) -> finalize (IO).

Audio lessons run on-device NeuTTS Mini 1 synthesis plus DB chapter-mark aggregation
(no ffmpeg subprocesses), so every segment fans out concurrently across
``zivo-worker-io`` replicas and ``finalize`` writes the assembled row once
(avoiding lost-update races on the JSONB segments array).
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from eta.context import get_parent_results
from eta.executions import submit_dag
from eta.models import EtaExecution, JobPriority, JobWorkload
from eta.spec import EtaDagEdge, EtaDagNode, EtaDagSpec
from eta.workflows.common import coerce_execution_id, is_terminal_attempt

NODE_SYNTH = "zivo.dag.audio_lesson.synth_io"
NODE_FINALIZE = "zivo.dag.audio_lesson.finalize_io"


def _synthesize_segment_via_io(text: str, *, voice: str, lang: str) -> Any:
    import audio_lessons

    if audio_lessons.synthesize_text is not audio_lessons._default_synthesize_text:
        return audio_lessons.synthesize_text(text, voice=voice, lang=lang)
    import local_tts
    import tts_cache
    from eta.workflows.async_ops import _synthesize_and_cache, normalize_tts_request

    if not local_tts.tts_available():
        raise RuntimeError(local_tts.unavailable_reason() or "On-device speech synthesis is unavailable.")
    req = normalize_tts_request(text, speed=1.0, voice=voice, lang=lang)
    meta = _synthesize_and_cache(req)
    cached = tts_cache.get_cached(meta["key"])
    if not cached or not cached.get("audio_b64"):
        raise RuntimeError("Voice synthesis returned no audio.")
    return {
        "audio_b64": cached["audio_b64"],
        "adur": cached.get("duration") or meta.get("audio_sec") or 0.0,
        "key": meta["key"],
        "timing": cached.get("speech_timing"),
    }


def handle_audio_lesson_synth_io(payload: Dict[str, Any]) -> Dict[str, Any]:
    import audio_lessons
    import speech_packs

    schema = str(payload.get("schema_name") or "public")
    job_id = str(payload.get("job_id") or "")
    lesson_id = int(payload.get("lesson_id") or 0)
    seg = dict(payload.get("segment") or {})
    language = str(payload.get("language") or speech_packs.DEFAULT_LANG)

    try:
        out = _synthesize_segment_via_io(
            str(seg.get("text") or ""),
            voice=str(seg.get("voice") or speech_packs.DEFAULT_VOICE),
            lang=str(seg.get("lang") or speech_packs.tts_lang_for(language) or speech_packs.DEFAULT_LANG),
        )
        audio, duration, key, timing = audio_lessons._normalize_synth_result(out)
        import object_store
        seg_index = int(seg.get("i") or 0)
        audio_key = f"dag-tmp/audio_lessons/{schema}/{lesson_id or job_id}/seg-{seg_index}.b64"
        object_store.put_bytes(audio_key, str(audio or "").encode("utf-8"), content_type="text/plain")
        seg["duration_sec"] = round(duration, 3)
        seg["key"] = key
        seg["timing"] = timing
        seg["audio_object_key"] = audio_key
        return {"ok": True, "segment": seg}
    except Exception as exc:
        if is_terminal_attempt():
            lesson_id = int(payload.get("lesson_id") or 0)
            if lesson_id > 0:
                try:
                    audio_lessons._update_row(
                        lesson_id,
                        status="failed",
                        error=("Audio synthesis failed: " + str(exc))[:300],
                    )
                except Exception:
                    pass
        raise


def handle_audio_lesson_finalize_io(payload: Dict[str, Any]) -> Dict[str, Any]:
    import audio_lessons

    schema = str(payload.get("schema_name") or "public")
    job_id = str(payload.get("job_id") or "")
    lesson_id = int(payload.get("lesson_id") or 0)
    cached_segments: List[Dict[str, Any]] = [
        dict(s) for s in (payload.get("cached_segments") or []) if isinstance(s, dict)
    ]
    total_expected = int(payload.get("total_segments") or 0)

    parent_results = list(get_parent_results().values())
    object_keys = [
        str((info.get("result") or {}).get("segment", {}).get("audio_object_key") or "")
        for info in parent_results
        if isinstance(info.get("result"), dict)
    ]
    completed = False
    try:
        import object_store

        row = audio_lessons.get_lesson(lesson_id, include_segments=True)
        if not row:
            res = {"ok": True, "lesson_id": lesson_id, "deleted": True}
            return res

        by_i: Dict[int, Dict[str, Any]] = {}
        for existing_seg in (row.get("segments") or []):
            if isinstance(existing_seg, dict) and existing_seg.get("i") is not None:
                by_i[int(existing_seg["i"])] = dict(existing_seg)
        for seg in cached_segments:
            if seg.get("i") is None:
                continue
            idx = int(seg["i"])
            base = dict(by_i.get(idx) or {})
            for k, v in seg.items():
                if k == "audio_object_key":
                    continue
                if k == "audio_b64" and not v and base.get("audio_b64"):
                    continue
                base[k] = v
            by_i[idx] = base
        for info in parent_results:
            parent_res = info.get("result") or {}
            seg = parent_res.get("segment")
            if not isinstance(seg, dict) or seg.get("i") is None:
                continue
            seg = dict(seg)
            audio_key = str(seg.pop("audio_object_key", "") or "")
            if audio_key:
                raw_audio = object_store.get_bytes(audio_key)
                if raw_audio is None:
                    raise RuntimeError("Missing synthesized audio segment in object storage")
                seg["audio_b64"] = raw_audio.decode("utf-8", errors="replace")
            by_i[int(seg["i"])] = seg

        segments = [by_i[k] for k in sorted(by_i.keys())]
        if not segments or (total_expected and len(segments) < total_expected):
            raise RuntimeError("Incomplete audio lesson segments")

        chapters: List[Dict[str, Any]] = []
        acc = 0.0
        total_dur = 0.0
        by_ch: Dict[int, Dict[str, Any]] = {}
        for seg in segments:
            dur = float(seg.get("duration_sec") or 0.0)
            total_dur += dur
            ci = int(seg.get("chapter_index") or 0)
            start = acc
            end = acc + dur
            acc = end
            mark = by_ch.get(ci)
            if mark is None:
                mark = {
                    "index": ci,
                    "title": seg.get("chapter_title") or ("Part %d" % (ci + 1)),
                    "first_segment": int(seg["i"]),
                    "start_sec": round(start, 3),
                    "end_sec": round(end, 3),
                    "segment_count": 0,
                }
                by_ch[ci] = mark
            mark["end_sec"] = round(end, 3)
            mark["segment_count"] = int(mark.get("segment_count") or 0) + 1
        for ci in sorted(by_ch.keys()):
            chapters.append(by_ch[ci])

        audio_lessons._update_row(
            lesson_id,
            segments=segments,
            chapters=chapters,
            duration_sec=round(total_dur, 3),
            progress=100,
            status="ready",
            error="",
            completed_at=True,
        )
        res = {
            "ok": True,
            "lesson_id": lesson_id,
            "status": "ready",
            "duration_sec": round(total_dur, 3),
            "segment_count": len(segments),
        }
        completed = True
        return res
    except Exception as exc:
        try:
            audio_lessons._update_row(
                lesson_id,
                status="failed",
                error=("Audio synthesis failed: " + str(exc))[:300],
            )
        except Exception:
            pass
        raise
    finally:
        if completed or is_terminal_attempt():
            for key in object_keys:
                if not key:
                    continue
                try:
                    object_store.delete(key)
                except Exception:
                    pass


def submit_audio_lesson_dag(
    schema: str,
    job_id: str,
    payload: Dict[str, Any],
    *,
    conn: Any = None,
    execution_id: Any = None,
    dedupe_key: str = "",
) -> Optional[EtaExecution]:
    import audio_lessons
    import speech_packs
    import tenant

    try:
        lesson_id = int((payload or {}).get("lesson_id") or 0)
    except (TypeError, ValueError):
        return None
    if lesson_id <= 0:
        return None

    tokens = tenant.activate(schema, None)
    try:
        row = audio_lessons.get_lesson(lesson_id)
        if not row or row.get("status") == "ready":
            return None
        script = audio_lessons.validate_script(row.get("script") or {})
        language = speech_packs.normalize_language(row.get("language"))
        segments = audio_lessons.build_tts_segments(
            script, row.get("voice_a"), row.get("voice_b"), language
        )
    except Exception:
        return None
    finally:
        tenant.reset(tokens)

    if not segments:
        return None

    existing_by_i: Dict[int, Dict[str, Any]] = {}
    for es in (row.get("segments") if isinstance(row.get("segments"), list) else []):
        if isinstance(es, dict) and es.get("audio_b64") and es.get("i") is not None:
            try:
                existing_by_i[int(es["i"])] = es
            except (TypeError, ValueError):
                pass

    cached_segments: List[Dict[str, Any]] = []
    pending_segments: List[Dict[str, Any]] = []
    for seg in segments:
        prev = existing_by_i.get(int(seg["i"])) if seg.get("i") is not None else None
        if prev and prev.get("text") == seg.get("text") and prev.get("voice") == seg.get("voice"):
            reused = dict(seg)
            # Audio stays in the lesson row; ETA payloads only carry metadata.
            reused["duration_sec"] = round(float(prev.get("duration_sec") or 0.0), 3)
            reused["key"] = prev.get("key")
            reused["timing"] = prev.get("timing")
            cached_segments.append(reused)
        else:
            pending_segments.append(seg)

    nodes: List[EtaDagNode] = []
    edges: List[EtaDagEdge] = []
    for seg in pending_segments:
        node_key = f"synth-{int(seg['i'])}"
        nodes.append(
            EtaDagNode(
                key=node_key,
                name=NODE_SYNTH,
                workload=JobWorkload.io,
                priority=JobPriority.MEDIUM,
                max_attempts=2,
                payload={
                    "schema_name": schema,
                    "job_id": job_id,
                    "lesson_id": lesson_id,
                    "language": language,
                    "segment": seg,
                },
            )
        )
        edges.append(EtaDagEdge(node_key, "finalize"))

    nodes.append(
        EtaDagNode(
            key="finalize",
            name=NODE_FINALIZE,
            workload=JobWorkload.io,
            priority=JobPriority.MEDIUM,
            max_attempts=2,
            dedupe_key=dedupe_key or None,
            payload={
                "schema_name": schema,
                "job_id": job_id,
                "lesson_id": lesson_id,
                "cached_segments": cached_segments,
                "total_segments": len(segments),
            },
        )
    )
    spec = EtaDagSpec(
        name=f"zivo.audio_lesson:{lesson_id}:{job_id[:8]}",
        priority=JobPriority.MEDIUM,
        nodes=nodes,
        edges=edges,
    )
    return submit_dag(spec=spec, conn=conn, schema_name=schema,
                      execution_id=coerce_execution_id(job_id, execution_id))
