"""
Per-question records for evaluation (scope BO-3, BO-10, section 6 "latency logging").

Latency is measured as the scope defines it: from the end of the spoken question
(the user stops speaking) to the first audible word of the reply (agent starts speaking).
Each answered question is logged as one JSON line with event="turn"; at session end a
summary with median and 90th percentile is logged with event="session_summary".
On LiveKit Cloud these land in `lk agent logs`; they can be shipped to a database later.

With log_text=False (privacy setting), only timings are recorded, never what was said.
"""
from __future__ import annotations

import json
import logging
import statistics
import time

log = logging.getLogger("jarvis.turns")


def _p90(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(0.9 * (len(ordered) - 1))))]


class TurnLog:
    def __init__(self, room: str, log_text: bool = True):
        self.room = room
        self.log_text = log_text
        self._user_end: float | None = None
        self._pending: dict | None = None      # question waiting for its answer
        self.latencies_ms: list[float] = []
        self.answered = 0
        self.ignored_count = 0

    # --- events from the session -------------------------------------------------
    def user_stopped(self) -> None:
        self._user_end = time.time()

    def question(self, text: str, how: str) -> None:
        self._pending = {"question": text if self.log_text else None, "trigger": how,
                         "user_end": self._user_end, "first_audio": None, "gate": time.time()}

    def update_question(self, text: str) -> None:
        """The full transcript arrived after the reply was started from a partial one."""
        if self._pending is not None and self.log_text:
            self._pending["question"] = text

    def ignored(self, text: str) -> None:
        self.ignored_count += 1
        log.info(json.dumps({"event": "ignored", "room": self.room,
                             "text": text if self.log_text else None}, ensure_ascii=False))

    def agent_started_speaking(self) -> None:
        if self._pending and self._pending["first_audio"] is None:
            self._pending["first_audio"] = time.time()

    def answer(self, text: str) -> None:
        turn = self._pending or {"question": None, "trigger": "greeting", "user_end": None,
                                 "first_audio": None}
        self._pending = None
        latency = None
        gate_ms = (round((turn["gate"] - turn["user_end"]) * 1000)
                   if turn.get("gate") and turn["user_end"] else None)
        if turn["user_end"] and turn["first_audio"]:
            latency = round((turn["first_audio"] - turn["user_end"]) * 1000)
            self.latencies_ms.append(latency)
        if turn["trigger"] != "greeting":
            self.answered += 1
        log.info(json.dumps({
            "event": "turn", "room": self.room, "trigger": turn["trigger"],
            "e2e_latency_ms": latency, "wake_check_ms": gate_ms,
            "question": turn["question"], "answer": text if self.log_text else None,
        }, ensure_ascii=False))

    # --- end of session ----------------------------------------------------------
    async def summary(self, *_args) -> None:
        lat = self.latencies_ms
        log.info(json.dumps({
            "event": "session_summary", "room": self.room,
            "answered": self.answered, "ignored": self.ignored_count,
            "latency_median_ms": round(statistics.median(lat)) if lat else None,
            "latency_p90_ms": round(_p90(lat)) if lat else None,
            "under_3s_pct": round(100 * sum(v < 3000 for v in lat) / len(lat)) if lat else None,
        }))
