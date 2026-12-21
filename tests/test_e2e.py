"""End-to-end on the mock LLM (no network): 3 rounds, then the exhaustion stop."""

import asyncio
import re

from backend.engine.loop import Runner, apply_user_input
from backend.engine.schemas import UserInput
from backend.llm.mock import MockLLM
from backend.report import render_report


async def test_auto_mode_runs_three_rounds_and_stops_exhausted(make_ctx):
    c = make_ctx("lean")
    await Runner(c).run()
    s = c.session
    assert s.state == "exhausted", (s.state, s.stop_evidence, s.error)
    assert len(s.rounds) == 3
    assert s.rounds[0].new_medium_plus > 0
    assert [r.new_medium_plus for r in s.rounds[1:]] == [0, 0]
    assert "rounds 2-3 produced 0 new points" in s.stop_evidence
    # each round critiqued the then-current proposal
    assert [r.proposal_version for r in s.rounds] == [1, 2, 3]
    assert s.calls_used == c.gw.session_calls == len(c.gw.records)

    report = render_report(s)
    assert "Exhausted" in report and "Stop reason, with evidence" in report
    # every point in the report has evidence or is labelled unverified
    for block in re.findall(r"^- \*\*P\d+\*\*.*?(?=^- \*\*P|\Z|^#)", report, re.M | re.S):
        assert "evidence:" in block and re.search(r"Evidence \(\w+\): (?!\(none given\)).+|unverified", block)


async def test_full_council_also_exhausts(make_ctx):
    c = make_ctx("council")
    await Runner(c).run()
    assert c.session.state == "exhausted", c.session.stop_evidence


async def test_step_mode_pauses_and_user_facts_take_priority(make_ctx):
    c = make_ctx("lean", mode="step")
    await Runner(c).run()
    s = c.session
    assert s.state == "awaiting_input" and len(s.rounds) == 1
    assert s.open_questions and s.proposals[-1].decision == "pending"

    apply_user_input(s, UserInput(after_round=1, answers=[{"question": s.open_questions[0], "answer": "Vilnius"}],
                                  facts=["I already have 200 followers who train outdoors"], proposal_decision="reject"))
    assert [i.id for i in s.ledger.items if i.kind == "user_fact"] == ["F1", "F2"]
    assert s.proposals[-1].decision == "rejected" and s.current_proposal().version == 1

    await Runner(c).run()
    assert len(s.rounds) == 2
    critique_prompt = next(r for r in reversed(c.mock.requests) if r.meta.get("stage") == "critique")
    text = critique_prompt.messages[-1]["content"]
    assert "USER FACT" in text and "Vilnius" in text and "200 followers" in text


async def test_budget_stop_is_reported(make_ctx):
    c = make_ctx("lean", max_calls_per_session=20)
    await Runner(c).run()
    s = c.session
    assert s.state == "budget" and "budget" in s.stop_evidence
    assert s.calls_used <= 20


async def test_stop_button_marks_round_partial(make_ctx):
    class SlowMock(MockLLM):
        async def complete(self, req):
            await asyncio.sleep(0.01)
            return await super().complete(req)

    c = make_ctx("lean", mock=SlowMock())
    runner = Runner(c)
    task = asyncio.create_task(runner.run())
    while not c.session.rounds:
        await asyncio.sleep(0.005)
    runner.stop_requested = True
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert c.session.state == "stopped"
    assert c.session.rounds[-1].status == "partial"


async def test_max_rounds_stop_explains_why_not_exhausted(make_ctx):
    c = make_ctx("lean")
    c.session.max_rounds = 1
    await Runner(c).run()
    assert c.session.state == "max_rounds" and "Not exhausted" in c.session.stop_evidence
