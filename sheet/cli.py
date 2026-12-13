"""Command-line interface.

  python -m sheet serve book.db [--port 8000] [--import data.csv]
  python -m sheet demo book.db [--rows 5000]     # a workbook to try the grid with
  python -m sheet.check --edits 10000
  python -m sheet.bench --rows 50000
"""

import argparse
import csv
import os
import sys

from .history import Workbook
from .server import serve


def import_csv(path):
    inputs = {}
    with open(path, newline="", encoding="utf-8") as f:
        for r, row in enumerate(csv.reader(f)):
            for c, text in enumerate(row):
                if text != "":
                    inputs[(r, c)] = text
    return inputs


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m sheet", description="Spreadsheet engine with history")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("serve", help="open a workbook in the browser grid")
    p.add_argument("book")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--import", dest="csv", help="start a new workbook from a CSV file")
    p = sub.add_parser("demo", help="create a demo workbook")
    p.add_argument("book")
    p.add_argument("--rows", type=int, default=5000)
    args = ap.parse_args(argv)

    if args.cmd == "demo":
        from .bench import make_inputs
        if os.path.exists(args.book):
            print(f"{args.book} already exists", file=sys.stderr)
            return 1
        wb = Workbook.from_inputs(make_inputs(args.rows), path=args.book)
        print(f"Wrote {len(wb.sheet.inputs):,} cells to {args.book}. Open it with: python -m sheet serve {args.book}")
        return 0
    if args.csv:
        if os.path.exists(args.book):
            print(f"{args.book} already exists; --import starts a new workbook", file=sys.stderr)
            return 1
        wb = Workbook.from_inputs(import_csv(args.csv), path=args.book)
    else:
        wb = Workbook(args.book)
    serve(wb, args.port)
    return 0
