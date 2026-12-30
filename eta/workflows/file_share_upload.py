"""ETA IO workflow for anonymous file share uploads.

The web process receives the streamed HTTP body, stages it under the share's
hashed object prefix, and submits this job. The ETA IO worker re-validates the
share expiry and 1 GB cap, copies the staged object into the final share file
location and writes metadata. The uploader page polls the public upload status
route for the job result.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from eta.models import EtaJob, JobPriority, JobWorkload
from eta.submit import submit_job
from eta.workflows.common import is_terminal_attempt

NODE_FILE_SHARE_UPLOAD = "zivo.file_share.upload"


def submit_file_share_upload_job(
    *,
    share_hash: str,
    upload_id: str,
    filename: str,
    mime: str,
    size: int,
    priority: JobPriority = JobPriority.HIGH,
) -> EtaJob:
    import eta.handlers  # noqa: F401
    import file_share

    th = str(share_hash or "")
    fid = str(upload_id or "")
    file_share.staging_key(th, fid)  # validates hash and upload id
    return submit_job(
        name=NODE_FILE_SHARE_UPLOAD,
        payload={
            "share_hash": th,
            "upload_id": fid,
            "filename": file_share.clean_filename(filename),
            "mime": file_share.clean_mime(mime),
            "size": int(size),
        },
        schema_name="public",
        user_id=None,
        workload=JobWorkload.io,
        priority=priority,
        max_attempts=2,
        dedupe_key="file-share:%s:%s" % (th, fid),
    )


def handle_file_share_upload_io(payload: Dict[str, Any]) -> Dict[str, Any]:
    import file_share

    th = str((payload or {}).get("share_hash") or "")
    fid = str((payload or {}).get("upload_id") or "")
    completed = False
    try:
        try:
            result = file_share.commit_staged_upload(
                th,
                fid,
                payload.get("filename") or "file",
                payload.get("mime") or "",
                int(payload.get("size") or 0),
            )
        except (file_share.ShareExpired, file_share.ShareNotFound, file_share.ShareTooLarge, ValueError) as exc:
            from eta.worker_core import EtaTerminalError

            raise EtaTerminalError(str(exc)) from exc
        completed = True
        return result
    finally:
        if completed or is_terminal_attempt():
            try:
                file_share.discard_staged_upload(th, fid)
            except Exception:
                pass
