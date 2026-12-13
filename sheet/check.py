"""Random edits: incremental recalculation must equal full recalculation.

  python -m sheet.check --edits 10000 --seed 1

Builds a generated sheet with numbers, text and formulas (arithmetic, SUM
and other range functions, IF, VLOOKUP, INDIRECT, OFFSET, INDEX, text
functions and errors), then makes random edits: new numbers, new formulas,
formulas that create or break circular references, and deletions. After
every edit, a fresh sheet built from the same inputs with a full
recalculation must show exactly the same value in every cell. The history
is checked too: random past states loaded from snapshots must equal a
replay of every edit from the start.
"""

import argparse
import random
import sys
import time

from .engine import Sheet
from .formula import address
from .history import SNAPSHOT_EVERY, Workbook
from .values import Error

ROWS, COLS = 30, 12
DATA_COLS = 4  # columns A-D hold numbers and text; INDIRECT and OFFSET only point there


def _cell(rng, cols=COLS):
    return address(rng.randrange(ROWS), rng.randrange(cols))


def _data_cell(rng):
    return address(rng.randrange(ROWS), rng.randrange(DATA_COLS))


def _range(rng):
    r0, c0 = rng.randrange(ROWS), rng.randrange(COLS)
    r1, c1 = min(ROWS - 1, r0 + rng.randrange(6)), min(COLS - 1, c0 + rng.randrange(3))
    return f"{address(r0, c0)}:{address(r1, c1)}"


def random_formula(rng):
    a, b = _cell(rng), _cell(rng)
    choices = [
        lambda: f"={a}+{b}",
        lambda: f"={a}*{rng.randint(-3, 3)}-{b}",
        lambda: f"={a}/{b}",
        lambda: f"=SUM({_range(rng)})",
        lambda: f"=AVERAGE({_range(rng)})",
        lambda: f"=MAX({_range(rng)})-MIN({_range(rng)})",
        lambda: f"=COUNTIF({_range(rng)},\">{rng.randint(0, 50)}\")",
        lambda: f"=SUMPRODUCT({address(0, 0)}:{address(4, 0)},{address(0, 1)}:{address(4, 1)})",
        lambda: f"=IF({a}>{rng.randint(0, 50)},{b},\"low\")",
        lambda: f"=IFERROR({a}/{b},0)",
        lambda: f"=VLOOKUP({rng.randint(0, 60)},A1:D{ROWS},{rng.randint(2, 4)},TRUE)",
        lambda: f"=INDIRECT(\"{'ABCD'[rng.randrange(4)]}\"&{rng.randint(1, ROWS)})*2",
        lambda: f"=INDIRECT(\"A\"&(MOD({_data_cell(rng)},{ROWS})+1))",
        lambda: f"=SUM(OFFSET(A1,MOD({_data_cell(rng)},{ROWS - 5}),{rng.randrange(DATA_COLS)},3,1))",
        lambda: f"=INDEX(A1:D{ROWS},{rng.randint(1, ROWS)},{rng.randint(1, 4)})+1",
        lambda: f"=LEN({a})&\"-\"&UPPER({b})",
        lambda: f"=ROUND({a}*1.5,{rng.randint(0, 2)})",
        lambda: f"={a}&{b}",
        lambda: f"=COUNTA({_range(rng)})",
        lambda: f"=MATCH({a},{_range(rng)},0)",
    ]
    return rng.choice(choices)()


def random_input(rng):
    r = rng.random()
    if r < 0.35:
        return str(rng.randint(0, 60))
    if r < 0.42:
        return rng.choice(["apple", "Banana", "kiwi", "", "TRUE"])
    if r < 0.5:
        return ""
    return random_formula(rng)


def same(a, b):
    if isinstance(a, float) and isinstance(b, float):
        return a == b or abs(a - b) <= 1e-9 * max(1.0, abs(a), abs(b))
    if isinstance(a, Error) or isinstance(b, Error):
        return a == b
    return a == b and type(a) is type(b)


def compare_sheets(a, b):
    keys = set(a.kind) | set(b.kind)
    for k in sorted(keys):
        va, vb = a.values.get(k), b.values.get(k)
        if not same(va, vb):
            return k, va, vb
    return None


def run(edits, seed, out=sys.stdout, show=3):
    rng = random.Random(seed)
    wb = Workbook()
    start = time.perf_counter()
    for r in range(ROWS):
        for c in range(DATA_COLS):
            wb.edit(r, c, str(rng.randint(0, 60)))
    mismatches = []
    cycles = 0
    for i in range(edits):
        if rng.random() < 0.6:
            r, c = rng.randrange(ROWS), rng.randrange(DATA_COLS, COLS)
        else:
            r, c = rng.randrange(ROWS), rng.randrange(DATA_COLS)
        text = random_input(rng) if c >= DATA_COLS else str(rng.randint(0, 60)) if rng.random() < 0.9 else ""
        wb.edit(r, c, text)
        fresh = Sheet.from_inputs(dict(wb.sheet.inputs))
        diff = compare_sheets(wb.sheet, fresh)
        cycles += sum(1 for v in wb.sheet.values.values() if isinstance(v, Error) and v.code == "#CYCLE!") > 0
        if diff:
            mismatches.append((i, address(*diff[0]), diff[1], diff[2]))
    history_bad = 0
    for _ in range(50):
        seq = rng.randint(0, wb.version)
        inputs = wb.history.inputs_at(seq)
        if inputs != wb.history.replay(seq):
            history_bad += 1
            continue
        # Values of a past window, computed lazily, must equal a full recalculation.
        full = Sheet.from_inputs(inputs)
        win = wb.window(0, 0, ROWS - 1, COLS - 1, at=seq)
        if any(not same(v, full.values.get(k)) for k, (_, v) in win.items()):
            history_bad += 1
    elapsed = time.perf_counter() - start
    ok = not mismatches and not history_bad
    print(f"{edits} random edits (seed {seed}) in {elapsed:.0f} s: "
          f"{'incremental equals full recalculation after every edit' if not mismatches else f'{len(mismatches)} MISMATCHES'}; "
          f"states with a circular reference: {cycles}", file=out)
    print(f"History: 50 random past states out of {wb.version} (snapshots every {SNAPSHOT_EVERY}): "
          f"{'inputs equal a full replay and lazily computed values equal a full recalculation' if not history_bad else f'{history_bad} differ'}", file=out)
    for m in mismatches[:show]:
        print(f"  after edit {m[0]}: {m[1]} incremental {m[2]!r}, full {m[3]!r}", file=out)
    return ok, len(mismatches), history_bad


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m sheet.check")
    ap.add_argument("--edits", type=int, default=10_000)
    ap.add_argument("--seed", type=int, default=1)
    args = ap.parse_args(argv)
    ok, _, _ = run(args.edits, args.seed)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
