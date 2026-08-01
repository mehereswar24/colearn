"""Topic extraction (B5 / prompt P-2) with label canonicalization."""
import re

from app.services.llm import complete_json

ALLOWED_DOMAINS = {"ml", "webdev", "math", "lang", "science", "business", "arts", "other"}

EXTRACTOR_SYSTEM = """You label what a student is learning from a tutoring chat excerpt.

Return ONLY JSON with this exact shape:
{"topics": [{"label": "domain: subtopic", "confidence": 0.0}],
 "difficulty": "intro" | "intermediate" | "advanced",
 "language": "en"}

Rules:
- 2 to 5 topics, most specific first. confidence in [0,1].
- label format is "domain: subtopic", lowercase. domain MUST be one of:
  ml, webdev, math, lang, science, business, arts, other.
- subtopic is 1-4 words naming the concrete thing being learned
  (e.g. "ml: transformer attention", "webdev: fastapi auth", "math: eigenvalues").
- difficulty reflects the student's apparent level in this excerpt.
- If the excerpt is small talk / not about learning anything, return {"topics": [],
  "difficulty": "intro", "language": "en"}.
"""

_LABEL_RE = re.compile(r"^[a-z]+:\s*.+$")


def canonicalize_label(label: str) -> str | None:
    label = label.strip().lower()
    label = re.sub(r"\s+", " ", label)
    if ":" not in label:
        label = f"other: {label}"
    domain, _, sub = label.partition(":")
    domain, sub = domain.strip(), sub.strip()
    if not sub:
        return None
    if domain not in ALLOWED_DOMAINS:
        domain = "other"
    sub = " ".join(sub.split()[:4])
    return f"{domain}: {sub}"


def extract_topics(window_text: str) -> dict | None:
    """Return {"topics": [{label, confidence}], "difficulty", "language"} or None."""
    out = complete_json(
        "extractor",
        EXTRACTOR_SYSTEM,
        [{"role": "user", "content": f"Chat excerpt:\n\n{window_text}"}],
        max_tokens=400,
    )
    if not out or not isinstance(out.get("topics"), list):
        return None
    topics = []
    for t in out["topics"][:5]:
        if not isinstance(t, dict) or "label" not in t:
            continue
        label = canonicalize_label(str(t["label"]))
        if not label:
            continue
        try:
            conf = min(1.0, max(0.0, float(t.get("confidence", 0.5))))
        except (TypeError, ValueError):
            conf = 0.5
        topics.append({"label": label, "confidence": conf})
    difficulty = out.get("difficulty")
    if difficulty not in ("intro", "intermediate", "advanced"):
        difficulty = "intro"
    return {"topics": topics, "difficulty": difficulty,
            "language": str(out.get("language", "en"))[:8]}
