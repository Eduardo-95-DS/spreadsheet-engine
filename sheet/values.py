"""Cell values and the conversions between them.

A value is one of:
  None          an empty cell
  float         a number (whole numbers display without a decimal point)
  str           text
  bool          TRUE or FALSE
  Error         an error value such as #DIV/0!

Conversions follow Excel: an empty cell is 0 in arithmetic and "" in text;
TRUE is 1; text that looks like a number converts in arithmetic, other text
gives #VALUE!. Errors pass through operators and most functions.
"""

import re


class Error(Exception):
    """An error value. Raised inside functions, stored as a cell value."""

    CODES = ("#DIV/0!", "#VALUE!", "#REF!", "#NAME?", "#N/A", "#NUM!", "#NULL!", "#CYCLE!")

    def __init__(self, code):
        super().__init__(code)
        self.code = code

    def __eq__(self, other):
        return isinstance(other, Error) and other.code == self.code

    def __hash__(self):
        return hash(self.code)

    def __repr__(self):
        return self.code


DIV0 = Error("#DIV/0!")
VALUE = Error("#VALUE!")
REF = Error("#REF!")
NAME = Error("#NAME?")
NA = Error("#N/A")
NUM = Error("#NUM!")
CYCLE = Error("#CYCLE!")

_NUMBER = re.compile(r"^\s*[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?\s*$")


def is_error(v):
    return isinstance(v, Error)


def to_number(v):
    """Value -> float, raising Error when it can't be a number."""
    if isinstance(v, Error):
        raise v
    if v is None:
        return 0.0
    if isinstance(v, bool):
        return 1.0 if v else 0.0
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        s = v.strip()
        if s.endswith("%") and _NUMBER.match(s[:-1]):
            return float(s[:-1]) / 100
        if _NUMBER.match(s):
            return float(s)
        raise VALUE
    raise VALUE


def to_text(v):
    if isinstance(v, Error):
        raise v
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, float):
        return format_number(v)
    return str(v)


def to_bool(v):
    if isinstance(v, Error):
        raise v
    if v is None:
        return False
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v != 0
    if isinstance(v, str):
        up = v.strip().upper()
        if up == "TRUE":
            return True
        if up == "FALSE":
            return False
    raise VALUE


def format_number(x):
    if x != x or x in (float("inf"), float("-inf")):
        return "#NUM!"
    if x == int(x) and abs(x) < 1e15:
        return str(int(x))
    s = repr(round(x, 15 - max(0, len(str(int(abs(x)))))))
    if "e" in s:
        return f"{x:.10g}"
    return s


def display(v):
    """How a value shows in a cell."""
    if v is None:
        return ""
    if isinstance(v, Error):
        return v.code
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, float):
        return format_number(v)
    return v


def type_rank(v):
    """Excel's ordering across types: numbers < text < booleans."""
    if isinstance(v, bool):
        return 2
    if isinstance(v, str):
        return 1
    return 0


def compare(a, b):
    """-1, 0 or 1. Empty compares as 0 or "" depending on the other side; text ignores case."""
    if isinstance(a, Error):
        raise a
    if isinstance(b, Error):
        raise b
    if a is None:
        a = "" if isinstance(b, str) else (False if isinstance(b, bool) else 0.0)
    if b is None:
        b = "" if isinstance(a, str) else (False if isinstance(a, bool) else 0.0)
    ra, rb = type_rank(a), type_rank(b)
    if ra != rb:
        return -1 if ra < rb else 1
    if isinstance(a, str):
        a, b = a.lower(), b.lower()
    if a < b:
        return -1
    if a > b:
        return 1
    return 0
