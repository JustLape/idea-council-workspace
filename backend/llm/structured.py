"""Get validated Pydantic objects out of model text.

Order: extract the JSON (strip <think> blocks, code fences, surrounding prose) ->
json.loads -> local repair (trailing commas, Python literals, smart quotes, comments,
unquoted keys, missing closing brackets) -> Pydantic validation. If that still fails,
the gateway makes one repair call to the model with the validation errors.
"""

from __future__ import annotations

import json
import re
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

T = TypeVar("T", bound=BaseModel)

_THINK = re.compile(r"<(think|thinking|reasoning)>.*?</\1>", re.S | re.I)
_FENCE = re.compile(r"```(?:json|JSON|javascript)?\s*(.*?)```", re.S)


def _balanced_span(text: str, start: int) -> int | None:
    """Index just past the bracket that closes text[start], string-aware. None if unclosed."""
    stack: list[str] = []
    in_str = False
    esc = False
    pairs = {"{": "}", "[": "]"}
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in pairs:
            stack.append(pairs[ch])
        elif ch in "}]":
            if not stack or stack[-1] != ch:
                return None
            stack.pop()
            if not stack:
                return i + 1
    return None


def extract_json_text(text: str) -> str | None:
    """Best guess at the JSON document inside a model reply."""
    if not text:
        return None
    text = _THINK.sub("", text)
    if "<think>" in text.lower():  # unclosed think block: keep what follows it
        text = re.split(r"</?think>", text, flags=re.I)[-1]
    fences = _FENCE.findall(text)
    candidates = [f.strip() for f in fences if f.strip()[:1] in "{["] + [text]
    for cand in candidates:
        starts = [i for i, ch in enumerate(cand) if ch in "{["][:60]
        if not starts:
            continue
        # The first JSON-looking start ({"key or [{ or [") is the outermost document:
        # return it whole (or its unclosed tail, which the repair step closes).
        jsonish = next((i for i in starts if re.match(r'[\[{]\s*["{\[\]}]', cand[i:])), None)
        if jsonish is not None:
            end = _balanced_span(cand, jsonish)
            return cand[jsonish:end] if end is not None else cand[jsonish:].strip()
        spans = []
        for start in starts:
            end = _balanced_span(cand, start)
            if end is None:
                continue
            span = cand[start:end]
            try:
                json.loads(span)
                return span  # first span that is valid JSON wins (skips "{like this}" prose)
            except json.JSONDecodeError:
                spans.append(span)
        if spans:
            return max(spans, key=len)
        # unclosed: prefer a start that looks like JSON ({" or [{), let the repair step close it
        jsonish = next((i for i in starts if re.match(r'[\[{]\s*["{\[]', cand[i:])), starts[0])
        return cand[jsonish:].strip()
    return None


def _close_brackets(s: str) -> str:
    stack: list[str] = []
    in_str = False
    esc = False
    for ch in s:
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in "{[":
            stack.append("}" if ch == "{" else "]")
        elif ch in "}]" and stack:
            stack.pop()
    if in_str:
        s += '"'
    s = re.sub(r",\s*$", "", s.rstrip())
    return s + "".join(reversed(stack))


def repair_candidates(s: str) -> list[str]:
    """Repairs from least to most invasive. Later steps may touch string contents,
    so they are only used when the gentler ones fail."""
    s = s.strip().lstrip("\ufeff")
    s = re.sub(r"(?m)^\s*//.*$", "", s)  # whole-line // comments
    s = re.sub(r"/\*.*?\*/", "", s, flags=re.S)

    def finish(x: str) -> str:
        x = _close_brackets(x)
        return re.sub(r",(\s*[}\]])", r"\1", x)  # trailing commas

    gentle = finish(s)
    literals = re.sub(r"(?<=[:\[,\s])True\b", "true", s)
    literals = re.sub(r"(?<=[:\[,\s])False\b", "false", literals)
    literals = re.sub(r"(?<=[:\[,\s])None\b", "null", literals)
    keys = re.sub(r'([{,]\s*)([A-Za-z_][A-Za-z0-9_]*)(\s*:)', r'\1"\2"\3', literals)
    medium = finish(keys)
    quotes = keys.replace("\u201c", '"').replace("\u201d", '"')
    aggressive = finish(quotes)
    out: list[str] = []
    for cand in (gentle, medium, aggressive):
        if cand not in out:
            out.append(cand)
    return out


def repair_json_text(s: str) -> str:
    """The first repair candidate that parses (or the most aggressive one)."""
    cands = repair_candidates(s)
    for cand in cands:
        try:
            json.loads(cand)
            return cand
        except json.JSONDecodeError:
            continue
    return cands[-1]


def loads_lenient(text: str) -> tuple[Any | None, str | None, bool]:
    """(data, error, repaired_locally)."""
    raw = extract_json_text(text)
    if raw is None:
        return None, "no JSON object found in the reply", False
    try:
        return json.loads(raw), None, False
    except json.JSONDecodeError:
        pass
    last_err = None
    for cand in repair_candidates(raw):
        try:
            return json.loads(cand), None, True
        except json.JSONDecodeError as e:
            last_err = e
    return None, f"invalid JSON after repair: {last_err}", True


def _wrap_bare_list(data: Any, model_cls: type[BaseModel]) -> Any:
    """Accept `[...]` when the model has exactly one required list field."""
    if not isinstance(data, list):
        return data
    list_fields = [
        name for name, f in model_cls.model_fields.items()
        if f.is_required() and "list" in str(f.annotation).lower()
    ]
    return {list_fields[0]: data} if len(list_fields) == 1 else data


def parse_structured(text: str, model_cls: type[T]) -> tuple[T | None, str | None, bool]:
    """(object, error, repaired_locally)."""
    data, err, repaired = loads_lenient(text)
    if err:
        return None, err, repaired
    data = _wrap_bare_list(data, model_cls)
    try:
        return model_cls.model_validate(data), None, repaired
    except ValidationError as e:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in x['loc']) or '(root)'}: {x['msg']}" for x in e.errors()[:8]
        )
        return None, f"schema validation failed: {problems}", repaired


def repair_prompt(error: str, example: str) -> str:
    return (
        "Your previous reply could not be used.\n"
        f"Problem: {error}\n\n"
        "Reply again with ONLY one valid JSON object, no prose and no code fences, "
        "following exactly this shape:\n"
        f"{example}"
    )
