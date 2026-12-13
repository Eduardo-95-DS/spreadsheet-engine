"""Operators and the function library (about 100 functions).

Functions get their arguments evaluated, except IF, IFS, IFERROR, IFNA,
CHOOSE and SWITCH, which evaluate only the branch they need (so an error or
circular reference in an unused branch does no harm). A range argument
arrives as a RangeRef; numbers inside ranges are used and text, booleans and
empty cells are skipped, while values typed directly as arguments are
converted (Excel's rule for SUM, AVERAGE and friends).

Dates are serial numbers: days since 1899-12-30 (Excel's 1900 system for any
date after February 1900).
"""

import math
import re
from datetime import date, timedelta

from .values import (DIV0, NA, NUM, REF, VALUE, Error, compare, to_bool, to_number,
                     to_text, type_rank)

EPOCH = date(1899, 12, 30)


def _ref_class():
    from .engine import RangeRef
    return RangeRef


def num(v):
    return to_number(v)


# --- operators ------------------------------------------------------------

def binary(op, a, b):
    if op == "&":
        return to_text(a) + to_text(b)
    if op in ("=", "<>", "<", ">", "<=", ">="):
        c = compare(a, b)
        return {"=": c == 0, "<>": c != 0, "<": c < 0, ">": c > 0, "<=": c <= 0, ">=": c >= 0}[op]
    x, y = to_number(a), to_number(b)
    if op == "+":
        return x + y
    if op == "-":
        return x - y
    if op == "*":
        return x * y
    if op == "/":
        if y == 0:
            raise DIV0
        return x / y
    if op == "^":
        if x == 0 and y < 0:
            raise DIV0
        try:
            r = x ** y
        except OverflowError:
            raise NUM from None
        if isinstance(r, complex):
            raise NUM
        return float(r)
    raise VALUE


# --- argument helpers -------------------------------------------------------

def _is_ref(v):
    return isinstance(v, (_ref_class(), _ListRef))


def scalar(v):
    if _is_ref(v):
        v = v.single()
    if isinstance(v, Error):
        raise v
    return v


def numbers(args):
    """Numbers for SUM-like functions (ranges: numbers only; direct args: converted)."""
    out = []
    for a in args:
        if _is_ref(a):
            for v in a.values():
                if isinstance(v, Error):
                    raise v
                if isinstance(v, float) and not isinstance(v, bool):
                    out.append(v)
        else:
            if isinstance(a, Error):
                raise a
            if a is None:
                continue
            out.append(to_number(a))
    return out


def all_values(args):
    out = []
    for a in args:
        if _is_ref(a):
            out.extend(a.values())
        else:
            out.append(a)
    return out


def grid(a):
    """A RangeRef or scalar as a list of rows (positions kept)."""
    if _is_ref(a):
        return [[a.value(i, j) for j in range(a.cols)] for i in range(a.rows)]
    return [[a]]


def flat(a):
    return [v for row in grid(a) for v in row]


def integer(v):
    return int(math.trunc(num(scalar(v))))


def _criteria(crit):
    """Excel criteria like ">5", "<>a", "=x", "ab*" or a value -> predicate."""
    if isinstance(crit, str):
        m = re.match(r"^(<=|>=|<>|<|>|=)?(.*)$", crit, re.S)
        op, rest = m.group(1) or "=", m.group(2)
        try:
            target = float(rest)
        except ValueError:
            target = rest
            if rest.upper() in ("TRUE", "FALSE"):
                target = rest.upper() == "TRUE"
    else:
        op, target = "=", crit
    if isinstance(target, str) and op in ("=", "<>") and any(ch in target for ch in "*?"):
        rx = re.compile("^" + re.escape(target).replace(r"\*", ".*").replace(r"\?", ".") + "$", re.I | re.S)

        def pred(v):
            ok = isinstance(v, str) and rx.match(v) is not None
            return ok if op == "=" else not ok
        return pred

    def pred(v):
        if isinstance(v, Error):
            return False
        if v is None:
            if op in ("=", "<>") and target == "":
                return (op == "=")
            return op == "<>"
        if isinstance(target, float) and not isinstance(target, bool):
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                if isinstance(v, str):
                    try:
                        v = float(v)
                    except ValueError:
                        return op == "<>"
                else:
                    return op == "<>"
        elif isinstance(target, str):
            if not isinstance(v, str):
                return op == "<>"
        elif isinstance(target, bool):
            if not isinstance(v, bool):
                return op == "<>"
        c = compare(v, target)
        return {"=": c == 0, "<>": c != 0, "<": c < 0, ">": c > 0, "<=": c <= 0, ">=": c >= 0}[op]
    return pred


def _ifs_mask(pairs):
    """pairs: [(range, criteria), ...] -> list of booleans per position."""
    mask = None
    shape = None
    for rng, crit in pairs:
        vals = flat(rng)
        if shape is None:
            shape = len(vals)
        elif len(vals) != shape:
            raise VALUE
        pred = _criteria(scalar(crit))
        m = [pred(v) for v in vals]
        mask = m if mask is None else [a and b for a, b in zip(mask, m)]
    return mask


# --- special forms (lazy) ---------------------------------------------------

def _lazy(name, args, ctx, ev):
    if name == "IF":
        if not 2 <= len(args) <= 3:
            raise VALUE
        cond = to_bool(scalar(ev(args[0], ctx)))
        if cond:
            return ev(args[1], ctx)
        return ev(args[2], ctx) if len(args) == 3 else False
    if name == "IFS":
        if len(args) % 2:
            raise VALUE
        for i in range(0, len(args), 2):
            if to_bool(scalar(ev(args[i], ctx))):
                return ev(args[i + 1], ctx)
        raise NA
    if name in ("IFERROR", "IFNA"):
        if len(args) != 2:
            raise VALUE
        try:
            v = ev(args[0], ctx)
            if _is_ref(v):
                v = v.single()
            if isinstance(v, Error):
                raise v
            return v
        except Error as e:
            if name == "IFNA" and e.code != "#N/A":
                raise
            e.__traceback__ = None
            return ev(args[1], ctx)
    if name == "CHOOSE":
        if len(args) < 2:
            raise VALUE
        k = integer(ev(args[0], ctx))
        if not 1 <= k < len(args):
            raise VALUE
        return ev(args[k], ctx)
    if name == "SWITCH":
        if len(args) < 3:
            raise VALUE
        target = scalar(ev(args[0], ctx))
        i = 1
        while i + 1 < len(args):
            if compare(target, scalar(ev(args[i], ctx))) == 0:
                return ev(args[i + 1], ctx)
            i += 2
        if i < len(args):
            return ev(args[i], ctx)
        raise NA
    return None


LAZY = {"IF", "IFS", "IFERROR", "IFNA", "CHOOSE", "SWITCH"}
CATCH = {"ISERROR", "ISNA", "ISERR", "ISBLANK", "ISNUMBER", "ISTEXT", "ISLOGICAL", "N", "T"}  # see errors as values


def call(name, arg_trees, ctx):
    from .engine import RangeRef, evaluate

    def ev(tree, c):
        if tree[0] == "ref":
            return RangeRef(c, tree[1], tree[2], tree[1], tree[2])
        return evaluate(tree, c)

    if name in LAZY:
        return _lazy(name, arg_trees, ctx, ev)
    fn = FUNCTIONS.get(name)
    if fn is None:
        raise Error("#NAME?")
    if name in CATCH:
        args = []
        for t in arg_trees:
            try:
                args.append(ev(t, ctx))
            except Error as e:
                e.__traceback__ = None
                args.append(Error(e.code))
        return fn(*args)
    args = [ev(t, ctx) for t in arg_trees]
    if name in REF_FUNCTIONS:
        return fn(ctx, *args)
    return fn(*args)


# --- math -------------------------------------------------------------------

def _round(x, digits, mode):
    x = num(scalar(x))
    d = integer(digits)
    f = 10.0 ** d
    y = abs(x) * f
    if mode == "round":
        y = math.floor(y + 0.5 + 1e-9 * max(1.0, y))
    elif mode == "up":
        y = math.ceil(y - 1e-9 * max(1.0, y))
    else:
        y = math.floor(y + 1e-9 * max(1.0, y))
    return math.copysign(y / f, x) if y else 0.0


def _sum(*a):
    return math.fsum(numbers(a))


def _product(*a):
    p = 1.0
    for x in numbers(a):
        p *= x
    return p


def _mod(a, b):
    x, y = num(scalar(a)), num(scalar(b))
    if y == 0:
        raise DIV0
    return x - y * math.floor(x / y)


def _need(cond, err=NUM):
    if not cond:
        raise err


def _sqrt(a):
    x = num(scalar(a))
    _need(x >= 0)
    return math.sqrt(x)


def _ln(a):
    x = num(scalar(a))
    _need(x > 0)
    return math.log(x)


def _log(a, base=10.0):
    x, b = num(scalar(a)), num(scalar(base))
    _need(x > 0 and b > 0)
    if b == 1:
        raise DIV0
    return math.log(x) / math.log(b)


def _ceiling(a, sig=1.0):
    x, s = num(scalar(a)), num(scalar(sig))
    if s == 0:
        return 0.0
    _need(not (x > 0 and s < 0))
    return math.ceil(x / s - 1e-12) * s


def _floor(a, sig=1.0):
    x, s = num(scalar(a)), num(scalar(sig))
    if s == 0:
        raise DIV0
    _need(not (x > 0 and s < 0))
    return math.floor(x / s + 1e-12) * s


def _fact(a):
    n = integer(a)
    _need(n >= 0)
    return float(math.factorial(n))


def _combin(a, b):
    n, k = integer(a), integer(b)
    _need(n >= 0 and 0 <= k <= n)
    return float(math.comb(n, k))


def _gcd(*a):
    xs = [int(x) for x in numbers(a)]
    _need(all(x >= 0 for x in xs))
    g = 0
    for x in xs:
        g = math.gcd(g, x)
    return float(g)


def _lcm(*a):
    xs = [int(x) for x in numbers(a)]
    _need(all(x >= 0 for x in xs))
    m = 1
    for x in xs:
        if x == 0:
            return 0.0
        m = m * x // math.gcd(m, x)
    return float(m)


def _even(a):
    x = num(scalar(a))
    y = math.ceil(abs(x) / 2) * 2
    return math.copysign(y, x) if x else 0.0


def _odd(a):
    x = num(scalar(a))
    y = math.ceil(abs(x))
    if y % 2 == 0:
        y += 1
    return math.copysign(y, x) if x else 1.0


def _sumif(rng, crit, sum_rng=None):
    vals = flat(rng)
    targets = flat(sum_rng) if sum_rng is not None else vals
    pred = _criteria(scalar(crit))
    total = 0.0
    for v, t in zip(vals, targets):
        if pred(v) and isinstance(t, float) and not isinstance(t, bool):
            total += t
    return total


def _sumifs(sum_rng, *pairs):
    if len(pairs) % 2:
        raise VALUE
    targets = flat(sum_rng)
    mask = _ifs_mask(list(zip(pairs[::2], pairs[1::2])))
    if len(mask) != len(targets):
        raise VALUE
    return math.fsum(t for t, m in zip(targets, mask) if m and isinstance(t, float) and not isinstance(t, bool))


def _sumproduct(*arrays):
    grids = [flat(a) for a in arrays]
    if len({len(g) for g in grids}) != 1:
        raise VALUE
    total = 0.0
    for vals in zip(*grids):
        p = 1.0
        for v in vals:
            if isinstance(v, Error):
                raise v
            p *= v if isinstance(v, float) and not isinstance(v, bool) else 0.0
        total += p
    return total


# --- statistics -------------------------------------------------------------

def _count(*a):
    n = 0
    for x in a:
        if _is_ref(x):
            n += sum(1 for v in x.values() if isinstance(v, float) and not isinstance(v, bool))
        else:
            try:
                if x is not None and not isinstance(x, Error):
                    to_number(x)
                    n += 1
            except Error as e:
                e.__traceback__ = None
    return float(n)


def _counta(*a):
    n = 0
    for x in a:
        if _is_ref(x):
            n += sum(1 for v in x.values() if v is not None)
        else:
            n += 1
    return float(n)


def _countblank(rng):
    vals = flat(rng)
    return float(sum(1 for v in vals if v is None or v == ""))


def _countif(rng, crit):
    pred = _criteria(scalar(crit))
    return float(sum(1 for v in flat(rng) if pred(v)))


def _countifs(*pairs):
    if len(pairs) % 2 or not pairs:
        raise VALUE
    return float(sum(_ifs_mask(list(zip(pairs[::2], pairs[1::2])))))


def _average(*a):
    xs = numbers(a)
    if not xs:
        raise DIV0
    return math.fsum(xs) / len(xs)


def _averageif(rng, crit, avg_rng=None):
    vals = flat(rng)
    targets = flat(avg_rng) if avg_rng is not None else vals
    pred = _criteria(scalar(crit))
    xs = [t for v, t in zip(vals, targets) if pred(v) and isinstance(t, float) and not isinstance(t, bool)]
    if not xs:
        raise DIV0
    return math.fsum(xs) / len(xs)


def _averageifs(avg_rng, *pairs):
    targets = flat(avg_rng)
    mask = _ifs_mask(list(zip(pairs[::2], pairs[1::2])))
    xs = [t for t, m in zip(targets, mask) if m and isinstance(t, float) and not isinstance(t, bool)]
    if not xs:
        raise DIV0
    return math.fsum(xs) / len(xs)


def _maxifs(target, *pairs, use_max=True):
    targets = flat(target)
    mask = _ifs_mask(list(zip(pairs[::2], pairs[1::2])))
    xs = [t for t, m in zip(targets, mask) if m and isinstance(t, float) and not isinstance(t, bool)]
    if not xs:
        return 0.0
    return max(xs) if use_max else min(xs)


def _max(*a):
    xs = numbers(a)
    return max(xs) if xs else 0.0


def _min(*a):
    xs = numbers(a)
    return min(xs) if xs else 0.0


def _median(*a):
    xs = sorted(numbers(a))
    if not xs:
        raise NUM
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2


def _mode(*a):
    xs = numbers(a)
    counts = {}
    for x in xs:
        counts[x] = counts.get(x, 0) + 1
    best = max(counts.values()) if counts else 0
    if best < 2:
        raise NA
    for x in xs:
        if counts[x] == best:
            return x


def _var(xs, sample):
    n = len(xs)
    if n < (2 if sample else 1):
        raise DIV0
    m = math.fsum(xs) / n
    return math.fsum((x - m) ** 2 for x in xs) / (n - 1 if sample else n)


def _kth(rng, k, largest):
    xs = sorted(numbers([rng]), reverse=largest)
    i = integer(k)
    _need(1 <= i <= len(xs))
    return xs[i - 1]


def _rank(x, rng, order=0.0):
    v = num(scalar(x))
    xs = numbers([rng])
    if v not in xs:
        raise NA
    if num(scalar(order)):
        return float(1 + sum(1 for y in xs if y < v))
    return float(1 + sum(1 for y in xs if y > v))


def _percentile(rng, p):
    xs = sorted(numbers([rng]))
    q = num(scalar(p))
    _need(xs and 0 <= q <= 1)
    pos = q * (len(xs) - 1)
    lo = math.floor(pos)
    hi = min(lo + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)


def _quartile(rng, q):
    k = integer(q)
    _need(0 <= k <= 4)
    return _percentile(rng, k / 4)


def _pairs(a, b):
    xa, xb = flat(a), flat(b)
    if len(xa) != len(xb):
        raise NA
    out = [(x, y) for x, y in zip(xa, xb)
           if isinstance(x, float) and not isinstance(x, bool) and isinstance(y, float) and not isinstance(y, bool)]
    return out


def _correl(a, b):
    ps = _pairs(a, b)
    if len(ps) < 2:
        raise DIV0
    mx = math.fsum(p[0] for p in ps) / len(ps)
    my = math.fsum(p[1] for p in ps) / len(ps)
    sxy = math.fsum((x - mx) * (y - my) for x, y in ps)
    sxx = math.fsum((x - mx) ** 2 for x, _ in ps)
    syy = math.fsum((y - my) ** 2 for _, y in ps)
    if sxx == 0 or syy == 0:
        raise DIV0
    return sxy / math.sqrt(sxx * syy)


def _covar(a, b, sample=False):
    ps = _pairs(a, b)
    n = len(ps)
    if n < (2 if sample else 1):
        raise DIV0
    mx = math.fsum(p[0] for p in ps) / n
    my = math.fsum(p[1] for p in ps) / n
    return math.fsum((x - mx) * (y - my) for x, y in ps) / (n - 1 if sample else n)


# --- logic and information ---------------------------------------------------

def _bools(args):
    """Truth values for AND/OR/XOR: text and empty cells inside ranges are skipped."""
    out = []
    for a in args:
        if _is_ref(a):
            for v in a.values():
                if isinstance(v, Error):
                    raise v
                if v is None or isinstance(v, str):
                    continue
                out.append(to_bool(v))
        else:
            out.append(to_bool(a))
    if not out:
        raise VALUE
    return out


def _and(*a):
    return all(_bools(a))


def _or(*a):
    return any(_bools(a))


def _xor(*a):
    return sum(_bools(a)) % 2 == 1


def _raw(v):
    if _is_ref(v):
        return v.single()
    return v


def _is(test):
    def f(v):
        try:
            x = _raw(v)
        except Error as e:
            e.__traceback__ = None
            x = Error(e.code)
        return test(x)
    return f


# --- text ---------------------------------------------------------------------

def _text(v):
    return to_text(scalar(v))


def _left(s, n=1.0):
    k = integer(n)
    _need(k >= 0, VALUE)
    return _text(s)[:k]


def _right(s, n=1.0):
    k = integer(n)
    _need(k >= 0, VALUE)
    t = _text(s)
    return t[len(t) - k:] if k else ""


def _mid(s, start, n):
    a, k = integer(start), integer(n)
    _need(a >= 1 and k >= 0, VALUE)
    return _text(s)[a - 1:a - 1 + k]


def _find(needle, hay, start=1.0, ci=False):
    n, h, a = _text(needle), _text(hay), integer(start)
    _need(1 <= a <= len(h) + 1, VALUE)
    if ci:
        rx = re.compile(re.escape(n).replace(r"\*", ".*").replace(r"\?", "."), re.I | re.S)
        m = rx.search(h, a - 1)
        if not m:
            raise VALUE
        return float(m.start() + 1)
    i = h.find(n, a - 1)
    if i < 0:
        raise VALUE
    return float(i + 1)


def _substitute(s, old, new, which=None):
    t, o, n = _text(s), _text(old), _text(new)
    if not o:
        return t
    if which is None:
        return t.replace(o, n)
    k = integer(which)
    _need(k >= 1, VALUE)
    idx = -1
    for _ in range(k):
        idx = t.find(o, idx + 1)
        if idx < 0:
            return t
    return t[:idx] + n + t[idx + len(o):]


def _replace(s, start, n, new):
    t, a, k = _text(s), integer(start), integer(n)
    _need(a >= 1 and k >= 0, VALUE)
    return t[:a - 1] + _text(new) + t[a - 1 + k:]


def _rept(s, n):
    k = integer(n)
    _need(k >= 0, VALUE)
    return _text(s) * k


def _value(s):
    v = scalar(s)
    if isinstance(v, float):
        return v
    return to_number(to_text(v))


def _textjoin(delim, ignore_empty, *a):
    d = _text(delim)
    skip = to_bool(scalar(ignore_empty))
    parts = []
    for v in all_values(a):
        if isinstance(v, Error):
            raise v
        t = to_text(v)
        if skip and t == "":
            continue
        parts.append(t)
    return d.join(parts)


def _proper(s):
    return re.sub(r"[A-Za-z]+", lambda m: m.group(0)[0].upper() + m.group(0)[1:].lower(), _text(s))


def _char(n):
    k = integer(n)
    _need(1 <= k <= 255, VALUE)
    return chr(k)


def _code(s):
    t = _text(s)
    if not t:
        raise VALUE
    return float(ord(t[0]))


# --- lookup and reference -----------------------------------------------------

def _match(x, rng, mode=1.0):
    target = scalar(x)
    if target is None:
        raise NA
    vals = flat(rng)
    m = integer(mode)
    if m == 0:
        if isinstance(target, str) and any(ch in target for ch in "*?"):
            pred = _criteria("=" + target)
            for i, v in enumerate(vals):
                if pred(v):
                    return float(i + 1)
            raise NA
        for i, v in enumerate(vals):
            if v is None or isinstance(v, Error):
                continue
            if type_rank(v) == type_rank(target) and compare(v, target) == 0:
                return float(i + 1)
        raise NA
    # Sorted data: binary search, like Excel. 1 = largest value <= target in
    # ascending data; -1 = smallest value >= target in descending data.
    lo, hi, best = 0, len(vals) - 1, -1
    while lo <= hi:
        mid = (lo + hi) // 2
        v = vals[mid]
        if v is None or isinstance(v, Error):
            hi = mid - 1
            continue
        c = compare(v, target)
        if (m > 0 and c <= 0) or (m < 0 and c >= 0):
            best = mid
            lo = mid + 1
        else:
            hi = mid - 1
    if best < 0:
        raise NA
    return float(best + 1)


def _vlookup(x, rng, col, approx=True):
    rows = grid(rng)
    k = integer(col)
    _need(1 <= k <= len(rows[0]), REF)
    first = _ListRef([r[0] for r in rows])
    i = int(_match(x, first, 1.0 if to_bool(scalar(approx)) else 0.0)) - 1
    return rows[i][k - 1]


class _ListRef:
    """A plain list that functions can treat like a one-column range."""

    def __init__(self, vals):
        self.vals = vals
        self.rows = len(vals)
        self.cols = 1

    def value(self, i, j):
        return self.vals[i]

    def values(self):
        return list(self.vals)

    def single(self):
        if len(self.vals) == 1:
            return self.vals[0]
        raise VALUE


def _hlookup(x, rng, row, approx=True):
    rows = grid(rng)
    k = integer(row)
    _need(1 <= k <= len(rows), REF)
    i = int(_match(x, _ListRef(rows[0]), 1.0 if to_bool(scalar(approx)) else 0.0)) - 1
    return rows[k - 1][i]


def _xlookup(x, look, ret, if_missing=None):
    vals = flat(look)
    outs = flat(ret)
    if len(vals) != len(outs):
        raise VALUE
    target = scalar(x)
    for v, o in zip(vals, outs):
        if v is not None and not isinstance(v, Error) and compare(v, target) == 0:
            return o
    if if_missing is not None:
        return scalar(if_missing)
    raise NA


def _index(ctx, rng, row, col=None):
    from .engine import RangeRef
    if not isinstance(rng, RangeRef):
        raise VALUE
    if col is None:
        # One number: a position along a single row or column.
        r, c = (1, integer(row)) if rng.rows == 1 else (integer(row), 1)
    else:
        r, c = integer(row), integer(col)
    _need(1 <= r <= rng.rows and 1 <= c <= rng.cols, REF)
    return RangeRef(ctx, rng.r0 + r - 1, rng.c0 + c - 1, rng.r0 + r - 1, rng.c0 + c - 1, dynamic=True)


def _offset(ctx, ref, rows, cols, height=None, width=None):
    from .engine import RangeRef
    if not _is_ref(ref):
        raise VALUE
    dr, dc = integer(rows), integer(cols)
    h = integer(height) if height is not None else ref.rows
    w = integer(width) if width is not None else ref.cols
    _need(h >= 1 and w >= 1, REF)
    return RangeRef(ctx, ref.r0 + dr, ref.c0 + dc, ref.r0 + dr + h - 1, ref.c0 + dc + w - 1, dynamic=True)


def _indirect(ctx, text, a1=True):
    from .engine import RangeRef
    from .formula import FormulaError, parse_address
    t = _text(text).strip()
    try:
        if ":" in t:
            a, b = t.split(":", 1)
            r0, c0 = parse_address(a)
            r1, c1 = parse_address(b)
            return RangeRef(ctx, min(r0, r1), min(c0, c1), max(r0, r1), max(c0, c1), dynamic=True)
        r, c = parse_address(t)
        return RangeRef(ctx, r, c, r, c, dynamic=True)
    except FormulaError:
        raise REF from None


def _row(ctx, ref=None):
    if ref is None:
        raise VALUE
    return float(ref.r0 + 1)


def _column(ctx, ref=None):
    if ref is None:
        raise VALUE
    return float(ref.c0 + 1)


def _address(row, col, abs_num=1.0):
    from .formula import col_letters
    r, c, a = integer(row), integer(col), integer(abs_num)
    _need(r >= 1 and c >= 1, VALUE)
    letters = col_letters(c - 1)
    return {1: f"${letters}${r}", 2: f"{letters}${r}", 3: f"${letters}{r}", 4: f"{letters}{r}"}.get(a, f"${letters}${r}")


# --- dates ----------------------------------------------------------------------

def _to_date(v):
    x = num(scalar(v))
    _need(x >= 0)
    return EPOCH + timedelta(days=int(math.floor(x)))


def _serial(d):
    return float((d - EPOCH).days)


def _date(y, m, d):
    yy, mm, dd = integer(y), integer(m), integer(d)
    if yy < 1900:
        yy += 1900
    total = yy * 12 + (mm - 1)
    yy, mm = divmod(total, 12)
    try:
        base = date(yy, mm + 1, 1)
    except ValueError:
        raise NUM from None
    return _serial(base + timedelta(days=dd - 1))


def _edate(start, months):
    d = _to_date(start)
    total = d.year * 12 + d.month - 1 + integer(months)
    y, m = divmod(total, 12)
    last = (date(y + (m + 1) // 12, (m + 1) % 12 + 1, 1) - timedelta(days=1)).day
    return _serial(date(y, m + 1, min(d.day, last)))


def _eomonth(start, months):
    d = _to_date(start)
    total = d.year * 12 + d.month - 1 + integer(months) + 1
    y, m = divmod(total, 12)
    return _serial(date(y, m + 1, 1) - timedelta(days=1))


def _weekday(v, kind=1.0):
    d = _to_date(v)
    k = integer(kind)
    wd = d.isoweekday()  # Monday 1 .. Sunday 7
    if k == 1:
        return float(wd % 7 + 1)  # Sunday 1
    if k == 2:
        return float(wd)
    if k == 3:
        return float(wd - 1)
    raise NUM


def _time_part(v, part):
    x = num(scalar(v))
    secs = round((x - math.floor(x)) * 86400)
    return float({"h": secs // 3600 % 24, "m": secs // 60 % 60, "s": secs % 60}[part])


def _days(end, start):
    return math.floor(num(scalar(end))) - math.floor(num(scalar(start)))


def _networkdays(start, end):
    a, b = _to_date(start), _to_date(end)
    sign = 1
    if a > b:
        a, b, sign = b, a, -1
    n = 0
    d = a
    while d <= b:
        if d.weekday() < 5:
            n += 1
        d += timedelta(days=1)
    return float(n * sign)


def _workday(start, days):
    d = _to_date(start)
    k = integer(days)
    step = 1 if k >= 0 else -1
    while k:
        d += timedelta(days=step)
        if d.weekday() < 5:
            k -= step
    return _serial(d)


def _n(v):
    x = _raw(v)
    if isinstance(x, Error):
        raise x
    if isinstance(x, bool):
        return 1.0 if x else 0.0
    return x if isinstance(x, float) else 0.0


def _t(v):
    x = _raw(v)
    if isinstance(x, Error):
        raise x
    return x if isinstance(x, str) else ""


def _na():
    raise NA


def _f(fn):
    """Wrap a one-number function."""
    def g(v):
        return float(fn(num(scalar(v))))
    return g


def _safe(fn, check):
    def g(v):
        x = num(scalar(v))
        _need(check(x))
        return float(fn(x))
    return g


FUNCTIONS = {
    # math
    "SUM": _sum, "PRODUCT": _product, "ABS": _f(abs), "SIGN": _f(lambda x: (x > 0) - (x < 0)),
    "ROUND": lambda x, d=0.0: _round(x, d, "round"), "ROUNDUP": lambda x, d=0.0: _round(x, d, "up"),
    "ROUNDDOWN": lambda x, d=0.0: _round(x, d, "down"), "INT": _f(math.floor), "TRUNC": lambda x, d=0.0: _round(x, d, "down"),
    "MOD": _mod, "POWER": lambda a, b: binary("^", scalar(a), scalar(b)), "SQRT": _sqrt, "EXP": _f(math.exp),
    "LN": _ln, "LOG": _log, "LOG10": lambda a: _log(a, 10.0), "PI": lambda: math.pi,
    "CEILING": _ceiling, "FLOOR": _floor, "QUOTIENT": lambda a, b: float(math.trunc(binary("/", scalar(a), scalar(b)))),
    "GCD": _gcd, "LCM": _lcm, "FACT": _fact, "COMBIN": _combin, "EVEN": _even, "ODD": _odd,
    "DEGREES": _f(math.degrees), "RADIANS": _f(math.radians), "SIN": _f(math.sin), "COS": _f(math.cos),
    "TAN": _f(math.tan), "ASIN": _safe(math.asin, lambda x: -1 <= x <= 1), "ACOS": _safe(math.acos, lambda x: -1 <= x <= 1),
    "ATAN": _f(math.atan), "ATAN2": lambda x, y: math.atan2(num(scalar(y)), num(scalar(x))),
    "SUMIF": _sumif, "SUMIFS": _sumifs, "SUMPRODUCT": _sumproduct,
    "SUMSQ": lambda *a: math.fsum(x * x for x in numbers(a)),
    # statistics
    "COUNT": _count, "COUNTA": _counta, "COUNTBLANK": _countblank, "COUNTIF": _countif, "COUNTIFS": _countifs,
    "AVERAGE": _average, "AVERAGEIF": _averageif, "AVERAGEIFS": _averageifs,
    "MAX": _max, "MIN": _min, "MAXIFS": lambda t, *p: _maxifs(t, *p, use_max=True),
    "MINIFS": lambda t, *p: _maxifs(t, *p, use_max=False), "MEDIAN": _median, "MODE": _mode,
    "STDEV": lambda *a: math.sqrt(_var(numbers(a), True)), "STDEV.S": lambda *a: math.sqrt(_var(numbers(a), True)),
    "STDEVP": lambda *a: math.sqrt(_var(numbers(a), False)), "STDEV.P": lambda *a: math.sqrt(_var(numbers(a), False)),
    "VAR": lambda *a: _var(numbers(a), True), "VAR.S": lambda *a: _var(numbers(a), True),
    "VARP": lambda *a: _var(numbers(a), False), "VAR.P": lambda *a: _var(numbers(a), False),
    "LARGE": lambda r, k: _kth(r, k, True), "SMALL": lambda r, k: _kth(r, k, False), "RANK": _rank,
    "PERCENTILE": _percentile, "QUARTILE": _quartile, "CORREL": _correl,
    "COVAR": lambda a, b: _covar(a, b, False), "COVARIANCE.S": lambda a, b: _covar(a, b, True),
    # logic and information
    "AND": _and, "OR": _or, "XOR": _xor, "NOT": lambda v: not to_bool(scalar(v)),
    "TRUE": lambda: True, "FALSE": lambda: False, "NA": _na,
    "ISBLANK": _is(lambda x: x is None), "ISNUMBER": _is(lambda x: isinstance(x, float) and not isinstance(x, bool)),
    "ISTEXT": _is(lambda x: isinstance(x, str)), "ISERROR": _is(lambda x: isinstance(x, Error)),
    "ISNA": _is(lambda x: isinstance(x, Error) and x.code == "#N/A"), "ISLOGICAL": _is(lambda x: isinstance(x, bool)),
    "ISERR": _is(lambda x: isinstance(x, Error) and x.code != "#N/A"),
    "ISEVEN": lambda v: integer(v) % 2 == 0, "ISODD": lambda v: integer(v) % 2 == 1, "N": _n, "T": _t,
    # text
    "CONCATENATE": lambda *a: "".join(_text(x) for x in a), "CONCAT": lambda *a: "".join(to_text(v) for v in all_values(a)),
    "LEN": lambda s: float(len(_text(s))), "LEFT": _left, "RIGHT": _right, "MID": _mid,
    "UPPER": lambda s: _text(s).upper(), "LOWER": lambda s: _text(s).lower(), "PROPER": _proper,
    "TRIM": lambda s: re.sub(" +", " ", _text(s)).strip(),
    "SUBSTITUTE": _substitute, "REPLACE": _replace, "FIND": _find,
    "SEARCH": lambda n, h, a=1.0: _find(n, h, a, ci=True), "REPT": _rept, "VALUE": _value,
    "EXACT": lambda a, b: _text(a) == _text(b), "TEXTJOIN": _textjoin, "CHAR": _char, "CODE": _code,
    # lookup and reference
    "VLOOKUP": _vlookup, "HLOOKUP": _hlookup, "MATCH": _match, "XLOOKUP": _xlookup,
    "ROWS": lambda r: float(r.rows) if _is_ref(r) else 1.0, "COLUMNS": lambda r: float(r.cols) if _is_ref(r) else 1.0,
    "INDEX": _index, "OFFSET": _offset, "INDIRECT": _indirect, "ROW": _row, "COLUMN": _column, "ADDRESS": _address,
    # dates
    "DATE": _date, "YEAR": lambda v: float(_to_date(v).year), "MONTH": lambda v: float(_to_date(v).month),
    "DAY": lambda v: float(_to_date(v).day), "WEEKDAY": _weekday, "EDATE": _edate, "EOMONTH": _eomonth,
    "DAYS": _days, "HOUR": lambda v: _time_part(v, "h"), "MINUTE": lambda v: _time_part(v, "m"),
    "SECOND": lambda v: _time_part(v, "s"), "NETWORKDAYS": _networkdays, "WORKDAY": _workday,
    "TIME": lambda h, m, s: (integer(h) * 3600 + integer(m) * 60 + integer(s)) / 86400 % 1,
}

REF_FUNCTIONS = {"INDEX", "OFFSET", "INDIRECT", "ROW", "COLUMN"}
NAMES = sorted(set(FUNCTIONS) | LAZY)
