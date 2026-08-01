"""Artifacts + slash commands API (G1-G5, E3 commands)."""
import asyncio
import json
import time
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from app.api.deps import get_current_user, get_db
from app.core.ratelimit import limiter
from app.core.ws import hub
from app.models import (
    Artifact,
    ArtifactRevision,
    QuizAttempt,
    ReviewItem,
    Room,
    RoomMember,
    RoomMessage,
    User,
)
from app.services import artifacts as svc
from app.services import facilitator
from app.services.llm import complete

router = APIRouter(tags=["artifacts"])

# Soft block locks for notes: {artifact_id: {block_id: (user_id, monotonic_ts)}}
NOTE_LOCK_TTL = 60.0
_note_locks: dict[str, dict[str, tuple[str, float]]] = {}


def _member_room(db: DbSession, user: User, room_id: str) -> Room:
    if db.get(RoomMember, (room_id, user.id)) is None:
        raise HTTPException(404, "Room not found.")
    return db.get(Room, room_id)


def _artifact_room(db: DbSession, user: User, artifact_id: str) -> tuple[Artifact, Room]:
    art = db.get(Artifact, artifact_id)
    if art is None or art.room_id is None:
        raise HTTPException(404, "Artifact not found.")
    return art, _member_room(db, user, art.room_id)


def _art_out(art: Artifact) -> dict:
    return {
        "id": art.id, "room_id": art.room_id, "kind": art.kind,
        "title": art.title, "content": json.loads(art.content),
        "created_by": art.created_by, "is_ai": art.created_by is None,
        "created_at": art.created_at, "updated_at": art.updated_at,
    }


async def _ai_room_message(db: DbSession, room: Room, text: str,
                           kind: str = "text") -> None:
    msg = RoomMessage(room_id=room.id, author_id=None, content=text, kind=kind)
    db.add(msg)
    db.commit()
    await hub.broadcast_room(room.id, {"t": "msg", "message": {
        "id": msg.id, "room_id": room.id, "author_id": None,
        "author_handle": None, "is_ai": True, "kind": kind,
        "content": text, "created_at": msg.created_at,
    }})


@router.get("/rooms/{room_id}/artifacts")
def list_artifacts(room_id: str, db: DbSession = Depends(get_db),
                   user: User = Depends(get_current_user)) -> list[dict]:
    _member_room(db, user, room_id)
    arts = db.scalars(select(Artifact).where(Artifact.room_id == room_id)
                      .order_by(Artifact.created_at)).all()
    out = []
    for a in arts:
        item = _art_out(a)
        if a.kind == "quiz":
            # never leak answers in the listing
            item["content"] = {"n_questions": len(item["content"]["questions"])}
        out.append(item)
    return out


@router.get("/rooms/{room_id}/note")
def room_note(room_id: str, db: DbSession = Depends(get_db),
              user: User = Depends(get_current_user)) -> dict:
    """Get-or-create the room's shared note (G1)."""
    room = _member_room(db, user, room_id)
    return _art_out(svc.get_or_create_room_note(db, room))


@router.get("/artifacts/{artifact_id}")
def get_artifact(artifact_id: str, db: DbSession = Depends(get_db),
                 user: User = Depends(get_current_user)) -> dict:
    art, _ = _artifact_room(db, user, artifact_id)
    out = _art_out(art)
    if art.kind == "quiz":
        attempt = db.get(QuizAttempt, (art.id, user.id))
        qs = out["content"]["questions"]
        if attempt is None:
            out["content"] = {"questions": [
                {"q": q["q"], "options": q["options"]} for q in qs]}
            out["attempted"] = False
        else:
            out["attempted"] = True
            out["my_answers"] = json.loads(attempt.answers)
            out["my_score"] = attempt.score
    return out


class NotePatch(BaseModel):
    block_id: str | None = None
    md: str | None = None
    add_block: str | None = None
    toggle_step: str | None = None


@router.patch("/artifacts/{artifact_id}")
def patch_artifact(artifact_id: str, body: NotePatch,
                   db: DbSession = Depends(get_db),
                   user: User = Depends(get_current_user)) -> dict:
    art, room = _artifact_room(db, user, artifact_id)
    if art.kind == "note":
        if body.add_block is not None:
            svc.append_note_block(db, room, body.add_block[:8000], user.id)
        elif body.block_id and body.md is not None:
            locks = _note_locks.get(art.id, {})
            holder = locks.get(body.block_id)
            if holder and holder[0] != user.id and time.monotonic() - holder[1] < NOTE_LOCK_TTL:
                raise HTTPException(409, "Block is being edited by someone else.")
            if not svc.edit_note_block(db, art, body.block_id, body.md[:8000], user.id):
                raise HTTPException(404, "Block not found.")
        else:
            raise HTTPException(422, "Provide add_block or block_id+md.")
    elif art.kind == "path" and body.toggle_step:
        if not svc.toggle_path_step(db, art, user.id, body.toggle_step):
            raise HTTPException(404, "Step not found.")
    else:
        raise HTTPException(422, "Unsupported edit for this artifact kind.")
    db.refresh(art)
    return _art_out(art)


def note_lock(artifact_id: str, block_id: str, user_id: str) -> bool:
    locks = _note_locks.setdefault(artifact_id, {})
    holder = locks.get(block_id)
    if holder and holder[0] != user_id and time.monotonic() - holder[1] < NOTE_LOCK_TTL:
        return False
    locks[block_id] = (user_id, time.monotonic())
    return True


def note_unlock(artifact_id: str, block_id: str, user_id: str) -> None:
    locks = _note_locks.get(artifact_id, {})
    if locks.get(block_id, ("", 0))[0] == user_id:
        del locks[block_id]


@router.get("/artifacts/{artifact_id}/revisions")
def revisions(artifact_id: str, db: DbSession = Depends(get_db),
              user: User = Depends(get_current_user)) -> list[dict]:
    art, _ = _artifact_room(db, user, artifact_id)
    revs = db.scalars(select(ArtifactRevision)
                      .where(ArtifactRevision.artifact_id == art.id)
                      .order_by(ArtifactRevision.created_at.desc()).limit(50)).all()
    return [{"id": r.id, "edited_by": r.edited_by, "created_at": r.created_at}
            for r in revs]


@router.post("/artifacts/{artifact_id}/revert/{revision_id}")
def revert(artifact_id: str, revision_id: str, db: DbSession = Depends(get_db),
           user: User = Depends(get_current_user)) -> dict:
    art, _ = _artifact_room(db, user, artifact_id)
    rev = db.get(ArtifactRevision, revision_id)
    if rev is None or rev.artifact_id != art.id:
        raise HTTPException(404, "Revision not found.")
    svc.save_revision(db, art, user.id)
    art.content = rev.content
    db.commit()
    return _art_out(art)


class AttemptIn(BaseModel):
    answers: list[int]


@router.post("/artifacts/{artifact_id}/attempt")
def attempt_quiz(artifact_id: str, body: AttemptIn,
                 db: DbSession = Depends(get_db),
                 user: User = Depends(get_current_user)) -> dict:
    art, _ = _artifact_room(db, user, artifact_id)
    if art.kind != "quiz":
        raise HTTPException(422, "Not a quiz.")
    if db.get(QuizAttempt, (art.id, user.id)):
        raise HTTPException(409, "Already attempted.")
    questions = json.loads(art.content)["questions"]
    if len(body.answers) != len(questions):
        raise HTTPException(422, f"Expected {len(questions)} answers.")
    correct = sum(1 for a, q in zip(body.answers, questions)
                  if a == q["answer_idx"])
    score = correct / len(questions)
    db.add(QuizAttempt(artifact_id=art.id, user_id=user.id,
                       answers=json.dumps(body.answers), score=score))
    # wrong answers feed the spaced-repetition queue (G2 ext)
    due = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    for a, q in zip(body.answers, questions):
        if a != q["answer_idx"]:
            db.add(ReviewItem(user_id=user.id, artifact_id=art.id,
                              question=json.dumps(q), due_at=due))
    db.commit()
    return {"score": score, "correct": correct, "total": len(questions),
            "results": [{"answer_idx": q["answer_idx"],
                         "explanation": q.get("explanation", "")}
                        for q in questions]}


@router.get("/artifacts/{artifact_id}/aggregate")
def quiz_aggregate(artifact_id: str, db: DbSession = Depends(get_db),
                   user: User = Depends(get_current_user)) -> dict:
    """Aggregate visible only after you attempted, or 24h after creation (G2)."""
    art, _ = _artifact_room(db, user, artifact_id)
    if art.kind != "quiz":
        raise HTTPException(422, "Not a quiz.")
    mine = db.get(QuizAttempt, (art.id, user.id))
    age_h = (datetime.now(timezone.utc)
             - datetime.fromisoformat(art.created_at)).total_seconds() / 3600
    if mine is None and age_h < 24:
        raise HTTPException(403, "Attempt the quiz first.")
    attempts = db.scalars(select(QuizAttempt)
                          .where(QuizAttempt.artifact_id == art.id)).all()
    questions = json.loads(art.content)["questions"]
    per_q = []
    for i, q in enumerate(questions):
        wrong = sum(1 for a in attempts
                    if json.loads(a.answers)[i] != q["answer_idx"])
        per_q.append({"q": q["q"], "wrong": wrong, "total": len(attempts)})
    return {"attempts": len(attempts),
            "avg_score": (sum(a.score for a in attempts) / len(attempts))
            if attempts else 0.0,
            "per_question": per_q}


class ResourceIn(BaseModel):
    url: str


@router.post("/rooms/{room_id}/resources", status_code=201)
def add_resource(room_id: str, body: ResourceIn, db: DbSession = Depends(get_db),
                 user: User = Depends(get_current_user)) -> dict:
    room = _member_room(db, user, room_id)
    if not svc.URL_RE.match(body.url.strip()):
        raise HTTPException(422, "Not a valid http(s) URL.")
    return _art_out(svc.capture_url(db, room, body.url.strip(), user.id))


@router.post("/artifacts/{artifact_id}/vote")
def vote_resource(artifact_id: str, db: DbSession = Depends(get_db),
                  user: User = Depends(get_current_user)) -> dict:
    art, _ = _artifact_room(db, user, artifact_id)
    if art.kind != "resource":
        raise HTTPException(422, "Not a resource.")
    content = json.loads(art.content)
    votes: list = content.setdefault("votes", [])
    if user.id in votes:
        votes.remove(user.id)
    else:
        votes.append(user.id)
    art.content = json.dumps(content)
    db.commit()
    return _art_out(art)


class ShareIn(BaseModel):
    content: str


@router.post("/rooms/{room_id}/share", status_code=201)
async def share_excerpt(room_id: str, body: ShareIn,
                        db: DbSession = Depends(get_db),
                        user: User = Depends(get_current_user)) -> dict:
    """G5: the ONLY path tutor-chat content reaches other users — explicit,
    user-initiated, trimmed to 600 chars."""
    room = _member_room(db, user, room_id)
    excerpt = body.content.strip()[:600]
    if not excerpt:
        raise HTTPException(422, "Nothing to share.")
    msg = RoomMessage(room_id=room.id, author_id=user.id,
                      kind="shared_excerpt",
                      content=f"Shared from my tutor session:\n\n{excerpt}")
    db.add(msg)
    db.commit()
    await hub.broadcast_room(room.id, {"t": "msg", "message": {
        "id": msg.id, "room_id": room.id, "author_id": user.id,
        "author_handle": user.handle, "is_ai": False, "kind": "shared_excerpt",
        "content": msg.content, "created_at": msg.created_at,
    }})
    return {"status": "shared", "message_id": msg.id}


class CommandIn(BaseModel):
    command: str
    args: str = ""


EXPLAIN_SYSTEM = """You are the CoLearn facilitator. Explain the requested
concept clearly for the requested level (default: the room's level). Be
concrete, use one example, max 200 words."""

RESOURCES_SYSTEM = """You are the CoLearn facilitator. Given the room's topics
and its current resource list, suggest exactly 3 further high-quality learning
resources (well-known docs, books, courses, papers). For each: name — one
sentence why. Do not invent URLs; name the resource instead."""


@router.post("/rooms/{room_id}/commands")
async def run_command(room_id: str, body: CommandIn,
                      db: DbSession = Depends(get_db),
                      user: User = Depends(get_current_user)) -> dict:
    room = _member_room(db, user, room_id)
    if room.archived_at:
        raise HTTPException(409, "Room is archived.")
    limiter.check(f"cmd:{room_id}", 5, 600)
    cmd = body.command.lstrip("/").lower()

    if cmd == "summarize":
        summary = await asyncio.to_thread(
            complete, "extractor",
            "Summarize this study-room discussion in max 150 words of markdown "
            "bullet points. Return only the summary.",
            [{"role": "user", "content": facilitator.recent_transcript(db, room.id, 40)}],
            False, 300)
        svc.append_note_block(db, room, f"**Summary ({user.handle} asked):**\n\n{summary}",
                              None)
        await _ai_room_message(db, room, f"Summary added to the shared notes:\n\n{summary}")
        return {"status": "ok", "kind": "note"}

    if cmd == "quiz":
        try:
            n = max(3, min(6, int(body.args or "4")))
        except ValueError:
            n = 4
        quiz = await asyncio.to_thread(svc.generate_quiz, db, room, n)
        if quiz is None:
            raise HTTPException(502, "Quiz generation failed — try again.")
        await _ai_room_message(
            db, room,
            f"I made a {len(json.loads(quiz.content)['questions'])}-question quiz "
            f"from our discussion — check the Quizzes tab. Scores stay private; "
            f"we'll see the aggregate once at least two of you try it.")
        return {"status": "ok", "kind": "quiz", "artifact_id": quiz.id}

    if cmd == "explain":
        if not body.args.strip():
            raise HTTPException(422, "Usage: /explain <concept> [level]")
        text = await asyncio.to_thread(
            complete, "facilitator", EXPLAIN_SYSTEM,
            [{"role": "user", "content":
              f"Room topics: {room.topic_labels}\nRequest: {body.args.strip()}"}],
            False, 400)
        await _ai_room_message(db, room, text)
        return {"status": "ok", "kind": "message"}

    if cmd == "resources":
        existing = db.scalars(select(Artifact).where(
            Artifact.room_id == room.id, Artifact.kind == "resource")).all()
        listing = "\n".join(f"- {a.title}" for a in existing) or "(none yet)"
        text = await asyncio.to_thread(
            complete, "facilitator", RESOURCES_SYSTEM,
            [{"role": "user", "content":
              f"Topics: {room.topic_labels}\nCurrent resources:\n{listing}"}],
            False, 400)
        await _ai_room_message(db, room, text)
        return {"status": "ok", "kind": "message"}

    if cmd == "path":
        path = await asyncio.to_thread(svc.generate_path, db, room)
        if path is None:
            raise HTTPException(502, "Path generation failed — try again.")
        await _ai_room_message(
            db, room,
            f"I drafted a learning path (\"{path.title}\") — see the Path tab. "
            f"Check off steps as you go; everyone's progress is visible.")
        return {"status": "ok", "kind": "path", "artifact_id": path.id}

    raise HTTPException(422, f"Unknown command: /{cmd}")
