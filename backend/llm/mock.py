"""A deterministic fake LLM for tests and `--mock` runs. Makes no network calls.

Scenario "exhaust": round 1 yields distinct points; later rounds only rephrase them
(plus one new low-severity point in round 2), so the council stops as exhausted after
round 3. Failures can be injected per (stage, seat, round) or per model.
"""

from __future__ import annotations

import json
import re
import zlib

from .types import LLMError, LLMRequest, LLMResponse

POOL = [
    ("risk", "high", "Most outdoor pull-up bars are already mapped in OpenStreetMap and Calisthenics Parks, so the map adds little.",
     "reasoning", "Existing maps cover the same locations; the app must beat them on freshness.", "Count bars in the home city on OSM vs. a walk."),
    ("risk", "fatal", "It is impossible to keep user-submitted bar locations accurate without moderators in every city.",
     "reasoning", "Crowd data decays: bars are removed, parks close; one student cannot moderate globally.", "Check 20 submitted spots after a month."),
    ("risk", "medium", "Weekly active use will be low because people visit the same nearby bar every time.",
     "reasoning", "Habitual users need the map once, then never again.", "Interview 10 calisthenics athletes about how they find bars."),
    ("opportunity", "medium", "Travelling athletes need bar locations in unfamiliar cities and would pay a small fee.",
     "calculation", "Assume 2% of 5,000 monthly travellers pay EUR 3: 0.02*5000*3 = EUR 300/month.", "Post a paywalled city guide and count purchases."),
    ("risk", "high", "Photo uploads create moderation and privacy problems because faces and children appear in parks.",
     "reasoning", "Playground photos may show minors; app stores require reporting tools.", "Review 50 park photos for faces."),
    ("alternative", "medium", "A curated Instagram account or Google My Maps list could reach the goal without building an app.",
     "reasoning", "Zero build cost; tests demand before coding.", "Publish a My Maps list for one city and track views."),
    ("risk", "medium", "Offline maps and GPS accuracy are hard to get right for a single student developer.",
     "calculation", "Map SDK integration ~40h, offline tiles ~60h, testing ~30h: ~130h total.", "Prototype offline tiles in a weekend."),
    ("opportunity", "low", "Local gyms could sponsor nearby bars to advertise outdoor training classes.",
     "reasoning", "Gyms want local reach; sponsorship is a known model.", "Email 5 local gyms with a one-page offer."),
    ("question", "medium", "Do ratings of bars actually change behaviour, or do users ignore them?",
     "experiment", "Unknown; needs testing.", "A/B test showing ratings vs. not to 40 users."),
    ("risk", "high", "Cold start: an empty map in a new city drives users away before they contribute.",
     "reasoning", "Network effects require seeded data per city.", "Seed one city with 30 bars and measure 2-week retention."),
    ("alternative", "low", "Partner with city councils who already publish outdoor fitness equipment datasets.",
     "source", "Some cities publish open data on fitness equipment (unverified).", "Search 5 city open-data portals."),
    ("risk", "medium", "Monetisation through ads will not cover map API costs at small scale.",
     "calculation", "10,000 map loads/month free tier; beyond that ~EUR 5 per 1,000 loads (unverified).", "Price three map providers."),
]


def _h(s: str) -> int:
    return zlib.crc32(s.encode())


def _point(idx: int, rephrase: int = 0, severity: str | None = None) -> dict:
    t, sev, claim, et, ev, test = POOL[idx % len(POOL)]
    if rephrase:
        claim = "Again, " + claim[0].lower() + claim[1:].rstrip(".") + " too."
    return {"type": t, "claim": claim, "reasoning": f"Because {ev.lower()}", "severity": severity or sev,
            "confidence": 0.7, "targets": ["A1"], "evidence_type": et, "evidence": ev, "cheapest_test": test}


class MockLLM:
    costs_money = False

    def __init__(self, fail_plan: dict | None = None, fail_models: set[str] | dict[str, str] | None = None,
                 grades: dict[str, str | None] | None = None, drift: dict[int, str] | None = None,
                 grounds: dict[str, str] | None = None):
        """fail_plan: {(stage, seat, round): ["rate_limit" | "server" | "garbage" | "auth" | "quota", ...]}
        consumed one entry per attempt. fail_models: models that always fail (a set = server error; a dict maps model -> error kind).
        grades: {text in the claim: severity the novelty judge gives it}; other points get "fatal", which never
        lowers the critic's severity. By default one point is graded down, so a demo shows it.
        drift: {round: "different_user" | ...}: rounds in which the scope check drops the revision.
        grounds: {text in the reason: "people_or_world" | ...}: what the second look says a reason stands on, else "plan"."""
        self.drift = drift or {}
        self.grounds = grounds or {}
        self.grades = {"Photo uploads": "medium"} if grades is None else grades
        self.fail_plan = {k: list(v) for k, v in (fail_plan or {}).items()}
        self.fail_models = dict(fail_models) if isinstance(fail_models, dict) else set(fail_models or ())
        self.requests: list[LLMRequest] = []

    async def complete(self, req: LLMRequest) -> LLMResponse:
        self.requests.append(req)
        m = req.meta
        stage, seat, rnd = m.get("stage", ""), m.get("seat", ""), m.get("round", 0)
        if req.model in self.fail_models:
            kind = self.fail_models[req.model] if isinstance(self.fail_models, dict) else "server"
            if kind == "unavailable":
                raise LLMError("unavailable", f"mock 400: {req.model} DEGRADED function cannot be invoked", 400)
            if kind == "upstream_busy":
                raise LLMError("upstream_busy", f"mock 429: {req.model} temporarily rate-limited upstream", 429)
            raise LLMError("server", f"mock: {req.model} is down", 503)
        plan = self.fail_plan.get((stage, seat, rnd))
        if plan:
            action = plan.pop(0)
            if action == "rate_limit":
                raise LLMError("rate_limit", "mock 429", 429, retry_after=0)
            if action == "server":
                raise LLMError("server", "mock 502", 502)
            if action == "auth":
                raise LLMError("auth", "mock 401", 401)
            if action == "timeout":
                raise LLMError("timeout", "mock: no answer within 180s")
            if action == "truncated":
                raise LLMError("truncated", "model returned no text (finish_reason=length)", 200)
            if action == "upstream_busy":
                raise LLMError("upstream_busy", "mock 429: temporarily rate-limited upstream", 429)
            if action == "unavailable":
                raise LLMError("unavailable", "mock 400: DEGRADED function cannot be invoked", 400)
            if action == "quota":
                raise LLMError("quota", "mock 429: free-models-per-day limit", 429)
            if action == "garbage":
                return LLMResponse(content="Sorry, here are my thoughts without any JSON.", answered_model=req.model)
        last = next(
            msg["content"] for msg in reversed(req.messages)
            if msg["role"] == "user" and not msg["content"].startswith("Your previous reply")
        )
        body = self._answer(stage, seat, rnd, last, req)
        return LLMResponse(content=json.dumps(body), answered_model=req.model, prompt_tokens=len(last) // 4,
                           completion_tokens=200)

    def _answer(self, stage: str, seat: str, rnd: int, text: str, req: LLMRequest) -> dict:
        if stage == "framing":
            idea = text.partition("\nIDEA\n")[2].partition("\n\nReturn JSON")[0]
            own = [t.strip() for t in re.findall(r"[^.?!\n]+(?:[.](?=\d)[^.?!\n]+)*[.?!]?", idea) if t.strip()]
            return {"facts": [t for t in own if re.search(r"\d", t) and not t.endswith("?")],
                    "questions": [t for t in own if t.endswith("?")], "title": "Outdoor pull-up bar map", "neutral_idea":
                    "A student proposes a mobile app that shows outdoor pull-up bars on a map, with user-submitted photos and ratings.",
                    "goal": "Help people find places to train outdoors", "target_user": "Calisthenics athletes",
                    "claims": ["People struggle to find pull-up bars", "Photos and ratings help choose a bar"],
                    "assumptions": ["Users will submit and update locations", "Enough people train outdoors weekly"]}
        if stage == "critique":
            base = _h(seat) % len(POOL)
            if rnd == 1:
                return {"points": [_point(base), _point(base + 6)]}
            pts = [_point(base, rephrase=1), _point(base + 6, rephrase=1)]
            if rnd == 2 and _h(seat) % 3 == 0:
                pts.append({**_point(base + 3, severity="low"), "claim": f"Seat {seat} notes a minor naming issue for the app store listing."})
            return {"points": pts}
        if stage == "review":
            labels = re.findall(r"\[(X\d+)\]", text)
            labels = sorted(set(labels), key=lambda x: _h(seat + x))
            new = [_point(11, severity="medium")] if rnd == 1 and _h(seat) % 2 == 0 else []
            return {"ranking": labels, "duplicates": [], "weak_evidence": labels[-1:], "new_points": new}
        if stage == "novelty":
            from ..engine.novelty import similarity  # local import: mock only
            prior = re.findall(r"^- (P\d+) \[[^\]]*\] (.+)$", text, re.M)
            cands = re.findall(r"^- (N\d+): \[[^\]]*\] (.+?) \| evidence", text, re.M)
            out, kept = [], []
            for label, claim in cands:
                dup = next((pid for pid, pc in prior if similarity(claim, pc) >= 0.6), None)
                dup = dup or next((kl for kl, kc in kept if similarity(claim, kc) >= 0.6), None)
                grade = next((v for k, v in self.grades.items() if k.lower() in claim.lower()), "fatal")
                kinds = {"fatal": "idea", "high": "core_plan", "medium": "one_part", "low": "detail"}
                out.append({"label": label, "verdict": "duplicate" if dup else "new", "duplicate_of": dup,
                            "reason": "rephrasing" if dup else "new mechanism",
                            "what_changes": "One part of the plan or the verdict.",
                            "change_kind": kinds.get(grade, grade)})
                if not dup:
                    kept.append((label, claim))
            return {"judgments": out}
        if stage.startswith("challenge"):
            return {"strongest_case": "Seed data from open datasets and let users flag removed bars.",
                    "how": "Import OSM fitness_station nodes; add a 'bar missing' button.",
                    "conditions": "Works where OSM coverage is good.", "confidence_it_can_be_done": 0.6}
        if stage == "judge":
            labels = sorted(set(re.findall(r"\[(Y\d+)\]", text)))
            findings = ["flaw", "false", "undecided", "suggestion", "missing_detail"]
            fails = ["The first users find an empty map and leave.", "nothing", "Unknown.", "nothing", "nothing"]
            return {"judgments": [
                {"label": lb, "if_built_as_written": fails[i % 5], "finding": findings[i % 5],
                 "rationale": "Weighed objection vs challenge.",
                 "evidence_type": "reasoning", "evidence": "Step 1 ... Step 2 ...",
                 "what_would_settle_it": "Interview 10 target users.", "settleable_by_desk_research": False}
                for i, lb in enumerate(labels)]}
        if stage == "second_look":
            return {"reasons": [{"label": lb, "check": "Put the two steps of the plan next to each other.",
                                 "stands_on": next((g for t, g in self.grounds.items() if t in why), "plan")}
                                for lb, why in re.findall(r"^(Z\d+): (.*)$", text, re.M)]}
        if stage == "audition_judge":
            labels = sorted(set(re.findall(r"^\[(C\d+)\]$", text, re.M)), key=lambda x: _h(seat + x))
            return {"ranking": labels, "comments": [{"label": lb, "strength": "specific", "weakness": "no numbers"}
                                                    for lb in labels[:1]]}
        if stage == "synthesis":
            v = int((re.search(r"CURRENT PROPOSAL \(v(\d+)\)", text) or [0, 1])[1])
            return {"verdict": "pivot" if v == 1 else "pursue", "confidence": 0.6,
                    "verdict_rationale": "Demand is unproven." if v == 1 else "One seeded city is cheap to test.",
                    "idea_verdict": "pivot", "idea_confidence": 0.7,
                    "idea_rationale": "As written it needs users in every city at once; start with one.",
                    "other_directions": ["A yearly safety inspection of outdoor bars, sold to city councils"] if v == 1 else [],
                    "top_risks": [{"label": "P001", "risk": "Cold start", "evidence": "reasoning", "status": "confirmed"}],
                    "strongest_case": "Travelling athletes have a real need.",
                    "refuted_objections": [], "ledger_updates": [{"id": "A1", "status": "open", "note": "untested"}],
                    "new_assumptions": [] if v > 1 else ["One city can be seeded by hand"],
                    "revised_proposal": f"A student proposes a pull-up bar map seeded from open data for one city (revision {v + 1}). "
                                        "Users flag missing bars. Photos are moderated.",
                    "change_summary": ["Seed from open data", "Start with one city"],
                    "answers": [{"id": q, "answer": "Demo answer: try it in one city first and count the visitors."}
                                for q in re.findall(r"^- (Q\d+): ", text, re.M)],
                    "questions_for_user": ["Which city do you live in?"]}
        if stage == "scope":
            kind = self.drift.get(rnd, "same_idea")
            return {"author_builds": "A map of outdoor pull-up bars for athletes.",
                    "revision_builds": "A map of outdoor pull-up bars for athletes." if kind == "same_idea"
                    else f"An advertising network for gyms (round {rnd}).",
                    "difference": "It starts with one city." if kind == "same_idea" else "It now sells adverts to gyms.",
                    "scope": kind}
        return {}
