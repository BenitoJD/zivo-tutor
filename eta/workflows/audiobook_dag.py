"""Native ETA DAG for audiobooks: prepare_i (IO) -> synth_i (IO) -> encode_i (CPU) -> finalize (IO).

Multiple chapters clean and synthesize TTS concurrently on ``zivo-worker-io``;
``zivo-worker-cpu`` only wakes up briefly for local ``ffmpeg`` MP3 encoding.
"""
from __future__ import annotations

import base64
import json
import os
import uuid
from typing import Any, Dict, List, Optional, Tuple

from eta.context import get_cancel_event, get_parent_results
from eta.executions import submit_dag
from eta.models import EtaExecution, JobPriority, JobWorkload
from eta.spec import EtaDagEdge, EtaDagNode, EtaDagSpec
from eta.workflows.common import coerce_execution_id, is_terminal_attempt

NODE_PREPARE = "zivo.dag.audiobook.prepare_io"
NODE_SYNTH = "zivo.dag.audiobook.synth_io"
NODE_ENCODE = "zivo.dag.audiobook.encode_cpu"
NODE_FINALIZE = "zivo.dag.audiobook.finalize_io"


def _load_chapter_row(book_id: int, idx: int) -> Optional[Dict[str, Any]]:
    import audiobooks
    import history_db

    try:
        with history_db._connect() as conn:
            row = conn.execute(
                "SELECT * FROM audiobook_chapters WHERE audiobook_id = %s AND idx = %s",
                (int(book_id), int(idx)),
            ).fetchone()
    except Exception:
        return None
    if not isinstance(row, dict):
        return None
    return audiobooks._row_chapter(row)


def _simple_ctx(cancel_event: Any = None):
    from eta.context import get_deadline_at, get_timeout_event

    deadline_at = get_deadline_at()
    timeout_event = get_timeout_event()

    class _Ctx:
        def __init__(self) -> None:
            self.cancel_event = cancel_event
            self.deadline_at = deadline_at
            self.shutting_down = False

        @property
        def timed_out(self) -> bool:
            return bool(timeout_event is not None and timeout_event.is_set())

        def update_progress(self, *_args, **_kwargs) -> None:
            return None

    return _Ctx()


def handle_audiobook_prepare_io(payload: Dict[str, Any]) -> Dict[str, Any]:
    import audiobooks

    schema = str(payload.get("schema_name") or "public")
    job_id = str(payload.get("job_id") or "")
    book_id = int(payload["book_id"])
    idx = int(payload["idx"])
    pos = int(payload.get("pos") or idx)
    total = max(1, int(payload.get("total") or 1))
    ctx = _simple_ctx(get_cancel_event())

    book = audiobooks.get_book(book_id, include_chapters=True)
    if not book:
        return {"ok": False, "skipped": True, "reason": "book_gone", "book_id": book_id, "idx": idx}
    public_ch = next((c for c in (book.get("chapters") or []) if int(c.get("idx", -1)) == idx), None)
    chapter = _load_chapter_row(book_id, idx) or public_ch
    if not chapter:
        return {"ok": False, "skipped": True, "reason": "chapter_missing", "book_id": book_id, "idx": idx}
    if str(chapter.get("status") or "") == "ready" and chapter.get("audio_file"):
        return {"ok": True, "skipped": True, "already_ready": True, "book_id": book_id, "idx": idx}

    study, effective_source, cleanup_meta, skipped_reason = audiobooks._cleanup_chapter_source(
        book, chapter, idx, pos, total, None, ctx,
    )
    if skipped_reason:
        return {"ok": True, "skipped": True, "reason": str(skipped_reason), "book_id": book_id, "idx": idx}

    narration = effective_source
    needs_adapt = (
        str(book.get("mode") or "verbatim") == "study"
        and not (study or {}).get("narration")
    )
    if needs_adapt:
        audiobooks.update_book(book_id, status="preparing", error="")
        audiobooks.update_chapter(book_id, idx, status="adapting", error="")
        adapt_ch = dict(chapter)
        adapt_ch["source_text"] = effective_source
        study, narration = audiobooks._adapt_source(book, adapt_ch, ctx)
        if not isinstance(study, dict):
            study = {}
        if isinstance(cleanup_meta, dict) and cleanup_meta:
            study["cleanup"] = cleanup_meta
        audiobooks.update_chapter(book_id, idx, study=study, narration_text=narration, status="pending", error="")
    else:
        narration = effective_source or str(chapter.get("source_text") or "")
        audiobooks.update_chapter(book_id, idx, narration_text=narration)

    return {"ok": True, "skipped": False, "book_id": book_id, "idx": idx, "title": str(chapter.get("title") or "")}


def handle_audiobook_synth_io(payload: Dict[str, Any]) -> Dict[str, Any]:
    import audiobooks
    import object_store
    import speech_packs

    parents = get_parent_results()
    prep = next(iter(parents.values()), {}).get("result") or {}
    book_id = int(payload["book_id"])
    idx = int(payload["idx"])
    schema = str(payload.get("schema_name") or "public")
    if prep.get("skipped") or prep.get("failed") or prep.get("ok") is False:
        return {"ok": True, "skipped": True, "book_id": book_id, "idx": idx}

    ctx = _simple_ctx(get_cancel_event())
    book = audiobooks.get_book(book_id, include_chapters=True)
    if not book:
        return {"ok": False, "skipped": True, "reason": "book_gone", "book_id": book_id, "idx": idx}
    public_ch = next((c for c in (book.get("chapters") or []) if int(c.get("idx", -1)) == idx), None)
    chapter = _load_chapter_row(book_id, idx) or public_ch
    if not chapter:
        return {"ok": False, "skipped": True, "reason": "chapter_missing", "book_id": book_id, "idx": idx}
    narration = str(chapter.get("narration_text") or chapter.get("source_text") or "").strip()
    segments = audiobooks.split_segments(narration)
    if not segments:
        msg = f"Chapter {idx + 1} failed: Chapter narration is empty."
        try:
            audiobooks.update_chapter(book_id, idx, status="failed", error=msg)
        except Exception:
            pass
        return {"ok": False, "failed": True, "book_id": book_id, "idx": idx, "error": msg}

    meta_raw = book.get("meta") if isinstance(book.get("meta"), dict) else {}
    lang_tag = str(meta_raw.get("tts_lang") or speech_packs.tts_lang_for(book.get("language")) or speech_packs.DEFAULT_LANG)
    voice = str(book.get("voice") or speech_packs.DEFAULT_VOICE)
    audiobooks.update_book(book_id, status="synthesizing", error="")
    audiobooks.update_chapter(book_id, idx, status="synthesizing", error="")

    import tempfile

    params: Optional[Tuple[int, int, int]] = None
    seg_meta: List[Dict[str, Any]] = []
    fd_pcm, pcm_tmp = tempfile.mkstemp(prefix="zivo_ab_synth_", suffix=".pcm")
    try:
        with os.fdopen(fd_pcm, "wb") as pcm_fh:
            for si, seg in enumerate(segments):
                audiobooks._check_cancel(ctx)
                out = audiobooks._synthesize_segment_with_retry(seg, voice=voice, lang=lang_tag, ctx=ctx)
                audio_b64, _dur, key = audiobooks._normalize_synth_result(out)
                raw = base64.b64decode(audio_b64, validate=False)
                channels, width, rate, frames = audiobooks._wav_params_from_bytes(raw, "segment")
                cur = (channels, width, rate)
                if params is None:
                    params = cur
                elif cur != params:
                    raise RuntimeError("Voice synthesis returned mismatched audio formats.")
                frame_size = max(1, channels * width)
                pcm_fh.write(frames)
                seg_meta.append({
                    "i": si,
                    "text": seg,
                    "chars": len(seg),
                    "duration_sec": round((len(frames) // frame_size) / float(rate), 3),
                    "key": key,
                })

        if params is None:
            raise RuntimeError("Chapter narration produced no audio.")
        pcm_key = f"dag-tmp/audiobooks/{schema}/{book_id}/ch-{idx:03d}.pcm"
        meta_key = f"dag-tmp/audiobooks/{schema}/{book_id}/ch-{idx:03d}.json"
        object_store.put_file(pcm_key, pcm_tmp, content_type="application/octet-stream")
    except Exception as exc:
        try:
            os.remove(pcm_tmp)
        except OSError:
            pass
        if getattr(ctx, "cancel_event", None) is not None and ctx.cancel_event.is_set():
            raise
        if not is_terminal_attempt():
            raise
        msg = audiobooks.clean_inline(
            "Chapter %d failed: %s" % (idx + 1, str(exc)), 240
        )
        try:
            audiobooks.update_chapter(book_id, idx, status="failed", error=msg)
        except Exception:
            pass
        return {"ok": False, "failed": True, "book_id": book_id, "idx": idx, "error": msg}
    else:
        try:
            os.remove(pcm_tmp)
        except OSError:
            pass
    object_store.put_bytes(
        meta_key,
        json.dumps({"params": list(params), "narration": narration, "seg_meta": seg_meta}).encode("utf-8"),
        content_type="application/json",
    )
    return {
        "ok": True,
        "skipped": False,
        "book_id": book_id,
        "idx": idx,
        "pcm_key": pcm_key,
        "meta_key": meta_key,
        "title": str(chapter.get("title") or f"Chapter {idx + 1}"),
    }


def handle_audiobook_encode_cpu(payload: Dict[str, Any]) -> Dict[str, Any]:
    import audiobooks
    import history_db
    import object_store

    parents = get_parent_results()
    synth = next(iter(parents.values()), {}).get("result") or {}
    schema = str(payload.get("schema_name") or "public")
    book_id = int(payload["book_id"])
    idx = int(payload["idx"])
    if synth.get("skipped") or synth.get("failed") or synth.get("ok") is False:
        return {"ok": True, "skipped": True, "book_id": book_id, "idx": idx}

    pcm_key = str(synth.get("pcm_key") or "")
    meta_key = str(synth.get("meta_key") or "")
    bdir = audiobooks.book_dir(schema, book_id)
    bdir.mkdir(parents=True, exist_ok=True)
    pcm_path = bdir / f".dag-ch-{idx:03d}-{uuid.uuid4().hex[:6]}.pcm"
    tmp_wav = bdir / f".dag-ch-{idx:03d}-{uuid.uuid4().hex[:6]}.wav"
    completed = False
    try:
        meta_bytes = object_store.get_bytes(meta_key)
        if not meta_bytes or not object_store.download_file(pcm_key, pcm_path):
            raise RuntimeError(f"Synthesized chapter {idx + 1} audio missing from storage.")
        meta = json.loads(meta_bytes.decode("utf-8"))
        params = tuple(int(x) for x in meta["params"])
        narration = str(meta["narration"])
        seg_meta = list(meta["seg_meta"])
        pcm_bytes = int(pcm_path.stat().st_size)
        frame_size = max(1, params[0] * params[1])
        duration = round((pcm_bytes // frame_size) / float(params[2]), 3) if pcm_bytes else 0.0

        audiobooks._write_wav_from_pcm(pcm_path, tmp_wav, params)
        mp3_path = bdir / audiobooks._chapter_filename(idx, "mp3")
        wav_path = bdir / audiobooks._chapter_filename(idx, "wav")
        audiobooks._safe_unlink(mp3_path)
        audiobooks._safe_unlink(wav_path)
        ok_mp3 = audiobooks.transcode_chapter(tmp_wav, mp3_path, str(synth.get("title") or f"Chapter {idx + 1}"))
        if ok_mp3 and mp3_path.is_file() and mp3_path.stat().st_size > 0:
            final_path = mp3_path
            mime = "audio/mpeg"
            audiobooks._safe_unlink(tmp_wav)
        else:
            audiobooks._safe_unlink(mp3_path)
            os.replace(str(tmp_wav), str(wav_path))
            final_path = wav_path
            mime = "audio/wav"

        if object_store.s3_enabled():
            object_store.put_file(f"audiobooks/{schema}/{book_id}/{final_path.name}", final_path, content_type=mime)

        size = int(final_path.stat().st_size)
        with history_db._connect() as conn:
            conn.execute(
                "UPDATE audiobook_chapters SET status = 'ready', error = '', narration_text = %s, chars = %s, "
                "duration_sec = %s, audio_file = %s, mime = %s, bytes = %s, segments = %s::jsonb, "
                "completed_at = now(), updated_at = now() WHERE audiobook_id = %s AND idx = %s",
                (narration, max(1, len(narration)), duration, final_path.name, mime, size,
                 history_db._jsonb(seg_meta), book_id, idx),
            )
        audiobooks._invalidate_downloads(schema, book_id)
        audiobooks._recalc_book(book_id)
        completed = True
        return {"ok": True, "book_id": book_id, "idx": idx, "audio_file": final_path.name, "duration_sec": duration}
    except Exception as exc:
        if not is_terminal_attempt():
            raise
        msg = audiobooks.clean_inline(
            "Chapter %d failed: %s" % (idx + 1, str(exc)), 240
        )
        try:
            audiobooks.update_chapter(book_id, idx, status="failed", error=msg)
        except Exception:
            pass
        return {"ok": False, "failed": True, "book_id": book_id, "idx": idx, "error": msg}
    finally:
        audiobooks._safe_unlink(pcm_path)
        audiobooks._safe_unlink(tmp_wav)
        if completed or is_terminal_attempt():
            for k in (pcm_key, meta_key):
                if k:
                    try:
                        object_store.delete(k)
                    except Exception:
                        pass


def handle_audiobook_finalize_io(payload: Dict[str, Any]) -> Dict[str, Any]:
    import audiobooks
    import history_db

    schema = str(payload.get("schema_name") or "public")
    job_id = str(payload.get("job_id") or "")
    book_id = int(payload["book_id"])
    final = audiobooks._recalc_book(book_id)
    if not final:
        res = {"ok": False, "book_id": book_id, "status": "deleted", "error": "Audiobook was deleted."}
        import job_service

        raise job_service.JobFailed(res["error"], result=res)
    total_ready = int(final.get("ready_chapters") or 0)
    total_narratable = max(1, int(final.get("total_chapters") or 0))
    if total_ready >= total_narratable:
        with history_db._connect() as conn:
            conn.execute(
                "UPDATE audiobooks SET status = 'ready', error = '', progress = 100, "
                "completed_at = COALESCE(completed_at, now()), updated_at = now() WHERE id = %s",
                (book_id,),
            )
        res = {"ok": True, "book_id": book_id, "status": "ready"}
        return res
    errs = [
        str(c.get("error") or "")
        for c in (final.get("chapters") or [])
        if str(c.get("status") or "") == "failed" and str(c.get("error") or "").strip()
    ]
    detail = (" " + " ".join(errs[:3])[:320]) if errs else ""
    msg = f"Audiobook partly ready ({total_ready} of {total_narratable} chapters).{detail} Press Retry to continue."
    audiobooks._mark_failed(book_id, None, msg)
    res = {"ok": False, "book_id": book_id, "error_code": "audiobook_incomplete", "error": msg}
    import job_service

    raise job_service.JobFailed(msg, result=res)


def submit_audiobook_dag(schema: str, job_id: str, payload: Dict[str, Any], *, conn: Any = None,
                         execution_id: Any = None, dedupe_key: str = "") -> Optional[EtaExecution]:
    import audiobooks

    book_id = int((payload or {}).get("book_id") or 0)
    if book_id <= 0:
        return None
    book = audiobooks.get_book(book_id, include_chapters=True)
    chapters = list((book or {}).get("chapters") or [])
    if not chapters:
        return None

    nodes: List[EtaDagNode] = []
    edges: List[EtaDagEdge] = []
    total = len(chapters)
    encode_keys: List[str] = []
    for pos, ch in enumerate(chapters):
        idx = int(ch.get("idx", pos))
        kp = f"prep-{idx}"
        ks = f"synth-{idx}"
        ke = f"encode-{idx}"
        base = {"schema_name": schema, "job_id": job_id, "book_id": book_id, "idx": idx, "pos": pos, "total": total}
        nodes.append(EtaDagNode(key=kp, name=NODE_PREPARE, payload=base, workload=JobWorkload.io, max_attempts=2))
        nodes.append(EtaDagNode(key=ks, name=NODE_SYNTH, payload=base, workload=JobWorkload.io, max_attempts=2))
        nodes.append(EtaDagNode(key=ke, name=NODE_ENCODE, payload=base, workload=JobWorkload.cpu, max_attempts=2))
        edges.append(EtaDagEdge(kp, ks))
        edges.append(EtaDagEdge(ks, ke))
        encode_keys.append(ke)

    nodes.append(EtaDagNode(
        key="finalize",
        name=NODE_FINALIZE,
        payload={"schema_name": schema, "job_id": job_id, "book_id": book_id},
        workload=JobWorkload.io,
        max_attempts=2,
        dedupe_key=dedupe_key or None,
    ))
    for ke in encode_keys:
        edges.append(EtaDagEdge(ke, "finalize"))

    spec = EtaDagSpec(
        name=f"zivo.audiobook_build:{book_id}:{job_id[:8]}",
        priority=JobPriority.LOW,
        nodes=nodes,
        edges=edges,
    )
    return submit_dag(spec=spec, conn=conn, schema_name=schema,
                      execution_id=coerce_execution_id(job_id, execution_id))
