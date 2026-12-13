# spreadsheet-engine

A spreadsheet engine written from scratch in Python, the kind behind Excel or
Google Sheets, with a full edit history: any past version of the sheet can
be viewed. It has:
- a hand-written formula parser and 139 functions with Excel's error values;
- recalculation of only the cells an edit affects;
- an edit history in SQLite;
- a browser grid in plain JavaScript, with a history slider.

No spreadsheet or formula library is used. Only the Python standard library
is needed; Playwright is optional, for the browser test.

## Quick start

```
python -m sheet demo book.db --rows 5000      # a demo workbook (100,000 cells)
python -m sheet serve book.db                 # open http://127.0.0.1:8000/
python -m sheet serve new.db --import data.csv
```

In the grid, click a cell, then type a value or a formula in the bar and
press Enter. Arrow keys and the mouse wheel move around. The history slider
shows any past state, read-only; **Live** goes back to the current one.

## Formulas

- **Operators:** `+ - * / ^ & = <> < > <= >=`, unary minus and `%`.
- **References:** `A1`, `$A$1`, ranges `A1:C10`.
- **Literals:** numbers, `"text"`, `TRUE`/`FALSE`, error values.

Values follow Excel. An empty cell is 0 in arithmetic and "" in text. TRUE
is 1. Text that looks like a number converts. Numbers sort before text, and
text before booleans. Text comparisons ignore case.

Errors: `#DIV/0!`, `#VALUE!`, `#REF!`, `#NAME?`, `#N/A`, `#NUM!`, and
`#CYCLE!` for cells on a circular reference.

Functions (139):

| Group | Functions |
|---|---|
| Math | SUM, PRODUCT, ROUND/ROUNDUP/ROUNDDOWN, INT, TRUNC, MOD, POWER, SQRT, EXP, LN, LOG, LOG10, CEILING, FLOOR, GCD, LCM, FACT, COMBIN, trigonometry, SUMIF(S), SUMPRODUCT, SUMSQ |
| Statistics | COUNT, COUNTA, COUNTBLANK, COUNTIF(S), AVERAGE, AVERAGEIF(S), MAX, MIN, MAXIFS, MINIFS, MEDIAN, MODE, STDEV/VAR (sample and population), LARGE, SMALL, RANK, PERCENTILE, QUARTILE, CORREL, COVAR |
| Logic | IF, IFS, IFERROR, IFNA, AND, OR, XOR, NOT, CHOOSE, SWITCH |
| Information | the IS functions, N, T, NA |
| Text | CONCAT(ENATE), TEXTJOIN, LEN, LEFT, RIGHT, MID, UPPER, LOWER, PROPER, TRIM, SUBSTITUTE, REPLACE, FIND, SEARCH, REPT, VALUE, EXACT, CHAR, CODE |
| Lookup | VLOOKUP, HLOOKUP, XLOOKUP, MATCH, INDEX, OFFSET, INDIRECT, ROW(S), COLUMN(S), ADDRESS |
| Dates | DATE, YEAR, MONTH, DAY, WEEKDAY, EDATE, EOMONTH, DAYS, NETWORKDAYS, WORKDAY, TIME, HOUR, MINUTE, SECOND |

IF, IFS, IFERROR, IFNA, CHOOSE and SWITCH evaluate only the branch they use.
Dates are serial numbers counted from 1899-12-30, as in Excel's 1900 system
after February 1900.

## How recalculation works

`sheet/engine.py` keeps every formula's dependencies:
- the static references written in it;
- the dynamic ones it actually read through INDIRECT, OFFSET or INDEX the
  last time it ran.

Dependents of a cell are found through a direct map for single cells and a
bucket index (64 rows per bucket) for ranges. A formula reading A1:A100000
is stored once, not 100,000 times.

An edit marks the cell and everything that depends on it, transitively.
Only those cells are recalculated, in dependency order, found with Tarjan's
strongly connected components. A component with more than one cell, or a
cell that reads itself, is a circular reference, and its cells get `#CYCLE!`.

If a formula reads a dirty cell that the order didn't put first, that cell
is computed on the spot. This happens when INDIRECT or OFFSET points
somewhere new. `full_recalculation()` recomputes everything from scratch,
and the checks below compare the two after every edit.

## History

`sheet/history.py` stores every edit (cell, old input, new input) in SQLite
with a sequence number, plus compressed snapshots of all inputs:
- every 1,000 edits, or every cells / 100 edits on large sheets;
- an imported sheet as state 0.

A past state is the nearest snapshot plus a replay of the edits after it.
Its values are computed lazily: only the visible cells and what they depend
on are parsed and evaluated. If those formulas contain a circular reference,
the state is fully recalculated, so cycles show the same `#CYCLE!` as
everywhere else.

## Checking it

```
python -m pytest                                # 141 tests: 132 hand-checked formulas, engine, history, server, browser
python -m sheet.check --edits 10000 --seed 1    # incremental vs full recalculation, and history
python -m sheet.bench --rows 50000              # 1 million cells
```

`sheet.check` builds a 30 x 12 sheet and makes random edits: numbers, text,
deletions, and formulas using ranges, lookups, INDIRECT, OFFSET, INDEX,
errors, and formulas that create and break circular references. After every
edit, a fresh sheet built from the same inputs with a full recalculation
must show the same value in every cell.

It also checks the history on 50 random past states. Each state's inputs
must equal a replay from the start, and its lazily computed values must
equal a full recalculation.

`tests/test_functions.py` has 132 hand-checked formulas. `tests/test_browser.py`
opens the grid in Chrome with Playwright, edits a cell, checks that the
dependent cell updates, and moves the history slider back.

### Current results

On a 4-core machine:

| Check | Result |
|---|---|
| 10,000 random edits, seed 1 and seed 2 | incremental equals full recalculation after every edit (8,180 and 8,679 of the states had a circular reference); 50 past states each equal a replay and a full recalculation |
| 1 million cells (50,000 rows x 20 columns: 10 of numbers, 10 of formulas including SUM/MAX over the row, a running total per 1,000-row block, IF, ROUND and VLOOKUP) | built and fully recalculated in 29 s |
| Edits that recalculate about 2,000 cells | median 13 ms, slowest 156 ms, including saving to the history |
| Past states, inputs plus a 30 x 12 window of values | median 19 ms; up to 0.8 s the first time a snapshot is decoded |
| Incremental values after the edits vs a fresh full recalculation | identical |
| Peak memory in the benchmark | about 3.2 GB (two copies of the sheet during the final comparison) |
| Browser, 5,000-row workbook | edit plus redraw in 73 ms |

### Known limits

- One sheet per workbook.
- No inserting or deleting rows and columns.
- No dynamic arrays (formulas that spill into neighboring cells).
- No Excel file import or export.

The first load of a past state on a very large sheet is slow, because the
whole snapshot is decoded.

## Layout

```
sheet/
  values.py      values, conversions and comparisons
  formula.py     addresses and the formula parser
  functions.py   operators and the function library
  engine.py      dependency graph and recalculation
  history.py     SQLite history, workbooks, lazy past states
  server.py      JSON API for the grid
  static/        index.html and grid.js
  check.py       incremental vs full recalculation
  bench.py       1 million cell benchmark
  cli.py         command line
tests/
```
