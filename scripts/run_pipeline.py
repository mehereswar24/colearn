"""Run the snapshot pipeline + profile build over all sessions. Usage:
    python scripts/run_pipeline.py
Idempotent per-session: skips sessions that already have snapshots.
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from sqlalchemy import select  # noqa: E402

from app.core.db import create_all, db_session  # noqa: E402
from app.models import LearningSession, TopicSnapshot, User  # noqa: E402
from app.services.profiles import build_user_profile  # noqa: E402
from app.workers.snapshot import process_session  # noqa: E402


def main() -> None:
    create_all()
    db = db_session()
    sessions = db.scalars(select(LearningSession)).all()
    t0 = time.time()
    for sess in sessions:
        existing = db.scalar(
            select(TopicSnapshot.id).where(TopicSnapshot.session_id == sess.id).limit(1)
        )
        if existing:
            print(f"  skip {sess.id} (already processed)")
            continue
        n = process_session(db, sess.id)
        print(f"  {sess.id}: {n} snapshot(s)")
    for user in db.scalars(select(User)):
        p = build_user_profile(db, user.id)
        status = "profile ok" if p else "no profile (no learning content)"
        print(f"  {user.id}: {status}")
    print(f"Pipeline done in {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main()
