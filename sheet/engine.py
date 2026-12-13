"""The sheet: cells, the dependency graph and recalculation.

Each formula's dependencies are its static references (cells and ranges in
the formula) plus the dynamic ones it actually read through INDIRECT,
OFFSET or INDEX last time it ran. Dependents of a cell are found through a
direct map for single cells and a bucket index for ranges, so a formula
reading A1:A100000 doesn't need 100,000 entries.

Editing a cell marks it and everything that depends on it (transitively) as
dirty, and only those are recalculated: in dependency order, found with
Tarjan's strongly connected components. Cells on a circular reference get
#CYCLE!. If a formula reads a dirty cell that the order didn't put first
(a dependency it has never read before, through INDIRECT or OFFSET), that
cell is computed on the spot.

full_recalculation() recomputes every formula from scratch; it must always
give the same values as the incremental path.
"""

import sys

from . import functions
from .formula import parse_input, references
from .values import CYCLE, REF, VALUE, Error

BUCKET = 64  # rows per bucket in the range index
MAX_ROWS = 1_048_576
MAX_COLS = 16_384


class RangeRef:
    """A rectangular reference passed to functions."""

    __slots__ = ("ctx", "r0", "c0", "r1", "c1", "dynamic")

    def __init__(self, ctx, r0, c0, r1, c1, dynamic=False):
        if r0 < 0 or c0 < 0 or r1 >= MAX_ROWS or c1 >= MAX_COLS or r0 > r1 or c0 > c1:
            raise REF
        self.ctx, self.r0, self.c0, self.r1, self.c1 = ctx, r0, c0, r1, c1
        self.dynamic = dynamic

    @property
    def rows(self):
        return self.r1 - self.r0 + 1

    @property
    def cols(self):
        return self.c1 - self.c0 + 1

    def _note(self):
        if self.dynamic:
            self.ctx.note_range(self.r0, self.c0, self.r1, self.c1)

    def value(self, i, j):
        self._note()
        return self.ctx.get(self.r0 + i, self.c0 + j)

    def values(self):
        """Row-major list of the range's values, for aggregates. Empty cells may be
        left out (large sparse ranges skip them), so use value(i, j) when
        positions matter."""
        self._note()
        return self.ctx.range_values(self.r0, self.c0, self.r1, self.c1)

    def single(self):
        if self.rows == 1 and self.cols == 1:
            return self.value(0, 0)
        raise VALUE


class _Eval:
    """Evaluation context for one recalculation pass."""

    def __init__(self, sheet, pending):
        self.sheet = sheet
        self.pending = pending
        self.computing = set()
        self.cycle_seen = False
        self.dyn_cells = None
        self.dyn_ranges = None

    def get(self, r, c):
        key = (r, c)
        if key in self.pending:
            if key in self.computing:
                self.cycle_seen = True
                return CYCLE
            self.sheet._compute_cell(key, self)
        return self.sheet.values.get(key)

    def note_range(self, r0, c0, r1, c1):
        if self.dyn_ranges is not None:
            self.dyn_ranges.add((r0, c0, r1, c1))

    def range_values(self, r0, c0, r1, c1):
        sheet = self.sheet
        area = (r1 - r0 + 1) * (c1 - c0 + 1)
        if area > 4 * max(1, len(sheet.values)) + 1024:
            # Sparse walk: only cells that exist (keeps row-major order).
            keys = sorted(k for k in sheet.kind if r0 <= k[0] <= r1 and c0 <= k[1] <= c1)
            for k in keys:
                if k in self.pending:
                    self.get(*k)
            return [sheet.values.get(k) for k in keys]
        out = []
        pend = self.pending
        vals = sheet.values
        for r in range(r0, r1 + 1):
            for c in range(c0, c1 + 1):
                k = (r, c)
                if k in pend:
                    out.append(self.get(r, c))
                else:
                    out.append(vals.get(k))
        return out


class Sheet:
    def __init__(self):
        self.inputs = {}       # (row, col) -> text as typed
        self.kind = {}         # (row, col) -> parsed input
        self.values = {}       # (row, col) -> value
        self.static = {}       # formula cell -> (cells, ranges)
        self.dynamic = {}      # formula cell -> (cells, ranges)
        self.deps = {}         # formula cell -> (cells, ranges) registered in the index
        self.cell_dep = {}     # cell -> set of formula cells
        self.range_dep = {}    # range -> set of formula cells
        self.buckets = {}      # (col, row // BUCKET) -> set of ranges
        self.last_dirty = 0

    # --- dependency index ------------------------------------------------
    def _register(self, f, cells, ranges):
        old = self.deps.get(f)
        if old is not None:
            if old[0] == cells and old[1] == ranges:
                return
            for c in old[0] - cells:
                s = self.cell_dep.get(c)
                if s is not None:
                    s.discard(f)
                    if not s:
                        del self.cell_dep[c]
            for rg in old[1] - ranges:
                s = self.range_dep.get(rg)
                if s is not None:
                    s.discard(f)
                    if not s:
                        del self.range_dep[rg]
                        self._unbucket(rg)
            new_cells, new_ranges = cells - old[0], ranges - old[1]
        else:
            new_cells, new_ranges = cells, ranges
        for c in new_cells:
            self.cell_dep.setdefault(c, set()).add(f)
        for rg in new_ranges:
            s = self.range_dep.get(rg)
            if s is None:
                self.range_dep[rg] = {f}
                self._bucket(rg)
            else:
                s.add(f)
        if cells or ranges:
            self.deps[f] = (cells, ranges)
        elif f in self.deps:
            del self.deps[f]

    def _bucket(self, rg):
        r0, c0, r1, c1 = rg
        for c in range(c0, c1 + 1):
            for b in range(r0 // BUCKET, r1 // BUCKET + 1):
                self.buckets.setdefault((c, b), set()).add(rg)

    def _unbucket(self, rg):
        r0, c0, r1, c1 = rg
        for c in range(c0, c1 + 1):
            for b in range(r0 // BUCKET, r1 // BUCKET + 1):
                s = self.buckets.get((c, b))
                if s is not None:
                    s.discard(rg)
                    if not s:
                        del self.buckets[(c, b)]

    def dependents(self, cell):
        out = set(self.cell_dep.get(cell, ()))
        r, c = cell
        for rg in self.buckets.get((c, r // BUCKET), ()):
            if rg[0] <= r <= rg[2] and rg[1] <= c <= rg[3]:
                out |= self.range_dep[rg]
        return out

    def _update_deps(self, f):
        sc, sr = self.static.get(f, (frozenset(), frozenset()))
        dc, dr = self.dynamic.get(f, (frozenset(), frozenset()))
        self._register(f, frozenset(sc | dc), frozenset(sr | dr))

    # --- editing -------------------------------------------------------------
    def set_input(self, row, col, text, recalc=True):
        """Change one cell. Returns the set of formula cells recalculated."""
        key = (row, col)
        text = "" if text is None else str(text)
        if text == "":
            self.inputs.pop(key, None)
            self.kind.pop(key, None)
        else:
            self.inputs[key] = text
            self.kind[key] = parse_input(text)
        k = self.kind.get(key)
        self.dynamic.pop(key, None)
        if k is not None and k[0] == "formula":
            cells, ranges = set(), set()
            references(k[1], cells, ranges)
            self.static[key] = (frozenset(cells), frozenset(ranges))
        else:
            self.static.pop(key, None)
            if k is None:
                self.values.pop(key, None)
            elif k[0] == "value":
                self.values[key] = k[1]
            else:
                self.values[key] = Error("#NAME?")
        self._update_deps(key)
        if not recalc:
            return set()
        dirty = self.affected(key)
        self.last_dirty = len(dirty)
        self.compute(dirty)
        return dirty

    def affected(self, cell):
        """The cell (if it's a formula) and every formula that depends on it, transitively."""
        dirty = set()
        start = [cell]
        if self._is_formula(cell):
            dirty.add(cell)
        stack = list(start)
        while stack:
            x = stack.pop()
            for f in self.dependents(x):
                if f not in dirty:
                    dirty.add(f)
                    stack.append(f)
        return dirty

    def _is_formula(self, cell):
        k = self.kind.get(cell)
        return k is not None and k[0] == "formula"

    # --- recalculation -------------------------------------------------------
    def compute(self, targets):
        """Recalculate the given formula cells in dependency order."""
        targets = {t for t in targets if self._is_formula(t)}
        if not targets:
            return
        succ = {t: [d for d in self.dependents(t) if d in targets] for t in targets}
        order = _tarjan(sorted(targets), succ)
        ctx = _Eval(self, set(targets))
        for comp in order:
            cyclic = len(comp) > 1 or comp[0] in succ.get(comp[0], ())
            if cyclic:
                for f in comp:
                    if f in ctx.pending:
                        self.values[f] = CYCLE
                        ctx.pending.discard(f)
                continue
            f = comp[0]
            if f in ctx.pending:
                self._compute_cell(f, ctx)

    def _compute_cell(self, f, ctx):
        ctx.computing.add(f)
        saved = (ctx.dyn_cells, ctx.dyn_ranges)
        ctx.dyn_cells, ctx.dyn_ranges = set(), set()
        tree = self.kind[f][1]
        try:
            v = evaluate(tree, ctx)
            if isinstance(v, RangeRef):
                v = v.single()
            if v is None:
                v = 0.0
            if isinstance(v, (int,)) and not isinstance(v, bool):
                v = float(v)
            if isinstance(v, float) and (v != v or v in (float("inf"), float("-inf"))):
                v = Error("#NUM!")
        except Error as e:
            # Store a fresh error: the shared ones (#DIV/0! and friends) are
            # raised many times, and a traceback kept on them would grow and
            # keep every evaluation frame alive.
            e.__traceback__ = None
            v = Error(e.code)
        except RecursionError:
            v = CYCLE
        self.values[f] = v
        dyn = (frozenset(ctx.dyn_cells), frozenset(ctx.dyn_ranges))
        ctx.dyn_cells, ctx.dyn_ranges = saved
        if dyn != self.dynamic.get(f, (frozenset(), frozenset())):
            if dyn[0] or dyn[1]:
                self.dynamic[f] = dyn
            else:
                self.dynamic.pop(f, None)
            self._update_deps(f)
        ctx.computing.discard(f)
        ctx.pending.discard(f)

    def full_recalculation(self):
        """Forget every computed value and dynamic dependency, recompute all formulas."""
        for f in list(self.dynamic):
            self.dynamic.pop(f)
            self._update_deps(f)
        formulas = [k for k, v in self.kind.items() if v[0] == "formula"]
        for f in formulas:
            self.values.pop(f, None)
        self.compute(set(formulas))

    @classmethod
    def from_inputs(cls, inputs):
        s = cls()
        for (r, c), text in inputs.items():
            s.set_input(r, c, text, recalc=False)
        s.full_recalculation()
        return s

    # --- reading ---------------------------------------------------------------
    def value(self, row, col):
        return self.values.get((row, col))

    def input(self, row, col):
        return self.inputs.get((row, col), "")

    def used_range(self):
        if not self.kind:
            return 0, 0
        return max(k[0] for k in self.kind) + 1, max(k[1] for k in self.kind) + 1


def _tarjan(nodes, succ):
    """Strongly connected components in dependency order (iterative Tarjan)."""
    index = {}
    low = {}
    on_stack = set()
    stack = []
    comps = []
    counter = 0
    for root in nodes:
        if root in index:
            continue
        work = [(root, 0)]
        while work:
            v, i = work.pop()
            if i == 0:
                index[v] = low[v] = counter
                counter += 1
                stack.append(v)
                on_stack.add(v)
            children = succ.get(v, ())
            if i < len(children):
                work.append((v, i + 1))
                w = children[i]
                if w not in index:
                    work.append((w, 0))
                elif w in on_stack:
                    low[v] = min(low[v], index[w])
                continue
            for w in children:
                if w in on_stack and index[w] > index[v]:
                    low[v] = min(low[v], low[w])
            if low[v] == index[v]:
                comp = []
                while True:
                    w = stack.pop()
                    on_stack.discard(w)
                    comp.append(w)
                    if w == v:
                        break
                comps.append(comp)
    comps.reverse()
    return comps


def evaluate(tree, ctx):
    kind = tree[0]
    if kind == "num" or kind == "str" or kind == "bool":
        return tree[1]
    if kind == "ref":
        return ctx.get(tree[1], tree[2])
    if kind == "range":
        return RangeRef(ctx, *tree[1:])
    if kind == "err":
        raise Error(tree[1])
    if kind == "bin":
        return functions.binary(tree[1], deref(evaluate(tree[2], ctx)), deref(evaluate(tree[3], ctx)))
    if kind == "neg":
        return -functions.num(deref(evaluate(tree[1], ctx)))
    if kind == "pct":
        return functions.num(deref(evaluate(tree[1], ctx))) / 100.0
    if kind == "call":
        return functions.call(tree[1], tree[2], ctx)
    raise VALUE


def deref(v):
    if isinstance(v, RangeRef):
        return v.single()
    if isinstance(v, Error):
        raise v
    return v


sys.setrecursionlimit(max(sys.getrecursionlimit(), 20_000))
