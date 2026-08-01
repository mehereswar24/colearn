"""Weekly community-formation worker (F1). Idempotent: existing forums are
matched by centroid and updated, never duplicated; nobody is auto-subscribed."""
import json

from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from app.models import Notification, User, UserProfile
from app.services.embeddings import from_blob, to_blob
from app.services.forums import (
    centroid_of,
    cluster_profiles,
    cluster_top_labels,
    create_forum_with_seeding,
    find_matching_forum,
)


def run_clustering(db: DbSession) -> list[dict]:
    items = []
    for profile in db.scalars(select(UserProfile)):
        user = db.get(User, profile.user_id)
        if user is None or user.deleted_at or not user.email_verified:
            continue
        if not json.loads(user.settings or "{}").get("discoverable", True):
            continue
        if profile.interest_vector:
            items.append((profile.user_id, from_blob(profile.interest_vector)))

    results = []
    for group in cluster_profiles(items):
        centroid = centroid_of(db, group)
        if centroid is None:
            continue
        labels = cluster_top_labels(db, group)
        forum = find_matching_forum(db, centroid)
        created = forum is None
        if created:
            forum = create_forum_with_seeding(db, labels, centroid)
        else:
            forum.centroid = to_blob(centroid)
            forum.topic_labels = json.dumps(labels)
            db.commit()
        # suggestion cards for cluster members not yet in the forum (F1: no auto-join)
        from app.models import ForumMember
        for uid_ in group:
            if db.get(ForumMember, (forum.id, uid_)) is None:
                already = db.scalar(
                    select(Notification).where(
                        Notification.user_id == uid_,
                        Notification.type == "forum_suggested",
                        Notification.payload.contains(forum.id)))
                if already is None:
                    db.add(Notification(user_id=uid_, type="forum_suggested",
                                        payload=json.dumps({
                                            "forum_id": forum.id,
                                            "name": forum.name})))
        db.commit()
        results.append({"forum": forum.name, "created": created,
                        "members": len(group), "labels": labels})
    return results
