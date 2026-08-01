"""Seed the DB with the frozen synthetic corpus. Usage:
    python scripts/seed_synthetic_users.py [--fresh]
"""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from corpus import CORPUS  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.db import create_all, db_session  # noqa: E402
from app.models import LearningSession, Message, User  # noqa: E402


def main() -> None:
    if "--fresh" in sys.argv:
        db_path = get_settings().database_url.replace("sqlite:///", "")
        Path(db_path).unlink(missing_ok=True)
    create_all()
    db = db_session()
    if db.query(User).count():
        print("DB already seeded; use --fresh to reset.")
        return

    now = datetime.now(timezone.utc)
    for key, spec in CORPUS.items():
        user = User(id=key, email=f"{key}@synthetic.local", handle=spec["handle"],
                    email_verified=True)
        db.add(user)
        for si, msgs in enumerate(spec["sessions"]):
            # main session 2 days ago, follow-up today
            base = now - timedelta(days=2 if si == 0 else 0, hours=1)
            sess = LearningSession(
                id=f"{key}-s{si}",
                user_id=key,
                title=f"{spec['subtopic']} #{si}",
                created_at=base.isoformat(),
                last_activity_at=(base + timedelta(minutes=len(msgs))).isoformat(),
            )
            db.add(sess)
            for mi, (role, content) in enumerate(msgs):
                db.add(Message(
                    session_id=sess.id, role=role, content=content,
                    created_at=(base + timedelta(minutes=mi)).isoformat(),
                ))
    db.commit()
    n_sessions = db.query(LearningSession).count()
    n_msgs = db.query(Message).count()
    print(f"Seeded {len(CORPUS)} users, {n_sessions} sessions, {n_msgs} messages.")


if __name__ == "__main__":
    main()
