"""Native ETA IO fan-out DAG for audio lessons: synth-i (IO) -> finalize (IO).

Audio lessons are purely cloud TTS synthesis plus DB chapter-mark aggregation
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
from eta.workflows.common import (
    finish_legacy_job,
    is_terminal_attempt,
    mark_legacy_running,
    update_legacy_progress,
)

NODE_SYNTH = "zivo.dag.audio_lesson.synth_io"
NODE_FINALIZE = "zivo.dag.audio_lesson.finalize_io"


def _synthesize_segment_via_io(text: str, *, voice: str, lang: str) -> Any:
    import audio_lessons

    if audio_lessons.synthesize_text is not audio_lessons._default_synthesize_text:
        return audio_lessons.synthesize_text(text, voice=voice, lang=lang)
    import cloud_speech
    import tts_cache
    from eta.workflows.async_ops import _synthesize_and_cache, normalize_tts_request

    if not cloud_speech.tts_available():
        raise RuntimeError("DEEPINFRA_API_KEY is not set; audio synthesis is unavailable.")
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
    seg = dict(payload.get("segment") or {})
    language = str(payload.get("language") or speech_packs.DEFAULT_LANG)

    mark_legacy_running(schema, job_id)
    try:
        out = _synthesize_segment_via_io(
            str(seg.get("text") or ""),
            voice=str(seg.get("voice") or speech_packs.DEFAULT_VOICE),
            lang=str(seg.get("lang") or speech_packs.tts_lang_for(language) or speech_packs.DEFAULT_LANG),
        )
        audio, duration, key, timing = audio_lessons._normalize_synth_result(out)
        seg["audio_b64"] = audio
        seg["duration_sec"] = round(duration, 3)
        seg["key"] = key
        seg["timing"] = timing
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
            finish_legacy_job(schema, job_id, "failed", error=str(exc)[:300])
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

    update_legacy_progress(schema, job_id, 95, stage="finalizing")
    try:
        row = audio_lessons.get_lesson(lesson_id, include_segments=False)
        if not row:
            res = {"ok": True, "lesson_id": lesson_id, "deleted": True}
            finish_legacy_job(schema, job_id, "ready", result=res)
            return res

        by_i: Dict[int, Dict[str, Any]] = {}
        for seg in cached_segments:
            if seg.get("i") is not None:
                by_i[int(seg["i"])] = seg
        for info in get_parent_results().values():
            parent_res = info.get("result") or {}
            seg = parent_res.get("segment")
            if isinstance(seg, dict) and seg.get("i") is not None:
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
        finish_legacy_job(schema, job_id, "ready", result=res)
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
        finish_legacy_job(schema, job_id, "failed", error=str(exc)[:300])
        raise


def submit_audio_lesson_dag(
    schema: str,
    job_id: str,
    payload: Dict[str, Any],
    *,
    conn: Any = None,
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
            reused["audio_b64"] = prev["audio_b64"]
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
        name=f"audio_lesson:{lesson_id}:{job_id[:8]}",
        priority=JobPriority.MEDIUM,
        nodes=nodes,
        edges=edges,
    )
    return submit_dag(spec=spec, conn=conn, schema_name=schema)
