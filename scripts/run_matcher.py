"""Run the async matcher (D1) once + expire stale proposals. Usage:
    python scripts/run_matcher.py
Schedule hourly (Task Scheduler) or run manually in dev.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.core.db import create_all, db_session  # noqa: E402
from app.workers.matcher import expire_matches, run_matcher  # noqa: E402


def main() -> None:
    create_all()
    db = db_session()
    expired = expire_matches(db)
    created = run_matcher(db)
    print(f"expired: {expired}, proposed: {len(created)}")
    for ev in created:
        print(f"  {json.loads(ev.user_ids)} score={ev.score} "
              f"topics={json.loads(ev.topic_overlap)}")


if __name__ == "__main__":
    main()
