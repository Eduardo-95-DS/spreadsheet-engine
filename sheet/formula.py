"""Cell addresses and the formula parser.

Addresses: A1, $B$2, and ranges A1:C10 (rows and columns are 0-based
internally). A formula starts with "=". Grammar, loosest to tightest:

  comparison   = <> < > <= >=
  concatenation  &
  additive     + -
  multiplicative * /
  power        ^
  unary        - +
  percent      postfix %
  primary      number, "text", TRUE/FALSE, #ERROR!, reference, range,
               function call NAME(arg, ...), ( expression )

Syntax trees are tuples, which are fast to walk:
  ("num", x) ("str", s) ("bool", b) ("err", code)
  ("ref", row, col) ("range", r0, c0, r1, c1)
  ("neg", e) ("pct", e) ("bin", op, a, b) ("call", NAME, [args])
"""

import re

from .values import Error

_ADDR = re.compile(r"^\$?([A-Za-z]{1,3})\$?(\d+)$")


class FormulaError(Exception):
    pass


def col_index(letters):
    n = 0
    for ch in letters.upper():
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def col_letters(c):
    s = ""
    c += 1
    while c:
        c, r = divmod(c - 1, 26)
        s = chr(65 + r) + s
    return s


def parse_address(text):
    m = _ADDR.match(text.strip())
    if not m:
        raise FormulaError(f"Bad cell address {text!r}")
    row = int(m.group(2)) - 1
    if row < 0:
        raise FormulaError(f"Bad cell address {text!r}")
    return row, col_index(m.group(1))


def address(row, col):
    return f"{col_letters(col)}{row + 1}"


_TOKEN = re.compile(r"""
    (?P<ws>\s+)
  | (?P<num>(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?)
  | (?P<str>"([^"]|"")*")
  | (?P<err>\#(DIV/0!|VALUE!|REF!|NAME\?|N/A|NUM!|NULL!|CYCLE!))
  | (?P<range>\$?[A-Za-z]{1,3}\$?\d+:\$?[A-Za-z]{1,3}\$?\d+)
  | (?P<name>\$?[A-Za-z_][A-Za-z0-9_.]*\$?\d*)
  | (?P<op><>|<=|>=|[-+*/^&=<>%(),:])
""", re.X)


def tokenize(text):
    out = []
    i = 0
    while i < len(text):
        m = _TOKEN.match(text, i)
        if not m:
            raise FormulaError(f"Unexpected character {text[i]!r} at position {i + 1}")
        kind = m.lastgroup
        val = m.group(kind)
        i = m.end()
        if kind == "ws":
            continue
        out.append((kind, val))
    out.append(("end", None))
    return out


class _Parser:
    def __init__(self, text):
        self.toks = tokenize(text)
        self.i = 0

    def peek(self):
        return self.toks[self.i]

    def take(self):
        t = self.toks[self.i]
        self.i += 1
        return t

    def expect(self, val):
        t = self.take()
        if t[1] != val:
            raise FormulaError(f"Expected {val!r}, found {t[1] or 'the end'}")

    def parse(self):
        e = self.comparison()
        if self.peek()[0] != "end":
            raise FormulaError(f"Unexpected {self.peek()[1]!r}")
        return e

    def comparison(self):
        e = self.concat()
        while self.peek()[1] in ("=", "<>", "<", ">", "<=", ">="):
            op = self.take()[1]
            e = ("bin", op, e, self.concat())
        return e

    def concat(self):
        e = self.additive()
        while self.peek()[1] == "&":
            self.take()
            e = ("bin", "&", e, self.additive())
        return e

    def additive(self):
        e = self.multiplicative()
        while self.peek()[1] in ("+", "-"):
            op = self.take()[1]
            e = ("bin", op, e, self.multiplicative())
        return e

    def multiplicative(self):
        e = self.power()
        while self.peek()[1] in ("*", "/"):
            op = self.take()[1]
            e = ("bin", op, e, self.power())
        return e

    def power(self):
        e = self.unary()
        while self.peek()[1] == "^":
            self.take()
            e = ("bin", "^", e, self.unary())
        return e

    def unary(self):
        if self.peek()[1] == "-":
            self.take()
            return ("neg", self.unary())
        if self.peek()[1] == "+":
            self.take()
            return self.unary()
        return self.percent()

    def percent(self):
        e = self.primary()
        while self.peek()[1] == "%":
            self.take()
            e = ("pct", e)
        return e

    def primary(self):
        kind, val = self.take()
        if kind == "num":
            return ("num", float(val))
        if kind == "str":
            return ("str", val[1:-1].replace('""', '"'))
        if kind == "err":
            return ("err", val)
        if kind == "range":
            a, b = val.split(":")
            r0, c0 = parse_address(a)
            r1, c1 = parse_address(b)
            return ("range", min(r0, r1), min(c0, c1), max(r0, r1), max(c0, c1))
        if kind == "name":
            if self.peek()[1] == "(":
                self.take()
                args = []
                if self.peek()[1] != ")":
                    args.append(self.comparison())
                    while self.peek()[1] == ",":
                        self.take()
                        args.append(self.comparison())
                self.expect(")")
                return ("call", val.upper(), args)
            up = val.upper()
            if up in ("TRUE", "FALSE"):
                return ("bool", up == "TRUE")
            if _ADDR.match(val):
                r, c = parse_address(val)
                return ("ref", r, c)
            raise FormulaError(f"Unknown name {val!r}")
        if val == "(":
            e = self.comparison()
            self.expect(")")
            return e
        raise FormulaError(f"Unexpected {val or 'end of formula'!r}")


def parse_formula(text):
    """Text after the '=' -> syntax tree."""
    return _Parser(text).parse()


def references(tree, cells, ranges):
    """Collect the static cell and range references of a tree."""
    kind = tree[0]
    if kind == "ref":
        cells.add((tree[1], tree[2]))
    elif kind == "range":
        ranges.add(tree[1:])
    elif kind in ("neg", "pct"):
        references(tree[1], cells, ranges)
    elif kind == "bin":
        references(tree[2], cells, ranges)
        references(tree[3], cells, ranges)
    elif kind == "call":
        for a in tree[2]:
            references(a, cells, ranges)


def parse_input(text):
    """A cell input -> ('empty',) | ('value', v) | ('formula', tree) | ('bad', message)."""
    if text is None or text == "":
        return ("empty",)
    if text.startswith("="):
        try:
            return ("formula", parse_formula(text[1:]))
        except FormulaError as e:
            return ("bad", str(e))
    s = text.strip()
    up = s.upper()
    if up in ("TRUE", "FALSE"):
        return ("value", up == "TRUE")
    if up in Error.CODES:
        return ("value", Error(up))
    try:
        return ("value", float(s))
    except ValueError:
        return ("value", text)
