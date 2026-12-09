# Wearable Vision and Voice Assistant (XIAO ESP32-S3 Sense)

A low-cost, hands-free wearable for people with low vision. A small module clipped to ordinary
spectacles listens for a wake word, captures the camera view and the spoken question, and the
cloud answers out loud in Urdu or English: "what is in front of me?", "what is this box?",
"is this a 500 or a 1000 note?". An optional local hub answers simple questions when there is no
internet.

Final Year Project, Faculty of Computer Science, GIKI (2023 to 2027).

---

## 1. Status at a glance

| Area | State |
|---|---|
| Voice + vision assistant on the XIAO through LiveKit Cloud | **Working, tested live on the device** |
| Urdu and English questions, reply in the language asked | Working (transcription with `gpt-4o-transcribe`) |
| Only answers when addressed ("Jarvis, ...", follow-ups, ignores side talk) | Working, three-tier reply gate |
| Agent deployed on LiveKit Cloud (no laptop needed) | Working |
| Per-question latency logging (median, p90) | Working |
| Speaker on the device | Not yet: answers play on the viewer web page |
| On-device wake word, power button, battery, enclosure | Not yet |
| Companion app | Not yet (settings contract ready in `livekit/agent/settings.py`) |
| Offline hub (Raspberry Pi 5 + AI HAT+ 2) | Not yet |
| User evaluation | Not yet |

Measured on the live device (Nov 2026): reply starts about **2.3 to 2.8 s** after the end of a
question that begins with the name; about **3.3 to 4 s** when the reply gate has to check a
follow-up. Simulated test run against the deployed agent: 9/10 scenarios correct.

---

## 2. Repository layout

```
livekit/                 MAIN VERSION (use this)
  agent/                 Python LiveKit Agents worker: persona, reply gate, language, metrics, settings
  firmware/              ESP-IDF 5.5 firmware for the XIAO (LiveKit ESP32 SDK 0.3.12)
  viewer/                Web page that joins the room: live camera, assistant voice, transcript
  scripts/               make_tokens.sh, deploy_agent.sh, idf_env.sh
  tests/                 sim_device.py (scripted end-to-end test), record_device.py (mic level)
local/                   Earlier version: Arduino firmware + laptop Python server over Wi-Fi HTTP
  firmware/              Arduino sketch
  server/                FastAPI server, dashboard, chained or realtime pipeline
```

Each folder has its own detailed README: [`livekit/README.md`](livekit/README.md) and
[`local/README.md`](local/README.md). The XIAO runs whichever firmware was flashed last.

### How the working version fits together

```
 XIAO ESP32-S3 Sense                    LiveKit Cloud                      OpenAI
 ┌──────────────────┐  WebRTC   ┌───────────────────────────┐  WebSocket  ┌──────────────────┐
 │ PDM mic → Opus   ├──────────▶│  room "jarvis"            │◀───────────▶│ gpt-realtime-2.1 │
 │ camera  → H.264  ├──────────▶│   ├ device                │             │ hears + sees +   │
 └──────────────────┘           │   ├ agent (gate, persona) │             │ speaks           │
                                │   └ viewer (browser) ◀────┤             └──────────────────┘
 Phone / laptop browser ◀───────┘  live camera + voice + transcript
```

---

## 3. Setup (LiveKit version)

### 3.1 Accounts and tools you need

| Need | Where |
|---|---|
| LiveKit Cloud project (URL, API key, API secret) | cloud.livekit.io → Settings → API Keys |
| OpenAI API key with Realtime access | platform.openai.com |
| `lk` CLI (LiveKit) | `brew install livekit-cli`, then `lk cloud auth` |
| Python 3.13 + `uv` | for the agent |
| ESP-IDF **v5.5.3** with Python 3.10 to 3.13 (not 3.14) | for the firmware |
| Seeed XIAO ESP32-S3 Sense + USB-C cable | hardware |
| 2.4 GHz Wi-Fi (or phone hotspot) | the ESP32-S3 has no 5 GHz |

### 3.2 Agent

```bash
cd livekit/agent
cp .env.example .env            # fill LIVEKIT_URL, LIVEKIT_API_KEY, LIVEKIT_API_SECRET, OPENAI_API_KEY
uv venv -p 3.13 .venv && uv pip install -p .venv/bin/python -r requirements.txt
.venv/bin/python agent.py dev   # run locally while developing
```

Deploy to LiveKit Cloud so it runs without a laptop (also syncs `.env` values as secrets):

```bash
livekit/scripts/deploy_agent.sh     # LK_PROJECT / LK_REGION can be overridden
cd livekit/agent && lk agent status && lk agent logs
```

`livekit/agent/livekit.toml` holds the project subdomain and agent ID of the team's current
LiveKit project. If you use a different project, delete it and let `deploy_agent.sh` create a new
one. Stop any local `agent.py dev` worker once the cloud agent is live, or the two share jobs.

### 3.3 Tokens

```bash
livekit/scripts/make_tokens.sh
```

Writes `livekit/firmware/secrets.defaults` and `livekit/viewer/config.js` (both git-ignored).
Then add the Wi-Fi name and password to `secrets.defaults`. Tokens last one year; rerun and
reflash to rotate.

### 3.4 Firmware

One-time ESP-IDF install:

```bash
git clone -b v5.5.3 --depth 1 --recursive --shallow-submodules https://github.com/espressif/esp-idf ~/esp/esp-idf
~/esp/esp-idf/install.sh esp32s3
```

Build and flash:

```bash
. livekit/scripts/idf_env.sh
cd livekit/firmware
idf.py set-target esp32s3        # first time only
idf.py build flash monitor       # after editing secrets.defaults: idf.py fullclean build flash
```

LED blinking = connecting; steady = live in the room.

### 3.5 Viewer

Open `livekit/viewer/index.html` in a browser and click **Connect**. Speak to the XIAO
("Jarvis, mere saamne kya hai?"); the answer plays in that browser until the device has its own
speaker.

### 3.6 Testing without the device

```bash
cd livekit/agent
AGENT_NAME=jarvis-dev JARVIS_ROOM=none .venv/bin/python agent.py dev    # terminal 1
.venv/bin/python ../tests/sim_device.py                                 # terminal 2
```

The simulator joins a private room as the device, shows a medicine box to the camera, plays
scripted Urdu and English lines, checks the assistant answered exactly the right ones, and reports
latency. `tests/record_device.py` records the live device mic and reports its level.

### 3.7 Configuration

All agent behaviour is set in `livekit/agent/.env` (documented in `.env.example`): name and wake
word, language (`auto`/`ur`/`en`), detail level, voice and speed, reply-gate windows, mic gain,
transcript logging. `settings.py` validates them and lets each session override them with JSON
metadata; this is the interface the companion app will write to. Persona and safety rules are in
`persona.py`.

---

## 4. Secrets and privacy rules

- Never commit `.env`, `secrets.h`, `secrets.defaults`, `viewer/config.js` or `sdkconfig`.
  They are in `.gitignore`; check `git status` before every commit.
- **Rotate the OpenAI key and the LiveKit API secret before any user testing.** Both were shared
  in chat during development.
- LiveKit Cloud session recording is off by default (`RECORD_SESSIONS=false`). Set
  `LOG_TRANSCRIPTS=false` for anyone who has not agreed to transcript logging.
- `local/server/captures/` (device photos and audio) is git-ignored and must stay that way.

---

## 5. Target system

The product is delivered in two phases. The wearable is the same in both; only the place where
the question is answered changes.

| | Phase 1: cloud | Phase 2: offline hub |
|---|---|---|
| Where the answer is made | Cloud services: gateway, orchestrator, speech-to-text, vision-language model, text-to-speech, data store | Raspberry Pi 5 (8 GB) + AI HAT+ 2 (Hailo-10H) at home |
| Connection | Home Wi-Fi or phone hotspot | The hub's own Wi-Fi access point, no internet |
| What it can do | Everything below | One question at a time about the scene or an object, Urdu or English |
| Latency target (end of question → first audible word) | **median below 4 s** | about 6 to 10 s |
| Candidate models | Realtime speech-to-speech today; cascaded STT → VLM → TTS also possible | Whisper Small (STT), Qwen2-VL-2B (VLM, on the Hailo), MMS-TTS (speech) |

Out of scope: reading printed text (the camera resolution is too low to do it reliably), medical
advice, caregiver monitoring, and naming people the user has not added to their personal memory.

### Deliverables

| # | Deliverable | Status | Feasibility notes |
|---|---|---|---|
| D1 | Wearable module: XIAO + camera + mic + speaker, battery, power button, connection LED, spectacle clip | Partly | Speaker via MAX98357A I2S amplifier on free pins (gives up the microSD slot). LiPo on the XIAO's charger. |
| D2 | On-device wake word and voice activity detection; mic stays muted until then | Not started | ESP-SR WakeNet has a ready "Jarvis" model; custom words need Espressif's paid service. VADNet is already in the build. |
| D3 | Intent-triggered capture: one photo per question (Mode A) or low-res stream only while speaking (Mode B) | Not started | Today the device streams continuously. Measure both modes and keep the better one. |
| D4 | Secure real-time link (WebRTC DTLS-SRTP, TLS) | Done | Per-device short-lived tokens still needed instead of a one-year token in firmware. |
| D5 | Cloud pipeline: scene description, object and item-type identification, follow-ups, general questions, Urdu/English | Done (prototype) | Must win the model benchmark (D10) before it is final. |
| D6 | Reply gate: answer only when addressed, stay silent otherwise | Done | Moving the wake word on-device (D2) removes ~0.3 to 0.8 s. |
| D7 | Safety behaviours: say when unsure, no medical advice, hazards first, emergencies → Rescue 1122 | Done in persona | Needs a test set to prove the model follows them. |
| D8 | Bluetooth earphone output (optional) | Not started | The ESP32-S3 has no Bluetooth Classic audio, so this needs an add-on Bluetooth audio transmitter fed from the amplifier output. |
| D9 | Companion web app: pairing, Wi-Fi setup, wake word, language, voice, speed, personal memory (people and items with photos) | Not started | Mobile-first web app; writes the settings JSON the agent already reads. |
| D10 | Model benchmark on Urdu and English questions about everyday Pakistani items | Not started | Dataset + harness + scoring (accuracy, WER/CER, latency). |
| D11 | Offline local hub (Phase 2) | Not started | Running Qwen2-VL-2B on the Hailo-10H is still unproven; build and measure before promising features. |
| D12 | Automatic cloud/hub mode selection | Not started | Try the cloud for ~10 s at start-up or after a drop, then the hub. |
| D13 | Logging and evaluation support: per-question latency, regression tests | Mostly done | Add hub latency and a scripted regression run before each deploy. |
| D14 | User evaluation with visually impaired participants | Not started | Needs ethics approval and informed consent first. |
| D15 | Bill of materials: wearable about PKR 14,000, optional hub about PKR 60,000 | Estimated | Price real parts locally. |

---

## 6. Next steps (in order)

### Step 0: housekeeping
- [ ] Rotate the OpenAI key and LiveKit API secret; update `.env` and redeploy.
- [ ] Set spending caps in the OpenAI and LiveKit dashboards.

### Step 1: the device works on its own (D1, D2, D3)
- [ ] Wire a MAX98357A + 8 Ω speaker; play the agent's audio track on the device (the firmware has a
      renderer slot that is silent today). Remove the need for the viewer page.
- [ ] ESP-SR WakeNet ("Jarvis") + VADNet on the device; keep the mic track muted until the wake word.
- [ ] Power button (hold to switch on/off) and status LED (steady = cloud, slow blink = hub,
      fast blink = connecting, off = offline).
- [ ] Capture Mode A: on wake, send one JPEG over a LiveKit byte stream; the agent attaches it to
      the question. Keep Mode B (stream only while speaking) behind a setting and measure both.
- [ ] Short Urdu clips stored in flash for "no internet" and "please try again".
- [ ] LiPo battery, battery-level ADC reading, spoken low-battery warning.
- [ ] Echo cancellation (ESP-SR AFE) so the user can interrupt an answer.
- [ ] 3D-printed enclosure with spectacle clip.

### Step 2: cloud pipeline as services (D5, D6, D7, D10)
- [ ] Build the benchmark set: photos of everyday items (medicine boxes, banknotes, food packets,
      rooms) with Urdu and English questions and reference answers.
- [ ] Benchmark the current realtime model against a cascaded pipeline (STT → VLM → TTS) on accuracy
      and latency; keep the winner.
- [ ] Split the cloud side into gateway, orchestrator, STT, VLM and TTS services with a message
      queue, so a model can be swapped without touching the rest.
- [ ] Safety test set (blurry label, half-hidden box, folded note) to check the assistant says it is
      unsure instead of guessing.
- [ ] Per-device credentials: device secret + token endpoint issuing short-lived tokens.

### Step 3: companion web app (D9)
- [ ] Sign in; pair a device; set Wi-Fi networks (BLE provisioning from the browser).
- [ ] Settings screen: wake word (from Espressif's available list), language, voice, speed,
      answer output (speaker, earphones or both).
- [ ] Personal memory: add, rename and delete people and items (name + up to five photos); the
      cloud compares the camera view with these when the user asks "who is this?" or "is this my bag?".
      Ask for the person's consent before adding them.
- [ ] Backend: auth + database with per-user access rules; the agent loads a device's settings and
      memory at session start.

### Step 4: offline hub (D11, D12)
- [ ] Set up Raspberry Pi 5 + AI HAT+ 2 as a Wi-Fi access point.
- [ ] Run Whisper Small, Qwen2-VL-2B (Hailo) and MMS-TTS; measure end-to-end latency on real questions.
- [ ] Hub service that accepts the recorded question + one photo over HTTP and returns audio.
- [ ] Firmware mode selection: cloud first, hub fallback, spoken announcement of the mode.

### Step 5: evaluation (D13, D14, D15)
- [ ] Ethics approval and consent forms (Urdu and English).
- [ ] Task kit: describe a room, identify an object, tell what kind of item something is, find a
      named item, recognise a saved person or item, ask a general question.
- [ ] Record task completion, latency (from logs), answer accuracy and user feedback; repeat a
      subset on the hub.
- [ ] Final bill of materials with local prices.

---

## 7. Open decisions

| Decision | Current default |
|---|---|
| Wake word | "Jarvis" (ready ESP-SR model). Other ready models exist; a custom Urdu word needs Espressif's paid service. |
| Cloud provider for the Phase 1 services | Not chosen; compare cost and latency from Pakistan. |
| Capture mode A vs B | Decide after measuring both. |
| Final cloud models | Decided by the benchmark. |
| Whether the hub models are good enough | Decided after the Step 4 measurements. |

---

## 8. Bill of materials (estimate, verify locally)

| Part | Approx. PKR |
|---|---|
| Seeed XIAO ESP32-S3 Sense | 4,500 to 6,000 |
| MAX98357A I2S amplifier + small 8 Ω speaker | 700 to 1,400 |
| LiPo 500 to 1000 mAh | 700 to 1,500 |
| Power button, LED, wiring | 200 to 400 |
| Enclosure + spectacle clip | 800 to 2,000 |
| Bluetooth audio transmitter module (optional) | TBD |
| **Wearable total** | **about 14,000 target** |
| Raspberry Pi 5 (8 GB) + AI HAT+ 2 + cooler, storage, power supply, case (optional hub) | about 60,000 |

---

## 9. Notes for anyone (or any agent) picking this up

- Start with `livekit/`. `local/` is kept only as a fallback and for reference.
- Read `livekit/README.md` for the reply-gate design, audio gain, tuning knobs and known issues
  (Urdu followed by English in one breath can lose the English tail in transcription).
- The LiveKit ESP32 SDK is a developer preview pinned to 0.3.12; check its changelog before upgrading.
- Use `tests/sim_device.py` as the regression test before every agent deploy.
- Keep secrets out of git (section 4). Ask the team for `.env` values; do not reuse keys found in
  logs or chat.
- Work through section 6 in order; each step lists what "done" means as checkboxes.
