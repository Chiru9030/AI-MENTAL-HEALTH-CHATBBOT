"""Gemini companion client with crisis short-circuit and deterministic CBT fallback."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Awaitable, Callable

import httpx

from .logger import log_event
from .safety import CRISIS_RESOURCES_MESSAGE, SafetyAssessment

SYSTEM_INSTRUCTION = (
    "You are SereneMind AI, an empathetic, evidence-informed wellness and CBT reflection companion. "
    "Do not diagnose, prescribe medication, or claim to replace licensed therapy. "
    "Keep replies concise (3-5 warm, grounded sentences), validate feelings first, offer one gentle open question "
    "or CBT reframing step, and avoid toxic positivity."
)

_FALLBACK_TEMPLATES = {
    "anxious": (
        "It makes sense that your mind feels on edge right now. When everything accelerates at once, "
        "narrowing focus to the next five minutes can calm your nervous system. "
        "Try one round of 4-7-8 breathing, then share which single thought feels loudest right now."
    ),
    "overwhelmed": (
        "Carrying too many demands at once is genuinely draining, and feeling overloaded is a signal to pause rather than push harder. "
        "We do not need to solve everything in one sitting. "
        "Which single task or worry can wait until tomorrow so you have room to breathe tonight?"
    ),
    "sad": (
        "Thank you for trusting me with how heavy things feel right now. You do not have to force optimism or pretend everything is fine. "
        "Would it help to unpack what weighed on you most today, or keep things gentle with one small comforting anchor?"
    ),
    "angry": (
        "Feeling frustrated when boundaries or expectations are strained is a completely valid signal. "
        "Giving yourself a moment to step back before reacting protects your clarity and energy. "
        "What part of the situation feels most unfair or draining right now?"
    ),
    "positive": (
        "It is encouraging to hear things feel steadier for you right now. Taking a moment to notice what helped "
        "can strengthen those habits for tougher days ahead. What stood out most positively today?"
    ),
    "neutral": (
        "I am here and listening without judgment whenever you want to reflect, vent, or untangle what is on your mind. "
        "What felt most present for you today?"
    ),
}


@dataclass(frozen=True)
class CompanionReply:
    text: str
    source: str
    provider: str


HttpPostFn = Callable[[str, dict[str, str], dict[str, object]], Awaitable[tuple[int, dict[str, object]]]]


async def _default_post_json(
    url: str, headers: dict[str, str], body: dict[str, object]
) -> tuple[int, dict[str, object]]:
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(url, headers=headers, json=body)
        data = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
        return resp.status_code, data if isinstance(data, dict) else {}


async def generate_companion_reply(
    user_message: str,
    assessment: SafetyAssessment,
    recent_turns: list[tuple[str, str]],
    *,
    gemini_api_key: str | None = None,
    gemini_model: str = "gemini-3.5-flash-lite",
    post_json: HttpPostFn | None = None,
) -> CompanionReply:
    # Crisis responses ALWAYS bypass the generative model and surface immediate human crisis lines.
    if assessment.crisis_detected:
        log_event("warn", "crisis_safeguard_triggered", emotion=assessment.emotion)
        return CompanionReply(
            text=CRISIS_RESOURCES_MESSAGE,
            source="crisis-safeguard",
            provider="safety-protocol",
        )

    if gemini_api_key:
        contents: list[dict[str, object]] = []
        for u_txt, b_txt in recent_turns[-4:]:
            contents.append({"role": "user", "parts": [{"text": u_txt[:800]}]})
            contents.append({"role": "model", "parts": [{"text": b_txt[:800]}]})
        contents.append(
            {
                "role": "user",
                "parts": [
                    {
                        "text": (
                            f"[Detected tone: {assessment.emotion}, compound={assessment.sentiment_compound}]\n"
                            f"{user_message.strip()}"
                        )
                    }
                ],
            }
        )
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{gemini_model}:generateContent"
        headers = {"x-goog-api-key": gemini_api_key, "Content-Type": "application/json"}
        payload: dict[str, object] = {
            "systemInstruction": {"parts": [{"text": SYSTEM_INSTRUCTION}]},
            "contents": contents,
            "generationConfig": {"maxOutputTokens": 512},
        }
        sender = post_json or _default_post_json
        try:
            status_code, data = await sender(url, headers, payload)
            if status_code == 200:
                candidates = data.get("candidates")
                if isinstance(candidates, list) and candidates:
                    first = candidates[0] if isinstance(candidates[0], dict) else {}
                    content_obj = first.get("content") if isinstance(first.get("content"), dict) else {}
                    parts = content_obj.get("parts") if isinstance(content_obj.get("parts"), list) else []
                    text_out = "".join(
                        str(p.get("text", ""))
                        for p in parts
                        if isinstance(p, dict) and not p.get("thought")
                    ).strip()
                    if text_out:
                        return CompanionReply(
                            text=text_out,
                            source="ai",
                            provider=f"gemini:{gemini_model}",
                        )
            log_event("warn", "gemini_fallback_status", status=status_code, model=gemini_model)
        except Exception as exc:
            log_event("warn", "gemini_fallback_error", error=str(exc), model=gemini_model)

    return CompanionReply(
        text=_FALLBACK_TEMPLATES.get(assessment.emotion, _FALLBACK_TEMPLATES["neutral"]),
        source="deterministic-cbt",
        provider="cbt-grounding-engine",
    )
