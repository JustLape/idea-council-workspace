"""Idea Council configuration: providers, seats, chairman, researcher, budgets.

Configs live in `config/*.yaml`. A config may `extends:` another file and then override
parts of it (dicts are merged, lists replaced), switch seats on/off with `enable_only`,
and change single seats with `seat_overrides`.
"""

from __future__ import annotations

import math
import os
import re
from pathlib import Path
from typing import Any, Literal

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field, field_validator, model_validator

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
DEFAULT_CONFIG = "council"

# A line in .env that holds only a key, with no NAME=, is accepted for these key formats.
BARE_KEY_PREFIXES = {"sk-or-": "OPENROUTER_API_KEY", "freellmapi-": "LOCAL_ROUTER_API_KEY"}


def load_env_file(path: Path) -> list[str]:
    """Load NAME=value lines with python-dotenv, plus bare keys by their known prefix.

    Returns the names of the variables that were set from bare keys (never the values).
    """
    load_dotenv(path)
    found: list[str] = []
    if not path.is_file():
        return found
    for raw in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        line = raw.strip().strip("'\"")
        if not line or line.startswith("#") or "=" in line or " " in line:
            continue
        for prefix, name in BARE_KEY_PREFIXES.items():
            if line.startswith(prefix) and not os.environ.get(name):
                os.environ[name] = line
                found.append(name)
    return found


load_env_file(ROOT / ".env")

SEVERITIES = ("low", "medium", "high", "fatal")


class ProviderConfig(BaseModel):
    kind: Literal["openrouter", "openai_compatible"] = "openai_compatible"
    base_url: str
    api_key_env: str | None = None
    rpm_limit: int = Field(20, ge=1)
    max_calls_per_day: int = Field(1000, ge=0)
    enabled: bool = True

    @field_validator("base_url")
    @classmethod
    def _strip_slash(cls, v: str) -> str:
        return v.rstrip("/")

    def api_key(self) -> str | None:
        """The key from the environment. Never log or return this to a client."""
        if not self.api_key_env:
            return None
        value = os.getenv(self.api_key_env)
        return value.strip() if value and value.strip() else None


class ModelRole(BaseModel):
    """A model slot: seat, chairman or researcher."""

    model: str
    provider: str = "openrouter"
    backup_model: str | None = None
    backup_provider: str | None = None
    fallbacks: list[str] = Field(default_factory=list)  # tried after the backup, on the backup's provider
    temperature: float = Field(0.5, ge=0.0, le=2.0)
    # Reasoning models spend part of max_tokens thinking; too little leaves an empty answer.
    max_tokens: int = Field(16000, ge=256)
    reasoning_effort: Literal["low", "medium", "high"] | None = "medium"
    family: str | None = None  # override automatic family detection
    json_mode: Literal["auto", "schema", "object", "prompt"] = "auto"
    # Overrides budgets.call_timeout_s for this role: the chairman writes the whole proposal.
    timeout_s: float | None = Field(None, gt=0)

    def resolved_family(self) -> str:
        return self.family or model_family(self.model)

    def backup(self) -> tuple[str, str] | None:
        if not self.backup_model:
            return None
        return self.backup_model, self.backup_provider or self.provider

    def chain(self) -> list[tuple[str, str, bool]]:
        """(model, provider, is_backup) in the order they are tried, without repeats."""
        out = [(self.model, self.provider, False)]
        prov = self.backup_provider or self.provider
        for m in ([self.backup_model] if self.backup_model else []) + list(self.fallbacks):
            if (m, prov) not in [(a, b) for a, b, _ in out]:
                out.append((m, prov, True))
        return out


class Seat(ModelRole):
    id: str
    name: str
    role_prompt: str
    enabled: bool = True

    @field_validator("id")
    @classmethod
    def _id_format(cls, v: str) -> str:
        if not re.fullmatch(r"[a-z0-9_]{1,40}", v):
            raise ValueError("seat id must be lowercase letters, digits or _")
        return v


class Budgets(BaseModel):
    max_rounds: int = Field(6, ge=1, le=50)
    max_calls_per_session: int = Field(160, ge=1)
    max_calls_per_day: int = Field(1000, ge=1)
    max_parallel: int = Field(4, ge=1, le=32)
    call_timeout_s: float = Field(180, gt=0)
    max_retries: int = Field(1, ge=0, le=5)
    backoff_base_s: float = Field(2, ge=0)
    backoff_max_s: float = Field(60, ge=0)
    max_challenges_per_round: int = Field(4, ge=0, le=20)
    max_evidence_attempts_per_point: int = Field(2, ge=1, le=5)
    # When every model a role may use is busy upstream (free, not billed), wait and try again.
    upstream_patience_s: list[float] = Field(default_factory=lambda: [20.0, 60.0])
    # Hard money cap per session in US dollars (paid models only; free models cost 0). None = no cap.
    max_cost_per_session_usd: float | None = Field(None, gt=0)


class StopRule(BaseModel):
    quiet_rounds: int = Field(2, ge=1, le=10)
    min_severity: Literal["low", "medium", "high", "fatal"] = "medium"
    # From round `late_from_round` on, only points of `late_min_severity` or worse count as
    # "new", and critics are told to raise only points that would change the plan. Otherwise
    # a detailed proposal never runs dry: there is always one more implementation detail.
    late_min_severity: Literal["low", "medium", "high", "fatal"] | None = "high"
    late_from_round: int = Field(4, ge=2, le=50)

    def is_late(self, round_no: int) -> bool:
        return self.late_min_severity is not None and round_no >= self.late_from_round

    def severity_for(self, round_no: int) -> str:
        """The severity bar a round's new points must reach to keep the council going."""
        if self.is_late(round_no):
            return max(self.min_severity, self.late_min_severity, key=_SEV_ORDER.index)
        return self.min_severity


_SEV_ORDER = ["low", "medium", "high", "fatal"]


class WebSearch(BaseModel):
    enabled: bool = False
    engine: str = "parallel"
    mode: str | None = "turbo"
    max_results: int = Field(3, ge=1, le=10)


class CouncilConfig(BaseModel):
    name: str = "Idea Council"
    config_id: str = DEFAULT_CONFIG
    providers: dict[str, ProviderConfig]
    seats: list[Seat]
    chairman: ModelRole
    researcher: ModelRole
    budgets: Budgets = Budgets()
    stop: StopRule = StopRule()
    web_search: WebSearch = WebSearch()

    @model_validator(mode="after")
    def _check_refs(self) -> "CouncilConfig":
        ids = [s.id for s in self.seats]
        if len(ids) != len(set(ids)):
            raise ValueError("seat ids must be unique")
        for role in [*self.seats, self.chairman, self.researcher]:
            for prov in (role.provider, role.backup_provider):
                if prov and prov not in self.providers:
                    raise ValueError(f"unknown provider '{prov}'")
        if not self.active_seats():
            raise ValueError("at least one seat must be enabled")
        return self

    def active_seats(self) -> list[Seat]:
        return [s for s in self.seats if s.enabled and self.providers[s.provider].enabled]

    def seat(self, seat_id: str) -> Seat | None:
        return next((s for s in self.seats if s.id == seat_id), None)

    def roles(self) -> dict[str, ModelRole]:
        out: dict[str, ModelRole] = {s.id: s for s in self.active_seats()}
        out["chairman"] = self.chairman
        out["researcher"] = self.researcher
        return out


# --------------------------------------------------------------------------- loading


def _deep_merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def _read_yaml(path: Path, depth: int = 0) -> dict[str, Any]:
    if depth > 5:
        raise ValueError("config 'extends' chain is too deep")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    parent = data.pop("extends", None)
    if parent:
        base = _read_yaml((path.parent / parent).resolve(), depth + 1)
        data = _deep_merge(base, data)
    return data


def _apply_seat_edits(data: dict[str, Any]) -> dict[str, Any]:
    enable_only = data.pop("enable_only", None)
    overrides = data.pop("seat_overrides", None) or {}
    seats = [dict(s) for s in data.get("seats", [])]
    for s in seats:
        if enable_only is not None:
            s["enabled"] = s.get("id") in enable_only
        if s.get("id") in overrides:
            s.update(overrides[s["id"]])
    data["seats"] = seats
    return data


def config_path(config_id: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_\-]{1,60}", config_id):
        raise ValueError(f"invalid config name: {config_id!r}")
    path = CONFIG_DIR / f"{config_id}.yaml"
    if not path.is_file():
        raise FileNotFoundError(f"config not found: {path}")
    return path


def load_config(config_id: str | None = None) -> CouncilConfig:
    config_id = config_id or os.getenv("IDEA_COUNCIL_CONFIG") or DEFAULT_CONFIG
    data = _apply_seat_edits(_read_yaml(config_path(config_id)))
    data["config_id"] = config_id
    return CouncilConfig.model_validate(data)


def list_configs() -> list[str]:
    return sorted(p.stem for p in CONFIG_DIR.glob("*.yaml"))


# --------------------------------------------------------------------------- families

# Ordered: first match wins. Patterns are matched against the lower-cased model id.
_FAMILY_PATTERNS: list[tuple[str, str]] = [
    (r"(^|/)openrouter/(free|auto)", "router:openrouter"),
    (r"^auto(:|$)|^fusion$", "router:local"),
    (r"glm|z-ai/|zhipu|chatglm", "zhipu"),
    (r"gemma|gemini|google/", "google"),
    (r"nemotron|nvidia/", "nvidia"),
    (r"llama|meta-llama/|meta/", "meta"),
    (r"qwen|qwq|alibaba/", "qwen"),
    (r"intellect|prime-intellect/", "prime-intellect"),
    (r"deepseek|particle-ai/", "deepseek"),  # Particle-1 is DeepSeek V4.1 Flash with more training (OpenRouter)
    (r"mistral|mixtral|codestral|magistral|devstral|ministral|pixtral", "mistral"),
    (r"gpt-oss|openai/|(^|/)gpt-|(^|/)o[134]-", "openai"),
    (r"claude|anthropic/", "anthropic"),
    (r"grok|x-ai/|xai", "xai"),
    (r"kimi|moonshot", "moonshot"),
    (r"command|cohere|aya", "cohere"),
    (r"phi-|microsoft/", "microsoft"),
    (r"lfm|liquid/", "liquid"),
    (r"flint|recursive/", "recursive"),
    (r"minimax", "minimax"),
    (r"hermes|nous", "nous"),
]


def model_family(model_id: str) -> str:
    mid = model_id.lower()
    for pattern, family in _FAMILY_PATTERNS:
        if re.search(pattern, mid):
            return family
    return mid.split("/")[0] if "/" in mid else mid.split("-")[0]


def diversity_warnings(cfg: CouncilConfig) -> list[str]:
    """Warn when two active seats share a model family (or use a random router)."""
    warnings: list[str] = []
    by_family: dict[str, list[str]] = {}
    for seat in cfg.active_seats():
        fam = seat.resolved_family()
        if fam.startswith("router:"):
            warnings.append(
                f"Seat '{seat.name}' uses a router ({seat.model}); its model family is unknown "
                "until it answers."
            )
        by_family.setdefault(fam, []).append(seat.name)
    for fam, names in by_family.items():
        if len(names) > 1 and not fam.startswith("router:"):
            warnings.append(f"Seats {', '.join(names)} share the '{fam}' model family.")
    return warnings


# --------------------------------------------------------------------------- estimates


def estimate_round_calls(cfg: CouncilConfig, first_round: bool) -> dict[str, Any]:
    """How many model calls one round costs: minimum, expected and worst case.

    Worst case adds one JSON-repair call per stage call and the configured retries plus
    one backup attempt for 10% of calls (rounded up); real numbers come from the call log.
    """
    s = len(cfg.active_seats())
    cap = cfg.budgets.max_challenges_per_round
    expected_challenges = min(cap, math.ceil(s / 2))
    parts = {
        "framing": 1 if first_round else 0,
        "critique": s,
        "peer_review": s if s >= 2 else 0,
        "novelty_check": 1,
        "challenges": expected_challenges,
        "researcher": 1 if expected_challenges else 0,
        "second_look": 1 if expected_challenges else 0,
        "synthesis": 1,
        "scope_check": 1,
    }
    expected = sum(parts.values())
    no_evidence = expected - parts["challenges"] - parts["researcher"] - parts["second_look"]
    minimum = no_evidence
    max_base = no_evidence + cap + (2 if cap else 0)  # the ruling and the second look at it
    worst = max_base * 2 + math.ceil(max_base * 0.1) * (cfg.budgets.max_retries + 1)
    return {"breakdown": parts, "min": minimum, "expected": expected, "worst_case": worst}


def estimate_session_calls(cfg: CouncilConfig, rounds: int | None = None) -> dict[str, Any]:
    rounds = rounds or cfg.budgets.max_rounds
    r1 = estimate_round_calls(cfg, True)
    rn = estimate_round_calls(cfg, False)
    min_rounds_to_exhaust = 1 + cfg.stop.quiet_rounds
    def total(key: str, n: int) -> int:
        return r1[key] + rn[key] * max(0, n - 1)
    return {
        "first_round": r1,
        "later_round": rn,
        "min_rounds_to_exhaust": min_rounds_to_exhaust,
        "to_exhaustion_expected": total("expected", min_rounds_to_exhaust),
        "max_rounds": rounds,
        "max_rounds_expected": total("expected", rounds),
        "max_rounds_worst_case": min(total("worst_case", rounds), cfg.budgets.max_calls_per_session),
    }


def config_summary(cfg: CouncilConfig) -> dict[str, Any]:
    """Safe to send to the UI: no keys, only whether a key is present."""
    return {
        "id": cfg.config_id,
        "name": cfg.name,
        "seats": [
            {
                "id": s.id, "name": s.name, "model": s.model, "provider": s.provider,
                "family": s.resolved_family(), "backup_model": s.backup_model,
                "temperature": s.temperature, "enabled": s.enabled,
            }
            for s in cfg.seats
        ],
        "chairman": {"model": cfg.chairman.model, "provider": cfg.chairman.provider},
        "researcher": {"model": cfg.researcher.model, "provider": cfg.researcher.provider},
        "providers": {
            name: {
                "kind": p.kind, "base_url": p.base_url, "enabled": p.enabled,
                "rpm_limit": p.rpm_limit, "max_calls_per_day": p.max_calls_per_day,
                "key_present": p.api_key() is not None, "key_env": p.api_key_env,
            }
            for name, p in cfg.providers.items()
        },
        "budgets": cfg.budgets.model_dump(),
        "stop": cfg.stop.model_dump(),
        "web_search": cfg.web_search.model_dump(),
        "diversity_warnings": diversity_warnings(cfg),
        "estimate": estimate_session_calls(cfg),
    }
