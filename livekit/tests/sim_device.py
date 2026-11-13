"""
Simulated XIAO: end-to-end test of the agent without the hardware.

Joins a fresh, private test room as the device ("xiao-jarvis"), publishes a camera image as
video and plays scripted spoken lines as the microphone, then reports what the agent said.
The room dispatches the agent named by --agent (default "jarvis-dev"), so a development copy
can be tested while the deployed agent keeps serving the real device.

    # terminal 1: a dev agent under its own name
    cd livekit/agent && AGENT_NAME=jarvis-dev JARVIS_ROOM=none .venv/bin/python agent.py dev
    # terminal 2:
    cd livekit/agent && .venv/bin/python ../tests/sim_device.py

Each scripted line says whether the agent should answer; the script checks it.
"""
import argparse
import asyncio
import os
import sys
import time
import uuid
from pathlib import Path

import numpy as np
from dotenv import load_dotenv
from livekit import api, rtc

HERE = Path(__file__).parent
load_dotenv(HERE.parent / "agent" / ".env")
CACHE = HERE / ".cache"
RATE = 24000

# (spoken line, should the agent answer?, expected reply script: "latin" | None)
SCRIPT = [
    ("Bhai, aaj mausam kaisa hai? Bahut garmi hai.", False, None),      # people talking
    ("Yaar, Jarvis ko bulao, woh bata dega.", False, None),             # talking ABOUT Jarvis
    ("Haan Jarvis, batao yeh kya hai?", True, None),                    # filler before the name
    ("Aur is ki expiry date kya hai?", True, None),                     # follow-up, no name
    ("Chalo yaar, khana khane chalte hain, bahut bhook lagi hai.", False, None),  # side chat
    ("Yeh to bas ek misaal thi. Jarvis, what is written on this box?", True, None),  # merged
    ("Jarvis, how many tablets are in this pack?", True, "english"),  # English in, English out
    ("Jarvis, France ka prime minister kaun hai?", True, "general"),  # general knowledge, not camera
    ("Jarvis, aaj kaun si tareekh hai?", True, "date"),             # needs the date tool
]
# words common in English replies but not in Roman Urdu ("is"/"in" are Urdu words too)
ENGLISH = {"the", "are", "there", "this", "it", "of", "and", "contains", "has", "box", "says"}


def tts(text: str) -> np.ndarray:
    """Spoken line as 24 kHz int16, cached so reruns are free."""
    CACHE.mkdir(exist_ok=True)
    path = CACHE / f"{uuid.uuid5(uuid.NAMESPACE_URL, text)}.pcm"
    if not path.exists():
        from openai import OpenAI
        r = OpenAI().audio.speech.create(model="gpt-4o-mini-tts", voice="alloy", input=text,
                                         response_format="pcm",
                                         instructions="Speak naturally, like a Pakistani Urdu speaker.")
        path.write_bytes(r.content)
    return np.frombuffer(path.read_bytes(), dtype=np.int16)


def test_image(w=640, h=480) -> bytes:
    """A medicine box with a printed strength and expiry date, as RGBA bytes."""
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGBA", (w, h), (235, 235, 230, 255))
    d = ImageDraw.Draw(img)
    d.rectangle((90, 90, 550, 390), fill=(255, 255, 255, 255), outline=(200, 30, 30, 255), width=8)
    try:
        big = ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial Bold.ttf", 64)
        small = ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial.ttf", 34)
    except OSError:
        big = small = ImageFont.load_default()
    d.text((130, 130), "PANADOL", fill=(200, 30, 30, 255), font=big)
    d.text((130, 220), "Paracetamol 500 mg", fill=(20, 20, 20, 255), font=small)
    d.text((130, 270), "20 Tablets", fill=(20, 20, 20, 255), font=small)
    d.text((130, 320), "EXP: 06/2027", fill=(20, 20, 20, 255), font=small)
    return img.tobytes()


async def main(agent_name: str, gap_s: float, answer_wait_s: float) -> int:
    room_name = f"jarvis-test-{int(time.time())}"
    token = (api.AccessToken()
             .with_identity(os.getenv("DEVICE_IDENTITY") or "xiao-jarvis")
             .with_name("Simulated XIAO")
             .with_grants(api.VideoGrants(room_join=True, room=room_name))
             .with_room_config(api.RoomConfiguration(agents=[api.RoomAgentDispatch(agent_name=agent_name)]))
             .to_jwt())

    room = rtc.Room()
    said: list[tuple[float, str]] = []
    agent_here = asyncio.Event()

    def on_transcript(reader: rtc.TextStreamReader, participant_identity: str):
        if not participant_identity.startswith("agent-"):
            return
        own = {pub.sid for pub in room.local_participant.track_publications.values()}
        if (reader.info.attributes or {}).get("lk.transcribed_track_id") in own:
            return                                # transcript of our own mic, not the agent
        said.append((time.time(), ""))            # counts as answered at its first words
        idx = len(said) - 1

        async def read():
            text = (await reader.read_all()).strip()
            said[idx] = (said[idx][0], text)
            print(f"   JARVIS: {text}")
        asyncio.create_task(read())

    room.register_text_stream_handler("lk.transcription", on_transcript)

    @room.on("participant_connected")
    def _joined(p: rtc.RemoteParticipant):
        if p.kind == rtc.ParticipantKind.PARTICIPANT_KIND_AGENT:
            agent_here.set()

    await room.connect(os.environ["LIVEKIT_URL"], token)
    print(f"room {room_name}: joined as {room.local_participant.identity}, waiting for {agent_name}...")

    mic = rtc.AudioSource(RATE, 1)
    cam = rtc.VideoSource(640, 480)
    await room.local_participant.publish_track(
        rtc.LocalAudioTrack.create_audio_track("mic", mic),
        rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE))
    await room.local_participant.publish_track(
        rtc.LocalVideoTrack.create_video_track("camera", cam),
        rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_CAMERA))

    frame = rtc.VideoFrame(640, 480, rtc.VideoBufferType.RGBA, test_image())

    async def camera():
        while True:
            cam.capture_frame(frame)
            await asyncio.sleep(0.2)

    silence = np.zeros(RATE // 100, dtype=np.int16)       # 10 ms

    async def play(samples: np.ndarray | None, seconds: float = 0.0):
        chunks = ([samples[i:i + RATE // 100] for i in range(0, len(samples), RATE // 100)]
                  if samples is not None else [silence] * int(seconds * 100))
        for c in chunks:
            if len(c) < RATE // 100:
                c = np.pad(c, (0, RATE // 100 - len(c)))
            await mic.capture_frame(rtc.AudioFrame(c.tobytes(), RATE, 1, len(c)))

    cam_task = asyncio.create_task(camera())
    try:
        await asyncio.wait_for(agent_here.wait(), timeout=60)
    except asyncio.TimeoutError:
        print(f"FAIL: agent {agent_name!r} never joined. Is it running with AGENT_NAME={agent_name}?")
        return 2
    await play(None, 4.0)                       # let the agent settle; it must not greet

    failures = 0
    if said:
        print(f"FAIL: agent spoke before being asked: {said}")
        failures += 1
    for line, should_answer, script in SCRIPT:
        before = len(said)
        print(f"\n>> {line}   (expect {'answer' if should_answer else 'silence'})")
        await play(tts(line))
        await play(None, answer_wait_s if should_answer else gap_s)
        answered = len(said) > before
        # like a real user, don't talk over the answer: wait until it has been spoken
        for _ in range(40):
            if all(t for _, t in said[before:]):
                break
            await play(None, 0.5)
        await play(None, 1.0)
        ok = answered == should_answer
        note = ""
        if ok and answered and script in ("english", "general", "date"):
            for _ in range(30):                       # let the reply's transcript finish
                if all(t for _, t in said[before:]):
                    break
                await asyncio.sleep(0.5)
            reply = said[-1][1] if len(said) > before else ""   # the answer to THIS question
            if script == "english":
                words = [w.strip(".,!?").lower() for w in reply.split()]
                ok = sum(w in ENGLISH for w in words) >= 2
                note = " (replied in English)" if ok else f" (expected English, got: {reply[:60]})"
            elif script == "general":   # must answer the question, not describe the box
                camera = any(w in reply.lower() for w in ("panadol", "paracetamol", "tablet", "box", "ڈبہ", "ڈبے"))
                ok = not camera
                note = " (answered without the camera)" if ok else " (talked about the camera view instead)"
            else:                        # today's date must be in the reply
                from datetime import datetime
                from zoneinfo import ZoneInfo
                today = datetime.now(ZoneInfo("Asia/Karachi"))
                ok = str(today.day) in reply and (str(today.year) in reply or today.strftime("%B") in reply
                                                  or any(m in reply for m in ("نومبر", "November")))
                note = " (correct date)" if ok else f" (wrong/no date: {reply[:70]})"
        failures += not ok
        print(f"   {'PASS' if ok else 'FAIL'}: {'answered' if answered else 'stayed silent'}{note}")

    cam_task.cancel()
    await room.disconnect()
    async with api.LiveKitAPI() as lk:
        await lk.room.delete_room(api.DeleteRoomRequest(room=room_name))
    print(f"\n{len(SCRIPT) + 1 - failures}/{len(SCRIPT) + 1} checks passed")
    return 1 if failures else 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--agent", default="jarvis-dev")
    ap.add_argument("--gap", type=float, default=6.0, help="seconds to wait after ignored lines")
    ap.add_argument("--answer-wait", type=float, default=12.0, help="seconds to wait for answers")
    args = ap.parse_args()
    sys.exit(asyncio.run(main(args.agent, args.gap, args.answer_wait)))
