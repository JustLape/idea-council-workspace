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


def test_few_families_are_shared_fairly():
    fam = {"q": "qwen", "z": "zhipu"}
    score = {(s, "q"): 1.0 for s in "abcd"} | {(s, "z"): 0.5 for s in "abcd"}
    picks = assign_seats(list("abcd"), score, fam)
    assert sorted(picks.values()) == ["q", "q", "z", "z"]  # 2 families, 4 seats: at most 2 each


def test_judges_skip_their_own_family(make_ctx):
    import asyncio

    from backend.engine.audition import run_task
    from backend.engine.critique import run_framing

    c = make_ctx()
    asyncio.run(run_framing(c))
    models = {"z-ai/glm-5.3:free": "openrouter", "google/gemma-4-31b-it:free": "openrouter",
              "google/gemma-4-26b-a4b-it:free": "openrouter"}
    entries = asyncio.run(run_task(c, "skeptic", models, {"google/gemma-4-31b-it:free": "openrouter"}))
    by = {e.model: e for e in entries}
    assert by["google/gemma-4-31b-it:free"].judge is None  # the Google judge never ranked Google answers
    judged = [r for r in c.gw.records if r.stage == "audition_judge"]
    assert len(judged) == 0  # only 1 non-Google answer: nothing to rank, so no judge call


def test_reuse_asks_only_missing_models(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(audition, "Manager", lambda: Manager(tmp_path / "data"))
    args = ["--config", "lean", "--idea", IDEA, "--seats", "skeptic", "--mock", "--out", str(tmp_path / "r")]
    assert audition.main(args) == 0
    first = next((tmp_path / "data" / "auditions").glob("*.json"))
    capsys.readouterr()
    assert audition.main([*args, "--reuse", str(first)]) == 0
    out = capsys.readouterr().out
    assert "Reusing 6 earlier answers" in out and "= 3 calls" in out  # framing + 2 judges


async def test_temperature_dropped_when_model_rejects_it(make_ctx):
    from backend.engine.critique import run_framing

    c = make_ctx()
    chair = c.cfg.chairman.model
    c.gw.caps = {"openrouter": {chair: ["response_format", "structured_outputs", "max_tokens"]}}
    await run_framing(c)
    assert c.gw.client.requests[0].temperature is None


def test_no_endpoint_for_parameters_degrades_json_mode():
    from backend.llm.client import classify_status

    msg = "No endpoints found that can handle the requested parameters. To learn more about provider routing"
    assert classify_status(404, msg) == "unsupported_param"
    assert classify_status(404, "No endpoints found for model x") == "unavailable"
