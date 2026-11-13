"""
User-facing settings for the assistant: one validated object, one source of truth.

Precedence (highest first):
  1. Per-session JSON metadata (job dispatch metadata or room metadata). This is the
     contract the companion app (scope BO-7) will write: caregivers change voice,
     language, level of detail and privacy options without redeploying anything.
  2. Environment variables (.env locally, secrets on LiveKit Cloud).
  3. The defaults below.

Unknown or invalid values are ignored (logged), never fatal: a bad setting from the
companion app must not take the assistant offline for a user who depends on it.
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass, fields

log = logging.getLogger("jarvis.settings")

LANGUAGES = {"ur": "Urdu", "en": "English", "auto": "the language the user speaks"}
DETAIL_LEVELS = ("brief", "normal", "detailed")
VOICES = ("cedar", "ash", "echo", "ballad", "verse", "marin", "sage", "coral", "alloy", "shimmer")


@dataclass
class AssistantSettings:
    # Identity
    assistant_name: str = "Jarvis"      # also the spoken wake word (on-device ESP-SR has "Jarvis")
    user_name: str = ""                 # how to address the user, e.g. "Ammi", "Haris sahab"
    # Language and speech
    language: str = "auto"              # auto (reply in the speaker's language) | ur | en
    detail_level: str = "brief"         # brief | normal | detailed
    voice: str = "cedar"
    voice_speed: float = 0.95           # older listeners: slightly slower than default
    greeting: bool = False              # stay silent until asked something
    # Turn-taking
    wake_word: bool = True              # only answer when addressed by name
    wake_word_position: str = "start"   # start = name must be the first word; anywhere = name anywhere
    followup_window_s: float = 0.0      # >0: ANY speech within this window is answered (no check)
    conversation_window_s: float = 30.0 # after an answer, speech without the name is checked:
                                        # answered if it continues the conversation with us
    allow_interruptions: bool = False   # True only when the device mic can't hear the speaker
    # Privacy (scope BO-8)
    log_transcripts: bool = True        # False = log timings only, never what was said

    def validated(self) -> "AssistantSettings":
        if self.language not in LANGUAGES:
            log.warning("unknown language %r, using ur", self.language)
            self.language = "ur"
        if self.detail_level not in DETAIL_LEVELS:
            log.warning("unknown detail level %r, using brief", self.detail_level)
            self.detail_level = "brief"
        if self.wake_word_position not in ("start", "anywhere"):
            log.warning("unknown wake_word_position %r, using start", self.wake_word_position)
            self.wake_word_position = "start"
        if self.voice not in VOICES:
            log.warning("unknown voice %r, using cedar", self.voice)
            self.voice = "cedar"
        self.voice_speed = min(max(float(self.voice_speed), 0.7), 1.3)
        self.followup_window_s = min(max(float(self.followup_window_s), 0.0), 60.0)
        self.conversation_window_s = min(max(float(self.conversation_window_s), 0.0), 300.0)
        self.assistant_name = (self.assistant_name or "Jarvis").strip()[:32]
        self.user_name = (self.user_name or "").strip()[:48]
        return self

    def public(self) -> dict:
        return asdict(self)


_ENV = {  # setting -> environment variable
    "assistant_name": "ASSISTANT_NAME", "user_name": "USER_NAME", "language": "LANGUAGE",
    "detail_level": "DETAIL_LEVEL", "voice": "VOICE", "voice_speed": "VOICE_SPEED",
    "greeting": "GREETING", "wake_word": "WAKE_WORD", "wake_word_position": "WAKE_WORD_POSITION",
    "followup_window_s": "FOLLOWUP_WINDOW_S", "conversation_window_s": "CONVERSATION_WINDOW_S",
    "allow_interruptions": "ALLOW_INTERRUPTIONS", "log_transcripts": "LOG_TRANSCRIPTS",
}


def _coerce(kind, value):
    if kind is bool or kind == "bool":
        return value if isinstance(value, bool) else str(value).strip().lower() in ("1", "true", "yes", "on")
    if kind is float or kind == "float":
        return float(value)
    return str(value)


def load_settings(*metadata_json: str | None) -> AssistantSettings:
    """Defaults <- environment <- each metadata JSON string in order (later wins)."""
    s = AssistantSettings()
    types = {f.name: f.type for f in fields(AssistantSettings)}
    for name, var in _ENV.items():
        raw = os.getenv(var)
        if raw not in (None, ""):
            try:
                setattr(s, name, _coerce(types[name], raw))
            except ValueError:
                log.warning("ignoring invalid %s=%r", var, raw)
    for blob in metadata_json:
        if not blob:
            continue
        try:
            data = json.loads(blob)
        except json.JSONDecodeError:
            continue                      # metadata that isn't ours (or isn't JSON)
        settings = data.get("settings", data) if isinstance(data, dict) else {}
        for name, value in settings.items():
            if name in types:
                try:
                    setattr(s, name, _coerce(types[name], value))
                except (TypeError, ValueError):
                    log.warning("ignoring invalid setting %s=%r", name, value)
    return s.validated()
