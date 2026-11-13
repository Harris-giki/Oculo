"""
Input audio conditioning for the XIAO's microphone.

Measured 13 Nov 2026 in the live room: speech from the XIAO's PDM mic peaks around
-45 dBFS (normal speech audio sits near -20 to -25 dBFS), so voice detection and
transcription were missing words. This processor applies a fixed pre-gain with a soft
limiter; LiveKit's adaptive gain control (AGC) then fine-tunes the level.
"""
from __future__ import annotations

import numpy as np
from livekit import rtc


class PreGain(rtc.FrameProcessor[rtc.AudioFrame]):
    def __init__(self, gain_db: float = 18.0):
        self._gain = float(10 ** (gain_db / 20))
        self._enabled = gain_db != 0

    @property
    def enabled(self) -> bool:
        return self._enabled

    @enabled.setter
    def enabled(self, value: bool) -> None:
        self._enabled = value

    def _process(self, frame: rtc.AudioFrame) -> rtc.AudioFrame:
        if not self._enabled:
            return frame
        x = np.frombuffer(frame.data, dtype=np.int16).astype(np.float32) / 32768.0
        # tanh soft limiter: linear for normal levels, rounds off peaks instead of clipping
        y = np.tanh(x * self._gain)
        out = (y * 32767.0).astype(np.int16)
        return rtc.AudioFrame(out.tobytes(), frame.sample_rate, frame.num_channels,
                              frame.samples_per_channel)

    def _close(self) -> None:
        pass
