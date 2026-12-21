"""Anonymous labels for peer review. Works for any number of items (no chr(65+i) limit)."""

from __future__ import annotations

import random
import re

PREFIX = "X"


def anon_labels(n: int, prefix: str = PREFIX) -> list[str]:
    width = max(2, len(str(n)))
    return [f"{prefix}{i:0{width}d}" for i in range(1, n + 1)]


def assign_labels(ids: list[str], seed: str, prefix: str = PREFIX) -> dict[str, str]:
    """Shuffle ids (deterministic per seed) and map label -> id."""
    order = list(ids)
    random.Random(seed).shuffle(order)
    return dict(zip(anon_labels(len(order), prefix), order))


def normalize_label(raw: str, valid: dict[str, str] | set[str], prefix: str = PREFIX) -> str | None:
    """Map what a model wrote ('x7', '[X07]', 'X-007', 'Point X07') to a valid label."""
    m = re.search(rf"{prefix}\s*-?\s*0*(\d+)", str(raw).upper())
    if not m:
        return None
    num = int(m.group(1))
    for label in valid:
        if int(label[len(prefix):]) == num:
            return label
    return None
