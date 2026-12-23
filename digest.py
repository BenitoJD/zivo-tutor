#!/usr/bin/env python3
"""Today digest for Zivo: print, save, or send a calm macOS notification.

Examples:
  .venv/bin/python digest.py                 # readable Today digest
  .venv/bin/python digest.py --json          # full digest payload
  .venv/bin/python digest.py --notify        # macOS notification + short print
  .venv/bin/python digest.py --write digest.txt
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import history_db
import progress_report


def digest_payload(day: str | None = None) -> dict:
    return history_db.digest(day)


def digest_text(day: str | None = None) -> str:
    return progress_report.format_digest_text(digest_payload(day))


def reminder_line(payload: dict) -> str:
    return progress_report.digest_reminder_text(payload)


def send_notification(message: str, *, title: str = "Zivo study digest", subtitle: str = "") -> bool:
    """Send a macOS notification through osascript. Returns False when unavailable."""
    msg = " ".join(str(message or "").split()).strip()
    if not msg:
        return False
    if sys.platform != "darwin":
        return False
    script_lines = ["on run argv", "set theTitle to item 1 of argv", "set theMsg to item 2 of argv",
                    "if (count of argv) > 2 then", "set theSub to item 3 of argv",
                    'display notification theMsg with title theTitle subtitle theSub', "else",
                    'display notification theMsg with title theTitle', "end if", "end run"]
    try:
        rc = subprocess.run(["osascript", "-e", "\n".join(script_lines), title, msg[:220], subtitle[:120]], timeout=10).returncode
        return rc == 0
    except Exception:
        return False


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Print, save or notify the Zivo Today digest.")
    parser.add_argument("--date", default=None, help="Local date in YYYY-MM-DD (default: today)")
    parser.add_argument("--json", action="store_true", help="Print the raw digest JSON")
    parser.add_argument("--reminder", action="store_true", help="Print the short one-line reminder instead")
    parser.add_argument("--notify", action="store_true", help="Send a macOS notification (quiet when there is nothing to report)")
    parser.add_argument("--write", default=None, help="Write the readable digest to this file")
    parser.add_argument("--suggest-time", action="store_true", help="Print the study-rhythm schedule suggestion as JSON")
    args = parser.parse_args(argv)
    if args.suggest_time:
        try:
            print(json.dumps(history_db.study_rhythm(), ensure_ascii=False, indent=2))
        except Exception as exc:
            print("digest: rhythm unavailable: %s" % exc, file=sys.stderr)
            return 1
        return 0
    try:
        payload = digest_payload(args.date)
    except ValueError as exc:
        print("digest: %s" % exc, file=sys.stderr)
        return 2
    text = progress_report.format_digest_text(payload)
    if args.write:
        try:
            Path(os.path.expanduser(args.write)).write_text(text + "\n", encoding="utf-8")
        except OSError as exc:
            print("digest: could not write %s: %s" % (args.write, exc), file=sys.stderr)
            return 1
    if args.notify:
        line = reminder_line(payload)
        if line:
            sent = send_notification(line)
            print(line if sent else ("%s (notification unavailable)" % line))
        else:
            print("No study activity yet today (%s)." % payload.get("date"))
        return 0
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    elif args.reminder:
        print(reminder_line(payload) or "No study activity yet today (%s)." % payload.get("date"))
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
