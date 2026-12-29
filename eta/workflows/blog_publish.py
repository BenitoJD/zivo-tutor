"""ETA IO workflow for scheduled Zivo Blog research, build, validation, and git publish.

Runs on ``zivo-worker-io`` (triggered twice daily by ``zivo.blog_publish`` on
``eta-scheduler`` or manually via ``POST /api/blog/publish/async``):
1. Shallow-clones the configured git repository into a temporary directory
   (keeps worker pods stateless and zero-PVC).
2. Runs ``blog_agent.run_blog_agent(...)``.
3. Validates static site output via ``scripts/build_site.py`` and text policy
   via ``qa_text_policy.py``.
4. Commits and pushes updated blog files to the configured branch using an
   ephemeral ``GIT_ASKPASS`` helper so push tokens never appear in URLs or logs.
"""
from __future__ import annotations

import logging
import os
import stat
import subprocess
import sys
import tarfile
import tempfile
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

from eta.models import EtaJob, JobPriority, JobWorkload
from eta.submit import submit_job

logger = logging.getLogger(__name__)

NODE_BLOG_PUBLISH = "zivo.blog.publish"
NODE_BLOG_PUBLISH_CPU = "zivo.blog.publish_cpu"

BLOG_STAGE_PATHS = (
    "blog_content",
    "site/blog",
    "site/sitemap.xml",
    "site/llms.txt",
    "site/llms-full.txt",
)


def _blog_env_enabled() -> bool:
    raw = str(os.environ.get("ZIVO_BLOG_ETA_ENABLED") or "0").strip().lower()
    return raw in ("1", "true", "yes", "on")


def current_ist_slot(now: Any = None) -> Dict[str, Any]:
    import blog_agent

    tz_name = str(os.environ.get("ZIVO_BLOG_TIMEZONE") or blog_agent.DEFAULT_TIMEZONE)
    now_local = blog_agent._now_local(now, tz_name)
    return dict(blog_agent.resolve_slot(now_local, tz_name, None))


def _write_askpass_script(directory: Path) -> Path:
    script = directory / "git_askpass.sh"
    script.write_text(
        "#!/bin/sh\n"
        "case \"$1\" in\n"
        "  *Username*) printf 'x-access-token\\n' ;;\n"
        "  *) printf '%s\\n' \"${ZIVO_BLOG_PUSH_TOKEN:-}\" ;;\n"
        "esac\n",
        encoding="utf-8",
    )
    os.chmod(script, stat.S_IRWXU)
    return script


def _git_env(askpass: Optional[Path]) -> Dict[str, str]:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    if env.get("CMD_API_KEY") and not env.get("OPENCODE_API_KEY"):
        env.setdefault("ZIVO_LLM_PROVIDER", "command-code")
        env.setdefault("ZIVO_LLM_MODEL", "deepseek/deepseek-v4.1-flash")
    if askpass is not None and env.get("ZIVO_BLOG_PUSH_TOKEN"):
        env["GIT_ASKPASS"] = str(askpass)
    return env


def _run_cmd(cmd: list[str], *, cwd: Path, env: Dict[str, str], timeout: int = 300) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=True,
    )


def _finish_blog_publish_build(
    *,
    repo_dir: Path,
    site_out: Path,
    tmp_path: Path,
    branch: str,
    env: Dict[str, str],
) -> Dict[str, Any]:
    """Build/QA/commit/push a cloned repo checkout (runs on eta-cpu only)."""
    build_script = repo_dir / "scripts" / "build_site.py"
    if build_script.is_file():
        _run_cmd(
            [
                sys.executable,
                str(build_script),
                "--base-url",
                "https://zivo.fyi/site",
                "--app-base",
                "https://zivo.fyi",
                "--refresh-llms-full",
                "--out",
                str(site_out),
            ],
            cwd=repo_dir,
            env=env,
            timeout=180,
        )

    qa_script = repo_dir / "qa_text_policy.py"
    if qa_script.is_file():
        _run_cmd([sys.executable, str(qa_script)], cwd=repo_dir, env=env, timeout=120)

    author_name = str(os.environ.get("ZIVO_BLOG_GIT_NAME") or "zivo-blog-agent")
    author_email = str(os.environ.get("ZIVO_BLOG_GIT_EMAIL") or "blog-agent@zivo.fyi")
    _run_cmd(["git", "config", "user.name", author_name], cwd=repo_dir, env=env)
    _run_cmd(["git", "config", "user.email", author_email], cwd=repo_dir, env=env)

    stage_targets = [p for p in BLOG_STAGE_PATHS if (repo_dir / p).exists()]
    if not stage_targets:
        return {"ok": True, "mock": False, "committed": False, "reason": "no_stage_paths"}

    _run_cmd(["git", "add", "--", *stage_targets], cwd=repo_dir, env=env)
    diff = subprocess.run(
        ["git", "diff", "--cached", "--quiet"],
        cwd=str(repo_dir),
        env=env,
        check=False,
    )
    if diff.returncode == 0:
        return {"ok": True, "mock": False, "committed": False, "reason": "no_changes"}

    _run_cmd(
        ["git", "commit", "-m", "content(blog): publish the latest Zivo Blog guide"],
        cwd=repo_dir,
        env=env,
    )
    _run_cmd(
        ["git", "push", "origin", f"HEAD:{branch}"],
        cwd=repo_dir,
        env=env,
        timeout=180,
    )
    logger.info("[eta-blog] committed and pushed blog updates to %s", branch)
    return {"ok": True, "mock": False, "committed": True, "branch": branch}


def handle_blog_publish_cpu(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Run static-site build, QA policy, commit and git push strictly on eta-cpu."""
    import object_store

    key = str((payload or {}).get("repo_object_key") or "").strip()
    branch = str((payload or {}).get("branch") or "main").strip() or "main"
    if not key:
        raise RuntimeError("repo_object_key is required")
    with tempfile.TemporaryDirectory(prefix="zivo_blog_cpu_") as tmp:
        tmp_path = Path(tmp)
        archive = tmp_path / "repo.tar"
        if not object_store.download_file(key, archive):
            raise RuntimeError("Blog repo bundle was missing from object storage")
        repo_dir = tmp_path / "repo"
        repo_dir.mkdir(parents=True, exist_ok=True)
        with tarfile.open(archive, mode="r:") as tf:
            tf.extractall(repo_dir)
        askpass = _write_askpass_script(tmp_path) if os.environ.get("ZIVO_BLOG_PUSH_TOKEN") else None
        env = _git_env(askpass)
        out = _finish_blog_publish_build(
            repo_dir=repo_dir,
            site_out=tmp_path / "site-dist",
            tmp_path=tmp_path,
            branch=branch,
            env=env,
        )
        out["ok"] = True
        out["mock"] = False
        return out


def handle_blog_publish_io(payload: Dict[str, Any]) -> Dict[str, Any]:
    import blog_agent
    import eta
    import object_store

    slot = str(payload.get("slot") or "").strip() or None
    if slot == "auto":
        slot = None
    count = max(1, min(int(payload.get("count") or 1), 10))
    force = bool(payload.get("force", False))
    mock = bool(payload.get("mock", False))
    topic = str(payload.get("topic") or "").strip() or None
    open_discovery = bool(payload.get("open_discovery", False)) and not topic

    if mock:
        res = blog_agent.run_blog_agent(
            slot=slot,
            force=force,
            mock=True,
            count=count,
            topic=topic,
            open_discovery=open_discovery,
        )
        return {"ok": True, "mock": True, "committed": False, "result": res}

    repo_url = str(payload.get("repo_url") or os.environ.get("ZIVO_BLOG_GIT_REPO") or "").strip()
    branch = str(payload.get("branch") or os.environ.get("ZIVO_BLOG_GIT_BRANCH") or "main").strip() or "main"
    if not repo_url:
        raise RuntimeError("ZIVO_BLOG_GIT_REPO is required to publish blog changes")

    with tempfile.TemporaryDirectory(prefix="zivo_blog_eta_") as tmp:
        tmp_path = Path(tmp)
        repo_dir = tmp_path / "repo"
        site_out = tmp_path / "site-dist"
        askpass = _write_askpass_script(tmp_path) if os.environ.get("ZIVO_BLOG_PUSH_TOKEN") else None
        env = _git_env(askpass)

        _run_cmd(
            ["git", "clone", "--depth", "1", "--branch", branch, repo_url, str(repo_dir)],
            cwd=tmp_path,
            env=env,
            timeout=180,
        )

        res = blog_agent.run_blog_agent(
            slot=slot,
            force=force,
            mock=False,
            count=count,
            topic=topic,
            open_discovery=open_discovery,
            content_dir=repo_dir / "blog_content",
            site_dir=repo_dir / "site",
            env=env,
        )

        archive_path = tmp_path / "repo.tar"
        with tarfile.open(archive_path, mode="w") as tf:
            for child in repo_dir.iterdir():
                tf.add(child, arcname=child.name)
        repo_key = f"dag-tmp/blog/{uuid.uuid4().hex}.tar"
        object_store.put_file(repo_key, archive_path, content_type="application/x-tar")
        try:
            job = eta.submit_job(
                name=NODE_BLOG_PUBLISH_CPU,
                payload={"repo_object_key": repo_key, "branch": branch},
                workload=JobWorkload.cpu,
                priority=JobPriority.LOW,
                max_attempts=1,
            )
            try:
                timeout_sec = max(30.0, float(os.environ.get("ZIVO_BLOG_BUILD_TIMEOUT_SEC", "600")))
            except (TypeError, ValueError):
                timeout_sec = 600.0
            done = eta.wait_for_job(job.id, timeout_sec=timeout_sec)
            if done is None or done.status.value != "succeeded":
                err = (done.error if done is not None else None) or "blog build timed out"
                raise RuntimeError("Blog build failed: " + str(err)[:300])
            out = dict(done.result or {})
            out.setdefault("ok", True)
            out["mock"] = False
            out["result"] = res
            return out
        finally:
            try:
                object_store.delete(repo_key)
            except Exception:
                pass


def submit_blog_publish_job(
    *,
    slot: Optional[str] = None,
    count: int = 1,
    force: bool = False,
    mock: bool = False,
    topic: Optional[str] = None,
    open_discovery: bool = False,
    dedupe_key: Optional[str] = None,
    schema_name: str = "public",
    user_id: Optional[str] = None,
    priority: JobPriority = JobPriority.LOW,
) -> EtaJob:
    import eta.handlers  # noqa: F401

    clean_topic = str(topic or "").strip() or None
    if clean_topic and open_discovery:
        raise ValueError("Choose either topic or open_discovery, not both")
    clean_slot = str(slot or "").strip() or None
    if clean_slot == "auto":
        clean_slot = None
    return submit_job(
        name=NODE_BLOG_PUBLISH,
        payload={
            "slot": clean_slot,
            "count": max(1, min(int(count or 1), 10)),
            "force": bool(force),
            "mock": bool(mock),
            "topic": clean_topic,
            "open_discovery": bool(open_discovery and not clean_topic),
        },
        schema_name=schema_name,
        user_id=user_id,
        workload=JobWorkload.io,
        priority=priority,
        max_attempts=1,
        dedupe_key=dedupe_key,
    )


def maybe_enqueue_scheduled_blog_publish(now: Any = None) -> Optional[EtaJob]:
    """Called by ``eta-scheduler``; submits one deduped job per IST slot when enabled."""
    if not _blog_env_enabled():
        return None
    if not str(os.environ.get("ZIVO_BLOG_GIT_REPO") or "").strip():
        logger.warning("[eta-scheduler] ZIVO_BLOG_ETA_ENABLED=1 but ZIVO_BLOG_GIT_REPO is unset")
        return None
    info = current_ist_slot(now=now)
    slot_key = str(info.get("key") or "")
    slot_name = str(info.get("slot") or "") or None
    if not slot_key:
        return None
    try:
        from eta.db import eta_connect

        with eta_connect() as conn:
            prior = conn.execute(
                "SELECT 1 FROM public.eta_jobs "
                "WHERE schema_name = %s AND name = %s AND dedupe_key = %s "
                "AND status = 'succeeded' LIMIT 1",
                ("public", NODE_BLOG_PUBLISH, f"blog:{slot_key}"),
            ).fetchone()
        if prior:
            return None
    except Exception:
        pass
    return submit_blog_publish_job(
        slot=slot_name,
        dedupe_key=f"blog:{slot_key}",
        schema_name="public",
        priority=JobPriority.LOW,
    )
