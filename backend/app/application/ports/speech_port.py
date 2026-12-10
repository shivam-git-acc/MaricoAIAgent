"""Speech port.

The console uses the browser's Web Speech API, which needs nothing installed and covers
eight of the ten languages in this dataset. It does not cover Odia or Assamese, and it
has no real model for the Hindi-English code-mixing a telecaller actually hears.

This port exists so a server-side Indic provider can replace it without the
conversation layer noticing. ``VOICE_MODE`` selects between them.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from app.domain.enums import Language


@dataclass(frozen=True, slots=True)
class Transcript:
    text: str
    language: Language
    confidence: float
    is_final: bool = True


@dataclass(frozen=True, slots=True)
class Utterance:
    audio: bytes
    mime_type: str
    language: Language


class SpeechPort(Protocol):
    @property
    def provider_name(self) -> str: ...

    @property
    def supported_languages(self) -> frozenset[Language]: ...

    async def transcribe(self, audio: bytes, *, language: Language, mime_type: str) -> Transcript: ...
    async def synthesise(self, text: str, *, language: Language) -> Utterance: ...
