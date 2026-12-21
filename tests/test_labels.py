"""Anonymous labels must work for any number of members (stock app broke past 26)."""

import pytest

from backend.engine.labels import anon_labels, assign_labels, normalize_label


@pytest.mark.parametrize("n", [1, 26, 27, 30, 99, 100, 1000])
def test_labels_unique_and_parseable(n):
    labels = anon_labels(n)
    assert len(labels) == len(set(labels)) == n
    valid = set(labels)
    for i, label in enumerate(labels, 1):
        assert normalize_label(label, valid) == label
        assert normalize_label(f"[x{i}]", valid) == label  # model writes it sloppily


def test_assign_labels_is_shuffled_but_deterministic():
    ids = [f"P{i:03d}" for i in range(1, 41)]
    a = assign_labels(ids, seed="s1")
    assert sorted(a.values()) == ids
    assert a == assign_labels(ids, seed="s1")
    assert list(a.values()) != ids  # order hides which seat wrote which point


def test_unknown_label_rejected():
    assert normalize_label("X99", {"X01", "X02"}) is None
    assert normalize_label("Response A", {"X01"}) is None


def test_no_prefix_collision_past_26():
    # stock bug: "Response A" also matched "Response AB"; numeric labels cannot collide
    valid = set(anon_labels(30))
    assert normalize_label("X3", valid) == "X03"
    assert normalize_label("X30", valid) == "X30"
