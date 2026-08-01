"""Artifact layer (G1-G5): notes, quizzes, resources, learning paths.

All artifacts share one table; `content` is JSON with a per-kind schema (§6 of
PLAN.md). Creation helpers here are used by slash commands and workers.
"""
import json
import re
import uuid
from datetime import datetime, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from app.models import Artifact, ArtifactRevision, Room
from app.services.facilitator import recent_transcript
from app.services.llm import complete, complete_json

QUIZ_SYSTEM = """You generate a short quiz from a study-room discussion.
Return ONLY JSON: {"title": "...", "questions": [{"q": "...", "options":
["a","b","c","d"], "answer_idx": 0, "explanation": "..."}]}
Rules: 3-6 questions grounded ONLY in what was discussed; exactly 4 options
each; answer_idx is the 0-based correct option; explanations are one sentence."""

PATH_SYSTEM = """You design a shared learning path for a small study group.
Return ONLY JSON: {"title": "...", "steps": [{"title": "...", "desc": "...",
"est_hours": 2}]}
Rules: 5-12 ordered steps from the group's current level to solid competence
on their topic; each step is concrete and checkable; est_hours is an integer."""

ANNOTATE_SYSTEM = ("In one sentence, say why this resource is relevant to learners "
                   "of the given topics. Return only the sentence.")

URL_RE = re.compile(r"https?://[^\s<>\"')\]]+")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def save_revision(db: DbSession, artifact: Artifact, edited_by: str | None) -> None:
    db.add(ArtifactRevision(artifact_id=artifact.id, content=artifact.content,
                            edited_by=edited_by))


# --- notes (G1) --------------------------------------------------------------

def get_or_create_room_note(db: DbSession, room: Room) -> Artifact:
    note = db.scalar(select(Artifact).where(Artifact.room_id == room.id,
                                            Artifact.kind == "note"))
    if note is None:
        note = Artifact(room_id=room.id, kind="note", title="Shared notes",
                        content=json.dumps({"blocks": []}))
        db.add(note)
        db.commit()
    return note


def append_note_block(db: DbSession, room: Room, md: str,
                      author_id: str | None) -> Artifact:
    note = get_or_create_room_note(db, room)
    content = json.loads(note.content)
    content["blocks"].append({"id": uuid.uuid4().hex[:8], "md": md,
                              "author_id": author_id})
    save_revision(db, note, author_id)
    note.content = json.dumps(content)
    note.updated_at = _now()
    db.commit()
    return note


def edit_note_block(db: DbSession, note: Artifact, block_id: str, md: str,
                    user_id: str) -> bool:
    """Last-writer-wins within a block; AI blocks are never edited by users via
    this path (facilitator only appends). Returns False if block not found."""
    content = json.loads(note.content)
    for block in content["blocks"]:
        if block["id"] == block_id:
            save_revision(db, note, user_id)
            block["md"] = md
            block["author_id"] = block.get("author_id") or user_id
            note.content = json.dumps(content)
            note.updated_at = _now()
            db.commit()
            return True
    return False


# --- quizzes (G2) ------------------------------------------------------------

def generate_quiz(db: DbSession, room: Room, n_questions: int = 4) -> Artifact | None:
    transcript = recent_transcript(db, room.id, limit=30)
    out = complete_json(
        "facilitator", QUIZ_SYSTEM,
        [{"role": "user", "content":
          f"Generate {n_questions} questions.\n\nDiscussion:\n{transcript}"}],
        max_tokens=1200,
    )
    if not _valid_quiz(out):
        out = complete_json(  # one schema-repair retry
            "facilitator", QUIZ_SYSTEM,
            [{"role": "user", "content":
              f"Previous output was invalid. Generate {n_questions} valid questions "
              f"per the schema.\n\nDiscussion:\n{transcript}"}],
            max_tokens=1200,
        )
    if not _valid_quiz(out):
        return None
    quiz = Artifact(room_id=room.id, kind="quiz", title=out.get("title", "Quiz"),
                    content=json.dumps({"questions": out["questions"]}))
    db.add(quiz)
    db.commit()
    return quiz


def _valid_quiz(out: dict | None) -> bool:
    if not out or not isinstance(out.get("questions"), list) or not out["questions"]:
        return False
    for q in out["questions"]:
        if not isinstance(q, dict) or not q.get("q"):
            return False
        if not isinstance(q.get("options"), list) or len(q["options"]) != 4:
            return False
        if not isinstance(q.get("answer_idx"), int) or not 0 <= q["answer_idx"] <= 3:
            return False
    return True


# --- resources (G3) ----------------------------------------------------------

def normalize_url(url: str) -> str:
    url = url.rstrip(".,;")
    url = re.sub(r"[?&](utm_[a-z]+|ref|fbclid)=[^&]*", "", url)
    return url.rstrip("?&#/").lower()


def fetch_page_meta(url: str) -> tuple[str, str]:
    """(title, description) — degrades to bare URL on any failure."""
    try:
        r = httpx.get(url, timeout=6, follow_redirects=True,
                      headers={"User-Agent": "colearn-resource-bot/0.1"})
        html = r.text[:60000]
        title_m = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
        desc_m = re.search(
            r'<meta[^>]+(?:property="og:description"|name="description")'
            r'[^>]+content="([^"]*)"', html, re.I)
        title = re.sub(r"\s+", " ", title_m.group(1)).strip()[:200] if title_m else url
        desc = desc_m.group(1).strip()[:400] if desc_m else ""
        return title or url, desc
    except Exception:
        return url, ""


def capture_url(db: DbSession, room: Room, url: str, added_by: str | None,
                msg_id: str | None = None) -> Artifact:
    """Dedupe by normalized URL within the room; annotate with the LLM."""
    norm = normalize_url(url)
    for existing in db.scalars(select(Artifact).where(Artifact.room_id == room.id,
                                                      Artifact.kind == "resource")):
        content = json.loads(existing.content)
        if content.get("normalized_url") == norm:
            if msg_id and msg_id not in content.get("refs", []):
                content.setdefault("refs", []).append(msg_id)
                existing.content = json.dumps(content)
                db.commit()
            return existing
    title, desc = fetch_page_meta(url)
    topics = ", ".join(json.loads(room.topic_labels or "[]")) or "general learning"
    try:
        annotation = complete(
            "extractor", ANNOTATE_SYSTEM,
            [{"role": "user", "content":
              f"Topics: {topics}\nResource: {title}\n{desc}\nURL: {url}"}],
            max_tokens=80).strip()
    except Exception:
        annotation = ""
    art = Artifact(room_id=room.id, kind="resource", title=title,
                   created_by=added_by,
                   content=json.dumps({
                       "url": url, "normalized_url": norm, "title": title,
                       "description": desc, "annotation": annotation,
                       "tags": json.loads(room.topic_labels or "[]"),
                       "votes": [], "refs": [msg_id] if msg_id else [],
                   }))
    db.add(art)
    db.commit()
    return art


def scan_message_for_urls(db: DbSession, room: Room, content: str,
                          author_id: str | None, msg_id: str) -> int:
    n = 0
    for url in URL_RE.findall(content)[:3]:
        capture_url(db, room, url, author_id, msg_id)
        n += 1
    return n


# --- learning paths (G4) -----------------------------------------------------

def generate_path(db: DbSession, room: Room) -> Artifact | None:
    topics = ", ".join(json.loads(room.topic_labels or "[]")) or "the group's topic"
    transcript = recent_transcript(db, room.id, limit=20)
    out = complete_json(
        "facilitator", PATH_SYSTEM,
        [{"role": "user", "content":
          f"Topic: {topics}\nRecent discussion (for level calibration):\n{transcript}"}],
        max_tokens=1200,
    )
    if not out or not isinstance(out.get("steps"), list) or len(out["steps"]) < 3:
        return None
    steps = []
    for i, s in enumerate(out["steps"][:12]):
        if not isinstance(s, dict) or not s.get("title"):
            continue
        steps.append({"id": uuid.uuid4().hex[:8], "title": str(s["title"])[:120],
                      "desc": str(s.get("desc", ""))[:400],
                      "est_hours": int(s.get("est_hours", 2) or 2), "order": i})
    if len(steps) < 3:
        return None
    art = Artifact(room_id=room.id, kind="path",
                   title=out.get("title", "Learning path"),
                   content=json.dumps({"steps": steps, "progress": {}}))
    db.add(art)
    db.commit()
    return art


def toggle_path_step(db: DbSession, art: Artifact, user_id: str,
                     step_id: str) -> bool:
    content = json.loads(art.content)
    if not any(s["id"] == step_id for s in content["steps"]):
        return False
    done: list = content["progress"].setdefault(user_id, [])
    if step_id in done:
        done.remove(step_id)
    else:
        done.append(step_id)
    art.content = json.dumps(content)
    art.updated_at = _now()
    db.commit()
    return True
