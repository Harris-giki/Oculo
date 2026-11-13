# JARVIS — LiveKit Cloud version

The XIAO talks straight to the cloud. Nothing has to run on your laptop.

```
 XIAO ESP32-S3 Sense                    LiveKit Cloud                      OpenAI
 ┌──────────────────┐  WebRTC   ┌───────────────────────────┐  WebSocket  ┌──────────────────┐
 │ PDM mic → Opus   ├──────────▶│  room "jarvis"            │◀───────────▶│ gpt-realtime-2.1 │
 │ camera  → H.264  ├──────────▶│   ├ xiao-jarvis (device)  │             │ hears + sees +   │
 └──────────────────┘           │   ├ Jarvis agent ─────────┼─────────────┤ speaks (cedar)   │
                                │   └ viewer (browser) ◀────┤ voice+video └──────────────────┘
 Phone / laptop browser ◀───────┘  live camera + Jarvis's voice + transcript
```

| Folder | What it is |
|---|---|
| `agent/` | Jarvis: a [LiveKit Agents](https://docs.livekit.io/agents/) worker using the OpenAI Realtime model, with the same personality and voice as the local version. Runs on LiveKit Cloud (or your laptop while developing). |
| `firmware/` | ESP-IDF firmware for the XIAO, built on the [LiveKit ESP32 SDK](https://github.com/livekit/client-sdk-esp32). It joins the room on boot and publishes the mic and camera. |
| `viewer/` | A web page that joins the same room: shows the live camera, plays Jarvis and shows the transcript. The XIAO has no speaker, so this is where Jarvis is heard. |
| `scripts/make_tokens.sh` | Creates the access tokens for the device and viewer. |

## Setup

### 1. LiveKit Cloud project and keys
Create a project at cloud.livekit.io and get its URL, API key and secret (Settings → API Keys).

```bash
cd livekit/agent
cp .env.example .env          # paste LIVEKIT_URL / KEY / SECRET and OPENAI_API_KEY
uv venv -p 3.13 .venv && uv pip install -p .venv/bin/python -r requirements.txt
```

### 2. Tokens for the device and the viewer
```bash
livekit/scripts/make_tokens.sh
```
This writes `firmware/secrets.defaults` and `viewer/config.js` (both git-ignored).
Add your Wi-Fi name and password to `firmware/secrets.defaults`.

### 3. Jarvis agent
Develop on your laptop:
```bash
cd livekit/agent && .venv/bin/python agent.py dev
```
Deploy to LiveKit Cloud so it runs without your laptop (first run creates the agent,
later runs push a new version and sync `agent/.env` settings as secrets):
```bash
livekit/scripts/deploy_agent.sh          # LK_PROJECT=<cli project name> LK_REGION=me-central by default
lk agent status                          # from livekit/agent
lk agent logs
```
Stop any local `agent.py dev` worker once the cloud one is running, or the two share the jobs.
LiveKit sends whichever Jarvis is running (laptop or cloud) into the room when the XIAO joins.

### 4. Flash the XIAO (ESP-IDF 5.5)
One-time install (Python 3.10–3.13; ESP-IDF 5.5 does not support 3.14+):
```bash
git clone -b v5.5.3 --depth 1 --recursive --shallow-submodules https://github.com/espressif/esp-idf ~/esp/esp-idf
~/esp/esp-idf/install.sh esp32s3
```
Then build and flash:
```bash
. livekit/scripts/idf_env.sh      # or: . ~/esp/esp-idf/export.sh
cd livekit/firmware
idf.py set-target esp32s3      # first time only
idf.py build flash monitor
```
The LED blinks while connecting and stays on when the XIAO is live in the room.

### 5. Open the viewer
Open `livekit/viewer/index.html` in a browser (or host the `viewer/` folder anywhere) and
click **Connect**. Talk to the XIAO; Jarvis answers through that browser.

## Tuning (agent/.env)
- `ASSISTANT_NAME`, `USER_NAME`, `LANGUAGE` (ur/en/auto), `DETAIL_LEVEL` (brief/normal/detailed),
  `VOICE`, `VOICE_SPEED`, `LOG_TRANSCRIPTS`: defaults; the companion app can override them per
  session with JSON metadata (see `agent/settings.py`). Personality and safety rules: `agent/persona.py`.
- Per-question latency and transcripts are logged as JSON (`event: turn`, `session_summary`);
  read them with `lk agent logs`.
- `VAD_SILENCE_MS`: how long a pause ends your question (default 500 ms).
- `ALLOW_INTERRUPTIONS`: off by default because the XIAO mic can hear the viewer's speakers.
  Turn it on if you listen with headphones, so you can talk over Jarvis.
- `VIDEO_FPS_SPEAKING`: camera frames per second sent to the model while you talk.

Video size/frame rate on the device: `CONFIG_JARVIS_VIDEO_WIDTH/HEIGHT/FPS` in
`firmware/sdkconfig.defaults` (the S3 encodes H.264 in software; keep it small).

## When Jarvis speaks
Never on its own (no greeting, no comments on what it overhears). Every utterance goes through
a three-tier gate:

1. **Instant** — the utterance starts with the name ("Jarvis, ...", "Hey/Haan/Suno Jarvis, ..."),
   in any script the transcriber uses. The reply starts from the first words (~2.3–2.8 s).
   Saying just the name ("Jarvis?") and pausing also works: the next utterance within
   `CALL_WINDOW_S` (6 s) is taken as the request.
2. **Checked** — the name appears mid-sentence ("...yeh misaal thi. Jarvis, what is this?"), or
   someone speaks without the name within `CONVERSATION_WINDOW_S` (30 s) of an answer. A small
   fast model (`ADDRESSEE_MODEL`, gpt-4.1-mini) decides from the recent exchange whether it is
   meant for Jarvis (a follow-up like "aur iski expiry?") or not ("Jarvis ko bulao", side chat).
   Adds ~1 s (~3.3–4 s total). Fails closed: errors mean silence.
3. **Ignored** — everything else, with no model call. Ignored speech is deleted from the model's
   conversation, so other people's talk never shapes answers or costs tokens later.

**What it answers:** anything — general knowledge, explanations, maths, translation, everyday
advice, conversation — plus the camera when the question is about what's in front of the user.
Tools: `get_current_time` (real date/time, Pakistan). For things that change (office holders,
news) it says its information may be out of date. There is no web search yet.

Speech recognition: `TRANSCRIBE_MODEL=gpt-4o-transcribe`. On real XIAO audio (13 Nov) it got 4/4
Urdu questions right; gpt-4o-mini-transcribe heard "Is dawai ki expiry date kya hai?" as "Is the
Viagra expiry date here?", and gpt-transcribe as "Is the Vicky expiry...". Known weakness: when
Urdu is followed by English in one breath, the English tail is sometimes lost.

Replies are in the language of each question (`LANGUAGE=auto`): detected from the transcript,
not guessed by the voice model. Numbers are read exactly as printed. Answers say each thing once.

Audio: the XIAO's PDM mic arrives ~20 dB quiet (measured: speech peaks about -45 dBFS), so the
agent applies `MIC_PREGAIN_DB` (+18 dB, soft-limited) before adaptive gain control.

Reliability: if the device's room ever has no assistant (redeploy, restart), a watchdog in the
worker dispatches one within `RESCUE_INTERVAL_S` (20 s). If OpenAI rejects the session settings,
the agent leaves instead of replying to everyone.

## Testing without the device
`tests/sim_device.py` joins a private test room as the XIAO, shows a medicine box to the camera
and plays scripted Urdu lines (people talking, the name mid-sentence, real questions), then checks
that Jarvis answered exactly the right ones and reports latency:
```bash
cd livekit/agent
AGENT_NAME=jarvis-dev JARVIS_ROOM=none .venv/bin/python agent.py dev     # terminal 1
.venv/bin/python ../tests/sim_device.py                                  # terminal 2
```
Scenarios: background chat, talking ABOUT Jarvis, "Haan Jarvis" with a pause, a follow-up without
the name, side chat during the conversation window, a merged sentence, and an English question
(answer must be English), a general-knowledge question (must not talk about the camera view) and
"what's the date" (must give today's real date). Last run against the deployed agent (13 Nov):
9/10; the miss was the merged Urdu+English sentence (transcription). `tests/record_device.py` records what the live
XIAO mic sends and reports its level.

## Notes
- The LiveKit ESP32 SDK is a developer preview; APIs may change between versions (pinned to 0.3.12).
- Tokens are valid for one year. Rerun `make_tokens.sh` and reflash to rotate them.
