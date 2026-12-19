"""Undo/redo over whole-state snapshots (PanelSet.snapshot()). Pure; no Tk.

Contract: the caller pushes the state BEFORE an edit (`stack.push(ps.snapshot(), "move", key="nudge")`), then edits.
undo(current) takes the snapshot of the state as it is NOW and returns the earlier one to restore (or None); redo likewise.
"""
import time

COALESCE = 0.8  # s: consecutive pushes with the same key closer than this are one step (the first 'before' wins)


class UndoStack:
    def __init__(self, limit=200):
        self.limit = limit
        self.clear()

    def clear(self):
        self._undo, self._redo, self._key, self._t = [], [], None, 0.0

    def push(self, snapshot, label="", key=None, now=None):
        now = time.monotonic() if now is None else now
        merge = key is not None and key == self._key and now - self._t <= COALESCE and self._undo
        self._key, self._t = key, now
        self._redo.clear()
        if not merge:
            self._undo.append((snapshot, label))
            del self._undo[:-self.limit]

    def undo(self, current):
        return self._swap(self._undo, self._redo, current)

    def redo(self, current):
        return self._swap(self._redo, self._undo, current)

    def _swap(self, src, dst, current):
        if not src:
            return None
        snap, label = src.pop()
        dst.append((current, label))
        self._key = None  # the next edit starts a new step
        return snap

    @property
    def can_undo(self):
        return bool(self._undo)

    @property
    def can_redo(self):
        return bool(self._redo)

    @property
    def undo_label(self):
        return self._undo[-1][1] if self._undo else ""

    @property
    def redo_label(self):
        return self._redo[-1][1] if self._redo else ""
