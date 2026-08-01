"""Run maintenance workers manually in dev. Usage:
    python scripts/run_workers.py [matcher|live|cluster|archive|digests|purge|all]
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.core.db import create_all, db_session  # noqa: E402


def main() -> None:
    which = sys.argv[1] if len(sys.argv) > 1 else "all"
    create_all()
    db = db_session()
    if which in ("matcher", "all"):
        from app.workers.matcher import expire_matches, run_matcher
        print("expired:", expire_matches(db))
        created = run_matcher(db)
        print(f"matcher proposed: {len(created)}")
    if which in ("live", "all"):
        from app.workers.live_matcher import run_live_matcher
        print(f"live proposed: {len(run_live_matcher(db))}")
    if which in ("cluster", "all"):
        from app.workers.cluster_worker import run_clustering
        for r in run_clustering(db):
            print("forum:", r)
    if which in ("archive", "all"):
        from app.workers.housekeeping import archive_stale_rooms
        print("archived rooms:", archive_stale_rooms(db))
    if which in ("digests",):
        from app.workers.housekeeping import send_digests
        print("digests sent:", send_digests(db, "weekly"))
    if which in ("purge", "all"):
        from app.workers.housekeeping import purge_deleted_users
        print("purged users:", purge_deleted_users(db))


if __name__ == "__main__":
    main()
