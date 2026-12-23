"""Phase 2: configuration loading, diversity warnings, call estimates."""

import pytest

from backend.council_config import (
    CouncilConfig,
    config_summary,
    diversity_warnings,
    estimate_round_calls,
    estimate_session_calls,
    list_configs,
    load_config,
    model_family,
)


def test_shipped_configs_load():
    assert {"council", "lean", "mixed"} <= set(list_configs())
    for name in list_configs():
        cfg = load_config(name)
        assert cfg.active_seats(), name


def test_every_config_uses_distinct_families():
    expected = {
        "council": ["skeptic", "target_user", "engineer", "business", "steelman"],
        "lean": ["skeptic", "target_user", "business", "steelman"],
        "mixed": ["skeptic", "target_user", "engineer", "competitor_scout", "business", "alternatives", "steelman"],
    }
    for cid, seats in expected.items():
        cfg = load_config(cid)
        assert [s.id for s in cfg.active_seats()] == seats, cid
        assert diversity_warnings(cfg) == [], cid
        backups = [s.backup_model for s in cfg.active_seats()]
        assert "openrouter/free" not in backups, cid  # random router could pick a tiny model


def test_shared_family_is_warned():
    cfg = load_config("council")
    for sid in ("competitor_scout", "alternatives"):  # 2nd NVIDIA and 2nd Google seat
        cfg.seat(sid).enabled = True
    warnings = diversity_warnings(cfg)
    assert any("google" in w for w in warnings) and any("nvidia" in w for w in warnings)


def test_lean_extends_and_enables_subset():
    cfg = load_config("lean")
    assert len(cfg.active_seats()) == 4
    assert cfg.budgets.max_calls_per_day == 50
    assert cfg.seat("skeptic").role_prompt  # inherited from council.yaml
    assert diversity_warnings(cfg) == []


def test_mixed_switches_provider_without_code_changes():
    cfg = load_config("mixed")
    seat = cfg.seat("competitor_scout")
    assert seat.provider == "freellmapi"
    assert cfg.providers["freellmapi"].base_url == "http://localhost:3001/v1"
    assert seat.backup() == ("nvidia/nemotron-3.5-super-vl:free", "openrouter")


@pytest.mark.parametrize("model,family", [
    ("z-ai/glm-5.3:free", "zhipu"),
    ("google/gemma-4-31b-it:free", "google"),
    ("gemini-2.5-flash", "google"),
    ("llama-3.3-70b-versatile", "meta"),
    ("nvidia/nemotron-3-ultra-550b-a55b:free", "nvidia"),
    ("openai/gpt-oss-120b", "openai"),
    ("mistral-small-latest", "mistral"),
    ("particle-ai/particle-1:free", "deepseek"),
    ("openrouter/free", "router:openrouter"),
    ("someco/brand-new-model", "someco"),
])
def test_model_family(model, family):
    assert model_family(model) == family


def _cfg(**over):
    base = load_config("council").model_dump()
    base.update(over)
    return CouncilConfig.model_validate(base)


def test_unknown_provider_rejected():
    data = load_config("council").model_dump()
    data["seats"][0]["provider"] = "nope"
    with pytest.raises(ValueError):
        CouncilConfig.model_validate(data)


def test_duplicate_seat_ids_rejected():
    data = load_config("council").model_dump()
    data["seats"][1]["id"] = data["seats"][0]["id"]
    with pytest.raises(ValueError):
        CouncilConfig.model_validate(data)


def test_round_estimate_breakdown():
    cfg = load_config("council")
    r1 = estimate_round_calls(cfg, first_round=True)
    r2 = estimate_round_calls(cfg, first_round=False)
    assert r1["breakdown"]["critique"] == 5 and r1["breakdown"]["peer_review"] == 5
    assert r1["expected"] == r2["expected"] + 1  # framing only in round 1
    assert r1["min"] <= r1["expected"] <= r1["worst_case"]


@pytest.mark.parametrize("name", ["council", "mixed", "paid", "audited"])  # lean is made for 50 calls a day
def test_the_call_limit_leaves_room_for_every_round(name):
    cfg = load_config(name)
    est = estimate_session_calls(cfg)
    every_round = est["first_round"]["expected"] + est["later_round"]["expected"] * (est["max_rounds"] - 1)
    assert every_round * 1.1 <= cfg.budgets.max_calls_per_session  # a tenth more for repairs and retries


def test_summary_never_contains_key(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-SECRETSECRET")
    summary = config_summary(load_config("council"))
    assert "SECRETSECRET" not in repr(summary)
    assert summary["providers"]["openrouter"]["key_present"] is True


def test_bare_key_line_in_env_file(tmp_path, monkeypatch):
    from backend.council_config import load_env_file

    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("LOCAL_ROUTER_API_KEY", raising=False)
    env = tmp_path / ".env"
    env.write_text("\ufeffsk-or-v1-TESTONLY123\n# comment\nfreellmapi-TESTONLY\n", encoding="utf-8")
    assert load_env_file(env) == ["OPENROUTER_API_KEY", "LOCAL_ROUTER_API_KEY"]
    import os
    assert os.environ["OPENROUTER_API_KEY"] == "sk-or-v1-TESTONLY123"


def test_named_key_still_wins(tmp_path, monkeypatch):
    from backend.council_config import load_env_file

    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    env = tmp_path / ".env"
    env.write_text("OPENROUTER_API_KEY=sk-or-v1-NAMED\nsk-or-v1-BARE\n", encoding="utf-8")
    assert load_env_file(env) == []
    import os
    assert os.environ["OPENROUTER_API_KEY"] == "sk-or-v1-NAMED"
