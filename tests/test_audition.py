"""Model audition: scoring, judging, seating, and the command line (offline, fake models)."""

import shutil

from backend import audition, council_config
from backend.engine.audition import (
    Entry, RankComment, RankOut, apply_ranking, assign_seats, backups_for, critique_rule_score, point_quality,
)
from backend.engine.loop import Runner
from backend.engine.schemas import PointDraft
from backend.manager import Manager

LEDGER = {"A1", "C1"}
IDEA = "I want to build a mobile app that finds outdoor pull-up bars on a map, with user-submitted photos and ratings."


def _pt(claim, reasoning="", test="", evidence="", targets=(), severity="medium"):
    return PointDraft(claim=claim, reasoning=reasoning, cheapest_test=test, evidence=evidence,
                      targets=list(targets), severity=severity)


def test_specific_point_beats_vague_point():
    vague = _pt("Users may not like it.", severity="low")
    specific = _pt("Only 3 of 20 OSM-listed bars in Vilnius have photos, so the map starts empty.",
                   reasoning=" ".join(["step"] * 60), test="Walk to 10 mapped bars this week and photograph each one",
                   evidence="OSM count", targets=["A1"], severity="high")
    assert point_quality(vague, LEDGER) == 0.0
    assert point_quality(specific, LEDGER) == 1.0


def test_repeated_point_counts_once():
    p = _pt("Cold start leaves the map empty in new cities.", reasoning=" ".join(["x"] * 60))
    assert critique_rule_score([p, p.model_copy()], LEDGER) == critique_rule_score([p], LEDGER)


def test_seating_uses_one_family_per_seat_and_beats_greedy():
    fam = {"g1": "google", "g2": "google", "z": "zhipu"}
    score = {("a", "g1"): 0.9, ("a", "z"): 0.8, ("b", "g1"): 0.85, ("b", "g2"): 0.84, ("b", "z"): 0.1}
    # greedy would give a=g1 and b=z (total 1.0); the best is a=z, b=g1 (1.65)
    assert assign_seats(["a", "b"], score, fam) == {"a": "z", "b": "g1"}
    assert backups_for("b", "g1", score, fam) == ["z"]  # g2 is the same family as g1


def test_judge_ranking_handles_odd_labels():
    a, b, c = (Entry(task="s", model=m, family=m, ok=True) for m in "abc")
    apply_ranking(RankOut(ranking=["[c2]", "C2", "Z9"], comments=[RankComment(label="C2", strength="clear")]),
                  {"C1": a, "C2": b, "C3": c})
    assert b.judge_votes == [1.0] and a.judge_votes == [0.5] and c.judge_votes == [0.0]
    assert b.comments == ["+ clear"]


def _configs_in(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "config"
    shutil.copytree(council_config.CONFIG_DIR, cfg_dir)
    monkeypatch.setattr(council_config, "CONFIG_DIR", cfg_dir)
    monkeypatch.setattr(audition, "CONFIG_DIR", cfg_dir)
    return cfg_dir


def test_mock_audition_writes_report_and_a_loadable_config(tmp_path, monkeypatch, capsys):
    cfg_dir = _configs_in(tmp_path, monkeypatch)
    monkeypatch.setattr(audition, "Manager", lambda: Manager(tmp_path / "data"))
    code = audition.main(["--config", "lean", "--idea", IDEA, "--mock", "--out", str(tmp_path / "r"),
                          "--write-config", "seated"])
    out = capsys.readouterr().out
    assert code == 0, out
    report = next((tmp_path / "r").glob("audition-*-lean-mock.md")).read_text(encoding="utf-8")
    assert "## Suggested seating" in report and "## skeptic" in report
    cfg = council_config.load_config("seated")
    fams = [council_config.model_family(s.model) for s in cfg.active_seats()]
    assert len(fams) == len(set(fams)) == 4  # one family per seat
    assert (cfg_dir / "seated.yaml").exists()


def test_audition_reuses_a_session_and_auditions_the_chairman(tmp_path, monkeypatch, make_ctx, capsys):
    import asyncio

    m = Manager(tmp_path / "data")
    c = make_ctx(max_rounds=1)
    asyncio.run(Runner(c).run())
    m.store.save(c.session)
    monkeypatch.setattr(audition, "Manager", lambda: m)
    code = audition.main(["--config", "lean", "--session", c.session.id, "--seats", "skeptic", "--mock",
                          "--out", str(tmp_path / "r")])
    assert code == 0
    report = next((tmp_path / "r").glob("audition-*.md")).read_text(encoding="utf-8")
    assert "## chairman" in report and "| chairman |" in report
    assert "framing" not in capsys.readouterr().out  # framing reused, not called again


def test_paid_audition_needs_allow_paid(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(audition, "Manager", lambda: Manager(tmp_path / "data"))
    code = audition.main(["--config", "paid", "--idea", IDEA, "--seats", "skeptic", "--dry-run"])
    assert code == 2 and "--allow-paid" in capsys.readouterr().err
