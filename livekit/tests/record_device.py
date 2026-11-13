"""
Diagnostic: record what the XIAO's microphone actually sends into the live room.

Joins the room as a hidden participant (the agent doesn't see it), records the device's
audio track to a WAV for --seconds, and reports the level. Optionally plays a list of WAV
files on this computer's speakers while recording (put the XIAO near the speakers).

    cd livekit/agent && .venv/bin/python ../tests/record_device.py --seconds 25 --play a.wav b.wav
"""
import argparse
import asyncio
import os
import subprocess
import time
import wave
from pathlib import Path

import numpy as np
from dotenv import load_dotenv
from livekit import api, rtc

HERE = Path(__file__).parent
load_dotenv(HERE.parent / "agent" / ".env")


async def main(room_name: str, device: str, seconds: float, out: Path, play: list[str]) -> None:
    token = (api.AccessToken().with_identity(f"diag-{int(time.time())}")
             .with_grants(api.VideoGrants(room_join=True, room=room_name, hidden=True,
                                          can_publish=False))
             .to_jwt())
    room = rtc.Room()
    got_track = asyncio.Event()
    chunks: list[np.ndarray] = []
    rate = 48000

    @room.on("track_subscribed")
    def _sub(track, pub, participant):
        nonlocal rate
        if participant.identity == device and track.kind == rtc.TrackKind.KIND_AUDIO:
            got_track.set()

            async def pull():
                nonlocal rate
                async for ev in rtc.AudioStream(track, sample_rate=16000, num_channels=1):
                    rate = ev.frame.sample_rate
                    chunks.append(np.frombuffer(ev.frame.data, dtype=np.int16).copy())
            asyncio.create_task(pull())

    await room.connect(os.environ["LIVEKIT_URL"], token)
    await asyncio.wait_for(got_track.wait(), timeout=20)
    print(f"recording {device} for {seconds:.0f}s ...")
    t0 = time.time()
    for f in play:
        await asyncio.sleep(2.0)
        print(f"  playing {Path(f).name}")
        await asyncio.to_thread(subprocess.run, ["afplay", f])
    await asyncio.sleep(max(0.0, seconds - (time.time() - t0)))
    await room.disconnect()

    pcm = np.concatenate(chunks) if chunks else np.zeros(1, np.int16)
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate); w.writeframes(pcm.tobytes())
    x = pcm.astype(np.float32)
    rms = np.sqrt(np.mean(x ** 2)) + 1e-9
    peak = np.abs(x).max() + 1e-9
    win = rate // 10
    levels = [np.sqrt(np.mean(x[i:i + win] ** 2)) for i in range(0, len(x) - win, win)]
    loud = np.percentile(levels, 95) if levels else 0
    quiet = np.percentile(levels, 10) if levels else 0
    db = lambda v: 20 * np.log10(max(v, 1e-9) / 32768)
    print(f"saved {out} ({len(pcm) / rate:.1f}s @ {rate} Hz)")
    print(f"level: rms {db(rms):.1f} dBFS, peak {db(peak):.1f} dBFS, "
          f"speech(p95) {db(loud):.1f} dBFS, background(p10) {db(quiet):.1f} dBFS")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--room", default="jarvis")
    ap.add_argument("--device", default="xiao-jarvis")
    ap.add_argument("--seconds", type=float, default=20)
    ap.add_argument("--out", default=str(HERE / ".cache" / "device.wav"))
    ap.add_argument("--play", nargs="*", default=[])
    a = ap.parse_args()
    (HERE / ".cache").mkdir(exist_ok=True)
    asyncio.run(main(a.room, a.device, a.seconds, Path(a.out), a.play))
