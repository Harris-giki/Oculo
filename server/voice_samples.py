"""Record a short Jarvis line in each Realtime voice so you can pick one.
Usage: python voice_samples.py            -> writes voice_samples/<voice>.wav
       python voice_samples.py --play     -> also plays them one after another
Then set VOICE=<name> in .env and restart server.py."""
import asyncio, base64, json, os, sys, wave
from pathlib import Path
import websockets
from dotenv import load_dotenv
HERE = Path(__file__).parent
load_dotenv(HERE / ".env")
from persona import instructions  # noqa: E402

VOICES = ["cedar", "ash", "echo", "ballad", "verse", "marin", "sage", "coral", "alloy", "shimmer"]
LINE = ("Say exactly this, in character: Good evening. All systems are online and the camera "
        "is looking rather well, if I may say so. What can I do for you?")
OUT = HERE / "voice_samples"


async def sample(voice):
    model = os.getenv("REALTIME_MODEL") or "gpt-realtime-2.1"
    async with websockets.connect(f"wss://api.openai.com/v1/realtime?model={model}",
                                  additional_headers={"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"},
                                  max_size=None) as ws:
        await ws.send(json.dumps({"type": "session.update", "session": {
            "type": "realtime", "model": model, "output_modalities": ["audio"],
            "instructions": instructions(),
            "audio": {"output": {"format": {"type": "audio/pcm", "rate": 24000}, "voice": voice}}}}))
        await ws.send(json.dumps({"type": "conversation.item.create", "item": {
            "type": "message", "role": "user", "content": [{"type": "input_text", "text": LINE}]}}))
        await ws.send(json.dumps({"type": "response.create"}))
        pcm = bytearray()
        async for m in ws:
            e = json.loads(m)
            if e["type"] == "response.output_audio.delta":
                pcm += base64.b64decode(e["delta"])
            elif e["type"] == "error":
                print(voice, "error:", e["error"].get("message")); return None
            elif e["type"] == "response.done":
                break
    OUT.mkdir(exist_ok=True)
    path = OUT / f"{voice}.wav"
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000); w.writeframes(bytes(pcm))
    print("wrote", path.name)
    return path


async def main():
    paths = await asyncio.gather(*(sample(v) for v in VOICES))
    if "--play" in sys.argv:
        import soundfile as sf, sounddevice as sd
        for v, p in zip(VOICES, paths):
            if p:
                print("playing", v); d, sr = sf.read(p); sd.play(d, sr); sd.wait()

asyncio.run(main())
