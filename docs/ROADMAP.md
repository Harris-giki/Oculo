# Roadmap: from working prototype to the FYP scope

*Source: "Project Scope Document — A Cloud-Assisted Wearable Vision and Voice Assistant for
Supporting Age-Related Visual Impairments" (GIKI, 2023–2027). Written 12 Nov 2026.*

## 1. What the scope asks for

A low-cost wearable (XIAO ESP32-S3 Sense, clipped to spectacles or magnetic on a shirt) for
people in Pakistan with irreversible low vision: mostly 50+, mostly unable to read, some with
mild cognitive decline. They ask in **Urdu** about what is in front of them (medicines,
banknotes, food packets, bills, clocks, rooms) and hear the answer **from the device**.

Four parts: the wearable (wake word, VAD, push-to-talk, single-frame capture, speaker,
battery); an encrypted real-time link; a cloud pipeline (Urdu STT → vision-language model →
Urdu TTS, streamed); and a companion app for caregivers (voice, detail, consent, retention,
review of recent answers). Hard targets: **median < 3 s** from end of question to first
audible word, **BOM < PKR 15,000**, privacy by design, safety behaviours for numbers and
doses, and an evaluation with 10–15 low-vision users.

## 2. Where we are vs. the scope

Legend: ✅ done · 🟡 partly · ❌ not started

| Scope item | Status | What exists today | Gap |
|---|---|---|---|
| BO-1 Wearable hardware | 🟡 | XIAO + camera + mic working | **No speaker, battery, button or enclosure.** Audio plays on a viewer web page instead of the device. |
| BO-2 On-device wake word + VAD | 🟡 | Wake word "Jarvis" detected **in the cloud** from the transcript | Must move on-device (ESP-SR WakeNet has a ready `wn9_jarvis_tts` model; VADNet is in the build already). Push-to-talk fallback missing. |
| BO-2 / BO-8 Single-frame, intent-triggered capture | ❌ | Device streams **continuous mic + 320×240 video** to the cloud | Conflicts with "no continuous recording". Needs firmware rework (see Phase 1). |
| BO-3 Latency < 3 s median | 🟡 | ~1.0–1.1 s measured (English, local); per-question latency now logged with median/p90 | Measure on Urdu, on the cloud deployment, on mobile hotspot. Cloud wake-word gating adds ~0.3–0.8 s that on-device wake word removes. |
| BO-4 Urdu STT + VLM + Urdu TTS, streamed | 🟡 | One speech-to-speech model (OpenAI `gpt-realtime-2.1`) hears, sees and speaks; replies stream | Urdu quality not yet measured. Scope names a cascaded pipeline as candidates; realtime is a valid candidate but must win the benchmark. |
| BO-5 Safety behaviours | 🟡 | **Done today in the prompt:** number/dose read-back, uncertainty, no medical advice, banknotes, emergencies, no face identification | Needs a test set to verify the model actually follows them. Caregiver review needs the app. |
| BO-6 Urdu benchmark (native + older speakers) | ❌ | — | Dataset + harness + scoring (WER/CER, accuracy, intelligibility, latency). |
| BO-7 Companion app | ❌ | Viewer page (live video + transcript) | **Settings contract is ready today** (`settings.py`); the app itself is not built. |
| BO-8 Privacy by design | 🟡 | Encrypted transport (WebRTC DTLS-SRTP, TLS); secrets git-ignored; **session recording to LiveKit Cloud now off by default**; transcript logging can be switched off | Continuous streaming, 1-year tokens baked into firmware, no consent flow, no retention policy, no visible capture indicator beyond the status LED. |
| BO-9 BOM < PKR 15,000 | 🟡 | Likely ~PKR 7–11k (estimate, §5) | Price the real parts locally. |
| BO-10 User evaluation | ❌ | Latency logging in place | Ethics approval, recruitment, task kit, questionnaire. |
| Risk: no internet | ❌ | Device reconnects silently | Spoken Urdu "service unavailable" message stored **on the device**; hotspot setup. |
| Device usable without a laptop | 🟡 | Agent runs on LiveKit Cloud | Wi-Fi is hard-coded in firmware; viewer page served from a laptop; no OTA updates. |

## 3. Done today (no permission needed, not yet deployed)

All in `livekit/agent/`. **Deployed to LiveKit Cloud on 12 Nov (version rSuGZw4Z6iuD)**; not yet tested live with Urdu speech.

1. **New persona** (`persona.py`): Urdu-first, simple respectful spoken Urdu ("aap"), short
   answers, camera coaching ("thora qareeb karein"), clock-face directions, and the safety
   rules from BO-5 / §6 risks: numbers and doses read slowly and repeated once, never guess,
   say "mujhe yaqeen nahi hai", no dosing/medical advice (refer to doctor/pharmacist),
   Pakistani banknote counting, describe people only generically, hazards first, Rescue 1122.
   The old "British butler, calls you boss" personality is gone. Name stays configurable.
2. **Settings layer** (`settings.py`): one validated object for assistant name, user's name,
   language (ur/en/auto), detail level (brief/normal/detailed), voice, speed (default 0.95
   for older listeners), greeting, wake word, follow-up window, interruptions, transcript
   logging. Precedence: defaults ← `.env` ← per-session JSON metadata. **This is the API the
   companion app will write to**, so the app needs no agent changes later. Invalid values
   are clamped or ignored, never fatal.
3. **Evaluation logging** (`metrics.py`): every answered question is a JSON log line with
   end-of-question → first-audio latency (the scope's exact definition), trigger type,
   and (optionally) question/answer text; each session ends with median, p90 and % under 3 s.
4. **Privacy fix**: LiveKit Cloud session recording (audio/transcripts uploaded for
   observability) was on by default; now off unless `RECORD_SESSIONS=true`.

## 4. Plan

### Phase 0 — housekeeping (this week)
- Commit the `local/` + `livekit/` restructure and today's work; push to a private team repo.
- Rotate the OpenAI key and LiveKit API secret (both were pasted into chat).
- Redeploy the agent with the new persona; run an Urdu smoke test with real items
  (Panadol box, Rs 100/500/1000 notes, a bill, a wall clock).

### Phase 1 — the device works on its own (BO-1, BO-2, BO-8)
The biggest change, and the one that makes it a product rather than a demo.
1. **Speaker on the device.** MAX98357A I2S amplifier + small 8 Ω speaker on free XIAO pins;
   the firmware already has a renderer slot (today a "silent speaker"). Removes the need for
   the viewer page for the user.
2. **On-device wake word + VAD + push-to-talk.** ESP-SR WakeNet (`wn9_jarvis_tts`) and
   VADNet on the XIAO; a physical button as fallback. The mic track stays **muted** until
   the wake word or button; the agent can then answer immediately (no cloud gating delay).
3. **Single-frame capture.** Stop the continuous video track. On wake/press, capture one JPEG
   and send it over a LiveKit byte stream; the agent attaches it to the question.
   Cuts bandwidth, battery, cloud cost, and matches "no continuous recording".
4. **Echo cancellation** (ESP-SR AFE AEC) so the user can interrupt the reply (scope:
   "follow-up questions with interruption").
5. **Visible indicator**: LED on only while listening/capturing (bystander privacy).
6. **Offline behaviour**: 3–4 pre-recorded Urdu clips in flash ("internet nahi mil raha",
   "thori der baad koshish karein") played when the cloud is unreachable.
7. **Wi-Fi provisioning** without reflashing: BLE provisioning from the companion web app
   (Web Bluetooth on Android Chrome) or Espressif's provisioning app; store several networks
   incl. the user's phone hotspot.
8. **OTA firmware updates** (ESP-IDF HTTPS OTA; switch to an OTA partition table) — needed
   once devices are with NGOs.
9. **Battery**: LiPo on the XIAO's built-in charger, voltage divider to an ADC pin for a
   "battery low" spoken warning; Wi-Fi modem sleep between questions.
10. **Per-device credentials**: replace the 1-year token in firmware with a device secret +
    a small token endpoint (short-lived tokens; revocable if a device is lost).

### Phase 2 — Urdu quality and model selection (BO-4, BO-5, BO-6)
1. **Benchmark dataset**: ~100–200 photos of Pakistani items (medicine boxes incl.
   Urdu-script, all current banknotes, food packets, utility bills, clocks, rooms) with Urdu
   questions and reference answers; spoken questions from native speakers incl. 50+.
2. **Harness** (`bench/`): run each candidate on the same items, record WER/CER, answer
   accuracy (native-speaker judged), TTS intelligibility (5-point), and latency median/p90.
3. **Candidates**: (a) current speech-to-speech `gpt-realtime-2.1`; (b) cascaded:
   STT {gpt-4o-transcribe, Whisper large-v3, Google/Azure ur-PK} → VLM {GPT-5.x, Gemini,
   Claude, Qwen-VL} → Urdu TTS {Azure ur-PK neural voices, Uplift AI, OpenAI TTS}.
   LiveKit Agents supports both shapes, so the winner can be swapped in without touching
   the firmware.
4. **Safety test set**: trick cases (half-hidden dose, folded note, blurry label) to check the
   assistant says "unsure" instead of guessing.

### Phase 3 — companion app (BO-7, BO-8)
A **mobile-first web app (PWA)** rather than a native app: caregivers open a link, no app
store, works on cheap Android phones, Web Bluetooth covers device setup.
- Pair a device; set name, language, detail level, voice, speed (writes the settings JSON).
- Consent screens in Urdu (and English), recorded with timestamp; caregiver-assisted consent.
- Retention: choose how long answers are kept (e.g. off / 24 h / 7 days); auto-delete.
- **Caregiver review**: recent questions and answers (images only if opted in), with a
  "this was wrong" flag that feeds the accuracy evaluation.
- Device status: online, battery, last used; latency dashboard for the team.
- Backend: auth + Postgres with row-level security + encrypted storage (e.g. Supabase), plus
  the device token endpoint. The agent fetches a device's settings at session start.

### Phase 4 — evaluation (BO-3, BO-9, BO-10)
Ethics approval (GIKI + partner hospital), recruitment of 10–15 participants in KP, the
7-task kit from the scope, counterbalanced with/without device, latency from the logs,
validated AT satisfaction questionnaire (e.g. QUEST 2.0), interviews; final BOM costing.

## 5. Bill of materials (rough estimate — verify local prices)

| Part | Est. PKR |
|---|---|
| Seeed XIAO ESP32-S3 Sense (camera + mic) | 4,500 – 6,000 |
| MAX98357A I2S amplifier | 500 – 900 |
| Small 8 Ω 1–2 W speaker | 200 – 500 |
| LiPo 500–1000 mAh | 700 – 1,500 |
| Push button, switch, resistors, wiring | 200 – 400 |
| 3D-printed enclosure + spectacle clip + magnets | 800 – 2,000 |
| **Total** | **≈ 6,900 – 11,300** (target < 15,000) |

## 6. Decisions and permissions I need from you

| # | Decision | My recommendation |
|---|---|---|
| D1 | **Assistant name / wake word.** On-device wake words are limited to Espressif's ready models unless we pay for a custom one. Ready options include *Jarvis, Sophia, Computer, Hi ESP, Alexa, Mycroft*. A custom Urdu word needs Espressif's custom wake-word service (cost + lead time). | Keep **Jarvis** for the prototype (model exists, works today); revisit with users in co-design. |
| D2 | **Redeploy** the agent to LiveKit Cloud with the new Urdu persona and settings. | Yes, then run the Urdu smoke test. |
| D3 | **Privacy-first device architecture** (Phase 1: muted mic until wake word, single JPEG instead of video). Major firmware rewrite. | Yes — the scope requires it and it also cuts cost and battery. |
| D4 | **Buy hardware**: MAX98357A, speaker, LiPo, button, enclosure material. | Yes, ~PKR 2.5–5k on top of the XIAO. |
| D5 | **Companion app stack + accounts**: PWA + Supabase (or Firebase) + Vercel/Netlify hosting; needs accounts created by you. | PWA + Supabase. |
| D6 | ~~**Urdu provider accounts/keys for the benchmark**~~ *(deferred by Haris, 12 Nov — benchmark will start with OpenAI models only)*: Azure Speech, Google Cloud, Uplift AI, Gemini, Anthropic (any subset), and an API budget. | At least Azure (ur-PK voices) + Gemini + Uplift AI. |
| D7 | **Privacy policy defaults**: retention period, whether images are ever stored, who sees logs; Urdu consent text. Also start the **ethics approval** paperwork. | Default: no images stored, answers kept 7 days for caregiver review, transcripts off for study participants who decline. |
| D8 | **Rotate the OpenAI key and LiveKit secret** that were pasted in chat. | Yes, before any real-user test. |
| D9 | **Commit and push** to a private GitHub repo for the 3-person team. | Yes. |
| D10 | ~~**Monthly cloud budget**~~ *(deferred by Haris, 12 Nov)* (OpenAI realtime + LiveKit agent minutes); and whether to keep the old `local/` version. | Set a budget cap in both dashboards; keep `local/` as an offline/dev fallback. |
| D11 | **Pin wiring for the speaker** — confirm we can give up the Sense board's microSD slot (shares pins D8–D10). | Yes; we don't use the SD card. |

## 7. Architecture (target)

```
 Wearable (XIAO ESP32-S3 Sense)                 LiveKit Cloud                 Model providers
 ┌───────────────────────────────┐   WebRTC   ┌─────────────────────────┐   ┌─────────────────┐
 │ WakeNet "Jarvis" + VADNet     │──(mic only │ room per device          │   │ realtime S2S or │
 │ button (push-to-talk)         │  after wake│  ├ device                │──▶│ STT → VLM → TTS │
 │ 1 JPEG per question ──────────┼─byte stream│  └ agent (settings,      │◀──│ (Urdu)          │
 │ speaker ◀─ streamed reply     │◀───────────│     persona, metrics)    │   └─────────────────┘
 │ LED indicator, offline clips  │            └───────────┬─────────────┘
 └───────────────────────────────┘                        │ settings / logs
              ▲ BLE provisioning                 ┌────────▼──────────────┐
              └──────────────────────────────────│ Companion PWA + API   │◀── caregivers
                                                 │ auth, consent, review │
                                                 └───────────────────────┘
```
