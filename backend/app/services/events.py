"""Product event log (J1). Cheap fire-and-forget rows for the stats rollup."""
import json

from sqlalchemy.orm import Session as DbSession

from app.models import Event


def log(db: DbSession, user_id: str | None, name: str, **props) -> None:
    try:
        db.add(Event(user_id=user_id, name=name,
                     props=json.dumps(props) if props else "{}"))
        db.commit()
    except Exception:
        db.rollback()  # analytics must never break product flow
