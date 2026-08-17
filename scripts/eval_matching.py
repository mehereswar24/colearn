"""Phase 0 gate: evaluate matcher quality on the frozen synthetic corpus.

Gate targets (PLAN.md §8): precision >= 0.8, recall >= 0.6, decoy sessions
contribute zero snapshots. Same-domain/different-subtopic proposals count as
FALSE positives (strict).

Usage: python scripts/eval_matching.py [--verbose]
Exit code 0 iff the gate passes (usable from gates/run_all.ps1).
"""
import itertools
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from corpus import CORPUS, POSITIVE_PAIRS  # noqa: E402

from sqlalchemy import select  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.db import db_session  # noqa: E402
from app.models import TopicSnapshot, UserProfile  # noqa: E402
from app.services.embeddings import from_blob  # noqa: E402
from app.services.matching import (  # noqa: E402
    LabelSimilarity,
    profile_labels,
    score_pair,
)


def main() -> int:
    verbose = "--verbose" in sys.argv
    s = get_settings()
    db = db_session()

    # 1. Decoy check: chit-chat sessions must have produced no snapshots.
    decoy_ids = ["u11-s1", "u12-s1"]
    decoy_snaps = db.scalars(
        select(TopicSnapshot).where(TopicSnapshot.session_id.in_(decoy_ids))
    ).all()
    decoys_clean = len(decoy_snaps) == 0

    # 2. Load profiles — CORPUS USERS ONLY.
    #
    # This previously loaded every profile in the database. The dev DB is the
    # same one the app writes to, so any real account that had chatted was
    # scored against the synthetic ground truth and counted as a false
    # positive: two genuine accounts learning about transformers correctly
    # matched u01/u02 and dragged precision from 1.00 to 0.44. The gate is
    # defined over the frozen corpus, so it must only see the corpus.
    all_profiles = {p.user_id: p for p in db.scalars(select(UserProfile))}
    profiles = {u: p for u, p in all_profiles.items() if u in CORPUS}

    missing = [u for u in CORPUS if u not in profiles]
    if missing:
        print(f"FAIL: users without profiles: {missing}")
        print("Seed the corpus first: "
              "python scripts/seed_synthetic_users.py --fresh && "
              "python scripts/run_pipeline.py")
        return 1

    ignored = len(all_profiles) - len(profiles)
    if ignored:
        print(f"note: ignoring {ignored} non-corpus profile(s) in this database "
              f"(real accounts do not belong in the Phase 0 gate)\n")

    label_sim = LabelSimilarity()
    all_labels = []
    for p in profiles.values():
        all_labels += [x["label"] for x in profile_labels(p.topic_labels)]
    label_sim.prime(all_labels)

    # 3. Pairwise matching over all user pairs.
    proposed: list[tuple[str, str, float, list[str], dict]] = []
    matrix: dict[tuple[str, str], float] = {}
    for a, b in itertools.combinations(sorted(profiles), 2):
        va = from_blob(profiles[a].interest_vector)
        vb = from_blob(profiles[b].interest_vector)
        cos = float(va @ vb)
        matrix[(a, b)] = cos
        if cos < s.match_cosine_min:
            continue
        la = profile_labels(profiles[a].topic_labels)
        lb = profile_labels(profiles[b].topic_labels)
        score, shared, parts = score_pair(cos, la, lb, recency_boost=1.0,
                                          label_sim=label_sim)
        if not shared:
            continue
        proposed.append((a, b, score, shared, parts))

    # 4. Metrics.
    gold = {tuple(sorted(p)) for p in POSITIVE_PAIRS}
    got = {tuple(sorted((a, b))) for a, b, *_ in proposed}
    tp = got & gold
    fp = got - gold
    fn = gold - got
    precision = len(tp) / len(got) if got else 0.0
    recall = len(tp) / len(gold)

    print("=== Phase 0 matching eval ===")
    print(f"cosine gate {s.match_cosine_min} | label fuzzy gate {s.label_cosine_min}\n")
    for a, b, score, shared, parts in sorted(proposed, key=lambda x: -x[2]):
        mark = "TP" if tuple(sorted((a, b))) in gold else "FP"
        print(f"  [{mark}] {a}--{b}  score={score:.3f}  {parts}  shared={shared}")
    for a, b in sorted(fn):
        print(f"  [FN] {a}--{b}  cosine={matrix[tuple(sorted((a, b)))]:.3f}  (missed)")
    print(f"\nprecision={precision:.2f} (target >=0.80)   "
          f"recall={recall:.2f} (target >=0.60)   "
          f"decoys clean: {decoys_clean}")

    if verbose:
        print("\nFull cosine matrix (top similarities):")
        for (a, b), c in sorted(matrix.items(), key=lambda kv: -kv[1])[:20]:
            print(f"  {a}--{b}: {c:.3f}")
        print("\nProfile labels:")
        for uid_, p in sorted(profiles.items()):
            labels = [x["label"] for x in profile_labels(p.topic_labels)][:5]
            print(f"  {uid_}: {labels}")

    ok = precision >= 0.80 and recall >= 0.60 and decoys_clean
    print("\nGATE:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
