#!/usr/bin/env python3
"""Durable job_runner handlers for studio generation, diagrams and hint pre-generation.

All Pi work runs through the tenant ``jobs`` table (job_runner): diagram illustrator
jobs, Notes studio generation, Diagrams studio generation/refine and first-rung hint
pre-generation. Handlers resolve the product helpers from tutor_app at call time so
test monkeypatches and runtime configuration stay authoritative.
"""
from __future__ import annotations

import inspect
import threading
import time
from typing import Any, Dict, Optional

import diagrams_studio
import history_db
import job_runner
import learning_blocks
import mnemonic_db
import notes_studio
import number_memory
import remediation
import tenant

HANDLER_KINDS = (
    "diagram",
    "notes_generate",
    "diagram_studio_generate",
    "diagram_studio_refine",
    "pregen_hint",
    "quiz_pack_generate",
    "mnemonic_weave",
)

_HANDLER_LOCK = threading.Lock()
_REGISTERED = False


def _app():
    import tutor_app
    return tutor_app


def _supports_kwarg(fn: Any, name: str) -> bool:
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return False
    for param in sig.parameters.values():
        if param.kind == inspect.Parameter.VAR_KEYWORD:
            return True
        if param.name == name and param.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD,
                                                 inspect.Parameter.KEYWORD_ONLY):
            return True
    return False


def call_runner(fn: Any, prompt: str, *, thinking: Optional[str] = None,
                cancel_event: Any = None, deadline_at: Any = None) -> Dict[str, Any]:
    """Call one isolated Pi runner, forwarding optional cancel/timeout kwargs only when supported."""
    kwargs: Dict[str, Any] = {}
    if thinking is not None:
        kwargs["thinking"] = thinking
    if cancel_event is not None and _supports_kwarg(fn, "cancel_event"):
        kwargs["cancel_event"] = cancel_event
    if deadline_at is not None:
        remaining = None
        try:
            remaining = max(0.05, float(deadline_at.timestamp()) - time.time())
        except Exception:
            remaining = None
        if remaining is not None:
            if _supports_kwarg(fn, "timeout"):
                kwargs["timeout"] = remaining
            elif _supports_kwarg(fn, "timeout_sec"):
                kwargs["timeout_sec"] = remaining
    try:
        return fn(prompt, **kwargs)
    except TypeError as exc:
        msg = str(exc)
        optional = [k for k in kwargs if k != "thinking"]
        if optional and "unexpected keyword argument" in msg and any(("'" + k + "'") in msg for k in optional):
            for k in optional:
                kwargs.pop(k, None)
            return fn(prompt, **kwargs)
        raise


def _clean_json(value: Any) -> Any:
    import json
    return json.loads(json.dumps(value, ensure_ascii=False, default=str))


# ---------------------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------------------

def _handle_diagram(schema: str, payload: Any, ctx: Any) -> Dict[str, Any]:
    app = _app()
    data = payload if isinstance(payload, dict) else {}
    sid = str(data.get("sid") or "")
    message_id = data.get("message_id")
    try:
        mid = int(message_id) if message_id is not None and not isinstance(message_id, bool) else None
    except (TypeError, ValueError):
        mid = None
    question = str(data.get("question") or "")
    explanation = str(data.get("explanation") or "")
    quiz = data.get("quiz") if isinstance(data.get("quiz"), dict) else None
    rough_svg = data.get("rough_svg") if isinstance(data.get("rough_svg"), str) else None
    raw_reply = data.get("raw_reply") if isinstance(data.get("raw_reply"), str) else None
    recovery = bool(data.get("recovery"))
    style = "cartoon" if str(data.get("style") or "").strip().lower() == "cartoon" else "clean"
    cancel_event = getattr(ctx, "cancel_event", None)
    job_id = str(getattr(ctx, "job_id", "") or "")
    t0 = time.time()
    res: Dict[str, Any] = {}
    try:
        if cancel_event is not None and cancel_event.is_set():
            res = {"ok": False, "cancelled": True, "error": "cancelled"}
        else:
            kwargs: Dict[str, Any] = {}
            if cancel_event is not None and _supports_kwarg(app.generate_diagram, "cancel_event"):
                kwargs["cancel_event"] = cancel_event
            if style == "cartoon" and _supports_kwarg(app.generate_diagram, "style"):
                kwargs["style"] = "cartoon"
            res = app.generate_diagram(
                question=question, explanation=explanation, quiz=quiz,
                rough_svg=rough_svg, raw_reply=raw_reply, recovery=recovery, **kwargs,
            ) or {}
    except Exception as e:
        res = {"ok": False, "error": str(e)[:400]}
    elapsed = round(time.time() - t0, 2)
    usage = res.get("usage") or (res.get("run") or {}).get("usage")
    cache = res.get("cache") or (res.get("run") or {}).get("cache")
    cancelled = bool(res.get("cancelled")) or (cancel_event is not None and cancel_event.is_set())
    if cancelled:
        if mid is not None:
            try:
                history_db.update_message_diagram(mid, rough_svg, ("llm" if rough_svg else None))
            except Exception as e:
                print("[db] diagram update failed message=%s: %r" % (mid, e), flush=True)
        print("[pi] job %s cancelled in %.1fs" % (job_id, elapsed), flush=True)
        try:
            app.emit_event("diagram_finished", {
                "job_id": job_id, "status": "cancelled",
                "engine": "llm" if rough_svg else None,
                "elapsed": elapsed, "message_id": mid,
            })
        except Exception:
            pass
        raise RuntimeError("diagram job cancelled")
    ok = bool(res.get("ok"))
    if mid is not None:
        try:
            if ok and res.get("svg"):
                history_db.update_message_diagram(mid, res["svg"], "pi")
            else:
                history_db.update_message_diagram(mid, rough_svg, ("llm" if rough_svg else None))
        except Exception as e:
            print("[db] diagram update failed message=%s: %r" % (mid, e), flush=True)
    if ok and res.get("svg"):
        note = ("The diagram in your previous reply was redrawn by the illustrator for display. "
                "Here is the final SVG shown to the learner; keep follow-up explanations consistent with it:\n"
                + res["svg"])
        persisted_meta = None
        try:
            with app.SESS_LOCK:
                sess = app.sessions.get(app._tkey(sid))
                if sess is not None:
                    notes = list(sess.get("pending_notes") or []) if isinstance(sess.get("pending_notes"), list) else []
                    notes = (notes + [note])[-8:]
                    sess["pending_notes"] = notes
                    persisted_meta = {
                        "last_effort": sess.get("last_effort"),
                        "last_diagram_turn": sess.get("last_diagram_turn"),
                        "last_compaction": sess.get("last_compaction"),
                        "pending_notes": notes,
                        "turn": sess.get("turn"),
                        "persona": sess.get("persona") or "default",
                    }
        except Exception:
            pass
        if sid:
            try:
                if persisted_meta is None:
                    existing = history_db.get_session_meta(sid)
                    if existing:
                        base = existing.get("metadata") if isinstance(existing.get("metadata"), dict) else {}
                        persisted_meta = dict(base)
                        notes = list(persisted_meta.get("pending_notes") or []) if isinstance(persisted_meta.get("pending_notes"), list) else []
                        persisted_meta["pending_notes"] = (notes + [note])[-8:]
                        persisted_meta.setdefault("persona", "default")
                if persisted_meta is not None:
                    history_db.update_session_meta(sid, persisted_meta)
            except Exception as _meta_err:
                print("[pi] diagram note persist failed session=%s: %r" % (sid, _meta_err), flush=True)
    err = None if ok else str(res.get("error") or "diagram failed")[:500]
    try:
        app.emit_event("diagram_finished", {
            "job_id": job_id, "status": "ready" if ok else "failed",
            "engine": "pi" if ok else ("llm" if rough_svg else None),
            "elapsed": elapsed, "message_id": mid, "error": err[:200] if err else None,
        })
    except Exception:
        pass
    toks = ""
    if cache:
        toks = " | tokens input=%d cacheRead=%d cacheWrite=%d output=%d reasoning=%d hit=%.1f%%" % (
            cache.get("input_tokens", 0), cache.get("cache_read_tokens", 0), cache.get("cache_write_tokens", 0),
            cache.get("output_tokens", 0), cache.get("reasoning_tokens", 0), cache.get("cache_hit_rate", 0.0))
    print("[pi] job %s %s in %.1fs%s%s" % (
        job_id, "ready" if ok else "failed -> fallback", elapsed, toks,
        "" if ok else (" (" + str(res.get("error"))[:200] + ")")), flush=True)
    result = {
        "ok": ok,
        "diagram": res.get("svg") if ok else rough_svg,
        "engine": "pi" if ok else ("llm" if rough_svg else None),
        "error": err,
        "elapsed": elapsed,
        "usage": usage,
        "cache": cache,
    }
    if not ok:
        raise job_runner.JobFailed(err or "diagram failed", result=result)
    return result


def _handle_notes(schema: str, payload: Any, ctx: Any) -> Dict[str, Any]:
    app = _app()
    data = payload if isinstance(payload, dict) else {}
    opts = notes_studio.normalize_options(data.get("mode"), data.get("style"), data.get("paper"), data.get("kind"))
    source_kind = str(data.get("source_kind") or "text").strip().lower()
    if source_kind not in ("youtube", "text", "document"):
        raise RuntimeError("invalid notes source_kind")
    source_text = notes_studio.normalize_source_text(data.get("source_text") or "")
    if not source_text:
        raise RuntimeError("notes source is empty")
    source_label = str(data.get("source_label") or "")[:180]
    source_url = str(data.get("source_url") or "")
    source_document_id = data.get("source_document_id") or None
    focus = data.get("focus") or ""
    if focus:
        import source_ingest
        source_text = notes_studio.normalize_source_text(
            source_ingest.apply_focus(source_text, focus, 40000))
    prompt = notes_studio.build_prompt(
        source_text=source_text, source_kind=source_kind, source_label=source_label,
        source_url=source_url, mode=opts["mode"], kind=opts["kind"], style=opts["style"], paper=opts["paper"],
    )
    try:
        r = call_runner(
            app.run_notes_architect, prompt,
            thinking=notes_studio.thinking_for(opts["mode"], opts["kind"]),
            cancel_event=getattr(ctx, "cancel_event", None),
            deadline_at=getattr(ctx, "deadline_at", None),
        )
    except Exception as e:
        raise RuntimeError("Notes studio failed: " + str(e)[:280])
    try:
        parsed = notes_studio.parse_studio_reply((r or {}).get("text") or "", opts["kind"])
    except ValueError:
        raise RuntimeError("Notes studio returned unusable notes. Please try again.")
    if opts["kind"] == "quiz" and isinstance(parsed.get("questions"), list):
        parsed["questions"] = [learning_blocks.shuffle_quiz_options(q) for q in parsed["questions"]]
    try:
        note = history_db.save_note(
            title=parsed["title"], subtitle=parsed.get("subtitle") or "", source_kind=source_kind,
            source_label=source_label, source_url=source_url, source_document_id=source_document_id,
            mode=opts["mode"], style=opts["style"], paper=opts["paper"], kind=opts["kind"], content=parsed,
        )
    except Exception as e:
        raise RuntimeError("History database unavailable: " + str(e)[:220])
    if source_document_id:
        try:
            history_db.touch_documents([source_document_id])
        except Exception:
            pass
    seconds = round(float((r or {}).get("seconds") or 0.0), 2)
    return {"ok": True, "note": note, "seconds": seconds}


def _diagram_pi_call(app: Any, prompt: str, *, diagram_type: str, preset: str, fallback_title: str,
                     thinking: Optional[str], ctx: Any):
    kwargs: Dict[str, Any] = {
        "diagram_type": diagram_type, "preset": preset,
        "fallback_title": fallback_title, "thinking": thinking,
    }
    cancel = getattr(ctx, "cancel_event", None)
    deadline = getattr(ctx, "deadline_at", None)
    if cancel is not None and _supports_kwarg(app._diagram_pi_checked, "cancel_event"):
        kwargs["cancel_event"] = cancel
    if deadline is not None and _supports_kwarg(app._diagram_pi_checked, "deadline_at"):
        kwargs["deadline_at"] = deadline
    try:
        return app._diagram_pi_checked(prompt, **kwargs)
    except app._DiagramPiFailure as e:
        raise RuntimeError("Diagrams studio failed: " + str(e)[:280])
    except app._DiagramReplyFailure as e:
        raise RuntimeError("Diagrams studio returned an unusable diagram. Please try again.")


def _diagram_cartoon_call(app: Any, *, question: str, explanation: str, fallback_title: str,
                          ctx: Any, stored_prompt: str = "", instruction: Optional[str] = None,
                          rough_svg: Optional[str] = None):
    """Run the cartoon Pi illustrator for one Diagrams studio generation or refinement."""
    kwargs: Dict[str, Any] = {
        "question": str(question or ""),
        "explanation": str(explanation or ""),
        "style": "cartoon",
    }
    if instruction:
        kwargs["instruction"] = str(instruction)
    if rough_svg:
        kwargs["rough_svg"] = str(rough_svg)
    cancel = getattr(ctx, "cancel_event", None)
    if cancel is not None and _supports_kwarg(app.generate_diagram, "cancel_event"):
        kwargs["cancel_event"] = cancel
    try:
        res = app.generate_diagram(**kwargs) or {}
    except Exception as e:
        raise RuntimeError("Cartoon explainer failed: " + str(e)[:280])
    if res.get("cancelled"):
        raise RuntimeError("Cartoon explainer cancelled")
    if not res.get("ok"):
        raise RuntimeError("Cartoon explainer failed: " + str(res.get("error") or "no valid SVG produced")[:280])
    try:
        spec = diagrams_studio.cartoon_spec(
            fallback_title, res.get("svg"), prompt=stored_prompt,
        )
    except ValueError as e:
        raise RuntimeError("Cartoon explainer failed: " + str(e)[:280])
    return spec, float(res.get("elapsed") or 0.0)


def _handle_diagram_studio_generate(schema: str, payload: Any, ctx: Any) -> Dict[str, Any]:
    app = _app()
    data = payload if isinstance(payload, dict) else {}
    prompt = str(data.get("prompt") or "")
    diagram_type = str(data.get("diagram_type") or "architecture")
    preset = str(data.get("preset") or "classic")
    fallback_title = str(data.get("fallback_title") or "Untitled diagram")
    stored_prompt = str(data.get("stored_prompt") or "")
    source_kind = str(data.get("source_kind") or "prompt")
    source_label = str(data.get("source_label") or "")
    source_ref = str(data.get("source_ref") or "")
    document_id = data.get("document_id") or None
    thinking = str(data.get("thinking") or "") or None
    if preset == "cartoon":
        c_question = str(data.get("cartoon_question") or stored_prompt or fallback_title or "")
        c_explanation = str(data.get("cartoon_explanation") or prompt or "")
        spec, seconds = _diagram_cartoon_call(
            app, question=c_question, explanation=c_explanation,
            fallback_title=fallback_title, ctx=ctx, stored_prompt=stored_prompt,
        )
    else:
        spec, seconds = _diagram_pi_call(
            app, prompt, diagram_type=diagram_type, preset=preset,
            fallback_title=fallback_title, thinking=thinking, ctx=ctx)
    try:
        diagram = history_db.save_diagram(
            title=spec["meta"]["title"], diagram_type=diagram_type, preset=preset,
            prompt=stored_prompt, source_kind=source_kind, source_label=source_label,
            source_ref=source_ref, spec=spec,
        )
    except Exception as e:
        raise RuntimeError("History database unavailable: " + str(e)[:220])
    if document_id:
        try:
            history_db.touch_documents([document_id])
        except Exception:
            pass
    return {"ok": True, "diagram": diagram, "seconds": round(float(seconds or 0.0), 2)}


def _handle_diagram_studio_refine(schema: str, payload: Any, ctx: Any) -> Dict[str, Any]:
    app = _app()
    data = payload if isinstance(payload, dict) else {}
    diagram_id = data.get("diagram_id")
    instruction = str(data.get("instruction") or "")
    prompt = str(data.get("prompt") or "")
    diagram_type = str(data.get("diagram_type") or "architecture")
    preset = str(data.get("preset") or "classic")
    fallback_title = str(data.get("fallback_title") or "Untitled diagram")
    thinking = str(data.get("thinking") or "") or None
    existing = history_db.get_diagram(diagram_id)
    if not existing:
        raise RuntimeError("diagram not found")
    is_cartoon_existing = diagrams_studio.is_cartoon_diagram(existing) or preset == "cartoon"
    if is_cartoon_existing:
        existing_spec = existing.get("spec") if isinstance(existing.get("spec"), dict) else {}
        prev_svg = str(existing_spec.get("svg") or "")
        original_prompt = str(data.get("original_prompt") or existing_spec.get("prompt") or existing.get("prompt") or "")
        c_question = str(data.get("cartoon_question") or instruction or "Refine this cartoon explainer")
        c_explanation = str(data.get("cartoon_explanation") or (
            "Revise the previous cartoon explainer illustration for the learner refinement request. "
            "Keep its good idea, accurate facts and friendly characters, and change only what the learner asks for."
        ))
        spec, seconds = _diagram_cartoon_call(
            app, question=c_question, explanation=c_explanation,
            fallback_title=fallback_title, ctx=ctx,
            stored_prompt=original_prompt or instruction,
            instruction=instruction, rough_svg=prev_svg or None,
        )
        preset_out = "cartoon"
    else:
        spec, seconds = _diagram_pi_call(
            app, prompt, diagram_type=diagram_type, preset=preset,
            fallback_title=fallback_title, thinking=thinking, ctx=ctx)
        preset_out = existing.get("preset") or "classic"
    try:
        updated = history_db.update_diagram(
            diagram_id, title=spec["meta"]["title"], preset=preset_out,
            prompt=instruction, spec=spec,
        )
    except Exception as e:
        raise RuntimeError("History database unavailable: " + str(e)[:220])
    if not updated:
        raise RuntimeError("diagram not found")
    return {"ok": True, "diagram": updated, "seconds": round(float(seconds or 0.0), 2)}


def _handle_pregen_hint(schema: str, payload: Any, ctx: Any) -> Dict[str, Any]:
    app = _app()
    data = payload if isinstance(payload, dict) else {}
    item_id = data.get("item_id")
    if item_id is None or isinstance(item_id, bool):
        return {"ok": True, "saved": False}
    try:
        item = history_db.get_quiz_item_internal(item_id=item_id)
        if not item:
            return {"ok": True, "saved": False}
        cached = history_db.get_quiz_hints(item_id=item["id"])
        hints = cached.get("hints") or []
        if hints and hints[0]:
            return {"ok": True, "saved": False, "cached": True}
        if not app.pi_hint_available():
            return {"ok": True, "saved": False}
        quiz = {"question": item.get("question") or "", "options": item.get("options") or [],
                "answer": item.get("answer"), "explanation": item.get("explanation") or ""}
        prompt = remediation.hint_prompt(quiz, 1, wrong_pick=None, prior_hints=[])
        t = time.time()
        out = call_runner(
            app.run_hint_coach, prompt,
            cancel_event=getattr(ctx, "cancel_event", None),
            deadline_at=getattr(ctx, "deadline_at", None),
        )
        raw = (out or {}).get("text")
        if not raw:
            return {"ok": True, "saved": False}
        parsed = remediation.parse_hint(raw, quiz, 1)
        hint = parsed.get("hint")
        if not hint or parsed.get("fallback"):
            return {"ok": True, "saved": False}
        saved = history_db.save_quiz_hint(item_id=item["id"], rung=1, hint=hint)
        print("[pregen] hint rung 1 ready item=%s in %.2fs cached=%s" % (
            item["id"], time.time() - t, bool((saved or {}).get("cached"))), flush=True)
        return {"ok": True, "saved": True, "item_id": int(item["id"]),
                "cached": bool((saved or {}).get("cached"))}
    except Exception as e:
        print("[pregen] hint pre-generation failed item=%s: %r" % (item_id, e), flush=True)
        raise


def _handle_quiz_pack_generate(schema: str, payload: Any, ctx: Any) -> Dict[str, Any]:
    app = _app()
    import quiz_packs as quiz_packs_mod

    data = payload if isinstance(payload, dict) else {}
    source_text = str(data.get("source_text") or "").strip()
    if not source_text:
        raise job_runner.JobFailed("Attach a document or provide study text first.")
    count = max(1, min(int(data.get("count") or 5), quiz_packs_mod.MAX_PACK_ITEMS))
    topic = str(data.get("topic") or "").strip()[:100]
    title_req = str(data.get("title") or "").strip()[:120]
    difficulty = str(data.get("difficulty") or "standard").strip().lower()
    ids = [str(x) for x in (data.get("document_ids") or []) if isinstance(x, str) and x.strip()]
    source_name = str(data.get("source_name") or "typed notes")[:200]
    if not app.pi_quiz_pack_available():
        raise job_runner.JobFailed("Quiz pack generation unavailable: Pi binary, prompt, or provider key missing")
    ctx.update_progress(15, stage="generating", detail={"message": "Writing quiz questions..."})
    prompt = quiz_packs_mod.build_pack_prompt(source_text, count=count, topic=topic, difficulty=difficulty)
    r = call_runner(
        app.run_quiz_pack,
        prompt,
        cancel_event=getattr(ctx, "cancel_event", None),
        deadline_at=getattr(ctx, "deadline_at", None),
    )
    ctx.update_progress(80, stage="saving", detail={"message": "Saving quiz pack..."})
    parsed = quiz_packs_mod.parse_pack(
        (r or {}).get("text") or "",
        default_title=title_req or "Quiz pack",
        default_topic=topic or "General",
        max_items=count,
        shuffle=True,
    )
    if not parsed.get("items"):
        raise job_runner.JobFailed("Pi returned no valid quiz items")
    title = title_req or parsed.get("title") or "Quiz pack"
    topic_final = topic or parsed.get("topic") or "General"
    pack = history_db.create_quiz_pack(
        title,
        topic_final,
        source_name,
        parsed["items"],
        scope={"document_ids": ids} if ids else {},
    )
    return {
        "ok": True,
        **pack,
        "dropped": parsed.get("dropped") or 0,
        "errors": parsed.get("errors") or [],
    }


def _handle_mnemonic_weave(schema: str, payload: Any, ctx: Any) -> Dict[str, Any]:
    app = _app()
    data = payload if isinstance(payload, dict) else {}
    try:
        story_id = int(data.get("story_id") or 0)
    except (TypeError, ValueError):
        story_id = 0
    if story_id <= 0:
        raise RuntimeError("Story id is missing")
    number = str(data.get("number") or "")
    title = str(data.get("title") or "")
    chunks = data.get("chunks") if isinstance(data.get("chunks"), list) else []
    try:
        prompt = number_memory.build_weave_prompt(number, chunks, title)
    except ValueError as exc:
        raise RuntimeError(str(exc)[:280])
    try:
        r = call_runner(
            app.run_mnemonic_weaver, prompt, thinking="low",
            cancel_event=getattr(ctx, "cancel_event", None),
            deadline_at=getattr(ctx, "deadline_at", None),
        )
    except Exception as e:
        raise RuntimeError("Story weaving failed: " + str(e)[:280])
    try:
        parsed = number_memory.parse_weave_reply((r or {}).get("text") or "")
    except ValueError:
        raise RuntimeError("Story weaver returned unusable text. Please try again.")
    try:
        out = mnemonic_db.update_story(story_id, {"title": parsed["title"], "story": parsed["story"]}, source="ai")
    except Exception as e:
        raise RuntimeError("History database unavailable: " + str(e)[:220])
    return {
        "ok": True,
        "story": out["story"],
        "story_id": story_id,
        "seconds": round(float((r or {}).get("seconds") or 0.0), 2),
    }


def ensure_handlers() -> bool:
    """Register handler callbacks once per process (idempotent)."""
    global _REGISTERED
    with _HANDLER_LOCK:
        handlers = {
            "diagram": _handle_diagram,
            "notes_generate": _handle_notes,
            "diagram_studio_generate": _handle_diagram_studio_generate,
            "diagram_studio_refine": _handle_diagram_studio_refine,
            "pregen_hint": _handle_pregen_hint,
            "quiz_pack_generate": _handle_quiz_pack_generate,
            "mnemonic_weave": _handle_mnemonic_weave,
        }
        for kind, fn in handlers.items():
            if not job_runner.has_handler(kind):
                job_runner.register_handler(kind, fn)
        _REGISTERED = True
    try:
        import audio_ingest
        audio_ingest.register_job_handlers()
    except Exception:
        pass
    try:
        import audio_lessons
        audio_lessons.register_job_handlers()
    except Exception:
        pass
    try:
        import audiobooks
        audiobooks.register_job_handlers()
    except Exception:
        pass
    return True


# ---------------------------------------------------------------------------
# Submission helpers
# ---------------------------------------------------------------------------

def _schema() -> str:
    return tenant.current_schema()


def submit_diagram_job(question: str, explanation: str, quiz: Any, rough_svg: Any,
                       raw_reply: Any, sid: Any, *, recovery: bool = False,
                       message_id: Any = None, style: str = "clean") -> str:
    ensure_handlers()
    style_value = "cartoon" if str(style or "").strip().lower() == "cartoon" else "clean"
    payload = {
        "question": str(question or ""),
        "explanation": str(explanation or ""),
        "quiz": _clean_json(quiz) if isinstance(quiz, dict) else None,
        "rough_svg": rough_svg if isinstance(rough_svg, str) else None,
        "raw_reply": raw_reply if isinstance(raw_reply, str) else None,
        "sid": str(sid or ""),
        "recovery": bool(recovery),
        "style": style_value,
        "message_id": int(message_id) if message_id is not None and not isinstance(message_id, bool) else None,
    }
    job = job_runner.submit(
        _schema(), "diagram", payload,
        session_id=str(sid or "")[:128] or None,
        message_id=payload["message_id"],
    )
    return str(job["id"])


def submit_notes_job(payload: Dict[str, Any]) -> Dict[str, Any]:
    ensure_handlers()
    return job_runner.submit(_schema(), "notes_generate", _clean_json(payload))


def submit_diagram_generate_job(payload: Dict[str, Any]) -> Dict[str, Any]:
    ensure_handlers()
    return job_runner.submit(_schema(), "diagram_studio_generate", _clean_json(payload))


def submit_diagram_refine_job(payload: Dict[str, Any]) -> Dict[str, Any]:
    ensure_handlers()
    return job_runner.submit(_schema(), "diagram_studio_refine", _clean_json(payload))


def submit_quiz_pack_job(payload: Dict[str, Any]) -> Dict[str, Any]:
    ensure_handlers()
    return job_runner.submit(_schema(), "quiz_pack_generate", _clean_json(payload), max_attempts=2)


def submit_mnemonic_weave_job(payload: Dict[str, Any]) -> Dict[str, Any]:
    ensure_handlers()
    return job_runner.submit(_schema(), "mnemonic_weave", _clean_json(payload), max_attempts=2)


def pregen_job_status(item_id: Any) -> Optional[Dict[str, Any]]:
    """Existing pregen job row for one item (used for dedupe/reschedule decisions)."""
    try:
        iid = int(item_id)
    except (TypeError, ValueError):
        return None
    key = "hint:%d" % iid
    try:
        with history_db._connect() as conn:
            row = conn.execute(
                "SELECT id, status, cancel_requested FROM jobs WHERE kind = 'pregen_hint' AND dedupe_key = %s",
                (key,),
            ).fetchone()
        return dict(row) if row else None
    except Exception:
        return None


def submit_pregen_job(item_id: Any) -> Optional[Dict[str, Any]]:
    ensure_handlers()
    try:
        iid = int(item_id)
    except (TypeError, ValueError):
        return None
    key = "hint:%d" % iid
    existing = pregen_job_status(iid)
    if existing:
        st = str(existing.get("status") or "")
        if st in ("pending", "running"):
            return None
        try:
            with history_db._connect() as conn:
                conn.execute(
                    "DELETE FROM jobs WHERE id = %s AND status IN ('ready', 'failed', 'cancelled')",
                    (str(existing.get("id") or ""),),
                )
        except Exception:
            return None
    try:
        job = job_runner.submit(_schema(), "pregen_hint", {"item_id": iid}, dedupe_key=key)
    except RuntimeError as exc:
        if "queue_full" in str(exc):
            return None
        raise
    if not job:
        return None
    # If a concurrent submit won the dedupe insert, job_runner returns that row;
    # only report queued when it is still pending.
    if str(job.get("id") or "") and job.get("status") == "pending":
        return job
    return None


# ---------------------------------------------------------------------------
# Legacy diagram job views / cancel
# ---------------------------------------------------------------------------

def _job_diagram_snapshot(job: Dict[str, Any]) -> Dict[str, Any]:
    result = job.get("result") if isinstance(job.get("result"), dict) else {}
    raw_status = str(job.get("status") or "pending")
    if raw_status in ("pending", "running"):
        status = "pending"
    elif raw_status == "ready":
        status = "failed" if result.get("ok") is False else "ready"
    else:
        status = raw_status
    return {
        "id": str(job.get("id") or ""),
        "status": status,
        "diagram": result.get("diagram"),
        "engine": result.get("engine"),
        "error": job.get("error") or result.get("error"),
        "elapsed": result.get("elapsed"),
        "usage": result.get("usage"),
        "cache": result.get("cache"),
    }


def diagram_job_view(job_id: str) -> Optional[Dict[str, Any]]:
    try:
        job = job_runner.get(_schema(), str(job_id or ""))
    except Exception:
        return None
    if not job or job.get("kind") != "diagram":
        return None
    return _job_diagram_snapshot(job)


def cancel_diagram_job(job_id: str) -> Optional[Dict[str, Any]]:
    schema = _schema()
    jid = str(job_id or "")
    try:
        prior = job_runner.get(schema, jid)
    except Exception:
        return None
    if not prior or prior.get("kind") != "diagram":
        return None
    if prior.get("status") in job_runner.TERMINAL_STATUSES:
        return {"id": str(prior.get("id") or jid), "status": prior.get("status"),
                "cancelled": False, "cancel_requested": bool(prior.get("cancel_requested"))}
    try:
        job = job_runner.cancel(schema, jid)
    except Exception:
        return None
    if not job or job.get("kind") != "diagram":
        return None
    cancelled = bool(job.get("status") == "cancelled" or job.get("cancel_requested"))
    return {"id": str(job.get("id") or jid), "status": job.get("status"),
            "cancelled": cancelled, "cancel_requested": bool(job.get("cancel_requested"))}
