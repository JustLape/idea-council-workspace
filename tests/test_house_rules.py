"""Rules about this repository that used to be sentences in CLAUDE.md. A sentence can be missed; these cannot."""

import hashlib
import json
import re
import subprocess
from pathlib import Path

import pytest

from backend.engine import prompts
from backend.engine.schemas import Point, Proposal, Session

ROOT = Path(__file__).resolve().parent.parent
LOCK = json.loads((ROOT / "tests" / "prompt_lock.json").read_text(encoding="utf-8"))


def _judge_prompts() -> dict[str, list[dict]]:
    """Every prompt that decides about a point or a plan, exactly as a model gets it, for one fixed session."""
    s = Session(id="lock", config_id="lean", idea_original="IDEA", idea_neutral="IDEA",
                proposals=[Proposal(version=1, text="PLAN", round_created=0)])
    p = Point(id="P001", round=1, seat_id="skeptic", claim="CLAIM", reasoning="WHY", evidence="EVIDENCE")
    return {
        "grading": prompts.novelty(s, [], [("N01", p, [])]),
        "ruling": prompts.judge(s, 2, [("E01", p, "CHALLENGE")], web=False),
        "second_look": prompts.second_look([("Z01", "REASON")]),
        "scope": prompts.scope(s, "REVISION"),
    }


@pytest.mark.parametrize("name", ["grading", "ruling", "second_look", "scope"])
def test_a_judge_prompt_changes_only_with_a_new_measurement(name):
    text = json.dumps(_judge_prompts()[name], ensure_ascii=False)
    now = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    assert LOCK[name]["measured"].strip()
    assert now == LOCK[name]["hash"], (
        f"The '{name}' prompt changed. Models grade by its wording, and a change that read better has made it worse "
        "before. Try it on labelled points it was not written for, with the pass marks set first, false objections "
        f"included. Then put the result and the new hash {now} into tests/prompt_lock.json.")


def _own_files(*suffixes: str) -> list[Path]:
    listed = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=ROOT,
                            capture_output=True, text=True, encoding="utf-8")
    if listed.returncode:
        pytest.skip("not a git checkout")
    return [ROOT / f for f in listed.stdout.splitlines() if f.endswith(suffixes) and (ROOT / f).is_file()]


def test_no_file_grows_past_500_lines():
    files = _own_files(".py", ".js", ".jsx", ".css", ".md", ".yaml", ".sh", ".ps1")
    assert len(files) > 50
    long = {f.relative_to(ROOT).as_posix(): n for f in files
            if (n := len(f.read_text(encoding="utf-8").splitlines())) > 500}
    assert not long, f"split these: {long}"


def test_only_the_client_talks_to_model_providers():
    """A request sent from anywhere else would miss the budgets, the money cap and the call log."""
    network = re.compile(r"^\s*(?:import|from)\s+(httpx|requests|aiohttp|openai|anthropic|urllib\.request|http\.client)\b", re.M)
    backend = ROOT / "backend"
    found = {f.relative_to(backend).as_posix() for f in backend.rglob("*.py") if network.search(f.read_text(encoding="utf-8"))}
    assert found == {"llm/client.py", "openrouter.py"}
    asks = {f.relative_to(backend).as_posix() for f in backend.rglob("*.py")
            if re.search(r"client\.complete\(", f.read_text(encoding="utf-8"))}
    assert asks == {"llm/gateway.py"}
    # Karpathy's originals call the provider directly. They are unused and must stay so.
    originals = re.compile(r"^\s*from \.+(config|openrouter|council|storage) import", re.M)
    users = {f.name for f in backend.rglob("*.py") if originals.search(f.read_text(encoding="utf-8"))}
    assert users <= {"config.py", "openrouter.py", "council.py", "storage.py"}


def test_claude_code_asks_before_money_and_never_reads_the_key():
    """Claude Code enforces these itself, also in auto mode. This file may only ever add limits."""
    s = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
    assert {"Read(.env)", "Read(.env.*)"} <= set(s["permissions"]["deny"])
    assert {"Bash(*--allow-paid*)", "PowerShell(*--allow-paid*)"} <= set(s["permissions"]["ask"])
    assert "allow" not in s["permissions"] and s["attribution"]["commit"] == ""
