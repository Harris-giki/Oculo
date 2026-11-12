#pragma once

// Wi-Fi name/password, laptop IP and device token live in secrets.h (not in git).
// First time: copy secrets.example.h to secrets.h and fill it in.
#include "secrets.h"

#define SERVER_PORT    8000

// How you trigger the assistant:
//   0 = push-to-talk: hold the BOOT button while speaking, release to send
//   1 = hands-free: the device listens and detects when you speak (voice activity detection)
#define HANDS_FREE_MODE 1

// ===================== TUNING (optional) =====================

#define MAX_RECORD_SECONDS   10     // longest single question
#define PREVIEW_INTERVAL_MS  1000   // how often a live camera frame is sent to the dashboard (0 = off)

// Hands-free mode only
#define VAD_SENSITIVITY      3.0f   // lower = triggers more easily (try 2.0 – 5.0)
#define VAD_MIN_LEVEL        250.0f // absolute minimum loudness to count as speech
#define VAD_SILENCE_MS       600    // how long a pause ends your question
#define VAD_MIN_SPEECH_MS    400    // ignore sounds shorter than this
