"""
Laptop server for the XIAO ESP32S3 Sense voice + vision assistant.

  XIAO mic + camera  --Wi-Fi-->  this server  -->  STT -> vision LLM -> TTS  -->  laptop speakers
                                        +--> dashboard at http://localhost:8000

Run:  python server.py
"""
import io
import json
import os
import socket
import threading
import time
import wave
from datetime import datetime
from pathlib import Path

import numpy as np
import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response

HERE = Path(__file__).parent
load_dotenv(HERE / ".env")

import providers  # noqa: E402  (needs .env loaded first)
from realtime import RATE_OUT, RealtimeAssistant  # noqa: E402

# realtime = one speech-to-speech model, streamed (fast, default)
# chained  = separate STT -> LLM -> TTS (the old, slower path; works with Groq/Anthropic/ElevenLabs)
PIPELINE = os.getenv("PIPELINE", "realtime").lower()

PORT = int(os.getenv("PORT", "8000"))
DEVICE_TOKEN = os.getenv("DEVICE_TOKEN", "")
PLAY_ON_LAPTOP = os.getenv("PLAY_ON_LAPTOP", "true").lower() == "true"
HISTORY_TURNS = int(os.getenv("HISTORY_TURNS", "6"))
SAVE_CAPTURES = os.getenv("SAVE_CAPTURES", "true").lower() == "true"
CAPTURES = HERE / "captures"
CAPTURES.mkdir(exist_ok=True)

app = FastAPI()
jarvis = RealtimeAssistant() if PIPELINE == "realtime" else None
state = {
    "status": "Waiting for the device",
    "frame": None, "frame_time": 0.0,
    "log": [],                  # [{time, transcript, reply, timings}]
    "reply_wav": None,
    "error": "",
    "device_seen": 0.0,
    "log_version": 0,
}
history: list[dict] = []        # text-only chat history for follow-up questions
play_lock = threading.Lock()


# ---------------------------------------------------------------- helpers
def check_token(request: Request):
    if DEVICE_TOKEN and request.headers.get("X-Device-Token", "") != DEVICE_TOKEN:
        raise HTTPException(401, "Bad device token")


def clean_audio(pcm: np.ndarray) -> np.ndarray:
    """Remove the PDM mic's DC offset and normalise volume (the onboard mic is quiet)."""
    x = pcm.astype(np.float32)
    x -= x.mean()
    peak = np.abs(x).max() or 1.0
    gain = min(0.9 * 32767 / peak, 40.0)
    return np.clip(x * gain, -32768, 32767).astype(np.int16)


def to_wav(pcm: np.ndarray, rate: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


def play(samples: np.ndarray, rate: int):
    try:
        import sounddevice as sd
        with play_lock:
            sd.play(samples, rate)
            sd.wait()
    except Exception as e:  # no speakers / driver issue shouldn't kill the server
        print(f"[audio] playback failed: {e}")


def lan_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


# ---------------------------------------------------------------- device endpoints
@app.post("/frame")
async def frame(request: Request):
    check_token(request)
    state["frame"] = await request.body()
    state["frame_time"] = time.time()
    state["device_seen"] = time.time()
    if state["status"] == "Waiting for the device":
        state["status"] = "Ready"
    return {"ok": True}


def set_status(text):
    state["status"] = text


@app.on_event("startup")  # noqa
async def _warm():
    if jarvis:
        jarvis.on_transcript = _got_transcript
        await jarvis.warm()             # open the Realtime connection before the first question


transcripts: dict[str, str] = {}


def _got_transcript(item_id, text):
    """The transcript of what you said arrives in parallel with the answer."""
    transcripts[item_id] = text
    for entry in state["log"]:
        if entry.get("item_id") == item_id:
            entry["transcript"] = text or "(couldn't make that out)"
            print(f"[you] {text!r}")
            stamp = entry.get("stamp")
            if SAVE_CAPTURES and stamp:
                (CAPTURES / f"{stamp}.json").write_text(json.dumps(entry, indent=2))
    state["log_version"] += 1


@app.post("/ask")
async def ask(request: Request):
    check_token(request)
    img_len = int(request.headers.get("X-Image-Length", "0"))
    rate = int(request.headers.get("X-Sample-Rate", "16000"))
    state["device_seen"] = time.time()
    state["error"] = ""

    if jarvis is None:                    # old chained pipeline
        body = await request.body()
        jpeg = body[:img_len] if img_len else None
        raw = body[img_len:]
        pcm = np.frombuffer(raw[: len(raw) // 2 * 2], dtype=np.int16)
        if jpeg:
            state["frame"], state["frame_time"] = jpeg, time.time()
        import anyio
        try:
            return await anyio.to_thread.run_sync(run_pipeline, pcm, rate, jpeg)
        except Exception as e:
            return _fail(e)

    try:
        r = await jarvis.ask(request.stream(), rate, img_len, set_status)
    except Exception as e:
        await jarvis.close()              # reconnect cleanly next time
        return _fail(e)

    if r["jpeg"]:
        state["frame"], state["frame_time"] = r["jpeg"], time.time()
    if not r["reply"]:
        state["status"] = "Ready"
        return {"transcript": "", "reply": "", "speak_ms": 0}

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    heard = transcripts.pop(r["item_id"], None)
    if heard is not None:
        print(f"[you] {heard!r}")
    entry = {"time": datetime.now().strftime("%H:%M:%S"), "transcript": heard or "…",
             "reply": r["reply"], "timings": r["timings"], "item_id": r["item_id"], "stamp": stamp}
    state["log"] = (state["log"] + [entry])[-30:]
    state["log_version"] += 1
    state["reply_wav"] = to_wav(np.frombuffer(r["pcm"], dtype=np.int16), RATE_OUT)
    if SAVE_CAPTURES:
        (CAPTURES / f"{stamp}-reply.wav").write_bytes(state["reply_wav"])
        (CAPTURES / f"{stamp}.wav").write_bytes(to_wav(np.frombuffer(r["mic"], dtype=np.int16), rate))
        if r["jpeg"]:
            (CAPTURES / f"{stamp}.jpg").write_bytes(r["jpeg"])
        (CAPTURES / f"{stamp}.json").write_text(json.dumps(entry, indent=2))

    async def _ready_after(ms):
        import asyncio
        await asyncio.sleep(ms / 1000)
        if state["status"] == "Speaking":
            state["status"] = "Ready"
    import asyncio
    asyncio.create_task(_ready_after(r["speak_ms"]))
    return {"transcript": heard or "", "reply": r["reply"], "speak_ms": r["speak_ms"], "timings": r["timings"]}


def _fail(e):
    state["status"] = "Ready"
    state["error"] = f"{type(e).__name__}: {e}"
    print(f"[error] {state['error']}")
    return JSONResponse({"transcript": "", "reply": "", "speak_ms": 0, "error": state["error"]},
                        status_code=500)


def run_pipeline(pcm: np.ndarray, rate: int, jpeg: bytes | None) -> dict:
    t0 = time.time()
    state["error"] = ""
    audio = clean_audio(pcm)
    wav = to_wav(audio, rate)

    state["status"] = "Transcribing"
    transcript = providers.transcribe(wav)
    t1 = time.time()
    print(f"\n[you] {transcript!r}  ({len(pcm) / rate:.1f}s audio, {t1 - t0:.1f}s)")
    if not transcript:
        state["status"] = "Ready"
        return {"transcript": "", "reply": "", "speak_ms": 0}

    state["status"] = "Thinking"
    reply = providers.ask_llm(transcript, jpeg, history[-HISTORY_TURNS * 2:])
    t2 = time.time()
    print(f"[assistant] {reply}  ({t2 - t1:.1f}s)")
    history.extend([{"role": "user", "content": transcript},
                    {"role": "assistant", "content": reply}])

    state["status"] = "Speaking"
    samples, sr = providers.synthesize(reply)
    t3 = time.time()
    speak_ms = int(len(samples) / sr * 1000)
    out = io.BytesIO()
    import soundfile as sf
    sf.write(out, samples, sr, format="WAV")
    state["reply_wav"] = out.getvalue()
    print(f"[tts] {speak_ms / 1000:.1f}s of speech ({t3 - t2:.1f}s)")

    timings = {"stt": round(t1 - t0, 2), "llm": round(t2 - t1, 2), "tts": round(t3 - t2, 2),
               "total": round(t3 - t0, 2)}
    entry = {"time": datetime.now().strftime("%H:%M:%S"), "transcript": transcript,
             "reply": reply, "timings": timings}
    state["log"] = (state["log"] + [entry])[-30:]
    state["log_version"] += 1

    if SAVE_CAPTURES:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        (CAPTURES / f"{stamp}.wav").write_bytes(wav)
        if jpeg:
            (CAPTURES / f"{stamp}.jpg").write_bytes(jpeg)
        (CAPTURES / f"{stamp}.json").write_text(json.dumps(entry, indent=2))

    def _speak():
        if PLAY_ON_LAPTOP:
            play(samples, sr)
        state["status"] = "Ready"
    threading.Thread(target=_speak, daemon=True).start()

    return {"transcript": transcript, "reply": reply, "speak_ms": speak_ms, "timings": timings}


# ---------------------------------------------------------------- dashboard
@app.get("/")
def dashboard():
    return FileResponse(HERE / "dashboard.html")


@app.get("/state")
def get_state():
    online = time.time() - state["device_seen"] < 10
    return {"status": state["status"] if online or state["status"] != "Ready" else "Device offline",
            "online": online, "frame_time": state["frame_time"], "log": state["log"],
            "log_version": state["log_version"],
            "error": state["error"], "has_reply": state["reply_wav"] is not None}


@app.get("/frame.jpg")
def frame_jpg():
    if not state["frame"]:
        raise HTTPException(404)
    return Response(state["frame"], media_type="image/jpeg",
                    headers={"Cache-Control": "no-store"})


@app.get("/reply.wav")
def reply_wav():
    if not state["reply_wav"]:
        raise HTTPException(404)
    return Response(state["reply_wav"], media_type="audio/wav",
                    headers={"Cache-Control": "no-store"})


@app.post("/reset")
async def reset():
    history.clear()
    state["log"] = []
    state["log_version"] += 1
    if jarvis:
        await jarvis.reset()             # fresh conversation memory
    return {"ok": True}


if __name__ == "__main__":
    ip = lan_ip()
    print("=" * 60)
    print(f"  Put this in firmware/config.h  ->  #define SERVER_HOST \"{ip}\"")
    print(f"  Dashboard:  http://localhost:{PORT}")
    if PIPELINE == "realtime":
        print(f"  Jarvis: realtime speech-to-speech  model={jarvis.model}  voice={jarvis.voice}")
    else:
        print(f"  STT={os.getenv('STT_PROVIDER', 'openai')}  LLM={os.getenv('LLM_PROVIDER', 'anthropic')}"
              f"  TTS={os.getenv('TTS_PROVIDER', 'openai')}")
    print("=" * 60)
    uvicorn.run(app, host="0.0.0.0", port=PORT, log_level="warning")
