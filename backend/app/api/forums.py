"""Forums API (F2/F4): join/leave, threads, posts, reactions, subscriptions."""
import json
from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DbSession

from app.api.deps import get_current_user, get_db, require_not_muted
from app.core.ratelimit import limiter
from app.models import Forum, ForumMember, Notification, Post, Thread, User
from app.services.forums import suggested_forums

router = APIRouter(tags=["forums"])

ALLOWED_REACTIONS = {"👍", "🎯", "🤯"}


def _forum_out(db: DbSession, forum: Forum, user_id: str) -> dict:
    member = db.get(ForumMember, (forum.id, user_id))
    n_threads = db.scalar(select(func.count()).select_from(Thread)
                          .where(Thread.forum_id == forum.id)) or 0
    n_members = db.scalar(select(func.count()).select_from(ForumMember)
                          .where(ForumMember.forum_id == forum.id)) or 0
    return {
        "id": forum.id, "name": forum.name, "description": forum.description,
        "topic_labels": json.loads(forum.topic_labels or "[]"),
        "threads": n_threads, "members": n_members,
        "joined": member is not None,
        "watching": member.watching if member else False,
    }


@router.get("/forums")
def list_forums(suggested: bool = False, db: DbSession = Depends(get_db),
                user: User = Depends(get_current_user)) -> list[dict]:
    if suggested:
        out = []
        for forum, cos in suggested_forums(db, user.id):
            item = _forum_out(db, forum, user.id)
            item["match"] = round(cos, 3)
            out.append(item)
        return out
    joined_ids = [m.forum_id for m in db.scalars(
        select(ForumMember).where(ForumMember.user_id == user.id))]
    return [_forum_out(db, f, user.id)
            for f in db.scalars(select(Forum)) if f.id in joined_ids]


@router.get("/forums/{forum_id}")
def get_forum(forum_id: str, db: DbSession = Depends(get_db),
              user: User = Depends(get_current_user)) -> dict:
    forum = db.get(Forum, forum_id)
    if forum is None:
        raise HTTPException(404, "Forum not found.")
    return _forum_out(db, forum, user.id)


@router.post("/forums/{forum_id}/join")
def join_forum(forum_id: str, db: DbSession = Depends(get_db),
               user: User = Depends(get_current_user)) -> dict:
    if db.get(Forum, forum_id) is None:
        raise HTTPException(404, "Forum not found.")
    if db.get(ForumMember, (forum_id, user.id)) is None:
        db.add(ForumMember(forum_id=forum_id, user_id=user.id))
        db.commit()
    return {"status": "joined"}


@router.post("/forums/{forum_id}/leave")
def leave_forum(forum_id: str, db: DbSession = Depends(get_db),
                user: User = Depends(get_current_user)) -> dict:
    member = db.get(ForumMember, (forum_id, user.id))
    if member:
        db.delete(member)
        db.commit()
    return {"status": "left"}


def _thread_out(db: DbSession, t: Thread) -> dict:
    author = db.get(User, t.author_id) if t.author_id else None
    n_posts = db.scalar(select(func.count()).select_from(Post)
                        .where(Post.thread_id == t.id)) or 0
    return {
        "id": t.id, "forum_id": t.forum_id, "title": t.title,
        "author_handle": author.handle if author else None,
        "is_ai": t.author_id is None, "pinned": t.pinned,
        "posts": n_posts, "last_post_at": t.last_post_at,
        "created_at": t.created_at,
    }


@router.get("/forums/{forum_id}/threads")
def list_threads(forum_id: str, sort: str = "latest",
                 db: DbSession = Depends(get_db),
                 user: User = Depends(get_current_user)) -> list[dict]:
    if db.get(Forum, forum_id) is None:
        raise HTTPException(404, "Forum not found.")
    threads = db.scalars(select(Thread).where(Thread.forum_id == forum_id)).all()
    out = [_thread_out(db, t) for t in threads]
    if sort == "top":
        out.sort(key=lambda t: (-t["pinned"], -t["posts"]))
    else:
        out.sort(key=lambda t: (-t["pinned"], t["last_post_at"]), reverse=False)
        out.sort(key=lambda t: t["last_post_at"], reverse=True)
        out.sort(key=lambda t: t["pinned"], reverse=True)
    return out


class ThreadIn(BaseModel):
    title: str = Field(min_length=3, max_length=120)
    body: str = Field(min_length=1, max_length=10000)


def _screen_post_bg(post_id: str, content: str) -> None:
    """H3: toxicity screening for forum content too."""
    from app.core.db import get_sessionmaker
    from app.services.safety import screen_and_report
    db = get_sessionmaker()()
    try:
        screen_and_report(db, "post", post_id, content)
    except Exception:
        pass
    finally:
        db.close()


@router.post("/forums/{forum_id}/threads", status_code=201)
def create_thread(forum_id: str, body: ThreadIn, background: BackgroundTasks,
                  db: DbSession = Depends(get_db),
                  user: User = Depends(get_current_user)) -> dict:
    if db.get(ForumMember, (forum_id, user.id)) is None:
        raise HTTPException(403, "Join the forum to post.")
    require_not_muted(user)
    limiter.check(f"threads:{user.id}", 10, 3600)
    thread = Thread(forum_id=forum_id, author_id=user.id, title=body.title.strip())
    db.add(thread)
    db.flush()
    first = Post(thread_id=thread.id, author_id=user.id, content=body.body)
    db.add(first)
    db.commit()
    background.add_task(_screen_post_bg, first.id, f"{body.title}\n{body.body}")
    return _thread_out(db, thread)


def _post_out(db: DbSession, p: Post) -> dict:
    author = db.get(User, p.author_id) if p.author_id else None
    return {
        "id": p.id, "thread_id": p.thread_id, "parent_post_id": p.parent_post_id,
        "author_handle": author.handle if author else ("AI" if p.author_id is None
                                                       else "deleted-user"),
        "is_ai": p.author_id is None, "content": p.content,
        "edited": p.edited_at is not None,
        "reactions": {k: len(v) for k, v in json.loads(p.reactions).items()},
        "created_at": p.created_at,
    }


@router.get("/threads/{thread_id}")
def get_thread(thread_id: str, db: DbSession = Depends(get_db),
               user: User = Depends(get_current_user)) -> dict:
    thread = db.get(Thread, thread_id)
    if thread is None:
        raise HTTPException(404, "Thread not found.")
    posts = db.scalars(select(Post).where(Post.thread_id == thread_id)
                       .order_by(Post.created_at)).all()
    return {**_thread_out(db, thread),
            "posts": [_post_out(db, p) for p in posts]}


class PostIn(BaseModel):
    content: str = Field(min_length=1, max_length=10000)
    parent_post_id: str | None = None


@router.post("/threads/{thread_id}/posts", status_code=201)
def create_post(thread_id: str, body: PostIn, background: BackgroundTasks,
                db: DbSession = Depends(get_db),
                user: User = Depends(get_current_user)) -> dict:
    thread = db.get(Thread, thread_id)
    if thread is None:
        raise HTTPException(404, "Thread not found.")
    if db.get(ForumMember, (thread.forum_id, user.id)) is None:
        raise HTTPException(403, "Join the forum to post.")
    require_not_muted(user)
    limiter.check(f"posts:{user.id}", 30, 3600)
    if body.parent_post_id:
        parent = db.get(Post, body.parent_post_id)
        if parent is None or parent.thread_id != thread_id:
            raise HTTPException(404, "Parent post not found.")
        if parent.parent_post_id:
            raise HTTPException(422, "Only one level of nesting.")
    post = Post(thread_id=thread_id, author_id=user.id, content=body.content,
                parent_post_id=body.parent_post_id)
    db.add(post)
    thread.last_post_at = datetime.now(timezone.utc).isoformat()
    # F4: notify watchers (thread author + forum watchers), never the poster
    notified = set()
    if thread.author_id and thread.author_id != user.id:
        db.add(Notification(user_id=thread.author_id, type="thread_reply",
                            payload=json.dumps({"thread_id": thread_id,
                                                "title": thread.title})))
        notified.add(thread.author_id)
    for member in db.scalars(select(ForumMember).where(
            ForumMember.forum_id == thread.forum_id,
            ForumMember.watching == True)):  # noqa: E712
        if member.user_id != user.id and member.user_id not in notified:
            db.add(Notification(user_id=member.user_id, type="forum_activity",
                                payload=json.dumps({"thread_id": thread_id,
                                                    "title": thread.title})))
    db.commit()
    background.add_task(_screen_post_bg, post.id, body.content)
    return _post_out(db, post)


class PostPatch(BaseModel):
    content: str = Field(min_length=1, max_length=10000)


@router.patch("/posts/{post_id}")
def edit_post(post_id: str, body: PostPatch, db: DbSession = Depends(get_db),
              user: User = Depends(get_current_user)) -> dict:
    post = db.get(Post, post_id)
    if post is None:
        raise HTTPException(404, "Post not found.")
    if post.author_id != user.id and user.role not in ("mod", "admin"):
        raise HTTPException(403, "Not your post.")
    post.content = body.content
    post.edited_at = datetime.now(timezone.utc).isoformat()
    db.commit()
    return _post_out(db, post)


@router.post("/posts/{post_id}/react")
def react(post_id: str, emoji: str, db: DbSession = Depends(get_db),
          user: User = Depends(get_current_user)) -> dict:
    if emoji not in ALLOWED_REACTIONS:
        raise HTTPException(422, f"Allowed: {' '.join(ALLOWED_REACTIONS)}")
    post = db.get(Post, post_id)
    if post is None:
        raise HTTPException(404, "Post not found.")
    reactions = json.loads(post.reactions)
    users: list = reactions.setdefault(emoji, [])
    if user.id in users:
        users.remove(user.id)
    else:
        users.append(user.id)
    post.reactions = json.dumps(reactions)
    db.commit()
    return _post_out(db, post)
