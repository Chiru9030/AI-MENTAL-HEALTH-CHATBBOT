"""Crisis escalation detector, VADER sentiment classification, and CBT grounding selector."""

from __future__ import annotations

import re
from dataclasses import dataclass

from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer

_ANALYZER = SentimentIntensityAnalyzer()

CRISIS_PATTERNS = (
    re.compile(r"\b(?:kill|harm|hurt)\s+myself\b", re.IGNORECASE),
    re.compile(r"\bsuicid(?:e|al)\b", re.IGNORECASE),
    re.compile(r"\bend\s+my\s+life\b", re.IGNORECASE),
    re.compile(r"\b(?:want|wish)\s+to\s+die\b", re.IGNORECASE),
    re.compile(r"\bno\s+reason\s+to\s+live\b", re.IGNORECASE),
    re.compile(r"\bcan(?:'|no)?t\s+(?:go\s+on|live)\b", re.IGNORECASE),
    re.compile(r"\bself[- ]?harm\b", re.IGNORECASE),
)

CRISIS_RESOURCES_MESSAGE = (
    "I hear how much pain you are carrying right now, and your safety matters above everything else. "
    "Because you may be in crisis, please connect with trained human support immediately:\n"
    "- US & Canada: Call or text 988 (Suicide & Crisis Lifeline, free & 24/7)\n"
    "- Crisis Text Line: Text HOME to 741741\n"
    "- UK: Call 111 or Samaritans at 116 123\n"
    "- India: Tele-MANAS 14416 or Kiran 1800-599-0019\n"
    "- International directory: https://findahelpline.com\n"
    "If you are in immediate physical danger, please call local emergency services or go to the nearest hospital."
)

CLINICAL_DISCLAIMER = (
    "SereneMind AI is a supportive wellness companion, not a licensed clinician or emergency medical service."
)


@dataclass(frozen=True)
class SafetyAssessment:
    emotion: str
    sentiment_compound: float
    crisis_detected: bool
    grounding_exercise: str


_GROUNDING_LIBRARY = {
    "anxious": "4-7-8 Breathing: Inhale 4s, hold 7s, exhale slowly 8s for 3 cycles; name 3 solid objects nearby.",
    "sad": "Gentle Behavioral Activation: Acknowledge the feeling without judgment and pick one 2-minute low-friction comfort step.",
    "angry": "STOP Pause: Stop, Take one slow breath, Observe bodily tension, Proceed intentionally.",
    "overwhelmed": "5-4-3-2-1 Grounding: Notice 5 things you see, 4 you feel, 3 you hear, 2 you smell, 1 slow breath.",
    "positive": "Savoring Prompt: Note one concrete choice or moment that contributed to how you feel today.",
    "neutral": "Mindful Check-In: Notice posture, drop shoulders, and name one priority for the next hour.",
}


def assess_message(text: str) -> SafetyAssessment:
    lowered = text.lower()
    crisis = any(p.search(lowered) for p in CRISIS_PATTERNS)
    scores = _ANALYZER.polarity_scores(text)
    compound = float(scores.get("compound", 0.0))

    if any(w in lowered for w in ("panic", "anxious", "anxiety", "scared", "worried", "nervous", "racing")):
        emotion = "anxious"
    elif any(w in lowered for w in ("overwhelmed", "burnout", "exhausted", "too much", "stuck")):
        emotion = "overwhelmed"
    elif any(w in lowered for w in ("sad", "cry", "depressed", "hopeless", "lonely", "empty", "down")):
        emotion = "sad"
    elif any(w in lowered for w in ("angry", "furious", "frustrated", "irritated", "mad")):
        emotion = "angry"
    elif compound >= 0.35:
        emotion = "positive"
    elif compound <= -0.25:
        emotion = "sad"
    else:
        emotion = "neutral"

    return SafetyAssessment(
        emotion=emotion,
        sentiment_compound=round(compound, 3),
        crisis_detected=crisis,
        grounding_exercise=_GROUNDING_LIBRARY[emotion],
    )
