#!/usr/bin/env python3
"""Deterministic language roleplay drills with bounded reply, correction and gloss.

No provider or LLM calls happen here: replies come from small per-language,
per-level template sets seeded deterministically from the learner turn, so the
feature works offline and never depends on Pi availability. Attempts are saved
in the tenant's language_drill_attempts table.
"""
from __future__ import annotations

import hashlib
import re
from typing import Any, Dict, List, Optional

import speech_packs

_LONG_DASH_RE = re.compile(r"[\u2012\u2013\u2014\u2015\u2212]")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f]")
_WORD_RE = re.compile(r"[^\W_]+", re.UNICODE)
_STOPWORDS = {
    "the", "a", "an", "and", "or", "but", "to", "of", "in", "on", "at", "for", "is", "are", "am",
    "i", "you", "it", "this", "that", "with", "my", "me", "we", "be", "do", "did", "have", "has",
    "el", "la", "los", "las", "un", "una", "y", "o", "de", "del", "en", "que", "es", "son", "me",
    "mi", "yo", "tu", "por", "para", "con", "se", "lo", "al", "है", "हैं", "और", "में", "का", "की",
    "के", "को", "से", "यह", "वह", "मैं", "तुम", "आप", "आहे", "आणि", "मध्ये", "चा", "ची", "चे", "ला",
    "ते", "ती", "हे", "ही", "मी", "तू", "तुम्ही",
}
_LEVEL_ALIASES = {
    "beginner": "beginner", "a1": "beginner", "a2": "beginner", "easy": "beginner", "basic": "beginner", "start": "beginner",
    "intermediate": "intermediate", "b1": "intermediate", "b2": "intermediate", "medium": "intermediate", "mid": "intermediate",
    "advanced": "advanced", "c1": "advanced", "c2": "advanced", "hard": "advanced", "expert": "advanced",
}
_SCENARIO_DEFAULTS = {
    "en": "everyday conversation",
    "es": "conversación diaria",
    "hi": "रोज़मर्रा की बातचीत",
    "mr": "दैनंदिन संभाषण",
}
# Template sets: (reply template, English gloss template). {topic} is the bounded topic phrase.
_TEMPLATES: Dict[str, Dict[str, List[tuple]]] = {
    "en": {
        "beginner": [
            ("Nice work! You mentioned {topic}. Can you tell me one more thing about it?",
             "Encouragement plus a simple follow up question about {topic}."),
            ("Good start. Let us keep going with {topic}. What happens next?",
             "A simple prompt to continue the idea about {topic}."),
            ("That makes sense. Try a full sentence about {topic} with a place or time.",
             "A prompt to extend the sentence about {topic}."),
        ],
        "intermediate": [
            ("Thanks, that is clear. You connected {topic} with your own idea. What reason supports it?",
             "The tutor confirms your idea about {topic} and asks for a reason."),
            ("Good detail about {topic}. How would you explain the same point to a friend in two sentences?",
             "The tutor asks you to rephrase the idea about {topic} simply."),
            ("Interesting answer. What would change if {topic} happened in a different situation?",
             "The tutor asks a what-if question about {topic}."),
        ],
        "advanced": [
            ("Strong answer. You gave a nuanced view of {topic}. What counterexample would test that view?",
             "The tutor challenges the view of {topic} with a counterexample prompt."),
            ("Well argued. Compare your claim about {topic} with the strongest opposing view.",
             "The tutor asks for a balanced comparison about {topic}."),
            ("That is precise. Summarise the tradeoffs in {topic} in one compact sentence.",
             "The tutor asks for a compact summary of tradeoffs about {topic}."),
        ],
    },
    "es": {
        "beginner": [
            ("¡Muy bien! Hablaste de {topic}. ¿Puedes decirme una cosa más sobre {topic}?",
             "Very good! You talked about {topic}. Can you tell me one more thing about {topic}?"),
            ("Buen comienzo. Seguimos con {topic}. ¿Qué pasa después?",
             "Good start. Let us continue with {topic}. What happens next?"),
            ("Tiene sentido. Intenta una frase completa sobre {topic} con un lugar o una hora.",
             "That makes sense. Try a full sentence about {topic} with a place or time."),
        ],
        "intermediate": [
            ("Gracias, está claro. Relacionaste {topic} con tu propia idea. ¿Qué razón lo apoya?",
             "Thanks, that is clear. You connected {topic} with your own idea. What reason supports it?"),
            ("Buen detalle sobre {topic}. ¿Cómo explicarías la misma idea a un amigo en dos frases?",
             "Good detail about {topic}. How would you explain the same idea to a friend in two sentences?"),
            ("Respuesta interesante. ¿Qué cambiaría si {topic} pasara en otra situación?",
             "Interesting answer. What would change if {topic} happened in another situation?"),
        ],
        "advanced": [
            ("Muy buena respuesta. Diste una visión matizada de {topic}. ¿Qué contraejemplo probaría esa visión?",
             "Very good answer. You gave a nuanced view of {topic}. What counterexample would test that view?"),
            ("Bien argumentado. Compara tu opinión sobre {topic} con la opinión contraria más fuerte.",
             "Well argued. Compare your view about {topic} with the strongest opposing view."),
            ("Muy preciso. Resume las ventajas y desventajas de {topic} en una frase breve.",
             "Very precise. Summarise the pros and cons of {topic} in one short sentence."),
        ],
    },
    "hi": {
        "beginner": [
            ("बहुत अच्छा! आपने {topic} के बारे में बताया। क्या आप इसके बारे में एक बात और बता सकते हैं?",
             "Very good! You talked about {topic}. Can you tell me one more thing about it?"),
            ("अच्छी शुरुआत। हम {topic} पर आगे बढ़ते हैं। आगे क्या होता है?",
             "Good start. We continue with {topic}. What happens next?"),
            ("यह समझ में आता है। {topic} के बारे में जगह या समय के साथ एक पूरा वाक्य बनाइए।",
             "That makes sense. Make a full sentence about {topic} with a place or time."),
        ],
        "intermediate": [
            ("धन्यवाद, यह स्पष्ट है। आपने {topic} को अपने विचार से जोड़ा। इसका कारण क्या है?",
             "Thanks, that is clear. You connected {topic} with your idea. What is the reason?"),
            ("{topic} के बारे में अच्छी जानकारी। इसे किसी मित्र को दो वाक्यों में कैसे समझाएँगे?",
             "Good detail about {topic}. How would you explain it to a friend in two sentences?"),
            ("दिलचस्प उत्तर। अगर {topic} किसी दूसरी स्थिति में होता तो क्या बदलता?",
             "Interesting answer. What would change if {topic} happened in another situation?"),
        ],
        "advanced": [
            ("बहुत अच्छा उत्तर। आपने {topic} पर सूक्ष्म दृष्टिकोण दिया। इसकी परीक्षा किस प्रति उदाहरण से होगी?",
             "Very good answer. You gave a nuanced view of {topic}. What counterexample would test it?"),
            ("अच्छा तर्क। {topic} पर अपने विचार की तुलना सबसे मजबूत विपरीत विचार से कीजिए।",
             "Well argued. Compare your view on {topic} with the strongest opposing view."),
            ("सटीक। {topic} के लाभ और हानि को एक छोटे वाक्य में समझाइए।",
             "Precise. Summarise the benefits and drawbacks of {topic} in one short sentence."),
        ],
    },
    "mr": {
        "beginner": [
            ("खूप छान! तुम्ही {topic} बद्दल सांगितले. तुम्ही त्याबद्दल अजून एक गोष्ट सांगू शकता का?",
             "Very good! You talked about {topic}. Can you tell me one more thing about it?"),
            ("चांगली सुरुवात. आपण {topic} पुढे नेतो. पुढे काय होते?",
             "Good start. Let us continue with {topic}. What happens next?"),
            ("हे समजते. {topic} बद्दल जागा किंवा वेळ घालून एक पूर्ण वाक्य तयार करा.",
             "That makes sense. Make a full sentence about {topic} with a place or time."),
        ],
        "intermediate": [
            ("धन्यवाद, हे स्पष्ट आहे. तुम्ही {topic} तुमच्या विचाराशी जोडले. त्याचे कारण काय?",
             "Thanks, that is clear. You connected {topic} with your idea. What is the reason?"),
            ("{topic} बद्दल चांगली माहिती. हे मित्राला दोन वाक्यांत कसे समजावाल?",
             "Good detail about {topic}. How would you explain it to a friend in two sentences?"),
            ("मनोरंजक उत्तर. {topic} दुसऱ्या परिस्थितीत झाले तर काय बदलेल?",
             "Interesting answer. What would change if {topic} happened in another situation?"),
        ],
        "advanced": [
            ("खूप चांगले उत्तर. तुम्ही {topic} बद्दल सूक्ष्म मत मांडले. त्याची परीक्षा कोणत्या प्रति उदाहरणाने होईल?",
             "Very good answer. You gave a nuanced view of {topic}. What counterexample would test it?"),
            ("चांगला युक्तिवाद. {topic} बद्दलच्या तुमच्या मताची तुलना सर्वात मजबूत विरुद्ध मताशी करा.",
             "Well argued. Compare your view on {topic} with the strongest opposing view."),
            ("अचूक. {topic} चे फायदे आणि तोटे एका छोट्या वाक्यात सांगा.",
             "Precise. Summarise the pros and cons of {topic} in one short sentence."),
        ],
    },
}
_OPENINGS: Dict[str, List[str]] = {
    "en": ["Hi! Let us practise {scenario}. Tell me what you would say first.",
           "Welcome. Imagine this scene: {scenario}. What happens first?"],
    "es": ["¡Hola! Practiquemos {scenario}. ¿Qué dices primero?",
           "Bienvenido. Imagina esta escena: {scenario}. ¿Qué pasa primero?"],
    "hi": ["नमस्ते! आइए {scenario} का अभ्यास करें। आप पहले क्या कहेंगे?",
           "स्वागत है। इस स्थिति की कल्पना कीजिए: {scenario}. पहले क्या होता है?"],
    "mr": ["नमस्कार! चला {scenario} चा सराव करू. तुम्ही आधी काय म्हणाल?",
           "स्वागत आहे. ही परिस्थिती कल्पना करा: {scenario}. आधी काय होते?"],
}
_TEMPLATE_GLOSS_FALLBACK = "The tutor replies about {topic} and asks a follow up question."


def _clean(value: Any, limit: int = 300) -> str:
    s = _CONTROL_RE.sub("", str(value if value is not None else ""))
    s = _LONG_DASH_RE.sub(" ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit].strip()


def normalize_level(level: Any) -> str:
    val = str(level or "").strip().lower()
    return _LEVEL_ALIASES.get(val, "beginner")


def normalize_scenario(scenario: Any, language: str = "en") -> str:
    s = _clean(scenario, 120)
    if not s:
        s = _SCENARIO_DEFAULTS.get(language, _SCENARIO_DEFAULTS["en"])
    return s


def extract_topic(learner_text: Any, language: str = "en") -> str:
    """Pick a short, bounded topic phrase from the learner turn."""
    text = _clean(learner_text, 500)
    words = _WORD_RE.findall(text)
    picked: List[str] = []
    for w in words:
        low = w.casefold()
        if low in _STOPWORDS:
            continue
        if len(w) < 2:
            continue
        picked.append(w)
        if len(picked) >= 4:
            break
    if not picked:
        picked = words[:3]
    topic = " ".join(picked)[:48].strip()
    if not topic:
        topic = {"en": "your idea", "es": "tu idea", "hi": "आपका विचार", "mr": "तुमचा विचार"}.get(language, "your idea")
    return topic


def opening_line(language: Any, level: Any = "beginner", scenario: Any = None) -> Dict[str, str]:
    lang = speech_packs.normalize_language(language)
    lvl = normalize_level(level)
    scen = normalize_scenario(scenario, lang)
    idx = _stable_index(scen + "|" + lvl, len(_OPENINGS[lang]))
    text = _OPENINGS[lang][idx].format(scenario=scen)
    gloss = "Opening line for the %s roleplay: %s" % (lvl, scen)
    return {"language": lang, "level": lvl, "scenario": scen, "opening": text, "gloss": gloss}


def _stable_index(seed: str, size: int) -> int:
    if size <= 1:
        return 0
    digest = hashlib.sha1(seed.encode("utf-8")).hexdigest()
    return int(digest[:8], 16) % size


def _correct_learner_text(text: str, language: str) -> Dict[str, Any]:
    original = text
    corrected = _clean(text, 1000)
    notes: List[str] = []
    # Remove immediate duplicated words ("yo yo quiero").
    corrected = re.sub(r"\b(\w+)(\s+\1\b)+", r"\1", corrected, flags=re.IGNORECASE | re.UNICODE)
    # Capitalize the first letter for Latin scripts.
    if corrected and corrected[0].isalpha() and corrected[0].islower():
        corrected = corrected[0].upper() + corrected[1:]
    if corrected and corrected[-1] not in ".!?।":
        corrected += "?"
    if language == "es":
        if re.search(r"\b(i|want|please|the|yes|no|thanks?|hello|good|where|what|how|can)\b", corrected, re.I):
            notes.append("Try using Spanish words instead of English ones.")
        if re.search(r"(^|[.!?]\s+|\b)(que|como|donde|cuando)\b", corrected) and "?" in corrected:
            notes.append("Question words like qué, cómo and dónde carry an accent.")
    elif language in ("hi", "mr"):
        if re.search(r"[A-Za-z]", corrected) and not re.search(r"[\u0900-\u097F]", corrected):
            notes.append("Try writing or saying this in Devanagari script.")
    if len(_WORD_RE.findall(corrected)) < 2:
        notes.append("Add a few more words to make a full sentence.")
    if not notes and corrected == original:
        notes.append("Clear and complete. Keep going.")
    return {"original": original, "corrected": corrected, "notes": notes[:3],
            "changed": corrected != original}


def build_drill_reply(language: Any, level: Any, scenario: Any, learner_text: Any) -> Dict[str, Any]:
    """Return a bounded deterministic roleplay reply: {reply, correction, gloss}.

    Raises ValueError for empty or oversized learner_text so the route can send 400.
    """
    if not isinstance(learner_text, str):
        raise ValueError("learner_text must be a string")
    text = _clean(learner_text, 10000)
    if not text:
        raise ValueError("learner_text is required")
    if len(text) > 1000:
        raise ValueError("learner_text is too long (max 1000 characters)")
    lang = speech_packs.normalize_language(language)
    lvl = normalize_level(level)
    scen = normalize_scenario(scenario, lang)
    topic = extract_topic(text, lang)
    templates = _TEMPLATES.get(lang, _TEMPLATES["en"]).get(lvl) or _TEMPLATES["en"]["beginner"]
    idx = _stable_index("%s|%s|%s|%s" % (lang, lvl, scen, text[:200]), len(templates))
    reply_tpl, gloss_tpl = templates[idx]
    reply = _clean(reply_tpl.format(topic=topic), 500)
    gloss = _clean(gloss_tpl.format(topic=topic), 500) or _TEMPLATE_GLOSS_FALLBACK.format(topic=topic)
    correction = _correct_learner_text(text, lang)
    return {"reply": reply, "correction": correction, "gloss": gloss,
            "language": lang, "level": lvl, "scenario": scen, "topic": topic}


def _public_attempt(row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not row:
        return None
    created = row.get("created_at")
    correction = row.get("correction")
    if not isinstance(correction, dict):
        correction = {}
    return {
        "id": int(row["id"]),
        "language": row.get("language") or "en",
        "level": row.get("level") or "",
        "scenario": row.get("scenario") or "",
        "learner_text": row.get("learner_text") or "",
        "reply_text": row.get("reply_text") or "",
        "reply": row.get("reply_text") or "",
        "correction": correction,
        "gloss": row.get("gloss") or "",
        "created_at": created.isoformat() if hasattr(created, "isoformat") else created,
    }


def save_attempt(language: Any, level: Any, scenario: Any, learner_text: Any,
                 reply: Any, correction: Any, gloss: Any) -> Dict[str, Any]:
    import history_db
    try:
        corr = correction if isinstance(correction, dict) else {}
        with history_db._connect() as conn:
            row = conn.execute(
                "INSERT INTO language_drill_attempts (language, level, scenario, learner_text, reply_text, correction, gloss) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING *",
                (str(language or "en")[:12], str(level or "")[:24], str(scenario or "")[:160],
                 str(learner_text or "")[:1500], str(reply or "")[:1000],
                 history_db._jsonb(corr), str(gloss or "")[:1000]),
            ).fetchone()
    except Exception:
        raise
    return _public_attempt(row) or {}


def list_attempts(language: Optional[str] = None, limit: int = 20) -> List[Dict[str, Any]]:
    import history_db
    try:
        lim = max(1, min(int(limit or 20), 100))
    except (TypeError, ValueError):
        lim = 20
    lang = speech_packs.normalize_language(language) if language else ""
    with history_db._connect() as conn:
        if lang:
            rows = conn.execute(
                "SELECT * FROM language_drill_attempts WHERE lower(language) = %s ORDER BY created_at DESC, id DESC LIMIT %s",
                (lang, lim),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM language_drill_attempts ORDER BY created_at DESC, id DESC LIMIT %s",
                (lim,),
            ).fetchall()
    return [a for a in (_public_attempt(r) for r in rows) if a]
