"""Edit history in SQLite, and the workbook that keeps it.

Every edit is stored (cell, old input, new input) with a sequence number.
Every SNAPSHOT_EVERY edits the full set of inputs is saved, compressed, so
any past state loads from the nearest snapshot at or before it plus a replay
of the edits after it. State n is the sheet after the first n edits.

Values of a past state are computed only for the cells being looked at (and
whatever they depend on), so moving the history slider doesn't recalculate
the whole sheet. A sheet imported in one go is stored as state 0, a single
snapshot. Large sheets are snapshotted less often (every cells / 100 edits,
at least every 1,000), and the last snapshot decoded is kept in memory.
"""

import json
import sqlite3
import zlib

from .engine import RangeRef, Sheet, _Eval, evaluate
from .formula import parse_input, references
from .values import CYCLE, Error

SNAPSHOT_EVERY = 1000


class History:
    def __init__(self, path=":memory:"):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS edits (seq INTEGER PRIMARY KEY, row INTEGER, col INTEGER, "
                        "old TEXT, new TEXT)")
        self.db.execute("CREATE TABLE IF NOT EXISTS snapshots (seq INTEGER PRIMARY KEY, data BLOB)")
        self.db.commit()
        self.count = self.db.execute("SELECT COALESCE(MAX(seq), 0) FROM edits").fetchone()[0]
        last = self.db.execute("SELECT COALESCE(MAX(seq), -1) FROM snapshots").fetchone()[0]
        self.last_snapshot = max(0, last)
        self.cells = 0
        self._cache = None  # (seq, inputs) of the last snapshot decoded

    def set_base(self, inputs):
        """Start the history from an imported sheet (state 0)."""
        self.db.execute("INSERT OR REPLACE INTO snapshots VALUES (0, ?)", (_pack(inputs),))
        self.db.commit()
        self.cells = len(inputs)

    def snapshot_interval(self):
        # Large sheets take longer to save, so they are saved less often.
        return max(SNAPSHOT_EVERY, self.cells // 100)

    def record(self, row, col, old, new, inputs):
        self.count += 1
        self.cells = len(inputs)
        self.db.execute("INSERT INTO edits VALUES (?, ?, ?, ?, ?)", (self.count, row, col, old, new))
        if self.count - self.last_snapshot >= self.snapshot_interval():
            self.db.execute("INSERT INTO snapshots VALUES (?, ?)", (self.count, _pack(inputs)))
            self.last_snapshot = self.count
        self.db.commit()

    def inputs_at(self, seq):
        """The cell inputs after the first seq edits (nearest snapshot + replay)."""
        if not 0 <= seq <= self.count:
            raise ValueError(f"state {seq} doesn't exist: the history has {self.count} edits")
        row = self.db.execute("SELECT seq FROM snapshots WHERE seq <= ? ORDER BY seq DESC LIMIT 1",
                              (seq,)).fetchone()
        if row is None:
            base, inputs = 0, {}
        elif self._cache is not None and self._cache[0] == row[0]:
            base, inputs = row[0], dict(self._cache[1])
        else:
            blob = self.db.execute("SELECT data FROM snapshots WHERE seq = ?", (row[0],)).fetchone()[0]
            decoded = _unpack(blob)
            self._cache = (row[0], decoded)
            base, inputs = row[0], dict(decoded)
        for r, c, new in self.db.execute("SELECT row, col, new FROM edits WHERE seq > ? AND seq <= ? ORDER BY seq",
                                         (base, seq)):
            if new:
                inputs[(r, c)] = new
            else:
                inputs.pop((r, c), None)
        return inputs

    def replay(self, seq):
        """Inputs after seq edits, by replaying every edit from state 0 (for checking)."""
        row = self.db.execute("SELECT data FROM snapshots WHERE seq = 0").fetchone()
        inputs = _unpack(row[0]) if row else {}
        for r, c, new in self.db.execute("SELECT row, col, new FROM edits WHERE seq <= ? ORDER BY seq", (seq,)):
            if new:
                inputs[(r, c)] = new
            else:
                inputs.pop((r, c), None)
        return inputs


def _pack(inputs):
    return zlib.compress(json.dumps([[r, c, t] for (r, c), t in inputs.items()]).encode(), 1)


def _unpack(blob):
    return {(r, c): t for r, c, t in json.loads(zlib.decompress(blob))}


class Workbook:
    """A sheet with its history. path=None keeps everything in memory."""

    def __init__(self, path=None):
        self.history = History(path or ":memory:")
        if self.history.count or self.history.last_snapshot or path:
            inputs = self.history.inputs_at(self.history.count)
            self.sheet = Sheet.from_inputs(inputs) if inputs else Sheet()
            self.history.cells = len(inputs)
        else:
            self.sheet = Sheet()

    @classmethod
    def from_inputs(cls, inputs, path=None):
        """A workbook whose history starts at an imported sheet."""
        wb = cls(path)
        wb.sheet = Sheet.from_inputs(inputs)
        wb.history.set_base(inputs)
        return wb

    def edit(self, row, col, text):
        old = self.sheet.input(row, col)
        text = "" if text is None else str(text)
        if text == old:
            return set()
        dirty = self.sheet.set_input(row, col, text)
        self.history.record(row, col, old, text, self.sheet.inputs)
        return dirty

    @property
    def version(self):
        return self.history.count

    def window(self, r0, c0, r1, c1, at=None):
        """{(row, col): (input, value)} for non-empty cells in a window, now or at a past state."""
        if at is None or at == self.version:
            s = self.sheet
            return {(r, c): (s.input(r, c), s.value(r, c))
                    for r in range(r0, r1 + 1) for c in range(c0, c1 + 1) if (r, c) in s.kind}
        inputs = self.history.inputs_at(at)
        cells = [(r, c) for r in range(r0, r1 + 1) for c in range(c0, c1 + 1) if (r, c) in inputs]
        values = window_values(inputs, cells)
        return {k: (inputs[k], values[k]) for k in cells}


class _LazyKinds:
    """Parsed inputs, parsed only when a cell is first read."""

    def __init__(self, inputs):
        self.inputs = inputs
        self.parsed = {}

    def __contains__(self, k):
        return k in self.inputs

    def __iter__(self):
        return iter(self.inputs)

    def __len__(self):
        return len(self.inputs)

    def get(self, k):
        p = self.parsed.get(k)
        if p is None:
            text = self.inputs.get(k)
            if text is None:
                return None
            p = self.parsed[k] = parse_input(text)
        return p

    def __getitem__(self, k):
        p = self.get(k)
        if p is None:
            raise KeyError(k)
        return p


class _LazySheet:
    """Read-only evaluation of a set of inputs, one cell at a time."""

    def __init__(self, inputs):
        self.inputs = inputs
        self.kind = _LazyKinds(inputs)
        self.values = _LazyValues(self)
        self.cycle = False

    def _compute_cell(self, f, ctx):
        ctx.computing.add(f)
        try:
            v = evaluate(self.kind[f][1], ctx)
            if isinstance(v, RangeRef):
                v = v.single()
            if v is None:
                v = 0.0
            if isinstance(v, float) and (v != v or v in (float("inf"), float("-inf"))):
                v = Error("#NUM!")
        except Error as e:
            e.__traceback__ = None
            v = Error(e.code)
        except RecursionError:
            v = CYCLE
        if v == CYCLE:
            self.cycle = True
        self.values.store[f] = v
        ctx.computing.discard(f)
        ctx.pending.discard(f)


class _LazyValues:
    def __init__(self, sheet):
        self.sheet = sheet
        self.store = {}

    def get(self, k, default=None):
        if k in self.store:
            return self.store[k]
        p = self.sheet.kind.get(k)
        if p is None:
            return default
        if p[0] == "value":
            return p[1]
        if p[0] == "bad":
            return Error("#NAME?")
        return default

    def __len__(self):
        return len(self.sheet.inputs)


class _LazyPending:
    """Every formula cell not computed yet, without listing them all."""

    def __init__(self, sheet):
        self.sheet = sheet

    def __contains__(self, k):
        if k in self.sheet.values.store:
            return False
        p = self.sheet.kind.get(k)
        return p is not None and p[0] == "formula"

    def discard(self, k):
        pass


def _static_cycle(lazy, cells):
    """Is there a circular reference among the formulas these cells reach
    through the references written in them? (Iterative depth-first search.)"""
    range_cache = {}

    def formula_cells_in(rg):
        hit = range_cache.get(rg)
        if hit is None:
            r0, c0, r1, c1 = rg
            if (r1 - r0 + 1) * (c1 - c0 + 1) <= 4 * len(lazy.inputs) + 1024:
                keys = ((r, c) for r in range(r0, r1 + 1) for c in range(c0, c1 + 1))
            else:
                keys = (k for k in lazy.inputs if r0 <= k[0] <= r1 and c0 <= k[1] <= c1)
            hit = range_cache[rg] = [k for k in keys if k in lazy.inputs and lazy.kind.get(k)[0] == "formula"]
        return hit

    def neighbors(cell):
        p = lazy.kind.get(cell)
        if p is None or p[0] != "formula":
            return []
        refs, ranges = set(), set()
        references(p[1], refs, ranges)
        out = [k for k in refs if k in lazy.inputs and lazy.kind.get(k)[0] == "formula"]
        for rg in ranges:
            out.extend(formula_cells_in(rg))
        return out

    color = {}
    for start in cells:
        if color.get(start):
            continue
        color[start] = 1
        stack = [(start, iter(neighbors(start)))]
        while stack:
            node, it = stack[-1]
            nxt = next(it, None)
            if nxt is None:
                color[node] = 2
                stack.pop()
                continue
            state = color.get(nxt, 0)
            if state == 1:
                return True
            if state == 0:
                color[nxt] = 1
                stack.append((nxt, iter(neighbors(nxt))))
    return False


def window_values(inputs, cells):
    """Values of some cells of a state, computing only what they need.

    Only the formulas those cells reach are parsed and evaluated. If those
    formulas contain a circular reference (by what they're written to read,
    or by what INDIRECT and OFFSET made them read), the state is fully
    recalculated instead, so cycles get the same #CYCLE! values as
    everywhere else."""
    lazy = _LazySheet(inputs)
    if _static_cycle(lazy, cells):
        full = Sheet.from_inputs(inputs)
        return {k: full.values.get(k) for k in cells}
    ctx = _Eval(lazy, _LazyPending(lazy))
    out = {k: ctx.get(*k) for k in cells}
    if lazy.cycle or ctx.cycle_seen:
        full = Sheet.from_inputs(inputs)
        return {k: full.values.get(k) for k in cells}
    return out
