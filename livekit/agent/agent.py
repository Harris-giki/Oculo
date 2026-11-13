"""
Cloud agent for the wearable low-vision assistant (default name "Jarvis").

The XIAO ESP32-S3 Sense joins a LiveKit room and publishes its microphone and camera.
This agent joins the same room, listens with OpenAI's speech-to-speech Realtime model,
looks at camera frames while the user speaks, and answers out loud, in Urdu by default.

Module map:
  settings.py  user settings (env defaults, overridable per session by the companion app)
  persona.py   personality + safety rules built from the settings
  metrics.py   per-question latency / transcript records for evaluation (BO-3, BO-10)

Run on your laptop (development):   python agent.py dev
Deploy to LiveKit Cloud:            lk agent create      (see ../README.md)
"""
import asyncio
import json
import logging
import os
import re
import time
from collections import deque
from datetime import datetime
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from livekit import agents, rtc
from livekit.agents import (Agent, AgentServer, AgentSession, StopResponse, TurnHandlingOptions,
                            function_tool, llm, room_io)
from livekit.agents.voice.agent_session import VoiceActivityVideoSampler
from livekit.plugins import openai
from openai.types.realtime import AudioTranscription
from openai.types.realtime.realtime_audio_input_turn_detection import ServerVad
from openai.types.realtime.realtime_reasoning import RealtimeReasoning

from addressee import AddresseeDetector
from audio import PreGain
from lang import reply_language
from metrics import TurnLog
from persona import greeting_instruction, instructions
from settings import AssistantSettings, load_settings

load_dotenv(".env.local")
load_dotenv(".env")
log = logging.getLogger("jarvis")


# "Jarvis" as speech-to-text writes it. Patterns, not a fixed list: transcription spellings vary
# (Jarvis/Jervis/Charvis; जार्विस/जारविस; جاروس/جارووس/جارویس/جاروز ...).
JARVIS_SPELLINGS = "|".join([
    r"(?:j|dj|ch|zh)[ae]a?r?[vw][ie]+[sz]",          # Latin
    r"ज[ाअ]?र्?[वब][िी]?[सज़]",                        # Devanagari (Hindi-script transcripts)
    r"ج[اآ]?ر[وُِ]{0,3}[ویِ]{0,2}[سزصذ]",              # Urdu / Arabic script
])
# Short call-outs people naturally put before a name: "Hey Jarvis", "Oye Jarvis", "سنو جاروس"
# (only unambiguous call-outs; anything else before the name goes to the addressee check)
CALL_OUTS = (r"hey|hi|hello|ok|okay|oye|oy|ae|suno|haan|han|ha|acha|achha|accha|ji|jee"
             r"|اوئے|سنو|ہاں|اچھا|جی|ہیلو|हाँ|हां|अच्छा|जी|सुनो|हेलो|हे")
# A postposition right after the name means people are talking ABOUT the assistant
# ("Jarvis ko bulao", "Jarvis se pucho"), not to it.
ABOUT_WORDS = {"ko", "ka", "ki", "ke", "se", "ne", "kو", "کو", "کا", "کی", "کے", "سے", "نے",
               "को", "का", "की", "के", "से", "ने"}


NAME_ONLY = "name_only"


def starts_with_name(pattern: re.Pattern, text: str, partial: bool = False) -> bool | str | None:
    """True = clearly addressed (name first, then a request); False = name not first;
    NAME_ONLY = just the name so far ("Jarvis?", "Haan Jarvis,"): the request comes next;
    None = name first but people are talking ABOUT the assistant ("Jarvis ko bulao")."""
    m = pattern.search(text)
    if not m:
        return False
    # split on spaces/punctuation, not \W: Devanagari vowel signs (को) are not \w in Python
    sep = r"[\s,.!?;:'\"()\-،۔؟]+"
    rest = re.sub(rf"^{sep}", "", text[m.end():])
    if not rest:
        return NAME_ONLY
    first = re.split(sep, rest, maxsplit=1)[0].lower()
    if first in ABOUT_WORDS:
        return None
    if partial and len(rest) < 2:
        return NAME_ONLY
    return True


def wake_pattern(name: str, position: str = "start") -> re.Pattern:
    names = JARVIS_SPELLINGS if name.lower() == "jarvis" else re.escape(name)
    if position == "anywhere":
        return re.compile(rf"(?<!\w)(?:{names})(?!\w)", re.IGNORECASE)
    # The name must open the utterance (optionally after one call-out word and punctuation),
    # so "Jarvis, yeh kya hai?" is for the assistant but "Jarvis ko bulao" mid-sentence
    # from someone else is not: "bhai, Jarvis ko bulao" is ignored.
    return re.compile(rf"^[\W_]*(?:(?:{CALL_OUTS})[\W_]+){{0,2}}(?:{names})(?!\w)", re.IGNORECASE)


WAKE_PATTERN = wake_pattern("jarvis", "anywhere")   # kept for compatibility


def env(name, default):
    v = os.getenv(name)
    return v if v not in (None, "") else default


class Assistant(Agent):
    def __init__(self, settings: AssistantSettings) -> None:
        super().__init__(instructions=instructions(settings))
        self.settings = settings

    async def on_enter(self) -> None:
        if self.settings.greeting:
            self.session.generate_reply(instructions=greeting_instruction(self.settings))

    @function_tool
    async def get_current_time(self) -> str:
        """Get today's date, the day of the week and the current local time.
        Use this whenever the user asks about the date, day, time, or anything relative
        to today (e.g. how many days until a date)."""
        now = datetime.now(ZoneInfo(env("TIMEZONE", "Asia/Karachi")))
        return now.strftime("%A, %d %B %Y, %I:%M %p (Pakistan time)")

    async def on_user_turn_completed(self, turn_ctx: llm.ChatContext,
                                     new_message: llm.ChatMessage) -> None:
        # LiveKit's own end-of-turn path would reply to every utterance, and it runs before
        # the realtime transcript exists, so it can't check the wake word. With the wake word
        # on, block it entirely; replies are requested from the transcript handler instead.
        if self.settings.wake_word:
            raise StopResponse()


server = AgentServer()


@server.rtc_session(agent_name=env("AGENT_NAME", "jarvis"))
async def entrypoint(ctx: agents.JobContext):
    # Only talk to the camera device (and ignore the viewer page, which just listens)
    device = env("DEVICE_IDENTITY", "")

    await ctx.connect()
    # Per-session settings: env defaults, overridden by the companion app's JSON in the
    # dispatch metadata or the room metadata.
    settings = load_settings(ctx.job.metadata, ctx.room.metadata)
    log.info("settings %s", json.dumps(settings.public(), ensure_ascii=False))
    interrupt = settings.allow_interruptions
    wake_word = settings.wake_word
    followup_s = settings.followup_window_s
    addressed_by = wake_pattern(settings.assistant_name, settings.wake_word_position)
    stt_language = env("STT_LANGUAGE", settings.language if settings.language in ("ur", "en") else "")
    turns = TurnLog(room=ctx.room.name, log_text=settings.log_transcripts)
    mentions_name = wake_pattern(settings.assistant_name, "anywhere")
    detector = AddresseeDetector(settings.assistant_name)
    recent: deque[str] = deque(maxlen=12)      # recent exchange with the assistant (text)
    engaged_until = 0.0                         # conversation window after each answer
    called_until = 0.0                          # someone said just the name: next utterance is for us
    last_lang = "Urdu"                          # reply language when a question is too short to tell
    just_ignored: deque[tuple[float, str]] = deque(maxlen=4)   # (time, text) of recent ignored speech

    transcribe_model = env("TRANSCRIBE_MODEL", "gpt-4o-transcribe")
    model = openai.realtime.RealtimeModel(
        model=env("REALTIME_MODEL", "gpt-realtime-2.1"),
        voice=settings.voice,
        speed=settings.voice_speed,
        reasoning=RealtimeReasoning(effort=env("REASONING_EFFORT", "low")),
        input_audio_noise_reduction="far_field",
        input_audio_transcription=AudioTranscription(
            model=transcribe_model,
            # No transcription prompt: gpt-4o-transcribe echoes it as text on silence
            # ("The assistant is called Jarvis."), which could look like a call by name.
            **({"language": stt_language} if stt_language else {})),
        turn_detection=ServerVad(
            type="server_vad",
            threshold=float(env("VAD_THRESHOLD", "0.5")),
            prefix_padding_ms=300,
            silence_duration_ms=int(env("VAD_SILENCE_MS", "500")),
            # With the wake word on, we decide when to answer (after reading the transcript)
            create_response=not wake_word,
            interrupt_response=interrupt,
        ),
    )

    session = AgentSession(
        llm=model,
        # Send a camera frame to the model once a second while you're talking, none while silent
        # (keeps cost down; the model always has a fresh view when it answers).
        video_sampler=VoiceActivityVideoSampler(speaking_fps=float(env("VIDEO_FPS_SPEAKING", "1.0")),
                                                silent_fps=float(env("VIDEO_FPS_SILENT", "0"))),
        turn_handling=TurnHandlingOptions(turn_detection="realtime_llm"),
    )

    # The XIAO has no speaker: Jarvis plays on the viewer page, so the mic may hear him and,
    # without echo cancellation, answer himself. Unless interruptions are allowed (headphones),
    # stop listening while Jarvis speaks and for a short tail afterwards.
    unmute_task = None
    followup_until = 0.0

    @session.on("user_state_changed")
    def _user_state(ev):
        if ev.old_state == "speaking" and ev.new_state != "speaking":
            turns.user_stopped()

    @session.on("agent_state_changed")
    def _echo_guard(ev):
        nonlocal unmute_task, followup_until, engaged_until
        if ev.new_state == "speaking":
            turns.agent_started_speaking()
        if ev.old_state == "speaking" and ev.new_state != "speaking":
            followup_until = time.time() + followup_s
            engaged_until = time.time() + settings.conversation_window_s
        if interrupt:
            return
        if ev.new_state in ("thinking", "speaking"):
            if unmute_task:
                unmute_task.cancel()
                unmute_task = None
            session.input.set_audio_enabled(False)
        elif ev.new_state == "listening":   # also after a reply that was cut short
            async def _unmute():
                await asyncio.sleep(float(env("ECHO_TAIL_S", "0.4")))
                session.input.set_audio_enabled(True)
            unmute_task = asyncio.create_task(_unmute())

    def answer(text: str, how: str, request: str = "") -> None:
        nonlocal followup_until, last_lang
        followup_until = 0.0
        turns.question(text, how=how)
        recent.append(f"User: {request or text}")
        notes = []
        if request and request != text:
            # the utterance mixed other talk with the request: answer just the request
            notes.append(f"The user's request to you was: \"{request}\". Answer only that; "
                         "ignore any other speech in the audio.")
        if settings.language == "auto":
            lang = reply_language(request or text, settings.assistant_name) or last_lang
            last_lang = lang
            notes.append(f"Reply in {lang} for this answer.")
        if notes:
            session.generate_reply(instructions=" ".join(notes))
        else:
            session.generate_reply()

    def ignore(text: str, item_id: str | None) -> None:
        just_ignored.append((time.time(), text))
        turns.ignored(text)
        if item_id:
            asyncio.create_task(_forget(item_id))

    async def decide(text: str, item_id: str | None) -> None:
        try:
            await _decide(text, item_id)
        except Exception:
            log.exception("reply gate failed for %r; staying silent", text[:80])

    async def _decide(text: str, item_id: str | None) -> None:
        """The reply gate, for utterances that don't simply start with the name.
        Tier 1 (instant) is handled from partial transcripts; this is tiers 2 and 3."""
        now = time.time()
        if now < followup_until:                          # optional no-name follow-ups
            return answer(text, "follow-up")
        named = bool(mentions_name.search(text))
        engaged = now < engaged_until
        if not (named or engaged):                        # tier 3: not for us, no AI call
            return ignore(text, item_id)
        verdict = await detector.check(text, list(recent))  # tier 2: ask the small model
        if verdict.to_assistant:
            return answer(text, "mentioned" if named else "conversation", verdict.request)
        ignore(text, item_id)

    started_early: set[str] = set()     # utterances already answered from a partial transcript

    def called(text: str) -> None:
        nonlocal called_until
        # Transcripts can arrive out of order: the request after "Jarvis." may already have
        # been transcribed (and ignored) a moment ago. If so, answer it now.
        now = time.time()
        while just_ignored:
            t, prev = just_ignored.pop()
            if now - t <= float(env("REORDER_WINDOW_S", "4")) and not mentions_name.search(prev):
                just_ignored.clear()
                log.info("name arrived after its request; answering %r", prev[:60])
                return answer(prev, "addressed", request=prev)
        called_until = now + float(env("CALL_WINDOW_S", "6"))
        turns.ignored(text)          # nothing to answer yet; the request follows
        log.info("called by name, waiting for the request")

    @session.on("user_input_transcribed")
    def _heard(ev):
        nonlocal called_until
        # Tier 1: transcripts stream in word by word; as soon as an utterance is seen to
        # *start* with the name ("Jarvis, ...", "Haan Jarvis, ..."), reply immediately.
        if not wake_word:
            return
        text = (ev.transcript or "").strip()
        if not ev.is_final:
            # start early only once the reply language is clear from the words so far
            lang_known = (settings.language != "auto"
                          or reply_language(text, settings.assistant_name) is not None)
            if ev.item_id and ev.item_id not in started_early and lang_known:
                if (starts_with_name(addressed_by, text, partial=True) is True
                        or (time.time() < called_until and len(text) >= 2
                            and not mentions_name.fullmatch(text.strip(" ,.!?،۔")))):
                    started_early.add(ev.item_id)
                    called_until = 0.0
                    answer(text, "addressed")
            return
        if ev.item_id in started_early:
            started_early.discard(ev.item_id)
            turns.update_question(text)
            if recent and recent[-1].startswith("User: "):
                recent[-1] = f"User: {text}"
            return
        if not text:
            return
        verdict = starts_with_name(addressed_by, text)
        if verdict is True:
            return answer(text, "addressed")
        if verdict == NAME_ONLY:
            return called(text)
        if time.time() < called_until:          # the request after "Jarvis?" / "Haan Jarvis,"
            called_until = 0.0
            return answer(text, "addressed")
        asyncio.create_task(decide(text, ev.item_id))

    async def _forget(item_id: str) -> None:
        """Remove speech that wasn't for the assistant from the model's conversation, so
        other people's talk never shapes later answers (and isn't re-billed as context)."""
        agent = session.current_agent
        chat_ctx = agent.chat_ctx.copy()
        item = chat_ctx.get_by_id(item_id)
        if item is None:
            return
        chat_ctx.items.remove(item)
        try:
            await agent.update_chat_ctx(chat_ctx)
        except Exception as e:
            log.warning("could not drop ignored speech from context: %s", e)

    @session.on("conversation_item_added")
    def _said(ev):
        if getattr(ev.item, "role", None) == "assistant":
            turns.answer(ev.item.text_content or "")
            recent.append(f"{settings.assistant_name}: {ev.item.text_content or ''}")

    @session.on("error")
    def _on_error(ev):
        # Fail closed: if OpenAI rejects our session settings, it keeps its defaults, which
        # include replying to every utterance. Better to leave than to talk over people.
        body = getattr(getattr(ev, "error", None), "error", None)
        body = getattr(body, "body", None)
        param = str(getattr(body, "param", "") or "")
        # session-level rejections (bad setting, unknown model) carry no event_id, unlike
        # errors about individual conversation items
        session_level = (getattr(body, "type", "") == "invalid_request_error"
                         and (param.startswith("session") or not getattr(body, "event_id", None)))
        if session_level:
            log.error("model rejected the session (%s: %s); leaving the room",
                      getattr(body, "code", ""), getattr(body, "message", ""))
            ctx.shutdown(reason="invalid model session settings")

    ctx.add_shutdown_callback(turns.summary)
    await session.start(
        room=ctx.room,
        agent=Assistant(settings),
        # Privacy (BO-8): don't upload audio/transcripts to LiveKit Cloud's session
        # recordings unless explicitly enabled for debugging.
        record=env("RECORD_SESSIONS", "false").lower() == "true",
        room_options=room_io.RoomOptions(
            video_input=True,
            # The XIAO's mic is ~20 dB quiet: fixed pre-gain, then adaptive gain control
            audio_input=room_io.AudioInputOptions(
                noise_cancellation=PreGain(float(env("MIC_PREGAIN_DB", "18"))),
                auto_gain_control=True),
            participant_identity=device or agents.NOT_GIVEN,
            close_on_disconnect=False,           # the device may drop off Wi-Fi briefly
        ),
    )

    # Leave once nobody (no XIAO, no viewer) has been in the room for a while, so an idle Jarvis
    # doesn't run up LiveKit/OpenAI costs. The room then closes; whoever joins next creates a
    # fresh room, and their token dispatches Jarvis into it again.
    grace = float(env("ROOM_IDLE_TIMEOUT_S", "120"))
    leave_task = None

    def _people() -> int:
        return sum(1 for p in ctx.room.remote_participants.values()
                   if p.kind != rtc.ParticipantKind.PARTICIPANT_KIND_AGENT)

    async def _leave_later():
        await asyncio.sleep(grace)
        if _people() == 0:
            log.info("room empty for %.0fs, leaving", grace)
            ctx.shutdown(reason="room empty")

    def _check(*_):
        nonlocal leave_task
        if _people() == 0 and leave_task is None:
            leave_task = asyncio.create_task(_leave_later())
        elif _people() > 0 and leave_task:
            leave_task.cancel()
            leave_task = None

    ctx.room.on("participant_disconnected", _check)
    ctx.room.on("participant_connected", _check)
    _check()


async def _room_watchdog():
    """Make sure the device's room always has an assistant.

    LiveKit dispatches the agent when a room is *created*. If the device rejoins a room that
    outlived its assistant (agent restart, redeploy, a quick reboot), nobody is sent. Every
    RESCUE_INTERVAL_S this checks the device room: people present, no agent, and no dispatch
    already pending -> dispatch one. Runs in the worker process, so it works on LiveKit Cloud.
    """
    from livekit import api
    room = env("JARVIS_ROOM", "jarvis")
    name = env("AGENT_NAME", "jarvis")
    interval = float(env("RESCUE_INTERVAL_S", "20"))
    if room == "none":
        return
    await asyncio.sleep(8)                 # let this worker register first
    while True:
        lk = api.LiveKitAPI()
        try:
            rooms = await lk.room.list_rooms(api.ListRoomsRequest(names=[room]))
            if rooms.rooms:
                people = (await lk.room.list_participants(
                    api.ListParticipantsRequest(room=room))).participants
                has_agent = any(p.kind == api.ParticipantInfo.Kind.AGENT for p in people)
                if people and not has_agent:
                    pending = (await lk.agent_dispatch.list_dispatch(room_name=room))
                    if not any(d.agent_name == name for d in pending):
                        await lk.agent_dispatch.create_dispatch(
                            api.CreateAgentDispatchRequest(room=room, agent_name=name))
                        log.info("room %r had no assistant; dispatched one", room)
        except Exception as e:
            log.warning("room watchdog: %s", e)
        finally:
            await lk.aclose()
        await asyncio.sleep(interval)


if __name__ == "__main__":
    import sys
    import threading
    if len(sys.argv) > 1 and sys.argv[1] in ("dev", "start"):
        threading.Thread(target=lambda: asyncio.run(_room_watchdog()), daemon=True).start()
    agents.cli.run_app(server)
