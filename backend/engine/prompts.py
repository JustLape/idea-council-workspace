"""Prompt text for every stage. Each stage asks for one JSON object and shows its shape."""

from __future__ import annotations

from .schemas import SEVERITY_RANK, Point, Session

MAX_PRIOR_CHARS = 14000

BASE_RULES = """Rules for everything you write:
- Be specific: name the mechanism, actor, number or situation. No generic advice.
- Back every point with evidence: step-by-step reasoning, explicit arithmetic, a source, or a concrete experiment.
- Never present an unsourced fact (a statistic, a price, a competitor's numbers) as verified. If you have no source, say "unverified" in the evidence and use evidence_type "reasoning" or "experiment".
- Facts marked USER FACT come from the idea's author and override model assumptions.
- Reply with ONE JSON object only: no prose before or after it, no code fences."""

POINT_SHAPE = """{
      "type": "risk | opportunity | alternative | question",
      "claim": "one sentence",
      "reasoning": "why this is true, step by step",
      "severity": "low | medium | high | fatal",
      "confidence": 0.0-1.0,
      "targets": ["A1", "C2"],
      "evidence_type": "reasoning | calculation | source | experiment",
      "evidence": "the actual argument, arithmetic (show each step) or citation",
      "cheapest_test": "how the author could check this in under a week",
      "sources": [{"url": "https://...", "quote": "short quote"}]
    }"""

SEVERITY_SCALE = """Severity scale: judge a point by what changes if it is true.
- fatal: the idea should be dropped or rebuilt from scratch.
- high: it changes the verdict, the goal, the target user or the core plan (what is built, for whom, from which data).
- medium: it changes one significant part of the plan: a feature, or the budget or timeline by a lot.
- low: a detail the builder can settle while building (a library, a setting, a limit, a header, an edge case)."""

CHANGE_KINDS = """change_kind: the biggest thing that changes if the point is true.
- idea: the idea should be dropped or rebuilt from scratch.
- verdict: it alone flips the decision between pursue, pivot and kill.
- goal: the author should aim at a different goal.
- target_user: the plan serves the wrong user, or its main user does not need it.
- core_plan: a different product should be built, the main product is unnecessary, or its main data or value does not hold.
- one_part: the product stays the same product, and one feature, field, process, channel, metric, cost or date is fixed, added or removed.
- detail: a setting, limit, wording or edge case to settle while building.
- nothing: no change is needed.
Alarming wording does not make a change bigger. If fixing one part answers the point, it is one_part, however serious that part is. If your sentence says a different or smaller product would do the job, it is core_plan, not one_part."""

RULINGS = """1. if_built_as_written: what concretely fails, and for whom, if the author builds the CURRENT PROPOSAL exactly as it is written, not an improved version of it. Write "nothing" if nothing fails.
2. evidence: what shows that: a line of the proposal, arithmetic (each step) or a source.
3. finding: the one that matches your own two sentences.
- flaw: something the proposal says, promises or relies on fails, and your evidence shows it: numbers that do not add up, parts that contradict each other, a step that cannot work, a promise it cannot keep. It stays a flaw when a good fix exists: name the fix in the rationale.
- missing_detail: the proposal leaves something open (a step, a cost, an owner, a limit) that the author can add without changing the plan.
- suggestion: another way, an extra, a different focus or a better version. The proposal works without it.
- false: the objection is wrong about the proposal: its facts, arithmetic or reading are wrong, or the proposal already handles it. "Impossible for anyone" is also false when there is one concrete way to do it.
- undecided: it depends on a fact outside the proposal (what people will do or pay, what others offer, what a law says) that you can neither derive nor cite.
"The proposal does not mention X" is not a flaw by itself: show what fails without X, or pick missing_detail or suggestion. An outside fact that only sounds likely is not evidence: pick undecided."""

LATE_ROUND = ("This is a late round and the proposal is already detailed. Raise ONLY points of severity "
              "high or fatal on the scale above. Do not raise implementation details and do not propose "
              "extra services, infrastructure or settings. ")

VERDICTS = ("pursue = worth building as written, with normal fixes along the way; pivot = worth it only after "
            "changing what is built, for whom, or from which data; kill = not worth building even then")

SCOPE_RULE = """SCOPE: the revised proposal must still be THE AUTHOR'S IDEA (v1): the same main thing, for the same people, for the same goal. You may make it smaller, simpler, cheaper or safer: fewer features, one place first, a web page instead of an app, other data, a manual first version, adverts or sponsors on the same product. You may not turn it into another product, a service for other users, or a business built around other customers, nor add one beside it as a second track, even if that looks better, unless the author's own input asks for it. Put such a direction into other_directions instead: what, for whom, and why it may be better. The author decides about it. An independent check compares the revised proposal with the author's idea and drops it if it became something else."""

SCOPE_KINDS = """scope: is the revision still the author's idea?
- same_idea: the same main thing for the same people. It stays the same idea when it is smaller, simpler, cheaper or safer: fewer features, one place first, a web page instead of an app, other data, a manual first version, or another way to earn, such as adverts or sponsors on a product for the same people.
- different_user: it now mainly serves other people, or its main work is selling a service to other customers.
- different_product: the main thing it builds is another one.
- different_goal: it no longer aims at the author's goal.
Example: the author wants an app where neighbours lend each other tools. A web page for one street, or a shared paper list to start with: same_idea. Lending software sold to housing companies: different_user. A tool rental shop: different_product. What the author asks for in their own input counts as the author's idea."""

UNCHANGED = "UNCHANGED"  # what the chairman returns instead of a proposal when the plan is locked

FRAMING_EXAMPLE = """{
  "title": "3-6 word title",
  "neutral_idea": "The author proposes ... (third person, neutral, complete)",
  "goal": "the underlying goal",
  "target_user": "who it is for",
  "claims": ["what the proposal asserts will be true"],
  "assumptions": ["what must be true for it to work but is not yet shown"],
  "facts": ["what the author states as known or checked, with its numbers ([] if nothing)"],
  "questions": ["what the author asks the council to decide ([] if nothing)"]
}"""

CRITIQUE_EXAMPLE = "{\n  \"points\": [\n    " + POINT_SHAPE + "\n  ]\n}"

REVIEW_EXAMPLE = """{
  "ranking": ["X03", "X01", "X02"],
  "duplicates": [{"label": "X02", "duplicate_of": "X01"}],
  "weak_evidence": ["X02"],
  "new_points": [ """ + POINT_SHAPE + """ ]
}"""

NOVELTY_EXAMPLE = """{
  "judgments": [
    {"label": "N01", "verdict": "new | duplicate", "duplicate_of": "P004 or N02 or null", "reason": "what is materially new, or what it repeats", "what_changes": "what in the plan or verdict changes if this is true", "change_kind": "idea | verdict | goal | target_user | core_plan | one_part | detail | nothing"}
  ]
}"""

CHALLENGE_EXAMPLE = """{
  "strongest_case": "the strongest serious argument that it CAN be done or does NOT fail",
  "how": "concrete steps, workarounds, precedents",
  "conditions": "under which conditions this case holds",
  "confidence_it_can_be_done": 0.0-1.0
}"""

JUDGMENT_EXAMPLE = """{
  "judgments": [
    {
      "label": "X01",
      "if_built_as_written": "what concretely fails, and for whom; or: nothing",
      "evidence_type": "reasoning | calculation | source | experiment",
      "evidence": "the line of the proposal, the arithmetic (step by step) or the source that shows it",
      "finding": "flaw | missing_detail | suggestion | false | undecided",
      "rationale": "why, weighing the objection against the challenge",
      "sources": [{"url": "https://...", "quote": "short quote"}],
      "what_would_settle_it": "the evidence or experiment that would settle it",
      "settleable_by_desk_research": true
    }
  ]
}"""

SECOND_LOOK = """Somebody read a project plan and wrote down why it would fail. Below are only these reasons, one per label. You do not see the plan, and you do not have to say whether a reason is right. Say what each reason stands on.

For each reason write, in this order:
1. check: the quickest way to find out whether it is true, in one sentence. For example: put steps 3 and 5 of the plan next to each other; do the sum; read the licence; ask ten customers; count the shops in one town.
2. stands_on, exactly one of:
- "plan": things that the plan says contradict each other, or its own numbers, dates or steps do not add up.
- "rule": a law, a licence, or the documentation of a technology or service settles it.
- "left_out": the plan does not say, name or include something, and somebody could simply add it.
- "people_or_world": it holds only if people do, want, know or pay something, or if things out there are as many, as good, as common or as expensive as the reason says.
If a reason stands on more than one of these, take the one it cannot do without.

Examples from another plan, renting out umbrellas from machines:
- "The plan pays 200 for a machine and earns 0.05 per day with it, so it never pays off within the two years it is meant to stand.": plan.
- "The payment service forbids storing card numbers, and the plan stores them.": rule.
- "The plan has no process for broken machines.": left_out.
- "Without an advertisement nobody notices the machines.": people_or_world."""

SECOND_LOOK_EXAMPLE = """{
  "reasons": [
    {
      "label": "Z01",
      "check": "the quickest way to find out whether the reason is true",
      "stands_on": "plan | rule | left_out | people_or_world"
    }
  ]
}"""

SYNTHESIS_EXAMPLE = """{
  "verdict": "kill | pivot | pursue",
  "confidence": 0.0-1.0,
  "verdict_rationale": "why",
  "idea_verdict": "kill | pivot | pursue: on the author's own idea (v1)",
  "idea_confidence": 0.0-1.0,
  "idea_rationale": "why, addressed to the author",
  "top_risks": [{"label": "P004", "risk": "...", "evidence": "...", "status": "confirmed | unresolved | open"}],
  "strongest_case": "the strongest honest case for the idea",
  "refuted_objections": [{"label": "P007", "objection": "...", "why_refuted": "..."}],
  "ledger_updates": [{"id": "A2", "status": "validated | invalidated | open", "note": "based on P004"}],
  "new_assumptions": ["assumptions the revised proposal now relies on"],
  "revised_proposal": "the complete improved proposal text (not a diff)",
  "change_summary": ["what changed vs the previous version and why"],
  "other_directions": ["a different product, user or business: what, for whom, why it may be better (max 3, [] if none)"],
  "questions_for_user": ["only questions the council cannot answer itself (max 5)"]
}"""


def synthesis_example(s: Session) -> str:
    """Asks for answers only if the author asked something."""
    return (SYNTHESIS_EXAMPLE.removesuffix("\n}") + ',\n  "answers": [{"id": "Q1", "answer": "the direct answer"}]\n}'
            if s.author_questions else SYNTHESIS_EXAMPLE)


SCOPE_EXAMPLE = """{
  "author_builds": "one sentence: what the author's idea builds, and for whom",
  "revision_builds": "one sentence: what the revision mainly builds, for whom, and who pays",
  "difference": "the biggest difference between the two sentences",
  "scope": "same_idea | different_user | different_product | different_goal"
}"""


def sys_msg(role_text: str) -> dict:
    return {"role": "system", "content": f"{role_text.strip()}\n\n{BASE_RULES}"}


def user_msg(text: str) -> dict:
    return {"role": "user", "content": text}


# ------------------------------------------------------------------ context blocks


def ledger_block(s: Session) -> str:
    lines = [f"Goal: {s.ledger.goal}", f"Target user: {s.ledger.target_user}"]
    for item in s.ledger.items:
        tag = "USER FACT" if item.kind == "user_fact" else item.kind
        note = f" ({item.note})" if item.note else ""
        lines.append(f"- {item.id} [{tag}, {item.status}] {item.text}{note}")
    return "IDEA LEDGER\n" + "\n".join(lines)


def proposal_block(s: Session) -> str:
    p = s.current_proposal()
    text = p.text if p else s.idea_neutral
    version = p.version if p else 1
    return f"CURRENT PROPOSAL (v{version})\n{text}"


def author_block(s: Session) -> str:
    """The author's own idea, shown next to the council's version once the two differ."""
    cur = s.current_proposal()
    if cur is None or cur.version == 1:
        return ""
    return (f"THE AUTHOR'S IDEA (v1)\n{s.proposals[0].text}\n"
            "(The current proposal below is the council's improved version of it. It must stay this idea.)")


def _point_line(p: Point) -> str:
    status = p.status if p.status != "open" else "open"
    return f"- {p.id} [{p.type}/{p.severity}, {status}] {p.claim}"


def prior_points_block(s: Session, exclude_round: int | None = None) -> str:
    """All accepted points from earlier rounds; trimmed to fit if large."""
    pts = [p for p in s.accepted_points() if p.round != exclude_round]
    if not pts:
        return "POINTS ALREADY RAISED\n(none yet)"
    pts.sort(key=lambda p: (-SEVERITY_RANK[p.severity], p.id))
    lines, used, dropped = [], 0, 0
    for p in pts:
        line = _point_line(p)
        if used + len(line) > MAX_PRIOR_CHARS and SEVERITY_RANK[p.severity] < 2:
            dropped += 1
            continue
        lines.append(line)
        used += len(line)
    if dropped:
        lines.append(f"- ... plus {dropped} more low/medium points (omitted to save space)")
    return "POINTS ALREADY RAISED (do not repeat or rephrase these)\n" + "\n".join(lines)


def user_input_block(s: Session) -> str:
    if not s.user_inputs:
        return ""
    out = []
    for ui in s.user_inputs:
        for qa in ui.answers:
            out.append(f"- Q: {qa.get('question', '')}\n  A (USER FACT): {qa.get('answer', '')}")
        out.extend(f"- USER FACT: {f}" for f in ui.facts)
        if ui.notes:
            out.append(f"- Author's note: {ui.notes}")
    return "INPUT FROM THE AUTHOR (takes priority over model assumptions)\n" + "\n".join(out) if out else ""


def context(s: Session, round_no: int) -> str:
    parts = [author_block(s), proposal_block(s), ledger_block(s), user_input_block(s)]
    if round_no > 1:
        parts.append(prior_points_block(s, exclude_round=round_no))
    return "\n\n".join(p for p in parts if p)


def questions_block(s: Session) -> str:
    """The author's questions, for those who help to answer them. Judges of single points do not need them."""
    return "".join(["\n\nTHE AUTHOR'S QUESTIONS TO THE COUNCIL (points that help to answer them are worth most)"]
                   + [f"\n- Q{n}: {q}" for n, q in enumerate(s.author_questions, 1)]) if s.author_questions else ""


# ------------------------------------------------------------------ stages


def framing(idea: str) -> list[dict]:
    return [
        sys_msg("You prepare ideas for an independent review panel. You are precise and neutral."),
        user_msg(
            "Rewrite the idea below in the neutral third person (\"The author proposes ...\"), "
            "keeping every concrete detail but removing first-person language, enthusiasm and "
            "hints about who wrote it. Then extract the Idea Ledger: the underlying goal, the "
            "target user, the key claims the idea makes, and the key assumptions it depends on "
            "(3-8 of each, one sentence each).\n"
            "The panel never sees the text below, only what you return. So return two more lists:\n"
            "- facts: everything the author states as known, checked or already true: prices, fees, rules, numbers, test "
            "results, what others offer. One sentence each, as close to the author's words as possible, with every number, "
            "date and source. Leave none out and add none; join related ones if there are more than 25. Hopes, plans and "
            "forecasts are claims. What the author calls unchecked or assumed is an assumption.\n"
            "- questions: everything the author asks the panel to decide, complete, one entry each, in the author's order.\n\n"
            f"IDEA\n{idea}\n\nReturn JSON shaped like:\n{FRAMING_EXAMPLE}"
        ),
    ]


def critique(s: Session, round_no: int, role_prompt: str, late: bool = False) -> list[dict]:
    later = (
        "This is a later round. Only add points that are MATERIALLY NEW compared with the "
        "points already raised: a new mechanism, a new risk, new evidence or a new alternative. "
        "Rephrasing an existing point does not count. Focus on the current proposal version. "
        "If you have nothing materially new, return fewer points (minimum 1, and say so in its reasoning).\n"
        if round_no > 1 else ""
    )
    if late:
        later += (LATE_ROUND + "If you have no such point, return one point of severity low that says so.\n")
    return [
        sys_msg(role_prompt),
        user_msg(
            f"{context(s, round_no)}{questions_block(s)}\n\nTASK\nCritique the current proposal from your role. "
            f"{later}Give 2-5 points. Each point's targets list the ledger IDs it attacks or supports. "
            "If you think the author should build something else, or for someone else, say so in one point of "
            "type alternative.\n\n"
            f"{SEVERITY_SCALE}\n\nReturn JSON shaped like:\n{CRITIQUE_EXAMPLE}"
        ),
    ]


def review(s: Session, round_no: int, role_prompt: str, labelled: list[tuple[str, Point]],
           late: bool = False) -> list[dict]:
    listing = "\n\n".join(
        f"[{label}] ({p.type}, severity {p.severity}, confidence {p.confidence:.2f})\n"
        f"Claim: {p.claim}\nReasoning: {p.reasoning}\nEvidence ({p.evidence_type}): {p.evidence or '(none)'}\n"
        f"Cheapest test: {p.cheapest_test or '(none)'}"
        for label, p in labelled
    )
    return [
        sys_msg(role_prompt + "\nNow you are reviewing points written by anonymous panel members."),
        user_msg(
            f"{context(s, round_no)}\n\nPOINTS TO REVIEW (anonymous)\n{listing}\n\nTASK\n"
            "1. Rank ALL points from most to least valuable by specificity x severity x checkability.\n"
            "2. Mark duplicates (a point that says the same as another listed point).\n"
            "3. Mark points whose evidence is weak or missing.\n"
            "4. Add at most 2 new points that everyone missed (or none).\n"
            + (LATE_ROUND + "That applies to your new points too.\n" if late else "")
            + f"\n{SEVERITY_SCALE}\n\nUse the labels exactly as given. Return JSON shaped like:\n{REVIEW_EXAMPLE}"
        ),
    ]


def novelty(s: Session, prior: list[Point], candidates: list[tuple[str, Point, list[Point]]]) -> list[dict]:
    prior_txt = "\n".join(_point_line(p) for p in prior) or "(none: this is the first round)"
    cand_txt = "\n".join(
        f"- {label}: [{p.type}] {p.claim} | evidence: {p.evidence[:200]}"
        + (f"\n  closest earlier: {'; '.join(c.id for c in close)}" if close else "")
        for label, p, close in candidates
    )
    return [
        sys_msg("You are a strict judge for a review panel: you remove duplicates and grade severity."),
        user_msg(
            f"{proposal_block(s)}\n\nGoal: {s.ledger.goal}\nTarget user: {s.ledger.target_user}\n\n"
            f"EARLIER ACCEPTED POINTS\n{prior_txt}\n\nCANDIDATE POINTS\n{cand_txt}\n\nTASK\n"
            "1. For each candidate decide: 'new' only if it adds something material: a new mechanism, "
            "a new risk, new evidence or a new alternative. A rephrasing or a narrower/broader "
            "version of an earlier point or of another candidate is a 'duplicate': give the ID it "
            "repeats (an earlier P-id, or an N-id of a better candidate). Judge every candidate.\n"
            "2. For every candidate, duplicates too, first say in what_changes what concretely changes in the "
            "proposal above if the point is true. Then pick the change_kind that matches your own sentence.\n\n"
            f"{CHANGE_KINDS}\n\n"
            f"Return JSON shaped like:\n{NOVELTY_EXAMPLE}"
        ),
    ]


def challenge(s: Session, round_no: int, role_prompt: str, p: Point) -> list[dict]:
    return [
        sys_msg(role_prompt + "\nRight now you are the impossibility challenger."),
        user_msg(
            f"{context(s, round_no)}\n\nOBJECTION UNDER CHALLENGE\n"
            f"Claim ({p.severity}): {p.claim}\nReasoning: {p.reasoning}\nEvidence: {p.evidence}\n\n"
            "TASK\nMake the strongest SERIOUS attempt to show that this can in fact be done, or that "
            "the objection does not hold: concrete workarounds, precedents, numbers. Do not "
            "pretend; if it truly cannot be done, say so and give a low confidence.\n\n"
            f"Return JSON shaped like:\n{CHALLENGE_EXAMPLE}"
        ),
    ]


def judge(s: Session, round_no: int, items: list[tuple[str, Point, str]], web: bool) -> list[dict]:
    blocks = "\n\n".join(
        f"[{label}] Objection ({p.severity}): {p.claim}\nObjection evidence ({p.evidence_type}): "
        f"{p.evidence or '(none)'}\nChallenge (best case that it can be done): {ch or '(challenge failed)'}"
        for label, p, ch in items
    )
    web_note = (
        "Web search results are attached to this request; cite them with their exact URL and a short quote. "
        if web else
        "You have NO web access: do not cite URLs; use reasoning, arithmetic or a proposed experiment, "
        "and say 'unverified' for any fact you cannot derive. "
    )
    return [
        sys_msg(
            "You are the Researcher: an impartial judge of evidence. You weigh each objection "
            "against the strongest challenge to it."
        ),
        user_msg(
            f"{context(s, round_no)}\n\nOBJECTIONS AND CHALLENGES\n{blocks}\n\nTASK\n"
            f"For each item write, in this order:\n{RULINGS}\n\nThen say why, what evidence "
            "would settle it, and whether more desk research (reading/searching/calculating) could "
            "settle it (settleable_by_desk_research=true) or it needs real-world data such as user "
            f"interviews or a launch (false). {web_note}\n\nReturn JSON shaped like:\n{JUDGMENT_EXAMPLE}"
        ),
    ]


def synthesis(s: Session, round_no: int, points_txt: str, evidence_txt: str,
              plan_lock: list[str] | None = None) -> list[dict]:
    """plan_lock: None = early round, free to revise; else the IDs that may change the plan ([] = none)."""
    if plan_lock is None:
        lock = ""
    elif plan_lock:
        lock = (f"\nPLAN LOCK: this is a late round and the plan's core is settled. Change it only to answer: "
                f"{', '.join(plan_lock)}. Copy everything else as it is. Do not add features, services, data "
                "sources or steps that these do not require, and do not make the proposal longer otherwise. "
                "Start each change_summary line with the ID it answers. Other points go into top_risks.")
    else:
        lock = ("\nPLAN LOCK: this is a late round and no high or fatal point was confirmed, so the plan stays "
                f"as it is. Set revised_proposal to exactly \"{UNCHANGED}\", and change_summary and "
                "new_assumptions to []. Report open objections in top_risks instead.")
    answer = ("8. answers: answer every question of the author by its ID, directly and in plain words, in 1-5 sentences "
              "each, with numbers where the question asks for them. Build on USER FACTs, confirmed points and arithmetic, "
              "and say which part is still a guess.\n" if s.author_questions else "")
    cur = s.current_proposal()
    verdicts = "1. Give a verdict (kill / pivot / pursue) with confidence"
    if cur is not None and cur.version != 1:
        verdicts = ("1. Give two verdicts (kill / pivot / pursue) with confidence: verdict on the CURRENT PROPOSAL as "
                    "written, and idea_verdict on THE AUTHOR'S IDEA (v1) as the author wrote it, with everything known "
                    "by now")
    last = s.proposals[-1] if s.proposals else None
    retry = (last is not None and last.scope_note and plan_lock != []
             and not any(ui.after_round >= last.round_created for ui in s.user_inputs))  # the author may have chosen it
    again = (f" Your last revision (v{last.version}) was dropped because it was no longer the author's idea: "
             f"{last.scope_note} Answer the same points within the author's idea." if retry else "")
    return [
        sys_msg(
            "You are the Chairman of an idea review council. You are rigorous and fair: you weigh "
            "confirmed evidence above opinion, and you improve the idea instead of only judging it."
        ),
        user_msg(
            f"{context(s, round_no)}{questions_block(s)}\n\n"
            "THIS ROUND'S NEW POINTS (with peer scores, 0-1, higher is better)\n"
            f"{points_txt}\n\nEVIDENCE PASS\n{evidence_txt}\n\nTASK\n"
            f"{verdicts}. {VERDICTS}.\n"
            "2. List the top risks, confirmed ones first, each with its evidence and point ID.\n"
            "3. State the strongest honest case for the idea.\n"
            "4. List refuted objections and why they were refuted.\n"
            "5. Update the ledger: mark assumptions/claims validated, invalidated or open (use their IDs).\n"
            "6. Write the complete revised proposal: a concrete improved version that addresses the "
            "confirmed risks (keep what works; do not just append caveats). Keep it lean and within the "
            "author's time and budget: change the plan for high and fatal points; do not add services, "
            "infrastructure or settings to answer low or medium details. Collect those details at the end "
            "under 'Build notes' (at most 8 short lines). Items marked SUGGESTION or MISSING DETAIL are not "
            "flaws: missing details belong in the build notes, and a suggestion is worth taking only if it makes "
            "the plan smaller, cheaper or clearly better for the same user. Only items marked CONFIRMED are confirmed. "
            "UNRESOLVED or open ones are guesses until somebody checks them: never call them confirmed and do not rebuild "
            "the plan around them. If much depends on one, let the plan check that fact early and cheaply. "
            f"\n{SCOPE_RULE}{again}{lock}\n"
            f"7. Ask the author at most 5 questions that only they can answer.\n{answer}\n"
            f"Return JSON shaped like:\n{synthesis_example(s)}"
        ),
    ]


def second_look(reasons: list[tuple[str, str]]) -> list[dict]:
    """Only the reasons: whoever answers must not know the objection, the plan or the ruling."""
    listed = "\n".join(f"{label}: {reason}" for label, reason in reasons)
    return [user_msg(f"{SECOND_LOOK}\n\nREASONS\n{listed}\n\nReturn JSON only, shaped like:\n{SECOND_LOOK_EXAMPLE}")]


def scope(s: Session, revision: str) -> list[dict]:
    author = "\n\n".join(p for p in (
        f"THE AUTHOR'S IDEA\n{s.proposals[0].text if s.proposals else s.idea_neutral}\n"
        f"Goal: {s.ledger.goal}\nTarget user: {s.ledger.target_user}", user_input_block(s)) if p)
    return [
        sys_msg("You are an impartial reader. You compare an author's idea with a revision of it that somebody else "
                "wrote, and say whether it is still the same idea. You do not judge which one is better."),
        user_msg(
            f"{author}\n\nTHE REVISION\n{revision}\n\nTASK\n"
            "1. author_builds: one sentence, what the author's idea builds and for whom.\n"
            "2. revision_builds: one sentence, what the revision mainly builds, for whom, and who pays.\n"
            "3. difference: the biggest difference between your two sentences.\n"
            "4. scope: the one that matches your own sentences.\n\n"
            f"{SCOPE_KINDS}\n\nReturn JSON shaped like:\n{SCOPE_EXAMPLE}"
        ),
    ]
