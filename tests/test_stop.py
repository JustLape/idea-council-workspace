"""The exhaustion stop condition, table-driven on hand-built sessions."""

from backend.engine.loop import blocking_points, check_exhausted
from backend.engine.schemas import Point, RoundRecord, Session


def _session(rounds: list[tuple[int, str]], points: list[dict] | None = None) -> Session:
    s = Session(id="t", config_id="lean", idea_original="x")
    s.rounds = [RoundRecord(number=i + 1, proposal_version=1, status=st, new_medium_plus=n)
                for i, (n, st) in enumerate(rounds)]
    for i, kw in enumerate(points or [], 1):
        base = dict(id=f"P{i:03d}", round=1, seat_id="s", claim="c", novelty="new")
        s.points[base["id"]] = Point(**{**base, **kw})
    return s


def ex(s):
    return check_exhausted(s, quiet_rounds=2, min_severity="medium", max_attempts=2)


def test_two_quiet_rounds_and_nothing_open_is_exhausted():
    done, why = ex(_session([(5, "complete"), (0, "complete"), (0, "complete")]))
    assert done and "rounds 2-3 produced 0 new points" in why


def test_one_quiet_round_is_not_enough():
    done, why = ex(_session([(5, "complete"), (0, "complete")]))
    assert not done and "round 1 still produced 5" in why


def test_loud_last_round_blocks():
    done, why = ex(_session([(5, "complete"), (0, "complete"), (1, "complete")]))
    assert not done and "round 3" in why


def test_partial_round_breaks_the_chain():
    done, _ = ex(_session([(5, "complete"), (0, "partial"), (0, "complete")]))
    assert not done


def test_open_high_point_blocks_until_attempts_used():
    s = _session([(5, "complete"), (0, "complete"), (0, "complete")],
                 [dict(severity="high", status="open", evidence_attempts=1)])
    done, why = ex(s)
    assert not done and "P001" in why
    s.points["P001"].evidence_attempts = 2  # attempts exhausted -> reported, not blocking
    assert ex(s)[0]


def test_unresolved_needing_real_world_data_does_not_block():
    s = _session([(3, "complete"), (0, "complete"), (0, "complete")],
                 [dict(severity="fatal", status="unresolved", needs_real_world_data=True, evidence_attempts=1)])
    done, why = ex(s)
    assert done and "need real-world data (P001)" in why


def test_unresolved_settleable_blocks():
    s = _session([(3, "complete"), (0, "complete"), (0, "complete")],
                 [dict(severity="high", status="unresolved", settleable_by_desk_research=True, evidence_attempts=1)])
    assert not ex(s)[0]
    assert [p.id for p in blocking_points(s, 2)] == ["P001"]


def test_low_and_duplicate_points_never_block():
    s = _session([(3, "complete"), (0, "complete"), (0, "complete")],
                 [dict(severity="low", status="open"), dict(severity="fatal", status="open", novelty="duplicate")])
    assert ex(s)[0]
