#!/usr/bin/env python3
"""Deterministic closed-grammar voice commands for Zivo.

Voice transcripts are matched against a small local grammar BEFORE calling
/api/chat. Anything that does not fully match falls through to Pi as normal
learner speech, so the command grammar can never swallow an open question.

Pure module: no I/O, no state. The browser mirrors the same action names in a
small JS parser (web/index.html) so local commands stay instant. Tests live in
test_voice_commands.py.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional

_LONG_DASH_RE = re.compile(r"[\u2012\u2013\u2014\u2015]")

ACTIONS = (
    "stop", "pause", "resume", "repeat", "speed_down", "speed_up", "speed_reset",
    "new_chat", "read_quiz", "answer_option", "reveal_card", "theme_dark", "theme_light",
    "theme_auto", "voice_on", "voice_off", "handsfree_on", "handsfree_off",
    "open_review", "open_library", "open_progress", "open_settings", "open_tutor",
    "open_shortcuts", "open_writing", "open_speaking", "read_answer", "mute", "unmute",
    "set_speed",
)

_OPTION_WORDS = {
    "a": 0, "ay": 0, "1": 0, "one": 0, "first": 0,
    "b": 1, "bee": 1, "be": 1, "2": 1, "two": 1, "second": 1,
    "c": 2, "see": 2, "sea": 2, "3": 2, "three": 2, "third": 2,
    "d": 3, "dee": 3, "4": 3, "four": 3, "fourth": 3,
}

_CANONICAL = {
    "stop": ("stop", {}, "Stopped."),
    "pause": ("pause", {}, "Paused."),
    "resume": ("resume", {}, "Resumed."),
    "repeat": ("repeat", {}, "Repeating."),
    "slower": ("speed_down", {}, "Slower."),
    "faster": ("speed_up", {}, "Faster."),
    "normal speed": ("speed_reset", {}, "Normal speed."),
    "new chat": ("new_chat", {}, "New chat."),
    "read quiz": ("read_quiz", {}, ""),
    "reveal card": ("reveal_card", {}, ""),
    "read answer": ("read_answer", {}, ""),
    "theme dark": ("theme_dark", {}, "Dark mode."),
    "theme light": ("theme_light", {}, "Light mode."),
    "theme auto": ("theme_auto", {}, "Auto appearance."),
    "voice on": ("voice_on", {}, "Voice on."),
    "voice off": ("voice_off", {}, "Quiet mode."),
    "mute": ("mute", {}, "Muted."),
    "unmute": ("unmute", {}, "Unmuted."),
    "handsfree on": ("handsfree_on", {}, "Hands-free on."),
    "handsfree off": ("handsfree_off", {}, "Hands-free off."),
    "open review": ("open_review", {}, "Opening review."),
    "start review": ("open_review", {"practice_all": True}, "Starting review."),
    "open library": ("open_library", {}, "Opening study library."),
    "open progress": ("open_progress", {}, "Opening progress."),
    "open settings": ("open_settings", {}, "Opening settings."),
    "open tutor": ("open_tutor", {}, ""),
    "open shortcuts": ("open_shortcuts", {}, ""),
    "open writing": ("open_writing", {}, "Opening writing coach."),
    "open speaking": ("open_speaking", {}, "Opening speaking lab."),
}

_ALIASES = {
    # playback / repeat
    "shut up": "stop", "be quiet": "stop", "stop talking": "stop", "stop speaking": "stop", "stop listening": "stop", "quiet": "stop",
    "continue": "resume", "play": "resume", "keep going": "resume",
    "repeat that": "repeat", "say that again": "repeat", "say again": "repeat", "come again": "repeat", "read that again": "repeat", "again": "repeat",
    "slow down": "slower", "speed up": "faster", "reset speed": "normal speed",
    # quiz reading / answer
    "read the quiz": "read quiz", "read the question": "read quiz", "read the options": "read quiz", "read quiz question": "read quiz",
    "reveal": "reveal card", "show answer": "reveal card", "show the answer": "reveal card", "read the card": "reveal card", "flip the card": "reveal card", "flip it": "reveal card",
    "read that": "read answer", "read the answer": "read answer", "read the reply": "read answer",
    "new conversation": "new chat", "start a new chat": "new chat", "start a new conversation": "new chat",
    # quiet / voice
    "turn quiet mode on": "voice off", "turn quiet mode off": "voice on", "quiet mode on": "voice off", "quiet mode off": "voice on",
    "turn voice off": "voice off", "turn voice on": "voice on", "turn on quiet mode": "voice off", "turn off quiet mode": "voice on",
    "quiet mode": "voice off", "text only": "voice off", "text only mode": "voice off", "silence replies": "voice off",
    "spoken replies": "voice on", "speak replies": "voice on", "voice mode on": "voice on", "voice mode off": "voice off",
    "turn on voice": "voice on", "turn off voice": "voice off", "turn on voice mode": "voice on", "turn off voice mode": "voice off",
    # hands-free
    "turn hands free on": "handsfree on", "turn hands free off": "handsfree off", "turn on hands free": "handsfree on", "turn off hands free": "handsfree off",
    "hands free on": "handsfree on", "hands free off": "handsfree off", "hands-free on": "handsfree on", "hands-free off": "handsfree off",
    "hands free mode": "handsfree on", "hands free mode on": "handsfree on", "hands free mode off": "handsfree off",
    "turn on hands free mode": "handsfree on", "turn off hands free mode": "handsfree off", "auto hands free": "handsfree on", "auto hands-free": "handsfree on",
    "turn auto hands free on": "handsfree on", "turn auto hands free off": "handsfree off", "handsfree": "handsfree on",
    "auto send on": "handsfree on", "auto send off": "handsfree off",
    # navigation
    "review": "open review", "review room": "open review", "start review": "start review", "study review": "open review",
    "practice all": "start review", "review everything": "start review",
    "library": "open library", "study library": "open library", "my library": "open library", "source shelf": "open library",
    "progress": "open progress", "progress page": "open progress",
    "settings": "open settings", "settings page": "open settings",
    "tutor": "open tutor", "home": "open tutor", "home page": "open tutor", "chat": "open tutor", "go home": "open tutor",
    "shortcuts": "open shortcuts", "keyboard shortcuts": "open shortcuts",
    "writing": "open writing", "writing coach": "open writing",
    "speaking": "open speaking", "speaking lab": "open speaking",
    # themes
    "dark": "theme dark", "dark mode": "theme dark", "dark theme": "theme dark", "switch to dark": "theme dark", "switch to dark mode": "theme dark", "switch to dark theme": "theme dark", "turn on dark mode": "theme dark",
    "light": "theme light", "light mode": "theme light", "light theme": "theme light", "switch to light": "theme light", "switch to light mode": "theme light", "switch to light theme": "theme light", "turn on light mode": "theme light",
    "auto": "theme auto", "auto mode": "theme auto", "auto theme": "theme auto", "auto appearance": "theme auto", "follow my mac": "theme auto", "follow system": "theme auto", "system theme": "theme auto", "use auto appearance": "theme auto",
}


def _clean(text: Any) -> str:
    s = _LONG_DASH_RE.sub("-", str(text or "")).lower().strip()
    s = s.replace("’", "'")
    s = re.sub(r"[\u201c\u201d\u2018\u2019]", "", s)
    s = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", s)
    s = re.sub(r"[!?,;:]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    if not s:
        return ""
    # Leading wake word ("Zivo, ..." / "Hey Zivo ...").
    s = re.sub(r"^(?:(?:hey|ok|okay|yo)\s+)?zivo\b[\s,.-]*", "", s).strip()
    # Polite prefix / suffix.
    s = re.sub(r"^(?:please\s+)?(?:can you\s+|could you\s+|would you\s+|will you\s+)?", "", s).strip()
    for _ in range(2):
        s = re.sub(r"\s+(?:please|for me|zivo)$", "", s).strip()
    return s


def _canonical(norm: str) -> str:
    if not norm:
        return ""
    if norm in _CANONICAL:
        return norm
    if norm in _ALIASES:
        return _ALIASES[norm]
    # Strip navigation verbs for known destinations: "go to library", "open the review room", "show me progress".
    m = re.fullmatch(r"(?:go to|open|show me|show|navigate to|take me to|switch to)\s+(.+)", norm)
    if m:
        rest = m.group(1).strip()
        rest = re.sub(r"^the\s+", "", rest)
        if rest in _ALIASES:
            return _ALIASES[rest]
        if rest in _CANONICAL:
            return rest
        for suffix in (" page", " screen", " tab"):
            if rest.endswith(suffix) and rest[:-len(suffix)] in _ALIASES:
                return _ALIASES[rest[:-len(suffix)]]
    # Theme variants: "change to dark", "set theme to dark", "dark please".
    m = re.fullmatch(r"(?:change|set|put|make)(?:\s+(?:it|the\s+theme|theme|appearance))*\s+(?:to\s+)?(dark|light|auto)(?:\s+(?:mode|theme|appearance))?", norm)
    if m:
        return _ALIASES[m.group(1)]
    # Quiet/voice variants: "turn voice off", "quiet mode on", "turn on quiet mode", "turn text only on".
    m = re.fullmatch(r"(?:turn\s+)?(quiet mode|voice|voice mode|text only)(?:\s+(on|off))?", norm)
    if m:
        state = m.group(2) or "on"
        if m.group(1) == "voice":
            return "voice on" if state == "on" else "voice off"
        return "voice off" if state == "on" else "voice on"
    m = re.fullmatch(r"(?:turn\s+)?(on|off)\s+(quiet mode|voice|voice mode|text only)", norm)
    if m:
        # "turn on quiet mode / text only" silences voice; "turn off text only" restores voice.
        return "voice off" if m.group(1) == "on" else "voice on"
    # Hands-free variants: "turn hands free mode on", "turn on hands-free mode".
    m = re.fullmatch(r"(?:turn\s+)?hands[ -]?free(?:\s+mode)?\s+(on|off)", norm)
    if m:
        return "handsfree on" if m.group(1) == "on" else "handsfree off"
    m = re.fullmatch(r"(?:turn\s+)?(on|off)\s+hands[ -]?free(?:\s+mode)?", norm)
    if m:
        return "handsfree on" if m.group(1) == "on" else "handsfree off"
    return ""


def _result(action: str, *, args: Optional[Dict[str, Any]] = None, say: str = "", echo: str = "") -> Dict[str, Any]:
    return {"matched": True, "action": action, "args": args or {}, "say": say, "echo": echo}


def parse_voice_command(transcript: Any) -> Dict[str, Any]:
    """Parse one transcript utterance.

    Returns ``{"matched": False, "action": "", "args": {}, "say": "", "echo": orig}``
    when the utterance should go to Pi unchanged.
    """
    original = str(transcript or "").strip()
    norm = _clean(original)
    if not norm:
        return {"matched": False, "action": "", "args": {}, "say": "", "echo": original}

    canonical = _canonical(norm)
    if canonical in _CANONICAL:
        action, args, say = _CANONICAL[canonical]
        return _result(action, args=dict(args), say=say, echo=original)

    # Option selection: "option b", "choose b", "answer is c", "b", "option two".
    m = re.fullmatch(r"(?:option|answer|choose|pick|select|letter)?\s*(?:is\s+)?([abcd]|one|two|three|four|[1-4]|first|second|third|fourth|ay|bee|see|dee|be|sea)", norm)
    if m:
        idx = _OPTION_WORDS.get(m.group(1))
        if idx is not None:
            letter = "ABCD"[idx]
            return _result("answer_option", args={"option": idx, "letter": letter}, say="Option " + letter + ".", echo=original)

    # Speed adjustments by number: "speed 1.5", "voice speed 0.75".
    m = re.fullmatch(r"(?:voice )?speed\s+(0?\.5|0?\.75|1(?:\.0)?|1\.25|1\.5|2(?:\.0)?|half|double)", norm)
    if m:
        val = m.group(1)
        speed = {"half": 0.5, "double": 2.0}.get(val)
        if speed is None:
            try:
                speed = float(val)
            except ValueError:
                speed = None
        if speed is not None:
            return _result("set_speed", args={"speed": speed}, say="Speed %s." % speed, echo=original)

    # Anything not fully matched goes to Pi unchanged.
    return {"matched": False, "action": "", "args": {}, "say": "", "echo": original}


def is_voice_command(transcript: Any) -> bool:
    return bool(parse_voice_command(transcript).get("matched"))


if __name__ == "__main__":
    import sys
    print(parse_voice_command(" ".join(sys.argv[1:])))
