# Wearable vision + voice assistant ("Jarvis") for the XIAO ESP32-S3 Sense

FYP: *A Cloud-Assisted Wearable Vision and Voice Assistant for Supporting Age-Related Visual
Impairments*. What's left against the project scope, and the decisions pending: **[docs/ROADMAP.md](docs/ROADMAP.md)**.

Talk to your XIAO. It hears you through its microphone, sees through its camera, and
Jarvis (OpenAI `gpt-realtime-2.1`, voice "cedar") answers out loud in about a second.

There are two independent implementations. Pick one; each folder is self-contained.

| | [`local/`](local/README.md) | [`livekit/`](livekit/README.md) |
|---|---|---|
| Where Jarvis runs | A Python server on your laptop | LiveKit Cloud (or your laptop while developing) |
| How the XIAO connects | Wi-Fi HTTP to your laptop, same network | WebRTC to LiveKit Cloud, any network with internet |
| Where you hear Jarvis | Laptop speakers | A viewer web page on any phone or laptop |
| Camera | Photo per question + 1 fps preview on a local dashboard | Live H.264 video, sampled by the model while you talk |
| Interrupt Jarvis mid-answer | No | Yes, with headphones (`ALLOW_INTERRUPTIONS`) |
| Firmware toolchain | Arduino (`arduino-cli`) | ESP-IDF 5.5 + LiveKit ESP32 SDK |
| Running cost | OpenAI only | OpenAI + LiveKit Cloud minutes |

The XIAO runs whichever firmware you flash last, so switching is just a reflash.
