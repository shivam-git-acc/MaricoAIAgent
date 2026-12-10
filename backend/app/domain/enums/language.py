from __future__ import annotations

from enum import StrEnum


class Language(StrEnum):
    """The ten preferred languages present in Retailer_Master / Retailer_Preferences.

    Counts in the supplied dataset: Hindi 30, Tamil 15, Gujarati 10, Marathi 10,
    Telugu 10, Kannada 5, Malayalam 5, Bengali 5, Odia 5, Assamese 5. The two sheets
    agree on all 100 rows, so either is a valid source.

    ``English`` is not a stored preference but is a valid *runtime* language: a retailer
    may switch to it mid-call (Call_Scenarios CS05).
    """

    HINDI = "Hindi"
    ENGLISH = "English"
    TAMIL = "Tamil"
    TELUGU = "Telugu"
    MARATHI = "Marathi"
    GUJARATI = "Gujarati"
    KANNADA = "Kannada"
    MALAYALAM = "Malayalam"
    BENGALI = "Bengali"
    ODIA = "Odia"
    ASSAMESE = "Assamese"

    @property
    def bcp47(self) -> str:
        """Tag for the browser Web Speech API (SpeechRecognition.lang / voice match)."""
        return {
            Language.HINDI: "hi-IN",
            Language.ENGLISH: "en-IN",
            Language.TAMIL: "ta-IN",
            Language.TELUGU: "te-IN",
            Language.MARATHI: "mr-IN",
            Language.GUJARATI: "gu-IN",
            Language.KANNADA: "kn-IN",
            Language.MALAYALAM: "ml-IN",
            Language.BENGALI: "bn-IN",
            Language.ODIA: "or-IN",
            Language.ASSAMESE: "as-IN",
        }[self]

    @property
    def browser_speech_supported(self) -> bool:
        """Chrome's SpeechRecognition has no usable Odia or Assamese model.

        For those two the console must fall back to text entry, or to a server-side
        Indic provider via SpeechPort. Stated openly rather than silently degrading.
        """
        return self not in {Language.ODIA, Language.ASSAMESE}

    @property
    def endonym(self) -> str:
        return {
            Language.HINDI: "हिन्दी",
            Language.ENGLISH: "English",
            Language.TAMIL: "தமிழ்",
            Language.TELUGU: "తెలుగు",
            Language.MARATHI: "मराठी",
            Language.GUJARATI: "ગુજરાતી",
            Language.KANNADA: "ಕನ್ನಡ",
            Language.MALAYALAM: "മലയാളം",
            Language.BENGALI: "বাংলা",
            Language.ODIA: "ଓଡ଼ିଆ",
            Language.ASSAMESE: "অসমীয়া",
        }[self]

    @classmethod
    def parse(cls, raw: str | None) -> Language:
        if not raw:
            return cls.HINDI
        key = raw.strip().lower()
        for member in cls:
            if member.value.lower() == key or member.bcp47.lower() == key:
                return member
        aliases = {
            "hi": cls.HINDI, "en": cls.ENGLISH, "ta": cls.TAMIL, "te": cls.TELUGU,
            "mr": cls.MARATHI, "gu": cls.GUJARATI, "kn": cls.KANNADA,
            "ml": cls.MALAYALAM, "bn": cls.BENGALI, "or": cls.ODIA, "as": cls.ASSAMESE,
            "oriya": cls.ODIA, "assami": cls.ASSAMESE, "hinglish": cls.HINDI,
        }
        if key in aliases:
            return aliases[key]
        raise ValueError(f"unrecognised language: {raw!r}")
