"""Phase 7: headless CLI."""

from backend import cli
from backend.llm.mock import MockLLM
from backend.manager import Manager
from tests.conftest import FakeClock

IDEA = "A mobile app that finds outdoor pull-up bars on a map, with user-submitted photos and ratings."


def _patch(monkeypatch, tmp_path):
    clock = FakeClock()
    monkeypatch.setattr(cli, "Manager", lambda: Manager(tmp_path / "data", sleep=clock.sleep, clock=clock))


def test_mock_run_writes_report(monkeypatch, tmp_path, capsys):
    _patch(monkeypatch, tmp_path)
    monkeypatch.setattr("backend.manager.MockLLM", lambda: MockLLM(fail_plan={("critique", "skeptic", 1): ["truncated"]}))
    idea = tmp_path / "idea.md"
    idea.write_text(IDEA, encoding="utf-8")
    code = cli.main(["--idea-file", str(idea), "--config", "lean", "--mock", "--out", str(tmp_path / "rep")])
    out = capsys.readouterr().out
    assert code == 0
    assert "Result: exhausted" in out
    assert "Verdict on your idea (v1): PIVOT (0.70, round 3)" in out
    assert "Verdict on the council's version (v3): PURSUE (0.60, round 3)" in out
    report = out.strip().splitlines()[-1].removeprefix("REPORT: ")
    text = open(report, encoding="utf-8").read()
    assert text.startswith("# Idea Council report") and report.endswith("-demo.md")
    assert "failed attempts: 1 (0 for good)" in out and "failed attempts: 1 (0 for good)" in text
    assert "(round 1 skeptic critique)" in text


def test_dry_run_and_bad_input(monkeypatch, tmp_path, capsys):
    _patch(monkeypatch, tmp_path)
    assert cli.main(["--config", "lean", "--dry-run"]) == 0
    assert "calls to reach exhaustion" in capsys.readouterr().out
    assert cli.main(["--config", "nope", "--dry-run"]) == 2
    assert cli.main(["--config", "lean", "--idea", "short"]) == 2


def test_real_run_without_key_is_refused(monkeypatch, tmp_path, capsys):
    _patch(monkeypatch, tmp_path)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    assert cli.main(["--config", "lean", "--idea", IDEA]) == 2
    assert "OPENROUTER_API_KEY" in capsys.readouterr().err


def test_slug_and_events():
    assert cli.slugify("Outdoor pull-up bar map!") == "outdoor-pull-up-bar-map"
    assert cli.slugify("???") == "idea"
    line = cli.format_event({"type": "substitution", "used": "b", "requested": "a"})
    assert "BACKUP" in line and cli.format_event({"type": "call", "record": {"status": "ok"}}) is None
