#!/usr/bin/env python3
"""Audio lessons: deterministic lesson script builder, validator, segment builder
and background cloud TTS synthesis persisted in audio_lessons.

No direct LLM provider calls happen here. The script is built deterministically
from the source text (and validated against strict JSON bounds). Synthesis uses
the existing tts_cache + tutor_app.synthesize_cached path in a daemon thread and
records progress, chapters, transcript and exit questions.
"""
from __future__ import annotations

import contextvars
import re
import threading
from typing import Any, Dict, List, Optional, Tuple

import cloud_speech
import speech_packs

MIN_CHAPTERS = 3
MAX_CHAPTERS = 5
MIN_WORDS = 520
MAX_WORDS = 1150
MAX_SPEAKING_CHARS = 7500
MIN_EXIT_QUESTIONS = 2
MAX_EXIT_QUESTIONS = 5
STALE_AFTER_SEC = 900

_LONG_DASH_RE = re.compile(r"[\u2012\u2013\u2014\u2015\u2212]")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f]")
_SENT_SPLIT_RE = re.compile(r"(?<=[.!?।])\s+|\n+")
_WORD_RE = re.compile(r"[^\W_]+", re.UNICODE)
_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "into", "your", "you", "are", "was", "were",
    "have", "has", "had", "not", "but", "can", "will", "would", "could", "should", "about", "when",
    "what", "which", "their", "there", "they", "them", "then", "than", "also", "more", "most", "some",
    "such", "only", "other", "these", "those", "been", "being", "each", "very", "just", "like", "one",
}


def clean_text(value: Any, limit: int = 2000) -> str:
    s = _CONTROL_RE.sub("", str(value if value is not None else ""))
    s = _LONG_DASH_RE.sub(" ", s)
    s = s.replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit].strip()


def count_words(text: Any) -> int:
    return sum(1 for tok in str(text or "").split() if _WORD_RE.search(tok))


def _clean_turn_text(value: Any, limit: int = 900) -> str:
    return clean_text(value, limit)


def validate_script(raw: Any) -> Dict[str, Any]:
    """Sanitize and strictly validate one lesson script shape and bounds.

    Raises ValueError when chapter count, spoken word count, speaking characters
    or exit question count fall outside bounds. Long dashes are stripped.
    """
    if not isinstance(raw, dict):
        raise ValueError("lesson script must be an object")
    title = clean_text(raw.get("title") or "Audio lesson", 120) or "Audio lesson"
    subtitle = clean_text(raw.get("subtitle") or "", 220)
    chapters_raw = raw.get("chapters")
    if not isinstance(chapters_raw, list) or not (MIN_CHAPTERS <= len(chapters_raw) <= MAX_CHAPTERS):
        raise ValueError("lesson script needs %d to %d chapters" % (MIN_CHAPTERS, MAX_CHAPTERS))
    chapters: List[Dict[str, Any]] = []
    total_words = 0
    total_chars = 0
    for ci, ch in enumerate(chapters_raw):
        if not isinstance(ch, dict):
            raise ValueError("chapter %d must be an object" % (ci + 1))
        ctitle = clean_text(ch.get("title") or ("Part %d" % (ci + 1)), 110) or ("Part %d" % (ci + 1))
        turns_raw = ch.get("turns")
        if not isinstance(turns_raw, list) or not turns_raw:
            raise ValueError("chapter %d needs at least one turn" % (ci + 1))
        if len(turns_raw) > 40:
            raise ValueError("chapter %d has too many turns" % (ci + 1))
        turns: List[Dict[str, str]] = []
        for ti, turn in enumerate(turns_raw):
            if not isinstance(turn, dict):
                raise ValueError("chapter %d turn %d must be an object" % (ci + 1, ti + 1))
            speaker = str(turn.get("speaker") or "").strip().lower()
            if speaker not in ("host", "guest"):
                raise ValueError("turn speaker must be host or guest")
            text = _clean_turn_text(turn.get("text"), 900)
            if not text:
                raise ValueError("turn text is required")
            turns.append({"speaker": speaker, "text": text})
            total_words += count_words(text)
            total_chars += len(text)
        chapters.append({"title": ctitle, "turns": turns})
    if not (MIN_WORDS <= total_words <= MAX_WORDS):
        raise ValueError("lesson script needs %d to %d spoken words (got %d)" % (MIN_WORDS, MAX_WORDS, total_words))
    if total_chars > MAX_SPEAKING_CHARS:
        raise ValueError("lesson script exceeds %d speaking characters (got %d)" % (MAX_SPEAKING_CHARS, total_chars))
    questions_raw = raw.get("exit_questions")
    if not isinstance(questions_raw, list) or not (MIN_EXIT_QUESTIONS <= len(questions_raw) <= MAX_EXIT_QUESTIONS):
        raise ValueError("lesson script needs %d to %d exit questions" % (MIN_EXIT_QUESTIONS, MAX_EXIT_QUESTIONS))
    questions: List[Dict[str, Any]] = []
    for qi, q in enumerate(questions_raw):
        if not isinstance(q, dict):
            raise ValueError("exit question %d must be an object" % (qi + 1))
        question = clean_text(q.get("question"), 400)
        answer = clean_text(q.get("answer"), 400)
        if not question or not answer:
            raise ValueError("exit question %d needs question and answer" % (qi + 1))
        item: Dict[str, Any] = {"question": question, "answer": answer}
        choices_raw = q.get("choices")
        if isinstance(choices_raw, list) and choices_raw:
            choices = [clean_text(c, 200) for c in choices_raw[:4]]
            choices = [c for c in choices if c]
            if 2 <= len(choices) <= 4:
                item["choices"] = choices
        questions.append(item)
    return {"title": title, "subtitle": subtitle, "chapters": chapters, "exit_questions": questions}


# Deterministic narrator frames per language: host and guest alternate.
_FRAMES: Dict[str, Dict[str, List[str]]] = {
    "en": {
        "host": [
            "Welcome to part {part}. Today we are exploring {topic}. Let us start with this point: {s}",
            "Here is another detail to hold on to: {s}",
            "Let us pause and connect that with {topic}. {s}",
            "A useful way to remember it is this: {s}",
            "Now let us check our understanding. {s}",
            "Let us look at {topic} from another angle. {s}",
        ],
        "guest": [
            "Think of it like this. {s} That matters because it gives us a clear way to explain {topic}.",
            "Exactly. Another way to say it is this: {s} Look for the cause and effect in that sentence.",
            "Good question. {s} If you can restate that in your own words, it will be easier to recall.",
            "Let us add one more piece. {s} Connect it to what we heard earlier about {topic}.",
            "So the takeaway is simple. {s} Try to explain that to someone else without looking.",
            "Keep that example in mind. {s} Small details like this make {topic} easier to remember.",
        ],
    },
    "es": {
        "host": [
            "Bienvenidos a la parte {part}. Hoy exploramos {topic}. Empecemos con esta idea: {s}",
            "Aquí hay otro detalle importante: {s}",
            "Relacionemos esto con {topic}. {s}",
            "Una forma útil de recordarlo es esta: {s}",
            "Ahora comprobemos lo que entendimos. {s}",
            "Miremos {topic} desde otro ángulo. {s}",
        ],
        "guest": [
            "Piénsalo así. {s} Eso importa porque nos ayuda a explicar {topic}.",
            "Exacto. Otra forma de decirlo es: {s} Fíjate en la causa y el efecto.",
            "Buena pregunta. {s} Si lo repites con tus palabras, será más fácil recordarlo.",
            "Añadamos una pieza más. {s} Conéctalo con lo que oímos sobre {topic}.",
            "La idea clave es sencilla. {s} Intenta explicarlo a otra persona sin mirar.",
            "Guarda este ejemplo. {s} Los detalles pequeños hacen que {topic} sea más fácil.",
        ],
    },
    "hi": {
        "host": [
            "भाग {part} में स्वागत है। आज हम {topic} को समझेंगे। इस विचार से शुरू करते हैं: {s}",
            "यहाँ एक और महत्वपूर्ण बात है: {s}",
            "आइए इसे {topic} से जोड़ें। {s}",
            "इसे याद रखने का आसान तरीका यह है: {s}",
            "अब अपनी समझ जाँचते हैं। {s}",
            "आइए {topic} को दूसरे तरीके से देखें। {s}",
        ],
        "guest": [
            "इस तरह सोचिए। {s} यह जरूरी है क्योंकि इससे {topic} समझाना आसान होता है।",
            "बिल्कुल। दूसरे शब्दों में: {s} कारण और परिणाम पर ध्यान दीजिए।",
            "अच्छा प्रश्न। {s} अपने शब्दों में दोहराने से यह याद रहना आसान होगा।",
            "एक और बात जोड़ते हैं। {s} इसे {topic} से जोड़िए।",
            "मुख्य बात सरल है। {s} इसे किसी और को बिना देखे समझाइए।",
            "इस उदाहरण को याद रखिए। {s} छोटी बातें {topic} को आसान बनाती हैं।",
        ],
    },
    "mr": {
        "host": [
            "भाग {part} मध्ये स्वागत आहे. आज आपण {topic} समजून घेऊ. या विचाराने सुरुवात करू: {s}",
            "येथे आणखी एक महत्त्वाची गोष्ट आहे: {s}",
            "चला हे {topic} शी जोडू. {s}",
            "हे लक्षात ठेवण्याचा सोपा मार्ग असा आहे: {s}",
            "आता आपली समज तपासू. {s}",
            "चला {topic} कडे दुसऱ्या दृष्टिकोनातून पाहू. {s}",
        ],
        "guest": [
            "असे विचार करा. {s} हे महत्त्वाचे आहे कारण त्यामुळे {topic} समजावणे सोपे होते.",
            "बरोबर. दुसऱ्या शब्दांत: {s} कारण आणि परिणाम याकडे लक्ष द्या.",
            "चांगला प्रश्न. {s} स्वतःच्या शब्दांत सांगितल्यास लक्षात राहणे सोपे होते.",
            "आणखी एक मुद्दा जोडू. {s} त्याला {topic} शी जोडा.",
            "मुख्य मुद्दा सोपा आहे. {s} कोणालाही न पाहता समजावून सांगा.",
            "हे उदाहरण लक्षात ठेवा. {s} छोट्या गोष्टी {topic} सोपे करतात.",
        ],
    },
}
_CHAPTER_TITLES: Dict[str, List[str]] = {
    "en": ["Big picture", "Key ideas", "Connections and recap"],
    "es": ["Idea general", "Ideas clave", "Conexiones y repaso"],
    "hi": ["बड़ी तस्वीर", "मुख्य विचार", "जोड़ और दोहराव"],
    "mr": ["मोठे चित्र", "मुख्य विचार", "जोडणी आणि उजळणी"],
}
_SUBTITLES: Dict[str, str] = {
    "en": "A spoken study lesson built from your material.",
    "es": "Una lección hablada creada a partir de tu material.",
    "hi": "आपकी सामग्री से बना एक बोला जाने वाला अध्ययन पाठ।",
    "mr": "तुमच्या सामग्रीतून तयार केलेला बोलला जाणारा अभ्यास धडा.",
}


def _source_sentences(source: str, limit: int = 80) -> List[str]:
    raw = _CONTROL_RE.sub("", _LONG_DASH_RE.sub(" ", str(source or "")))
    raw = raw.replace("\r\n", "\n").replace("\r", "\n")
    parts = [clean_text(p, 260) for p in _SENT_SPLIT_RE.split(raw)]
    out = [p for p in parts if len(p) >= 12 and count_words(p) >= 2]
    if not out:
        # Fall back to bounded chunks at word boundaries.
        words = raw.split()
        for i in range(0, len(words), 20):
            chunk = clean_text(" ".join(words[i:i + 20]), 260)
            if chunk:
                out.append(chunk)
    if not out:
        raise ValueError("source text is too short to build an audio lesson")
    return out[:limit]


def _topic_terms(source: str, limit: int = 3) -> List[str]:
    seen = set()
    out: List[str] = []
    for w in _WORD_RE.findall(source):
        low = w.casefold()
        if len(w) < 4 or low in _STOPWORDS or low in seen:
            continue
        seen.add(low)
        out.append(w)
        if len(out) >= limit:
            break
    return out


def _make_title(source: str, title_hint: str, sentences: List[str]) -> str:
    hint = clean_text(title_hint, 72)
    if hint:
        return hint
    first = sentences[0] if sentences else source
    words = first.split()[:9]
    title = " ".join(words).strip(" .,!?:;।")
    return clean_text(title, 72) or "Audio lesson"


def build_lesson_script(source_text: Any, *, title_hint: Any = "", language: Any = "en") -> Dict[str, Any]:
    """Deterministically build one validated audio lesson script from source text."""
    lang = speech_packs.normalize_language(language)
    source = clean_text(source_text, 30000)
    if len(source) < 12 or count_words(source) < 3:
        raise ValueError("source text is too short to build an audio lesson")
    sentences = _source_sentences(source)
    terms = _topic_terms(source)
    topic_join = {"en": " and ", "es": " y ", "hi": " और ", "mr": " आणि "}.get(lang, " and ")
    topic = clean_text(topic_join.join(terms[:2]), 60) if terms else clean_text(sentences[0].split()[0] if sentences else "the topic", 40)
    frames = _FRAMES.get(lang, _FRAMES["en"])
    titles = _CHAPTER_TITLES.get(lang, _CHAPTER_TITLES["en"])
    title = _make_title(source, str(title_hint or ""), sentences)
    subtitle = _SUBTITLES.get(lang, _SUBTITLES["en"])
    chapter_count = 3
    chapters: List[Dict[str, Any]] = [{"title": clean_text(titles[ci], 110), "turns": []} for ci in range(chapter_count)]
    total_words = 0
    total_chars = 0
    sentence_i = 0
    frame_i = 0
    turn_counts = [0] * chapter_count

    def make_turn(ci: int, speaker: str) -> Optional[Dict[str, str]]:
        nonlocal sentence_i, frame_i, total_words, total_chars
        if total_chars >= MAX_SPEAKING_CHARS - 120 or total_words >= MAX_WORDS - 8:
            return None
        pool = frames[speaker]
        frame = pool[frame_i % len(pool)]
        frame_i += 1
        s = sentences[sentence_i % len(sentences)]
        sentence_i += 1
        text = clean_text(frame.format(part=ci + 1, topic=topic, s=s), 900)
        if not text:
            return None
        w = count_words(text)
        if total_words + w > MAX_WORDS or total_chars + len(text) > MAX_SPEAKING_CHARS:
            return None
        turn = {"speaker": speaker, "text": text}
        total_words += w
        total_chars += len(text)
        turn_counts[ci] += 1
        chapters[ci]["turns"].append(turn)
        return turn

    # Seed every chapter with at least four alternating turns.
    for ci in range(chapter_count):
        for k in range(4):
            if make_turn(ci, "host" if k % 2 == 0 else "guest") is None:
                break
    # Add balanced turns until the spoken word floor is comfortably met.
    target_words = 640
    ci = 0
    guard = 0
    while total_words < target_words and guard < 240:
        guard += 1
        speaker = "host" if (turn_counts[ci] + 0) % 2 == 0 else "guest"
        if make_turn(ci, speaker) is None:
            # Try other chapters before giving up.
            tried = 0
            advanced = False
            for shift in range(1, chapter_count + 1):
                alt = (ci + shift) % chapter_count
                if make_turn(alt, "host" if turn_counts[alt] % 2 == 0 else "guest") is not None:
                    ci = (alt + 1) % chapter_count
                    advanced = True
                    break
                tried += 1
            if not advanced:
                break
            continue
        ci = (ci + 1) % chapter_count
    if total_words < MIN_WORDS:
        raise ValueError("could not build enough spoken words from this source")
    # Build 3 bounded exit questions grounded in the generated chapters.
    q_answers: List[str] = []
    for ch in chapters:
        first_text = ch["turns"][0]["text"] if ch["turns"] else subtitle
        q_answers.append(clean_text(first_text, 220))
    exit_questions = [
        {"question": "What is the main idea of part 1, %s?" % chapters[0]["title"], "answer": q_answers[0]},
        {"question": "What important detail did part 2 explain?", "answer": q_answers[1]},
        {"question": "How would you explain %s in your own words?" % topic, "answer": q_answers[2]},
    ]
    raw_script = {"title": title, "subtitle": subtitle, "chapters": chapters, "exit_questions": exit_questions}
    return validate_script(raw_script)


def default_voices(language: Any = "en") -> Tuple[str, str]:
    lang = speech_packs.normalize_language(language)
    pack = speech_packs.PACKS.get(lang) or speech_packs.PACKS["en"]
    voices = list(pack.get("voices") or [])
    if not voices:
        return speech_packs.DEFAULT_VOICE, "Dean"
    host = str(pack.get("default_voice") or voices[0])
    others = [v for v in voices if v != host]
    guest = str(others[0]) if others else host
    return host, guest


def build_tts_segments(script: Any, voice_a: Any = None, voice_b: Any = None,
                       language: Any = "en") -> List[Dict[str, Any]]:
    """Flatten validated script turns into ordered TTS segments."""
    cleaned = validate_script(script)
    lang = speech_packs.normalize_language(language)
    host_voice = speech_packs.canonical_voice(voice_a) or default_voices(lang)[0]
    guest_voice = speech_packs.canonical_voice(voice_b) or default_voices(lang)[1]
    lang_tag = speech_packs.tts_lang_for(lang) or speech_packs.DEFAULT_LANG
    segments: List[Dict[str, Any]] = []
    idx = 0
    for ci, ch in enumerate(cleaned["chapters"]):
        for turn in ch["turns"]:
            speaker = turn["speaker"]
            voice = host_voice if speaker == "host" else guest_voice
            segments.append({
                "i": idx, "chapter_index": ci, "chapter_title": ch["title"],
                "speaker": speaker, "voice": voice, "lang": lang_tag,
                "text": turn["text"], "audio_b64": None, "duration_sec": 0.0,
                "key": None, "timing": None,
            })
            idx += 1
    return segments


def build_transcript(script: Any) -> str:
    lines: List[str] = []
    for ch in (script or {}).get("chapters") or []:
        if not isinstance(ch, dict):
            continue
        title = clean_text(ch.get("title") or "", 110)
        if title:
            lines.append("[" + title + "]")
        for turn in ch.get("turns") or []:
            if not isinstance(turn, dict):
                continue
            speaker = "Host" if str(turn.get("speaker") or "host").lower() == "host" else "Guest"
            lines.append(speaker + ": " + clean_text(turn.get("text") or "", 900))
    return "\n".join(lines).strip()[:30000]


# ── Persistence ─────────────────────────────────────────────────────────────
def _public_row(row: Optional[Dict[str, Any]], *, include_segments: bool = True) -> Optional[Dict[str, Any]]:
    if not row:
        return None
    def _json_val(val: Any, default: Any) -> Any:
        if isinstance(val, (dict, list)):
            return val
        return default
    script = _json_val(row.get("script"), {})
    segments = _json_val(row.get("segments"), [])
    chapters = _json_val(row.get("chapters"), [])
    questions = _json_val(row.get("exit_questions"), [])
    created = row.get("created_at"); updated = row.get("updated_at"); completed = row.get("completed_at")
    out = {
        "id": int(row["id"]),
        "title": row.get("title") or "Audio lesson",
        "subtitle": row.get("subtitle") or "",
        "source_kind": row.get("source_kind") or "text",
        "source_ref": row.get("source_ref") or "",
        "source_label": row.get("source_label") or "",
        "language": row.get("language") or "en",
        "status": row.get("status") or "generating",
        "error": row.get("error") or "",
        "script": script,
        "segments": segments if include_segments else [],
        "segment_count": len(segments) if isinstance(segments, list) else 0,
        "chapters": chapters,
        "transcript": row.get("transcript") or "",
        "exit_questions": questions,
        "duration_sec": round(float(row.get("duration_sec") or 0.0), 3),
        "progress": int(row.get("progress") or 0),
        "voice_a": row.get("voice_a") or "",
        "voice_b": row.get("voice_b") or "",
        "created_at": created.isoformat() if hasattr(created, "isoformat") else created,
        "updated_at": updated.isoformat() if hasattr(updated, "isoformat") else updated,
        "completed_at": completed.isoformat() if hasattr(completed, "isoformat") else completed,
    }
    return out


def _fail_stale() -> None:
    import history_db
    try:
        with history_db._connect() as conn:
            conn.execute(
                "UPDATE audio_lessons SET status = 'failed', error = %s, updated_at = now() "
                "WHERE status = 'generating' AND updated_at < now() - (%s * interval '1 second')",
                ("Audio lesson generation stalled. Try Retry.", int(STALE_AFTER_SEC)),
            )
    except Exception:
        pass


def create_lesson(*, title: str, subtitle: str, source_kind: str, source_ref: str = "",
                  source_label: str = "", language: str = "en", script: Dict[str, Any],
                  transcript: str, voice_a: str, voice_b: str) -> Dict[str, Any]:
    import history_db
    chapters = script.get("chapters") or []
    before_marks = []
    idx = 0
    for ci, ch in enumerate(chapters):
        count = len(ch.get("turns") or [])
        before_marks.append({"index": ci, "title": ch.get("title") or "", "first_segment": idx, "segment_count": count,
                             "start_sec": 0.0, "end_sec": 0.0})
        idx += count
    with history_db._connect() as conn:
        row = conn.execute(
            "INSERT INTO audio_lessons (title, subtitle, source_kind, source_ref, source_label, language, status, error, "
            "script, segments, chapters, transcript, exit_questions, duration_sec, progress, voice_a, voice_b) "
            "VALUES (%s, %s, %s, %s, %s, %s, 'generating', '', %s, '[]'::jsonb, %s, %s, %s, 0, 0, %s, %s) RETURNING *",
            (str(script.get("title") or title or "Audio lesson")[:160], str(script.get("subtitle") or subtitle or "")[:240],
             str(source_kind or "text")[:16], str(source_ref or "")[:120], str(source_label or "")[:240],
             str(language or "en")[:12], history_db._jsonb(script), history_db._jsonb(before_marks),
             str(transcript or "")[:30000], history_db._jsonb(script.get("exit_questions") or []),
             str(voice_a or "")[:40], str(voice_b or "")[:40]),
        ).fetchone()
    return _public_row(row) or {}


def get_lesson(lesson_id: Any, *, include_segments: bool = True) -> Optional[Dict[str, Any]]:
    import history_db
    try:
        lid = int(lesson_id)
    except (TypeError, ValueError):
        return None
    if isinstance(lesson_id, bool) or lid <= 0:
        return None
    _fail_stale()
    with history_db._connect() as conn:
        row = conn.execute("SELECT * FROM audio_lessons WHERE id = %s", (lid,)).fetchone()
    return _public_row(row, include_segments=include_segments)


def list_lessons(limit: Any = 20, *, include_segments: bool = False) -> List[Dict[str, Any]]:
    import history_db
    try:
        lim = max(1, min(int(limit or 20), 50))
    except (TypeError, ValueError):
        lim = 20
    _fail_stale()
    cols = (
        "*" if include_segments
        else "id, title, subtitle, source_kind, source_ref, source_label, language, status, error, "
             "script, chapters, transcript, exit_questions, duration_sec, progress, voice_a, voice_b, "
             "created_at, updated_at, completed_at"
    )
    with history_db._connect() as conn:
        rows = conn.execute(
            "SELECT " + cols + " FROM audio_lessons ORDER BY updated_at DESC, id DESC LIMIT %s",
            (lim,),
        ).fetchall()
    return [p for p in (_public_row(r, include_segments=include_segments) for r in rows) if p]


def delete_lesson(lesson_id: Any) -> bool:
    import history_db
    try:
        lid = int(lesson_id)
    except (TypeError, ValueError):
        return False
    if isinstance(lesson_id, bool) or lid <= 0:
        return False
    with history_db._connect() as conn:
        row = conn.execute("DELETE FROM audio_lessons WHERE id = %s RETURNING id", (lid,)).fetchone()
    return bool(row)


def reset_for_retry(lesson_id: Any) -> Optional[Dict[str, Any]]:
    import history_db
    try:
        lid = int(lesson_id)
    except (TypeError, ValueError):
        return None
    if isinstance(lesson_id, bool) or lid <= 0:
        return None
    with history_db._connect() as conn:
        row = conn.execute(
            "UPDATE audio_lessons SET status = 'generating', error = '', segments = '[]'::jsonb, "
            "duration_sec = 0, progress = 0, completed_at = NULL, updated_at = now() "
            "WHERE id = %s RETURNING *", (lid,),
        ).fetchone()
    return _public_row(row)


def _update_row(lesson_id: int, **fields: Any) -> Optional[Dict[str, Any]]:
    import history_db
    allowed = {"segments", "chapters", "progress", "duration_sec", "status", "error", "completed_at", "script", "transcript", "exit_questions"}
    sets: List[str] = []
    params: List[Any] = []
    for key, value in fields.items():
        if key not in allowed:
            continue
        if key == "completed_at" and value is True:
            sets.append("completed_at = now()")
            continue
        sets.append(key + " = %s")
        if key in ("segments", "chapters", "script", "exit_questions"):
            params.append(history_db._jsonb(value))
        else:
            params.append(value)
    sets.append("updated_at = now()")
    with history_db._connect() as conn:
        row = conn.execute(
            "UPDATE audio_lessons SET " + ", ".join(sets) + " WHERE id = %s RETURNING *",
            tuple(params) + (int(lesson_id),),
        ).fetchone()
    return _public_row(row)


def _default_synthesize_text(text: str, *, voice: str, lang: str, speed: float = 1.0) -> Dict[str, Any]:
    if not cloud_speech.tts_available():
        raise RuntimeError("DEEPINFRA_API_KEY is not set; audio synthesis is unavailable.")
    import tutor_app
    out = tutor_app.synthesize_cached(text, speed, voice=voice, lang=lang)
    if not isinstance(out, dict) or not out.get("audio_b64"):
        raise RuntimeError("Voice synthesis returned no audio.")
    return out


# Tests patch this module attribute to avoid network calls.
synthesize_text = _default_synthesize_text


def _normalize_synth_result(out: Any) -> Tuple[str, float, Optional[str], Optional[Dict[str, Any]]]:
    if isinstance(out, dict):
        audio = out.get("audio_b64")
        adur = out.get("adur") if out.get("adur") is not None else out.get("audio_sec")
        key = out.get("key")
        timing = out.get("timing")
    elif isinstance(out, (tuple, list)) and len(out) >= 3:
        audio, _secs, adur = out[0], out[1], out[2]
        key = None; timing = None
    else:
        raise RuntimeError("Voice synthesis returned an unexpected result")
    if not isinstance(audio, str) or not audio:
        raise RuntimeError("Voice synthesis returned no audio.")
    try:
        duration = max(0.0, float(adur or 0.0))
    except (TypeError, ValueError):
        duration = 0.0
    return audio, duration, key, timing


def synthesize_lesson(lesson_id: Any, *, cancel_event: Any = None, progress_cb: Any = None,
                      shutdown_event: Any = None) -> Optional[Dict[str, Any]]:
    """Synthesize every segment for one lesson, updating progress in the DB.

    Resumes cleanly from already-synthesized segments when restarted by a worker.
    """
    row = get_lesson(lesson_id)
    if not row:
        return None
    if row.get("status") == "ready":
        return row
    try:
        script = validate_script(row.get("script") or {})
        language = speech_packs.normalize_language(row.get("language"))
        segments = build_tts_segments(script, row.get("voice_a"), row.get("voice_b"), language)
    except Exception as exc:
        _update_row(int(row["id"]), status="failed", error=("Invalid lesson script: " + str(exc))[:300])
        return get_lesson(row["id"])
    if not segments:
        _update_row(int(row["id"]), status="failed", error="No lesson segments to synthesize.")
        return get_lesson(row["id"])
    existing_segs = row.get("segments") if isinstance(row.get("segments"), list) else []
    existing_by_i: Dict[int, Dict[str, Any]] = {}
    for es in existing_segs:
        if isinstance(es, dict) and es.get("audio_b64") and es.get("i") is not None:
            try:
                existing_by_i[int(es["i"])] = es
            except (TypeError, ValueError):
                pass
    total = len(segments)
    try:
        for idx, seg in enumerate(segments):
            if cancel_event is not None and cancel_event.is_set():
                if shutdown_event is not None and shutdown_event.is_set():
                    return get_lesson(row["id"])
                _update_row(int(row["id"]), status="failed", error="Audio lesson cancelled.")
                return get_lesson(row["id"])
            prev = existing_by_i.get(int(seg["i"])) if seg.get("i") is not None else None
            if prev and prev.get("text") == seg.get("text") and prev.get("voice") == seg.get("voice"):
                seg["audio_b64"] = prev["audio_b64"]
                seg["duration_sec"] = round(float(prev.get("duration_sec") or 0.0), 3)
                seg["key"] = prev.get("key")
                seg["timing"] = prev.get("timing")
            else:
                out = synthesize_text(seg["text"], voice=seg.get("voice") or speech_packs.DEFAULT_VOICE,
                                      lang=seg.get("lang") or speech_packs.tts_lang_for(language) or speech_packs.DEFAULT_LANG)
                audio, duration, key, timing = _normalize_synth_result(out)
                seg["audio_b64"] = audio
                seg["duration_sec"] = round(duration, 3)
                seg["key"] = key
                seg["timing"] = timing
            progress = min(95, int(round((idx + 1) * 95.0 / total)))
            updated = _update_row(int(row["id"]), segments=segments, progress=progress)
            if not updated:
                return None  # deleted while generating
            if callable(progress_cb):
                try:
                    progress_cb(progress, stage="synthesizing", detail={"lesson_id": int(row["id"]), "done": idx + 1, "total": total})
                except Exception:
                    pass
        # Chapter marks with cumulative start/end seconds.
        chapters: List[Dict[str, Any]] = []
        acc = 0.0
        total_dur = 0.0
        for seg in segments:
            total_dur += float(seg.get("duration_sec") or 0.0)
        by_ch: Dict[int, Dict[str, Any]] = {}
        for seg in segments:
            ci = int(seg.get("chapter_index") or 0)
            start = acc
            end = acc + float(seg.get("duration_sec") or 0.0)
            acc = end
            mark = by_ch.get(ci)
            if mark is None:
                mark = {"index": ci, "title": seg.get("chapter_title") or ("Part %d" % (ci + 1)),
                        "first_segment": int(seg["i"]), "start_sec": round(start, 3), "end_sec": round(end, 3),
                        "segment_count": 0}
                by_ch[ci] = mark
            mark["end_sec"] = round(end, 3)
            mark["segment_count"] = int(mark.get("segment_count") or 0) + 1
        for ci in sorted(by_ch.keys()):
            chapters.append(by_ch[ci])
        _update_row(int(row["id"]), segments=segments, chapters=chapters, duration_sec=round(total_dur, 3),
                    progress=100, status="ready", error="", completed_at=True)
        return get_lesson(row["id"])
    except Exception as exc:
        if shutdown_event is not None and shutdown_event.is_set():
            return get_lesson(row["id"])
        _update_row(int(row["id"]), status="failed", error=("Audio synthesis failed: " + str(exc))[:300])
        return get_lesson(row["id"])


def handle_lesson_job(schema: str, payload: Any, ctx: Any) -> Dict[str, Any]:
    """Durable job_runner handler for audio_lesson synthesis."""
    data = payload if isinstance(payload, dict) else {}
    try:
        lesson_id = int(data.get("lesson_id") or 0)
    except (TypeError, ValueError):
        raise RuntimeError("invalid audio lesson job payload")
    if lesson_id <= 0:
        raise RuntimeError("invalid audio lesson job payload")
    cancel_event = getattr(ctx, "cancel_event", None)
    shutdown_event = getattr(ctx, "shutdown_event", None)
    update_progress = getattr(ctx, "update_progress", None)

    def _progress(pct: int, *, stage: Optional[str] = None, detail: Optional[Dict[str, Any]] = None) -> None:
        if callable(update_progress):
            update_progress(pct, stage=stage, detail=detail)

    result = synthesize_lesson(
        lesson_id,
        cancel_event=cancel_event,
        progress_cb=_progress,
        shutdown_event=shutdown_event,
    )
    if shutdown_event is not None and shutdown_event.is_set():
        return {"ok": False, "interrupted": True, "lesson_id": lesson_id}
    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError("Audio lesson cancelled")
    if result is None:
        return {"ok": True, "lesson_id": lesson_id, "deleted": True}
    if result.get("status") != "ready":
        raise RuntimeError(str(result.get("error") or "Audio synthesis failed")[:300])
    return {
        "ok": True,
        "lesson_id": lesson_id,
        "status": "ready",
        "duration_sec": float(result.get("duration_sec") or 0.0),
    }


def register_job_handlers() -> bool:
    """Register the audio_lesson handler with job_runner (idempotent)."""
    import job_runner
    if not job_runner.has_handler("audio_lesson"):
        job_runner.register_handler("audio_lesson", handle_lesson_job)
    return True


def start_background_synthesis(lesson_id: Any) -> Any:
    """Queue durable audio_lesson synthesis via job_runner (daemon thread fallback if unavailable)."""
    try:
        import job_runner
        import tenant
        register_job_handlers()
        schema = tenant.current_schema()
        return job_runner.submit(schema, "audio_lesson", {"lesson_id": int(lesson_id)}, start=True)
    except Exception as exc:
        print("[audio_lessons] job_runner submit failed, falling back to thread: %r" % (exc,), flush=True)
        ctx = contextvars.copy_context()
        thread = threading.Thread(
            target=ctx.run, args=(synthesize_lesson, lesson_id), daemon=True,
            name="zivo-audio-lesson-%s" % str(lesson_id),
        )
        thread.start()
        return thread
