"""Large-sheet benchmark.

  python -m sheet.bench --rows 50000

Builds a sheet of rows x 20 columns (1 million cells at 50,000 rows): ten
columns of numbers and ten of formulas per row. The formula columns are
row arithmetic, IF, ROUND, SUM and MAX over the row, a running total that
restarts every 1,000 rows, and a VLOOKUP into a small rate table.
Then it times:
  - building the sheet and the first full recalculation;
  - edits that each recalculate about 2,000 cells (a number at the start of
    a running-total block, which reaches the whole block twice), median and
    slowest;
  - loading random past states of the history (inputs, plus the values of a
    30 x 12 window computed lazily);
and checks that the incremental values equal a fresh full recalculation.
"""

import argparse
import random
import resource
import statistics
import sys
import time

from .check import compare_sheets
from .engine import Sheet
from .formula import address
from .history import Workbook

BLOCK = 1000


def make_inputs(rows, seed=1):
    rng = random.Random(seed)
    inputs = {}
    for r in range(rows):
        n = r + 1
        for c in range(10):
            inputs[(r, c)] = str(rng.randint(1, 99))
        first = r - r % BLOCK
        inputs[(r, 10)] = f"=A{n}*B{n}"
        inputs[(r, 11)] = f"=K{n}+C{n}"
        inputs[(r, 12)] = f"=IF(L{n}>2500,L{n},0)"
        inputs[(r, 13)] = f"=ROUND(M{n}/3,2)"
        inputs[(r, 14)] = f"=SUM(A{n}:J{n})"
        inputs[(r, 15)] = f"=N{n}" if r == first else f"=P{n - 1}+N{n}"
        inputs[(r, 16)] = f"=MAX(F{n}:J{n})"
        inputs[(r, 17)] = f"=VLOOKUP(MOD(D{n},10),$V$1:$W$10,2,FALSE)"
        inputs[(r, 18)] = f"=O{n}*R{n}"
        inputs[(r, 19)] = f"=P{n}-S{n}"
    for i in range(10):
        inputs[(i, 21)] = str(i)
        inputs[(i, 22)] = str(round(1 + i / 10, 2))
    return inputs


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m sheet.bench")
    ap.add_argument("--rows", type=int, default=50_000)
    ap.add_argument("--edits", type=int, default=20)
    ap.add_argument("--states", type=int, default=20)
    ap.add_argument("--seed", type=int, default=1)
    args = ap.parse_args(argv)
    rng = random.Random(args.seed)

    inputs = make_inputs(args.rows, args.seed)
    t = time.perf_counter()
    wb = Workbook.from_inputs(inputs)
    print(f"Sheet: {len(inputs):,} cells ({args.rows:,} rows x 20 columns), built and fully "
          f"recalculated in {time.perf_counter() - t:.1f} s")

    times, sizes = [], []
    for _ in range(args.edits):
        block = rng.randrange(args.rows // BLOCK) if args.rows >= BLOCK else 0
        r = block * BLOCK
        t = time.perf_counter()
        dirty = wb.edit(r, rng.choice([0, 1, 2]), str(rng.randint(1, 99)))
        times.append((time.perf_counter() - t) * 1000)
        sizes.append(len(dirty))
    print(f"Edits recalculating about {statistics.median(sizes):,.0f} cells: median {statistics.median(times):.0f} ms, "
          f"slowest {max(times):.0f} ms (includes saving the edit to the history)")

    loads = []
    for _ in range(args.states):
        seq = rng.randint(0, wb.version)
        r0 = rng.randrange(max(1, args.rows - 30))
        t = time.perf_counter()
        wb.window(r0, 0, r0 + 29, 11, at=seq)
        loads.append((time.perf_counter() - t) * 1000)
    print(f"Past states ({args.states} random of {wb.version}), inputs plus a 30 x 12 window of values: "
          f"median {statistics.median(loads):.0f} ms, slowest {max(loads):.0f} ms "
          f"(the first load decodes the snapshot)")

    t = time.perf_counter()
    fresh = Sheet.from_inputs(dict(wb.sheet.inputs))
    diff = compare_sheets(wb.sheet, fresh)
    print(f"Incremental values vs a fresh full recalculation ({time.perf_counter() - t:.1f} s): "
          f"{'identical' if diff is None else f'DIFFER at {address(*diff[0])}: {diff[1]!r} vs {diff[2]!r}'}")
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    print(f"Peak memory {peak:,.0f} MB")
    return 0 if diff is None else 1


if __name__ == "__main__":
    sys.exit(main())
