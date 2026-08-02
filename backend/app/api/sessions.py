"""Tutor session endpoints (B1/B2/B6): CRUD, SSE chat, transparency."""
import json

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session as DbSession

from app.api.deps import get_current_user, get_db
from app.core.db import get_sessionmaker
from app.core.ratelimit import limiter
from app.models import LearningSession, Message, TopicSnapshot, User
from app.services import tutor
from app.services.profiles import build_user_profile

router = APIRouter(tags=["sessions"])


class SessionIn(BaseModel):
    title: str | None = None
    incognito: bool | None = None  # None -> user's incognito_default setting (A3)


class SessionPatch(BaseModel):
    title: str | None = None
    incognito: bool | None = None


class MessageIn(BaseModel):
    content: str = Field(min_length=1, max_length=8000)


def _own_session(db: DbSession, user: User, session_id: str) -> LearningSession:
    sess = db.get(LearningSession, session_id)
    if sess is None or sess.user_id != user.id:
        raise HTTPException(404, "Session not found.")
    return sess


def _session_out(db: DbSession, sess: LearningSession) -> dict:
    labels: list[str] = []
    for snap in db.scalars(
        select(TopicSnapshot).where(TopicSnapshot.session_id == sess.id)
        .order_by(TopicSnapshot.created_at.desc()).limit(3)
    ):
        for t in json.loads(snap.topics):
            if t["label"] not in labels:
                labels.append(t["label"])
    return {
        "id": sess.id, "title": sess.title, "incognito": sess.incognito,
        "topic_labels": labels[:3],
        "last_activity_at": sess.last_activity_at, "created_at": sess.created_at,
    }


@router.post("/sessions", status_code=201)
def create_session(body: SessionIn, db: DbSession = Depends(get_db),
                   user: User = Depends(get_current_user)) -> dict:
    limiter.check(f"sessions:{user.id}", 20, 86400)
    incognito = body.incognito
    if incognito is None:
        incognito = bool(json.loads(user.settings or "{}").get("incognito_default"))
    sess = LearningSession(user_id=user.id, title=body.title,
                           title_locked=bool(body.title), incognito=incognito)
    db.add(sess)
    db.commit()
    from app.services.events import log
    log(db, user.id, "session_started", incognito=incognito)
    return _session_out(db, sess)


@router.get("/sessions")
def list_sessions(db: DbSession = Depends(get_db),
                  user: User = Depends(get_current_user)) -> list[dict]:
    sessions = db.scalars(
        select(LearningSession).where(LearningSession.user_id == user.id)
        .order_by(LearningSession.last_activity_at.desc().nulls_last(),
                  LearningSession.created_at.desc())
    ).all()
    return [_session_out(db, s) for s in sessions]


@router.get("/sessions/{session_id}")
def get_session(session_id: str, db: DbSession = Depends(get_db),
                user: User = Depends(get_current_user)) -> dict:
    return _session_out(db, _own_session(db, user, session_id))


@router.patch("/sessions/{session_id}")
def patch_session(session_id: str, body: SessionPatch,
                  db: DbSession = Depends(get_db),
                  user: User = Depends(get_current_user)) -> dict:
    sess = _own_session(db, user, session_id)
    if body.title is not None:
        sess.title = body.title[:80]
        sess.title_locked = True
    if body.incognito is not None and body.incognito != sess.incognito:
        sess.incognito = body.incognito
        if body.incognito:
            # Retroactive (B1): derived snapshots are deleted so the toggle is trustworthy.
            db.execute(delete(TopicSnapshot).where(TopicSnapshot.session_id == sess.id))
            sess.session_vector = None
            db.commit()
            build_user_profile(db, user.id)
    db.commit()
    return _session_out(db, sess)


@router.delete("/sessions/{session_id}", status_code=204)
def delete_session(session_id: str, db: DbSession = Depends(get_db),
                   user: User = Depends(get_current_user)) -> None:
    sess = _own_session(db, user, session_id)
    db.execute(delete(TopicSnapshot).where(TopicSnapshot.session_id == sess.id))
    db.execute(delete(Message).where(Message.session_id == sess.id))
    db.delete(sess)
    db.commit()
    build_user_profile(db, user.id)


@router.get("/sessions/{session_id}/messages")
def list_messages(session_id: str, before: str | None = None, limit: int = 50,
                  db: DbSession = Depends(get_db),
                  user: User = Depends(get_current_user)) -> list[dict]:
    _own_session(db, user, session_id)
    q = select(Message).where(Message.session_id == session_id)
    if before:
        q = q.where(Message.created_at < before)
    msgs = db.scalars(q.order_by(Message.created_at.desc()).limit(min(limit, 100))).all()
    return [
        {"id": m.id, "role": m.role, "content": m.content,
         "interrupted": m.interrupted, "created_at": m.created_at}
        for m in msgs[::-1]
    ]


def _persist_assistant(db: DbSession, sess: LearningSession, content: str,
                       interrupted: bool) -> None:
    if content or interrupted:
        db.add(Message(session_id=sess.id, role="assistant",
                       content=content, interrupted=interrupted))
        tutor.touch(db, sess)


def _persist_partial(session_id: str, user_id: str, *texts: str) -> None:
    """Client disconnected mid-stream: the request-scoped session may already be
    torn down, so persist the partial reply on a fresh one."""
    from app.services.usage import add_usage
    fresh = get_sessionmaker()()
    try:
        content = texts[-1] if texts else ""
        if content:
            fresh.add(Message(session_id=session_id, role="assistant",
                              content=content, interrupted=True))
        sess = fresh.get(LearningSession, session_id)
        if sess:
            from datetime import datetime, timezone
            sess.last_activity_at = datetime.now(timezone.utc).isoformat()
        fresh.commit()
        add_usage(fresh, user_id, *texts)
    except Exception:
        fresh.rollback()
    finally:
        fresh.close()


def _post_reply_work(session_id: str, user_id: str) -> None:
    """Background after a reply: title, summary, snapshot, profile refresh."""
    db = get_sessionmaker()()
    try:
        sess = db.get(LearningSession, session_id)
        if sess is None:
            return
        n = db.scalar(select(func.count()).select_from(Message)
                      .where(Message.session_id == session_id)) or 0
        tutor.maybe_title(db, sess, n)
        tutor.maybe_summarize(db, sess, n)
        if tutor.snapshot_due(db, sess):
            if tutor.snapshot_new_window(db, sess):
                build_user_profile(db, user_id)
    finally:
        db.close()


@router.post("/sessions/{session_id}/messages")
def send_message(session_id: str, body: MessageIn, request: Request,
                 background: BackgroundTasks,
                 db: DbSession = Depends(get_db),
                 user: User = Depends(get_current_user)) -> StreamingResponse:
    limiter.check(f"chat:{user.id}", 30, 60)
    sess = _own_session(db, user, session_id)
    db.add(Message(session_id=sess.id, role="user", content=body.content))
    tutor.touch(db, sess)

    from app.services.usage import BUDGET_NOTICE, add_usage, over_budget
    if over_budget(db, user.id):
        # B3: friendly budget notice instead of a hard error
        def budget_stream():
            db.add(Message(session_id=sess.id, role="assistant",
                           content=BUDGET_NOTICE))
            db.commit()
            yield f"event: delta\ndata: {json.dumps({'text': BUDGET_NOTICE})}\n\n"
            yield f"event: done\ndata: {json.dumps({'interrupted': False, 'budget': True})}\n\n"
        return StreamingResponse(budget_stream(), media_type="text/event-stream")

    def event_stream():
        parts: list[str] = []
        interrupted = False
        error_event = None
        try:
            for delta in tutor.stream_reply(db, sess):
                parts.append(delta)
                yield f"event: delta\ndata: {json.dumps({'text': delta})}\n\n"
        except GeneratorExit:
            # Client disconnected: persist on a fresh session, never yield again.
            _persist_partial(sess.id, user.id, body.content, "".join(parts))
            raise
        except Exception as e:  # provider failure mid-stream
            interrupted = True
            error_event = f"event: error\ndata: {json.dumps({'detail': str(e)[:200]})}\n\n"
        reply = "".join(parts)
        _persist_assistant(db, sess, reply, interrupted=interrupted)
        add_usage(db, user.id, body.content, reply)
        if error_event:
            yield error_event
        yield f"event: done\ndata: {json.dumps({'interrupted': interrupted})}\n\n"

    background.add_task(_post_reply_work, sess.id, user.id)
    return StreamingResponse(event_stream(), media_type="text/event-stream")


@router.get("/meta")
def meta(user: User = Depends(get_current_user)) -> dict:
    """Which model/provider the assistant is running on (for the UI badge)."""
    from app.core.config import get_settings
    s = get_settings()
    model = (s.claude_tutor_model if s.llm_provider == "claude"
             else s.ollama_tutor_model)
    return {"llm_provider": s.llm_provider, "chat_model": model,
            "embed_model": s.embed_model,
            "local": s.llm_provider == "ollama"}


@router.post("/sessions/{session_id}/regenerate")
def regenerate(session_id: str, request: Request, background: BackgroundTasks,
               db: DbSession = Depends(get_db),
               user: User = Depends(get_current_user)) -> StreamingResponse:
    """Delete the trailing assistant reply and stream a fresh one."""
    limiter.check(f"chat:{user.id}", 30, 60)
    sess = _own_session(db, user, session_id)
    last = db.scalar(select(Message).where(Message.session_id == sess.id)
                     .order_by(Message.created_at.desc()).limit(1))
    if last is None or last.role != "assistant":
        raise HTTPException(409, "Nothing to regenerate.")
    db.delete(last)
    db.commit()

    from app.services.usage import BUDGET_NOTICE, add_usage, over_budget
    if over_budget(db, user.id):
        def budget_stream():
            db.add(Message(session_id=sess.id, role="assistant",
                           content=BUDGET_NOTICE))
            db.commit()
            yield f"event: delta\ndata: {json.dumps({'text': BUDGET_NOTICE})}\n\n"
            yield f"event: done\ndata: {json.dumps({'interrupted': False})}\n\n"
        return StreamingResponse(budget_stream(), media_type="text/event-stream")

    def event_stream():
        parts: list[str] = []
        interrupted = False
        error_event = None
        try:
            for delta in tutor.stream_reply(db, sess):
                parts.append(delta)
                yield f"event: delta\ndata: {json.dumps({'text': delta})}\n\n"
        except GeneratorExit:
            _persist_partial(sess.id, user.id, "".join(parts))
            raise
        except Exception as e:
            interrupted = True
            error_event = f"event: error\ndata: {json.dumps({'detail': str(e)[:200]})}\n\n"
        reply = "".join(parts)
        _persist_assistant(db, sess, reply, interrupted=interrupted)
        add_usage(db, user.id, reply)
        if error_event:
            yield error_event
        yield f"event: done\ndata: {json.dumps({'interrupted': interrupted})}\n\n"

    background.add_task(_post_reply_work, sess.id, user.id)
    return StreamingResponse(event_stream(), media_type="text/event-stream")


@router.get("/me/learning")
def my_learning(db: DbSession = Depends(get_db),
                user: User = Depends(get_current_user)) -> dict:
    """Transparency page (B6): what CoLearn derived, with sources."""
    from app.models import UserProfile
    profile = db.get(UserProfile, user.id)
    labels = json.loads(profile.topic_labels) if profile else []
    sources: dict[str, list[str]] = {}
    for snap in db.scalars(select(TopicSnapshot).where(TopicSnapshot.user_id == user.id)):
        for t in json.loads(snap.topics):
            sources.setdefault(t["label"], [])
            if snap.session_id not in sources[t["label"]]:
                sources[t["label"]].append(snap.session_id)
    for entry in labels:
        entry["sessions"] = sources.get(entry["label"], [])
    return {"topics": labels}


@router.delete("/me/topics/{label:path}", status_code=204)
def forget_topic(label: str, db: DbSession = Depends(get_db),
                 user: User = Depends(get_current_user)) -> None:
    """Forget (B6): remove snapshots contributing this label, rebuild profile."""
    snaps = db.scalars(
        select(TopicSnapshot).where(TopicSnapshot.user_id == user.id)
    ).all()
    touched_sessions = set()
    for snap in snaps:
        if any(t["label"] == label for t in json.loads(snap.topics)):
            touched_sessions.add(snap.session_id)
            db.delete(snap)
    db.commit()
    from app.services.embeddings import to_blob
    from app.services.vectors import session_vector
    for sid in touched_sessions:
        sess = db.get(LearningSession, sid)
        remaining = db.scalars(
            select(TopicSnapshot).where(TopicSnapshot.session_id == sid)
        ).all()
        sv = session_vector([(s.created_at, s.embedding) for s in remaining])
        sess.session_vector = to_blob(sv) if sv is not None else None
    db.commit()
    build_user_profile(db, user.id)
