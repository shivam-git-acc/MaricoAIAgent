"""Speech endpoints: a port with no server-side provider behind it yet.

The prototype does speech in the browser, with the Web Speech API. These endpoints
exist so that swapping to a server-side Indic provider is an adapter change rather than
a change to the conversation layer, and they are honest about their current state: with
``VOICE_MODE=browser`` they return 501 with an explanation rather than silence or a
stub transcript, because a fake transcript is worse than a clear "not configured".

Why a server-side port is needed at all: browser recognition is Chrome-only, has no
model for Hindi-English code-mixing, and has no Odia or Assamese at all -- and those
two are 10 of the 100 retailers in this dataset.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, status

from app.api.deps import SettingsDep
from app.api.v1.schemas import SpeechToTextRequest, TextToSpeechRequest
from app.domain.enums import Language

router = APIRouter(tags=["speech"])

# BCP-47 tags for the browser's SpeechRecognition and speechSynthesis. Odia and
# Assamese have no widely supported tag, which is the gap the server-side port closes.
BROWSER_LANGUAGE_TAGS: dict[Language, str | None] = {
    Language.HINDI: "hi-IN",
    Language.ENGLISH: "en-IN",
    Language.TAMIL: "ta-IN",
    Language.TELUGU: "te-IN",
    Language.MARATHI: "mr-IN",
    Language.GUJARATI: "gu-IN",
    Language.KANNADA: "kn-IN",
    Language.MALAYALAM: "ml-IN",
    Language.BENGALI: "bn-IN",
    Language.ODIA: None,
    Language.ASSAMESE: None,
}


def _not_configured(mode: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail={
            "code": "SPEECH_PROVIDER_NOT_CONFIGURED",
            "message": (
                "Server-side speech is not configured. The prototype uses the "
                "browser's Web Speech API."
            ),
            "voice_mode": mode,
        },
    )


@router.get("/speech/config")
async def speech_config(settings: SettingsDep) -> dict[str, Any]:
    """What the browser needs in order to listen and speak, per language."""
    return {
        "voice_mode": settings.voice_mode,
        "server_side_available": settings.voice_mode == "server",
        "languages": [
            {
                "language": language.value,
                "browser_tag": tag,
                "browser_supported": tag is not None,
                "note": (
                    None if tag is not None
                    else "No browser speech support; needs a server-side provider."
                ),
            }
            for language, tag in BROWSER_LANGUAGE_TAGS.items()
        ],
        "known_limits": [
            "Web Speech recognition is Chrome-only.",
            "No model for Hindi-English code-mixing; expect errors on mixed speech.",
            "Odia and Assamese are unsupported in the browser.",
            "Text input remains available at all times.",
        ],
    }


@router.post("/speech/stt")
async def speech_to_text(
    payload: SpeechToTextRequest, settings: SettingsDep
) -> dict[str, Any]:
    if settings.voice_mode != "server":
        raise _not_configured(settings.voice_mode)
    raise _not_configured(settings.voice_mode)


@router.post("/speech/tts")
async def text_to_speech(
    payload: TextToSpeechRequest, settings: SettingsDep
) -> dict[str, Any]:
    if settings.voice_mode != "server":
        raise _not_configured(settings.voice_mode)
    raise _not_configured(settings.voice_mode)
