"""
Addressee detection: is this utterance meant for the assistant?

Used when the fast rule ("the utterance starts with the name") doesn't settle it:
  - the name appears mid-utterance ("...yeh to hai. Jarvis, what is this?", "Haan Jarvis...",
    but also "Jarvis ko bulao", which is *about* the assistant, not *to* it);
  - someone speaks without the name shortly after the assistant answered, which may be a
    continuation of that conversation ("Aur iski expiry kya hai?") or people talking among
    themselves ("Chalo khana khate hain").

A small, fast text model decides from the utterance plus the recent exchange with the
assistant. Benchmarked 13 Nov 2026 on 7 cases: gpt-4.1-mini 7/7, median 0.73 s
(gpt-5.4-mini 6/7 at 0.68 s, gpt-5.4-nano 6/7 at 0.94 s).

Fails closed: on any error or timeout the answer is "not addressed", so the assistant stays
silent rather than talking over people.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from dataclasses import dataclass

log = logging.getLogger("jarvis.addressee")

_SYSTEM = """\
You decide whether the LATEST utterance, overheard by a wearable voice assistant named {name},
is addressed to {name}. Several people may be talking near the user, in any language
(Urdu, English, Hindi, Punjabi, Pashto, or a mix).

It IS addressed to {name} when it asks {name} something, tells {name} to do something, or
continues the recent conversation with {name} (a follow-up, a correction, "and the other one?",
a reply to what {name} just said), even without the name.
It is NOT addressed to {name} when people talk to each other, talk ABOUT {name}
("{name} ko bulao", "ask {name} later"), greet or react to someone else, or say something
unrelated to the recent exchange.

When the utterance mixes other talk with a request to {name}, extract only the request,
copied word for word in its original language and script (never translate or paraphrase).
Answer with JSON only: {{"to_assistant": true|false, "request": "<the part meant for {name}, or empty>"}}"""


@dataclass
class Verdict:
    to_assistant: bool
    request: str


class AddresseeDetector:
    def __init__(self, assistant_name: str, model: str | None = None, timeout_s: float = 2.5):
        self.name = assistant_name
        self.model = model or os.getenv("ADDRESSEE_MODEL") or "gpt-4.1-mini"
        self.timeout_s = timeout_s
        self._client = None

    def _openai(self):
        if self._client is None:
            from openai import AsyncOpenAI
            self._client = AsyncOpenAI()
        return self._client

    async def check(self, utterance: str, recent: list[str]) -> Verdict:
        history = "\n".join(recent[-8:]) or "(no recent conversation with the assistant)"
        kwargs = ({"reasoning_effort": "none"} if self.model.startswith("gpt-5")
                  else {"temperature": 0})
        try:
            r = await asyncio.wait_for(self._openai().chat.completions.create(
                model=self.model,
                messages=[{"role": "system", "content": _SYSTEM.format(name=self.name)},
                          {"role": "user", "content":
                              f"Recent conversation with {self.name}:\n{history}\n\n"
                              f"LATEST utterance: {utterance}"}],
                response_format={"type": "json_object"},
                max_completion_tokens=120, **kwargs), timeout=self.timeout_s)
            data = json.loads(r.choices[0].message.content or "{}")
            return Verdict(bool(data.get("to_assistant")), str(data.get("request") or "").strip())
        except Exception as e:               # timeout, network, bad JSON: stay silent
            log.warning("addressee check failed (%s); treating as not addressed", e)
            return Verdict(False, "")
