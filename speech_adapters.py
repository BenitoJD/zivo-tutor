#!/usr/bin/env python3
"""Provider-agnostic speech and realtime voice-to-voice adapter contracts.

Wraps Zivo's on-device TinyASR (local_asr, no ASR API) and cloud Xiaomi MiMo TTS
(cloud_speech) behind clean AsrAdapter / TtsAdapter protocols and defines the
bidirectional RealtimeVoiceAdapter contract for future native speech-to-speech
backends.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterator, List, Optional, Protocol


@dataclass(frozen=True)
class AsrResult:
    text: str
    language: str = ""
    duration_sec: float = 0.0
    words: List[Dict[str, Any]] = field(default_factory=list)
    provider: str = ""
    model: str = ""


@dataclass(frozen=True)
class TtsResult:
    audio_bytes: bytes
    mime: str = "audio/wav"
    duration_sec: float = 0.0
    word_timings: List[Dict[str, Any]] = field(default_factory=list)
    provider: str = ""
    model: str = ""
    supports_native_timestamps: bool = False


@dataclass(frozen=True)
class RealtimeEvent:
    kind: str  # user_transcript_delta | assistant_audio_delta | assistant_text_delta | tool_call | interrupted | turn_done | error
    data: Dict[str, Any] = field(default_factory=dict)


class AsrAdapter(Protocol):
    name: str

    def is_available(self) -> bool:
        ...

    def transcribe_batch(
        self,
        audio_bytes: bytes,
        *,
        mime: str = "audio/wav",
        language: Optional[str] = None,
        timestamps: bool = False,
    ) -> AsrResult:
        ...


class TtsAdapter(Protocol):
    name: str
    supports_word_timestamps: bool

    def is_available(self) -> bool:
        ...

    def synthesize(
        self,
        text: str,
        *,
        voice: str = "af_heart",
        speed: float = 1.0,
        language: Optional[str] = None,
        instruct: Optional[str] = None,
    ) -> TtsResult:
        ...


class RealtimeVoiceSession(Protocol):
    def send_audio_pcm(self, pcm_bytes: bytes, sample_rate: int = 16000) -> None:
        ...

    def send_tool_result(self, call_id: str, output: Dict[str, Any]) -> None:
        ...

    def receive_events(self) -> Iterator[RealtimeEvent]:
        ...

    def interrupt(self) -> None:
        ...

    def close(self) -> None:
        ...


class RealtimeVoiceAdapter(Protocol):
    """Contract for native bidirectional speech-to-speech providers."""

    name: str

    def is_available(self) -> bool:
        ...

    def open_session(
        self,
        *,
        system_prompt: str,
        tools: List[Dict[str, Any]],
        voice: str = "",
        language: str = "en",
        barge_in: bool = True,
        on_tool_call: Optional[Callable[[str, Dict[str, Any]], Dict[str, Any]]] = None,
    ) -> RealtimeVoiceSession:
        ...


class TinyAsrAdapter:
    name = "tinyasr"

    def is_available(self) -> bool:
        try:
            import local_asr
            return bool(local_asr.asr_available())
        except Exception:
            return False

    def transcribe_batch(
        self,
        audio_bytes: bytes,
        *,
        mime: str = "audio/wav",
        language: Optional[str] = None,
        timestamps: bool = False,
    ) -> AsrResult:
        import local_asr
        out = local_asr.transcribe_bytes(
            audio_bytes, mime=mime, language=language, fast=not timestamps,
        )
        if isinstance(out, dict):
            return AsrResult(
                text=str(out.get("text") or ""),
                language=str(out.get("language") or language or ""),
                duration_sec=float(out.get("duration") or 0.0),
                words=list(out.get("words") or []),
                provider=local_asr.asr_provider(),
                model=local_asr.asr_model(),
            )
        return AsrResult(
            text=str(out or ""),
            language=str(language or ""),
            provider=local_asr.asr_provider(),
            model=local_asr.asr_model(),
        )


# Backwards-compatible name for imports that referenced the old cloud adapter.
DeepInfraAsrAdapter = TinyAsrAdapter


class DeepInfraTtsAdapter:
    name = "deepinfra"
    supports_word_timestamps = False

    def is_available(self) -> bool:
        try:
            import cloud_speech
            return bool(cloud_speech.tts_available())
        except Exception:
            return False

    def synthesize(
        self,
        text: str,
        *,
        voice: str = "af_heart",
        speed: float = 1.0,
        language: Optional[str] = None,
        instruct: Optional[str] = None,
    ) -> TtsResult:
        import base64
        import cloud_speech
        kwargs: Dict[str, Any] = {"speed": speed, "voice": voice}
        if instruct is not None:
            kwargs["instruct"] = instruct
        res = cloud_speech.synthesize_wav(text, **kwargs)
        raw = res if isinstance(res, (bytes, bytearray)) else (
            base64.b64decode(res.get("audio_b64") or "") if isinstance(res, dict) else b""
        )
        dur = float(res.get("duration") or 0.0) if isinstance(res, dict) else 0.0
        return TtsResult(
            audio_bytes=bytes(raw),
            mime="audio/wav",
            duration_sec=dur,
            word_timings=[],
            provider=cloud_speech.tts_provider(),
            model=cloud_speech.tts_model(),
            supports_native_timestamps=False,
        )


class SpeechRouter:
    """Central registry for ASR, TTS, and optional realtime S2S adapters."""

    def __init__(
        self,
        asr: Optional[AsrAdapter] = None,
        tts: Optional[TtsAdapter] = None,
        realtime: Optional[RealtimeVoiceAdapter] = None,
    ) -> None:
        self.asr: AsrAdapter = asr or TinyAsrAdapter()
        self.tts: TtsAdapter = tts or DeepInfraTtsAdapter()
        self.realtime: Optional[RealtimeVoiceAdapter] = realtime

    def capabilities(self) -> Dict[str, Any]:
        return {
            "asr": {"provider": self.asr.name, "available": self.asr.is_available()},
            "tts": {
                "provider": self.tts.name,
                "available": self.tts.is_available(),
                "native_timestamps": bool(getattr(self.tts, "supports_word_timestamps", False)),
            },
            "realtime_s2s": {
                "configured": self.realtime is not None,
                "provider": self.realtime.name if self.realtime is not None else "",
                "available": bool(self.realtime.is_available()) if self.realtime is not None else False,
            },
        }


class OpenAIRealtimeAdapter:
    """Opt-in adapter descriptor for OpenAI Realtime bidirectional speech-to-speech.

    Activated only when ZIVO_REALTIME_VOICE_PROVIDER=openai and OPENAI_API_KEY is set.
    """

    name = "openai_realtime"
    endpoint = "wss://api.openai.com/v1/realtime"

    def is_available(self) -> bool:
        import os
        return (
            os.environ.get("ZIVO_REALTIME_VOICE_PROVIDER", "").strip().lower() == "openai"
            and bool(os.environ.get("OPENAI_API_KEY", "").strip())
        )

    def open_session(
        self,
        *,
        system_prompt: str,
        tools: List[Dict[str, Any]],
        voice: str = "alloy",
        language: str = "en",
        barge_in: bool = True,
        on_tool_call: Optional[Callable[[str, Dict[str, Any]], Dict[str, Any]]] = None,
    ) -> RealtimeVoiceSession:
        if not self.is_available():
            raise RuntimeError("OpenAI Realtime not configured (set ZIVO_REALTIME_VOICE_PROVIDER=openai and OPENAI_API_KEY)")
        raise NotImplementedError("WebSocket client transport requires runtime websocket package installation")


def _default_realtime_adapter() -> Optional[RealtimeVoiceAdapter]:
    import os
    if os.environ.get("ZIVO_REALTIME_VOICE_PROVIDER", "").strip().lower() == "openai":
        return OpenAIRealtimeAdapter()
    return None


DEFAULT_SPEECH_ROUTER = SpeechRouter(realtime=_default_realtime_adapter())
