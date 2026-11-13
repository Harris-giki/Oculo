"""
Speech-to-Text, vision LLM and Text-to-Speech providers.

Pick providers in .env:
  STT_PROVIDER = openai | groq
  LLM_PROVIDER = anthropic | openai | groq
  TTS_PROVIDER = openai | elevenlabs | offline
Model names are also set in .env, so you can change them without touching code
when a provider renames or retires a model.
"""
import base64
import io
import os
import subprocess
import sys
import tempfile

import httpx
import numpy as np
import soundfile as sf

SYSTEM_PROMPT = os.getenv("SYSTEM_PROMPT") or (
    "You are a helpful voice assistant running on a small wearable camera. "
    "With each question you get a photo of what the user is looking at right now. "
    "Use the photo when the question is about the surroundings; ignore it otherwise. "
    "Your answer will be spoken aloud, so reply in one to three short, natural sentences. "
    "No markdown, lists, emojis or special symbols."
)


def _env(name, default=None):
    v = os.getenv(name)
    return v if v not in (None, "") else default


def _require(name):
    v = _env(name)
    if not v:
        raise RuntimeError(f"{name} is missing. Add it to server/.env")
    return v


def _openai_compatible(provider):
    from openai import OpenAI
    if provider == "groq":
        return OpenAI(api_key=_require("GROQ_API_KEY"), base_url="https://api.groq.com/openai/v1")
    return OpenAI(api_key=_require("OPENAI_API_KEY"))


# ---------------------------------------------------------------- STT
def transcribe(wav_bytes: bytes) -> str:
    provider = _env("STT_PROVIDER", "openai")
    default_model = {"openai": "gpt-4o-mini-transcribe", "groq": "whisper-large-v3-turbo"}[provider]
    client = _openai_compatible(provider)
    kwargs = {}
    lang = _env("STT_LANGUAGE")          # e.g. "en" or "ur"; empty = auto-detect
    if lang:
        kwargs["language"] = lang
    result = client.audio.transcriptions.create(
        model=_env("STT_MODEL", default_model),
        file=("speech.wav", wav_bytes, "audio/wav"),
        **kwargs,
    )
    return (result.text or "").strip()


# ---------------------------------------------------------------- LLM
def ask_llm(question: str, jpeg: bytes | None, history: list[dict]) -> str:
    provider = _env("LLM_PROVIDER", "anthropic")
    if provider == "anthropic":
        return _ask_anthropic(question, jpeg, history)
    return _ask_openai_compatible(provider, question, jpeg, history)


def _ask_anthropic(question, jpeg, history):
    import anthropic
    client = anthropic.Anthropic(api_key=_require("ANTHROPIC_API_KEY"))
    content = []
    if jpeg:
        content.append({
            "type": "image",
            "source": {"type": "base64", "media_type": "image/jpeg",
                       "data": base64.b64encode(jpeg).decode()},
        })
    content.append({"type": "text", "text": question})
    msg = client.messages.create(
        model=_env("LLM_MODEL", "claude-haiku-5-5"),
        max_tokens=300,
        system=SYSTEM_PROMPT,
        messages=history + [{"role": "user", "content": content}],
    )
    return "".join(b.text for b in msg.content if b.type == "text").strip()


def _ask_openai_compatible(provider, question, jpeg, history):
    client = _openai_compatible(provider)
    default_model = {"openai": "gpt-4.1-mini",
                     "groq": "meta-llama/llama-4-scout-17b-16e-instruct"}[provider]
    content = [{"type": "text", "text": question}]
    if jpeg:
        url = "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()
        content.append({"type": "image_url", "image_url": {"url": url}})
    resp = client.chat.completions.create(
        model=_env("LLM_MODEL", default_model),
        max_tokens=300,
        messages=[{"role": "system", "content": SYSTEM_PROMPT}] + history
                 + [{"role": "user", "content": content}],
    )
    return (resp.choices[0].message.content or "").strip()


# ---------------------------------------------------------------- TTS
def synthesize(text: str) -> tuple[np.ndarray, int]:
    """Returns (float32 samples, sample_rate)."""
    provider = _env("TTS_PROVIDER", "openai")
    if provider == "openai":
        client = _openai_compatible("openai")
        kwargs = {}
        instructions = _env("TTS_INSTRUCTIONS")
        if instructions:
            kwargs["instructions"] = instructions
        resp = client.audio.speech.create(
            model=_env("TTS_MODEL", "gpt-4o-mini-tts"),
            voice=_env("TTS_VOICE", "alloy"),
            input=text,
            response_format="wav",
            **kwargs,
        )
        data, sr = sf.read(io.BytesIO(resp.content), dtype="float32")
        return data, sr

    if provider == "elevenlabs":
        voice = _env("TTS_VOICE", "21m00Tcm4TlvDq8ikWAM")
        r = httpx.post(
            f"https://api.elevenlabs.io/v1/text-to-speech/{voice}?output_format=pcm_22050",
            headers={"xi-api-key": _require("ELEVENLABS_API_KEY")},
            json={"text": text, "model_id": _env("TTS_MODEL", "eleven_flash_v2_5")},
            timeout=60,
        )
        r.raise_for_status()
        pcm = np.frombuffer(r.content, dtype=np.int16).astype(np.float32) / 32768.0
        return pcm, 22050

    if provider == "offline":
        return _offline_tts(text)

    raise RuntimeError(f"Unknown TTS_PROVIDER: {provider}")


def _offline_tts(text):
    """Free, no API key: uses your operating system's built-in voice via pyttsx3.
    Runs in a subprocess because pyttsx3 is unreliable inside server threads."""
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "speech.wav")
        script = (
            "import pyttsx3,sys;e=pyttsx3.init();e.setProperty('rate',175);"
            "e.save_to_file(sys.argv[1],sys.argv[2]);e.runAndWait()"
        )
        subprocess.run([sys.executable, "-c", script, text, out], check=True, timeout=60)
        data, sr = sf.read(out, dtype="float32")
        return data, sr
