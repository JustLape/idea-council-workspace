"""What the author states as fact and what they ask must reach the council.

On 2026-12-23 a prompt of 3,383 characters with checked prices and five questions came out of the framing as 1,023
characters: the questions were gone and the facts had become claims to attack.
"""

import pytest

from backend.engine import prompts
from backend.engine.critique import lost_numbers, run_framing
from backend.engine.round import new_round, run_round
from backend.engine.schemas import FramingOut, SynthesisOut
from backend.llm.mock import MockLLM
from backend.report import render_report

IDEA = """Resell products on Amazon.de.
A Keepa plan costs EUR 49 a month. Amazon takes EUR 0.99 per item.
Is this worth trying?
Which numbers mean stop?"""


class Chairman(MockLLM):
    """Answers with fixed lists for the framing and, per round, for the author's questions."""

    def __init__(self, framing=None, answers=None):
        super().__init__()
        self.framing, self.by_round = framing or {}, answers or {}

    def _answer(self, stage, seat, rnd, text, req):
        out = super()._answer(stage, seat, rnd, text, req)
        if stage == "framing":
            return {**out, **self.framing}
        if stage == "synthesis" and rnd in self.by_round:
            return {**out, "answers": self.by_round[rnd]}
        return out


async def _framed(make_ctx, idea=IDEA, **kw):
    c = make_ctx(mock=Chairman(**kw))
    c.session.idea_original = idea
    await run_framing(c)
    return c


def _asked(c, stage, rnd=1):
    return [r.messages[-1]["content"] for r in c.mock.requests if r.meta["stage"] == stage and r.meta["round"] == rnd]


async def test_facts_and_questions_reach_the_critics_and_the_chairman(make_ctx):
    c = await _framed(make_ctx)
    s = c.session
    facts = [(i.id, i.status, i.text) for i in s.ledger.items if i.kind == "user_fact"]
    assert facts == [("F1", "validated", "A Keepa plan costs EUR 49 a month."),
                     ("F2", "validated", "Amazon takes EUR 0.99 per item.")]
    assert s.author_questions == ["Is this worth trying?", "Which numbers mean stop?"]
    assert s.warnings == []

    await run_round(c, new_round(c))
    for stage in ("critique", "synthesis"):
        asked = _asked(c, stage)
        assert asked and all("F2 [USER FACT, validated] Amazon takes EUR 0.99 per item." in p for p in asked)
        assert all("- Q2: Which numbers mean stop?" in p for p in asked)
    # the judges of single points see the facts, but their measured prompts get no new instructions
    for stage in ("novelty", "judge"):
        assert _asked(c, stage) and all("THE AUTHOR'S QUESTIONS" not in p for p in _asked(c, stage))


async def test_every_question_shows_its_latest_answer_or_that_there_is_none(make_ctx):
    c = await _framed(make_ctx, answers={1: [{"id": "Q1", "answer": "Not yet."}],
                                         2: [{"id": "Q1", "answer": "Yes, with EUR 50."}]})
    await run_round(c, new_round(c))
    await run_round(c, new_round(c))
    s = c.session
    assert [(a.answer, a.round) for a in s.answers] == [("Yes, with EUR 50.", 2), ("", 0)]
    report = render_report(s)
    assert "1. **Is this worth trying?** Yes, with EUR 50. (round 2)" in report
    assert "2. **Which numbers mean stop?** *No answer.*" in report
    assert report.index("Verdict on your idea") < report.index("Your questions, answered") < report.index("Final proposal")


async def test_without_questions_nobody_is_asked_for_answers(make_ctx):
    c = await _framed(make_ctx, idea="A map of outdoor pull-up bars with photos.")
    await run_round(c, new_round(c))
    (asked,) = _asked(c, "synthesis")
    assert '"answers"' not in asked and "8. answers" not in asked
    assert prompts.synthesis_example(c.session) == prompts.SYNTHESIS_EXAMPLE
    assert c.session.answers == [] and "Your questions" not in render_report(c.session)


async def test_a_number_that_the_framing_drops_is_reported(make_ctx):
    c = await _framed(make_ctx, framing={"facts": ["A Keepa plan costs EUR 49 a month."]})
    (warning,) = c.session.warnings
    assert "leaves out these numbers from your text: 0.99." in warning
    assert warning in render_report(c.session)


@pytest.mark.parametrize("original, kept, lost", [
    ("165,000 sellers, 44 percent", "165000 sellers (44%)", []),       # another way to write the same number
    ("EUR 25 each on 23 December 2026", "EUR 25.00, 2026-12-23", []),
    ("10. Buy a batch\n11) Sell it", "Buy a batch and sell it", []),   # list markers
    ("about 5 hours a week", "about five hours a week", []),           # single digits are often spelled out
    ("costs 39 a month and 0.99 an item, 39 again", "costs money", ["39", "0.99"]),
    ("under EUR 100,000 a year, 165,000 sellers", "under EUR 100k a year, 165 thousand sellers", []),
    ("weighs 400,000 g", "weighs 400 kg", ["400,000"]),
])
def test_lost_numbers(original, kept, lost):
    assert lost_numbers(original, kept) == lost


@pytest.mark.parametrize("sent", [
    [{"id": "Q1", "answer": "Yes."}, {"id": "Q2", "answer": "No."}],
    [{"id": 1, "answer": "Yes."}, {"id": "question 2", "answer": "No."}],
    {"Q1": "Yes.", "Q2": "No."},
    ["Yes.", "No."],
])
def test_answers_are_read_in_any_usual_shape(sent):
    out = SynthesisOut(verdict="pivot", revised_proposal="P", answers=sent)
    assert [(a.id, a.answer) for a in out.answers] == [("Q1", "Yes."), ("Q2", "No.")]


@pytest.mark.parametrize("sent", [None, "", [], [{"id": "Q1"}], [None], 7])
def test_bad_answers_never_cost_the_whole_synthesis(sent):
    assert SynthesisOut(verdict="pivot", revised_proposal="P", answers=sent).answers == []


@pytest.mark.parametrize("sent, kept", [
    ("Fees are 8 to 15 percent, plus EUR 0.99, plus shipping.", ["Fees are 8 to 15 percent, plus EUR 0.99, plus shipping."]),
    (["No other app covers this city.", "None of the 3 tests failed."],
     ["No other app covers this city.", "None of the 3 tests failed."]),
    (["none"], []), (["N/A."], []), (["-"], []), (None, []),
])
def test_only_an_empty_answer_counts_as_no_facts(sent, kept):
    assert FramingOut(title="T", neutral_idea="N", goal="G", target_user="U", facts=sent).facts == kept
