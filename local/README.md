# JARVIS on XIAO ESP32S3 Sense — Voice + Vision Assistant (Wi-Fi)

> **Now powered by the OpenAI Realtime API.** One speech-to-speech model hears you, looks
> at the camera photo and answers out loud. The XIAO streams its microphone to the laptop
> *while you talk*, the Realtime connection stays open between questions, and the answer
> plays as soon as the first audio arrives: about 1 s after you stop talking (it was ~8 s).
> Personality lives in `local/server/persona.py`; voice and model are set in `local/server/.env`
> (`VOICE`, `REALTIME_MODEL`). Set `PIPELINE=chained` to use the old STT → LLM → TTS path.

Talk to your XIAO. It hears you through its own microphone, takes a photo with its own
camera, and your laptop answers out loud.

```
 XIAO ESP32S3 Sense                         Laptop (server.py)
 ┌──────────────────┐   Wi-Fi (HTTP)   ┌────────────────────────────────────────┐
 │ PDM mic  ────────┼─── audio ───────▶│ Speech-to-Text  (OpenAI / Groq)        │
 │ OV camera ───────┼─── photo ───────▶│ Vision LLM      (Claude / OpenAI / Groq)│
 │ BOOT = talk      │◀── reply text ───│ Text-to-Speech  (OpenAI / ElevenLabs /  │
 │ LED = listening  │                  │                  offline) ─▶ speakers   │
 └──────────────────┘                  │ Dashboard: http://localhost:8000        │
        └── live preview every 2 s ───▶└────────────────────────────────────────┘
```

The XIAO Sense has no speaker, so answers play on the laptop. The dashboard shows the
live camera view and the conversation.

## 1. API keys you need

Pick one of these combinations and put the keys in `local/server/.env`:

| Setup | Keys | Notes |
|---|---|---|
| **Recommended** | OpenAI + Anthropic | OpenAI for hearing and speaking, Claude for seeing and answering |
| One key only | OpenAI | Set `LLM_PROVIDER=openai` |
| Cheapest | Groq + Anthropic, `TTS_PROVIDER=offline` | Groq has a free tier for Whisper; offline TTS uses your OS voice |

Get keys at: platform.openai.com, console.anthropic.com, console.groq.com, elevenlabs.io.

## 2. Laptop server

Needs Python 3.10+.

```bash
cd server
pip install -r requirements.txt
cp .env.example .env          # Windows: copy .env.example .env
# edit .env and paste your keys
python server.py
```

It prints your laptop's IP, e.g. `#define SERVER_HOST "192.168.1.23"` — you need it next.
Open http://localhost:8000 to see the dashboard.

**Test the AI pipeline before touching the hardware** (in a second terminal):

```bash
python test_pipeline.py
python test_pipeline.py --image any_photo.jpg --question "What is in this picture?"
```

You should hear an answer from your speakers. If this works, all three APIs are good.

## 3. Flash the XIAO (Arduino IDE)

1. **File > Preferences > Additional Boards Manager URLs**, add:
   `https://raw.githubusercontent.com/espressif/arduino-esp32/gh-pages/package_esp32_index.json`
2. **Tools > Board > Boards Manager**, search `esp32`, install **esp32 by Espressif, version 3.x**.
   (Version 2.x will not compile this sketch.)
3. Open `local/firmware/xiao_voice_assistant/xiao_voice_assistant.ino`.
4. Copy `secrets.example.h` to `secrets.h` (same folder) and fill in your Wi-Fi name, password, and `SERVER_HOST` from step 2. `secrets.h` is git-ignored.
5. Tools menu:
   - **Board:** XIAO_ESP32S3
   - **PSRAM:** OPI PSRAM  ← required
   - **Port:** the XIAO's COM / tty port
6. Click Upload. If upload fails: hold **BOOT**, tap **RESET**, release **BOOT**, upload again,
   then tap **RESET** after it finishes.
7. Open **Serial Monitor at 115200 baud**. You should see:
   ```
   Camera: OK   Microphone: OK
   Wi-Fi connected. Device IP: 192.168.1.57
   Ready. Hold the BOOT button, speak, then release.
   ```

## 4. Use it

- **Push-to-talk (default):** hold **BOOT**, ask "What am I looking at?", release.
  The orange LED is on while it's recording.
- **Hands-free:** set `#define HANDS_FREE_MODE 1` in `config.h` and re-upload. Stay quiet
  for one second at startup while it measures background noise, then just talk. It stops
  listening while the answer plays so it doesn't hear itself.

Each question's audio, photo and answer are saved in `local/server/captures/`. Listen to the
`.wav` files there if recognition seems off.

## Troubleshooting

| Problem | Fix |
|---|---|
| `PSRAM not found`, fast blinking LED | Tools > PSRAM > OPI PSRAM, re-upload |
| `Camera init failed` | Reseat the camera ribbon on the Sense expansion board; make sure the board is fully clicked on |
| Wi-Fi dots forever | 2.4 GHz network only; check the password; avoid captive-portal Wi-Fi (hotels, campus) |
| `Could not reach server` | Laptop and XIAO on same network; allow Python through the firewall (Windows asks the first time — tick Private networks); check `SERVER_HOST` |
| Dashboard says Device offline | Same as above; the preview posts every 2 s |
| Empty transcripts | Speak within ~30 cm of the mic; check `captures/*.wav`; set `STT_LANGUAGE=en` |
| Hands-free triggers on noise | Raise `VAD_SENSITIVITY` to 4–5 in `config.h` |
| Hands-free misses you | Lower `VAD_SENSITIVITY` to 2 or `VAD_MIN_LEVEL` to 150 |
| `model not found` errors | Providers rename models; set `STT_MODEL` / `LLM_MODEL` / `TTS_MODEL` in `.env` to a current one |
| `Sketch too big` | Tools > Partition Scheme > Maximum APP |

## Files

```
firmware/xiao_voice_assistant/
  xiao_voice_assistant.ino   mic, camera, Wi-Fi, push-to-talk + hands-free
  config.h                   your Wi-Fi + laptop IP + tuning
server/
  server.py                  receives audio/photos, runs the pipeline, dashboard
  providers.py               STT / LLM / TTS backends (swap in .env)
  dashboard.html             live camera + conversation page
  test_pipeline.py           test the AI pipeline without the device
  .env.example               settings template
```

Based on ideas from [Voice-Assistant-Camera-Wearable](https://github.com/xanderchinxyz/Voice-Assistant-Camera-Wearable),
rewritten for Wi-Fi and the ESP32 Arduino core 3.x.
