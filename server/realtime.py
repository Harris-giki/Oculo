"""
Low-latency speech-to-speech engine using the OpenAI Realtime API.

One model hears the question, sees the photo and speaks the answer, so there is no
separate STT -> LLM -> TTS chain. The WebSocket stays open between questions (saves
~1-2 s per turn), the XIAO's audio is forwarded while you are still talking, and the
answer is played on the laptop as soon as the first audio arrives.
"""
import asyncio
import base64
import json
import os
import time

import numpy as np
import websockets

from persona import instructions

RATE_OUT = 24000            # Realtime API PCM rate (input and output)


def _env(name, default=None):
    v = os.getenv(name)
    return v if v not in (None, "") else default


# ---------------------------------------------------------------- audio helpers
class Upsampler:
    """Streaming 16 kHz -> 24 kHz conversion with DC removal and automatic gain.
    The XIAO's PDM mic is quiet and has a DC offset; this fixes both chunk by chunk."""

    def __init__(self, rate_in: int):
        self.step = rate_in / RATE_OUT
        self.pos = 0.0               # read position into the (prev + chunk) signal
        self.prev = 0.0              # last sample of the previous chunk
        self.dc = None
        self.peak = 600.0            # running peak used for gain

    def process(self, pcm16: np.ndarray) -> bytes:
        if pcm16.size == 0:
            return b""
        x = pcm16.astype(np.float32)
        if self.dc is None:
            self.dc = float(x.mean())
        # one-pole DC tracker (cheap high-pass)
        out = np.empty_like(x)
        dc = self.dc
        a = 0.999
        for i in range(0, x.size, 160):           # update DC per 10 ms block
            blk = x[i:i + 160]
            dc = a ** blk.size * dc + (1 - a ** blk.size) * float(blk.mean())
            out[i:i + 160] = blk - dc
        self.dc = dc
        self.peak = max(self.peak * 0.995, float(np.abs(out).max()))
        gain = min(0.8 * 32767 / self.peak, 30.0)
        out *= gain

        # linear-interpolation resample, continuous across chunks
        sig = np.concatenate(([self.prev], out))
        n = int(np.floor((sig.size - 1 - self.pos) / self.step)) + 1
        idx = self.pos + self.step * np.arange(n)
        y = np.interp(idx, np.arange(sig.size), sig)
        self.pos = idx[-1] + self.step - (sig.size - 1)
        self.prev = float(sig[-1])
        return np.clip(y, -32768, 32767).astype(np.int16).tobytes()


class Player:
    """Plays 24 kHz PCM16 on the laptop speakers the moment it arrives."""

    def __init__(self):
        self.stream = None
        self.buf = bytearray()
        self.enabled = _env("PLAY_ON_LAPTOP", "true").lower() == "true"

    def _ensure(self):
        if self.stream or not self.enabled:
            return
        try:
            import sounddevice as sd
            self.stream = sd.RawOutputStream(samplerate=RATE_OUT, channels=1, dtype="int16",
                                             blocksize=480, latency="low", callback=self._cb)
            self.stream.start()
        except Exception as e:
            print(f"[audio] speaker unavailable: {e}")
            self.enabled = False

    def _cb(self, outdata, frames, t, status):
        n = frames * 2
        chunk = self.buf[:n]
        del self.buf[:n]
        outdata[:len(chunk)] = chunk
        if len(chunk) < n:
            outdata[len(chunk):] = b"\x00" * (n - len(chunk))

    def feed(self, pcm: bytes):
        self._ensure()
        if self.enabled:
            self.buf.extend(pcm)

    def stop(self):
        self.buf.clear()

    def remaining_ms(self) -> int:
        return int(len(self.buf) / 2 / RATE_OUT * 1000)


# ---------------------------------------------------------------- realtime session
class RealtimeAssistant:
    def __init__(self):
        self.model = _env("REALTIME_MODEL", "gpt-realtime-2.1")
        self.voice = _env("VOICE", "cedar")
        self.ws = None
        self.connected_at = 0.0
        self.turns = 0
        self.lock = asyncio.Lock()
        self.player = Player()
        self.events: asyncio.Queue = asyncio.Queue()
        self.reader = None
        self.on_transcript = None      # callback(item_id, text) when input transcription lands

    # -- connection -------------------------------------------------------
    async def connect(self):
        await self.close()
        url = f"wss://api.openai.com/v1/realtime?model={self.model}"
        self.ws = await websockets.connect(
            url, additional_headers={"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"},
            max_size=None, ping_interval=20)
        session = {
            "type": "realtime",
            "model": self.model,
            "output_modalities": ["audio"],
            "instructions": instructions(),
            "audio": {
                "input": {
                    "format": {"type": "audio/pcm", "rate": RATE_OUT},
                    "turn_detection": None,          # the XIAO decides when you stopped talking
                    "noise_reduction": {"type": "far_field"},
                    "transcription": {"model": _env("TRANSCRIBE_MODEL", "gpt-4o-mini-transcribe"),
                                      **({"language": _env("STT_LANGUAGE")} if _env("STT_LANGUAGE") else {})},
                },
                "output": {"format": {"type": "audio/pcm", "rate": RATE_OUT},
                           "voice": self.voice,
                           "speed": float(_env("VOICE_SPEED", "1.08"))},
            },
            "reasoning": {"effort": _env("REASONING_EFFORT", "low")},
        }
        await self.ws.send(json.dumps({"type": "session.update", "session": session}))
        self.connected_at = time.time()
        self.turns = 0
        self.events = asyncio.Queue()
        self.reader = asyncio.create_task(self._read())
        print(f"[realtime] connected: {self.model}, voice={self.voice}")

    async def close(self):
        if self.reader:
            self.reader.cancel()
            self.reader = None
        if self.ws:
            try:
                await self.ws.close()
            except Exception:
                pass
            self.ws = None

    async def _read(self):
        try:
            async for msg in self.ws:
                e = json.loads(msg)
                t = e.get("type")
                if t == "conversation.item.input_audio_transcription.completed":
                    if self.on_transcript:
                        self.on_transcript(e.get("item_id"), (e.get("transcript") or "").strip())
                    continue
                if t == "error":
                    print(f"[realtime] error: {e.get('error')}")
                await self.events.put(e)
        except Exception as ex:
            print(f"[realtime] connection closed: {ex}")
        finally:
            self.ws = None
            await self.events.put({"type": "_closed"})

    async def ensure(self):
        too_old = time.time() - self.connected_at > 25 * 60       # sessions have a time limit
        too_long = self.turns >= int(_env("MAX_TURNS_PER_SESSION", "20"))  # caps cost of old photos
        if self.ws is None or too_old or too_long:
            await self.connect()

    async def warm(self):
        try:
            await self.ensure()
        except Exception as e:
            print(f"[realtime] could not connect yet: {e}")

    async def send(self, event: dict):
        await self.ws.send(json.dumps(event))

    async def reset(self):
        async with self.lock:
            await self.connect()

    # -- one question -----------------------------------------------------
    async def ask(self, chunks, rate_in: int, img_len: int, status) -> dict:
        """chunks: async iterator of raw bytes = [JPEG (img_len bytes)][PCM16 @ rate_in ...]"""
        async with self.lock:
            self.player.stop()                     # barge-in: stop any answer still playing
            await self.ensure()
            t_start = time.time()
            ups = Upsampler(rate_in)
            jpeg = bytearray()
            pending = b""
            audio_in = 0
            raw_in = bytearray()            # what the mic heard (saved to captures/ for debugging)
            await self.send({"type": "input_audio_buffer.clear"})
            status("Listening")
            try:
                async for chunk in chunks:
                    if len(jpeg) < img_len:
                        need = img_len - len(jpeg)
                        jpeg.extend(chunk[:need])
                        chunk = chunk[need:]
                        if len(jpeg) == img_len and img_len:
                            await self.send({"type": "conversation.item.create", "item": {
                                "type": "message", "role": "user", "content": [{
                                    "type": "input_image",
                                    "image_url": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()}]}})
                    if not chunk:
                        continue
                    data = pending + chunk
                    cut = len(data) // 2 * 2
                    pending = data[cut:]
                    pcm = np.frombuffer(data[:cut], dtype=np.int16)
                    audio_in += pcm.size
                    raw_in.extend(data[:cut])
                    out = ups.process(pcm)
                    if out:
                        await self.send({"type": "input_audio_buffer.append",
                                         "audio": base64.b64encode(out).decode()})
            except Exception:            # device dropped the request (noise / too short)
                await self.send({"type": "input_audio_buffer.clear"})
                print("[jarvis] ignored a short noise")
                return {"transcript": "", "reply": "", "speak_ms": 0, "jpeg": bytes(jpeg),
                        "timings": {}}
            t_heard = time.time()
            if audio_in < rate_in * 0.3:
                await self.send({"type": "input_audio_buffer.clear"})
                return {"transcript": "", "reply": "", "speak_ms": 0, "jpeg": bytes(jpeg),
                        "timings": {}}

            status("Thinking")
            await self.send({"type": "input_audio_buffer.commit"})
            await self.send({"type": "response.create"})
            self.turns += 1

            reply, out_pcm, item_id = "", bytearray(), None
            t_first = None
            while True:
                e = await asyncio.wait_for(self.events.get(), timeout=45)
                t = e["type"]
                if t == "input_audio_buffer.committed":
                    item_id = e.get("item_id")
                elif t == "response.output_audio.delta":
                    pcm = base64.b64decode(e["delta"])
                    if t_first is None:
                        t_first = time.time()
                        status("Speaking")
                    self.player.feed(pcm)
                    out_pcm.extend(pcm)
                elif t == "response.output_audio_transcript.delta":
                    reply += e.get("delta", "")
                elif t == "response.done":
                    r = e.get("response", {})
                    if r.get("status") == "failed":
                        raise RuntimeError(json.dumps(r.get("status_details")))
                    break
                elif t == "error":
                    raise RuntimeError(e.get("error", {}).get("message", "realtime error"))
                elif t == "_closed":
                    raise RuntimeError("Realtime connection dropped")

            t_end = time.time()
            first = (t_first or t_end) - t_heard
            print(f"[jarvis] {reply.strip()}  (first audio {first:.2f}s after you stopped, "
                  f"upload overlap {t_heard - t_start:.1f}s)")
            return {"transcript": "", "item_id": item_id, "reply": reply.strip(),
                    "speak_ms": self.player.remaining_ms() if self.player.enabled
                    else int(len(out_pcm) / 2 / RATE_OUT * 1000),
                    "pcm": bytes(out_pcm), "jpeg": bytes(jpeg), "mic": bytes(raw_in), "audio_s": audio_in / rate_in,
                    "timings": {"first_audio": round(first, 2), "total": round(t_end - t_heard, 2)}}
