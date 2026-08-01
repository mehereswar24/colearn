"""Email service (I2). Dev transport writes .eml files to var/emails/; a real
provider (Resend/SES) drops in behind send()."""
import re
from datetime import datetime, timezone
from pathlib import Path

from app.core.config import REPO_ROOT

EMAIL_DIR = REPO_ROOT / "var" / "emails"


def send(to: str, subject: str, body: str) -> None:
    EMAIL_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
    safe_to = re.sub(r"[^a-z0-9]+", "-", to.lower())[:40]
    (EMAIL_DIR / f"{stamp}-{safe_to}.eml").write_text(
        f"To: {to}\nSubject: {subject}\n\n{body}", encoding="utf-8")


def compose_digest(handle: str, waiting_matches: int, unread: int,
                   top_topics: list[str], suggested_forum: str | None) -> str:
    lines = [f"Hi {handle},", ""]
    if waiting_matches:
        lines.append(f"• {waiting_matches} match proposal(s) waiting in your inbox.")
    if unread:
        lines.append(f"• {unread} unread notification(s).")
    if top_topics:
        lines.append(f"• Your momentum this week: {', '.join(top_topics[:3])}.")
    if suggested_forum:
        lines.append(f"• A community that fits you: {suggested_forum} — take a look.")
    if len(lines) == 2:
        lines.append("• Quiet week — open the tutor and learn something new!")
    lines += ["", "— CoLearn"]
    return "\n".join(lines)
