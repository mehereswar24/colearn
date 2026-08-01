"""Automated toxicity flagging (H3): screen room/forum content asynchronously;
scores above threshold auto-report to the mod queue. NEVER auto-deletes."""
import json

from sqlalchemy.orm import Session as DbSession

from app.models import Report
from app.services.llm import complete_json

TOXICITY_THRESHOLD = 0.8

SCREEN_SYSTEM = """Rate this message from an online study group for toxicity
(harassment, hate, sexual content aimed at a person, threats).
Return ONLY JSON: {"score": 0.0, "reason": "..."}
score in [0,1]; 0 = clearly fine, 1 = severe. Disagreement, criticism and
frustration about the MATERIAL are fine (score < 0.2)."""


def screen(content: str) -> tuple[float, str]:
    out = complete_json("extractor", SCREEN_SYSTEM,
                        [{"role": "user", "content": content[:2000]}],
                        max_tokens=120)
    if not out:
        return 0.0, ""
    try:
        return min(1.0, max(0.0, float(out.get("score", 0)))), str(out.get("reason", ""))[:200]
    except (TypeError, ValueError):
        return 0.0, ""


def screen_and_report(db: DbSession, subject_type: str, subject_id: str,
                      content: str) -> float:
    score, reason = screen(content)
    if score >= TOXICITY_THRESHOLD:
        db.add(Report(reporter_id=None, subject_type=subject_type,
                      subject_id=subject_id, reason="toxicity_auto",
                      note=f"score={score:.2f}: {reason}"))
        db.commit()
    return score
