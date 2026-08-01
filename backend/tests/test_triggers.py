"""Facilitator trigger engine (E3): pure logic, fake clock, zero LLM calls."""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.facilitator import (
    FACILITATOR_MSG_RATIO,
    Decision,
    RoomState,
    TriggerEngine,
)

NOW = datetime(2026, 8, 1, 12, 0, 0, tzinfo=timezone.utc)
E = TriggerEngine()


def state(**kw) -> RoomState:
    return RoomState(now=NOW, **kw)


def test_mention_always_answers():
    d = E.on_message(state(mentioned_ai=True, human_msgs_total=1, ai_msgs_total=5))
    assert d.speak and d.mode == "answer"


def test_no_trigger_on_plain_message():
    assert not E.on_message(state(human_msgs_total=3)).speak


def test_cap_blocks_over_talking():
    # 2 AI msgs vs 5 human msgs: 2*5=10 > 5 -> over cap
    st = state(human_msgs_total=5, ai_msgs_total=2,
               last_msg_is_unanswered_question=True,
               last_question_at=NOW - timedelta(seconds=300), online_members=2)
    assert not E.on_tick(st).speak
    # 1 AI msg vs 10 human msgs: under cap
    st.ai_msgs_total = 1
    st.human_msgs_total = 10
    assert E.on_tick(st).speak


def test_unanswered_question_after_120s_with_2_online():
    st = state(human_msgs_total=10, last_msg_is_unanswered_question=True,
               last_question_at=NOW - timedelta(seconds=121), online_members=2)
    d = E.on_tick(st)
    assert d.speak and d.reason == "unanswered_question"
    # too soon
    st.last_question_at = NOW - timedelta(seconds=60)
    assert not E.on_tick(st).speak
    # only 1 person online -> stay quiet
    st.last_question_at = NOW - timedelta(seconds=121)
    st.online_members = 1
    assert not E.on_tick(st).speak


def test_silence_nudge_requires_burst_and_cooldown():
    base = dict(human_msgs_total=20, burst_msgs_last_30m=12,
                last_msg_at=NOW - timedelta(seconds=700))
    assert E.on_tick(state(**base)).mode == "nudge"
    # no prior burst -> no nudge
    assert not E.on_tick(state(**{**base, "burst_msgs_last_30m": 3})).speak
    # nudge cooldown (2h) respected
    st = state(**base, last_ai_nudge_at=NOW - timedelta(seconds=3600))
    assert not E.on_tick(st).speak
    st.last_ai_nudge_at = NOW - timedelta(seconds=7300)
    assert E.on_tick(st).speak


def test_ratio_constant_matches_plan():
    assert FACILITATOR_MSG_RATIO == 5
