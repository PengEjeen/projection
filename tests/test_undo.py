import copy
import os
import random
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import panels as pn  # noqa: E402
from undo import UndoStack  # noqa: E402


def test_push_undo_redo_roundtrip():
    u = UndoStack()
    u.push("A", "edit1", now=0)
    u.push("B", "edit2", now=1)  # state now "C"
    assert u.can_undo and not u.can_redo and u.undo_label == "edit2"
    assert u.undo("C") == "B" and u.redo_label == "edit2" and u.undo_label == "edit1"
    assert u.undo("B") == "A" and not u.can_undo
    assert u.undo("A") is None
    assert u.redo("A") == "B" and u.redo("B") == "C" and u.redo("C") is None
    assert u.undo("C") == "B"


def test_coalesce_same_key_within_window_keeps_earliest():
    u = UndoStack()
    u.push("s0", "nudge", key="n", now=0.0)
    u.push("s1", "nudge", key="n", now=0.7)
    u.push("s2", "nudge", key="n", now=1.4)  # window slides from the last push
    assert u.undo("s3") == "s0" and not u.can_undo
    u.push("a", key="n", now=10)
    u.push("b", key="n", now=11)  # too late
    u.push("c", key="m", now=11.1)  # other key
    u.push("d", now=11.2)  # no key never merges
    u.push("e", now=11.3)
    assert [u.undo(x) for x in "12345"] == ["e", "d", "c", "b", "a"]


def test_new_push_clears_redo_and_undo_breaks_coalescing():
    u = UndoStack()
    u.push("A", key="n", now=0)
    assert u.undo("B") == "A" and u.can_redo
    u.push("A2", key="n", now=0.1)  # same key right after an undo is a new step
    assert not u.can_redo and u.undo("X") == "A2"
    u.push("p", key="n", now=5)
    u.undo("q")
    u.push("r", key="n", now=5.1)
    assert u.undo("s") == "r"


def test_limit_drops_oldest_and_clear():
    u = UndoStack(limit=200)
    for i in range(250):
        u.push(i)
    got = [u.undo("x") for _ in range(250)]
    assert got[:200] == list(range(249, 49, -1)) and got[200:] == [None] * 50
    u.push(1)
    u.clear()
    assert not u.can_undo and not u.can_redo and u.undo_label == ""


def _ps():
    ps = pn.PanelSet(1280, 720)
    for _ in range(3):
        ps.add()
    return ps


def _random_edit(ps, rnd):
    r = rnd.random()
    p = ps.selected
    if r < 0.2 and len(ps.panels) < ps.max_panels:
        ps.add()
    elif r < 0.3 and len(ps.panels) > 1:
        ps.remove()
    elif r < 0.4:
        ps.duplicate() if len(ps.panels) < ps.max_panels else None
    elif r < 0.5:
        ps.move(rnd.choice((-1, 1)))
    elif r < 0.6:
        ps.select(rnd.randrange(len(ps.panels)))
    elif r < 0.8:
        p.grid.points = p.grid.points + rnd.uniform(-20, 20)
    elif r < 0.9:
        p.look.brightness, p.speed, p.video = rnd.random() * 2, 0.25 + rnd.random() * 3, rnd.choice((None, "a.mp4", "b.mp4"))
    else:
        ps.glob["out_xform"] = rnd.choice(pn.OUT_XFORMS)
        p.grid.corner_only = rnd.random() < 0.5


def test_random_edits_then_undo_all_returns_initial():
    for seed in range(15):
        rnd = random.Random(seed)
        ps, u = _ps(), UndoStack()
        first = copy.deepcopy(ps.snapshot())
        for _ in range(60):
            u.push(ps.snapshot())
            _random_edit(ps, rnd)
        while (snap := u.undo(ps.snapshot())) is not None:
            ps.restore(snap)
        assert ps.snapshot() == first
        while (snap := u.redo(ps.snapshot())) is not None:
            ps.restore(snap)
        assert u.can_undo and not u.can_redo


def test_random_snapshot_restore_snapshot_identical():
    for seed in range(15):
        rnd = random.Random(100 + seed)
        a, b = _ps(), _ps()
        for _ in range(40):
            _random_edit(a, rnd)
            _random_edit(b, rnd)
        s = a.snapshot()
        b.restore(s)
        assert b.snapshot() == s
        assert all(np.array_equal(x.grid.points, y.grid.points) for x, y in zip(a.panels, b.panels))
