"""Hand-checked examples (expected values worked out by hand or taken from
Excel's documented behavior)."""

import pytest

from sheet.engine import Sheet
from sheet.formula import parse_address
from sheet.values import display


@pytest.fixture
def sheet():
    s = Sheet()
    data = {
        "A1": "10", "A2": "20", "A3": "30", "A4": "apple", "A5": "",
        "B1": "1", "B2": "2", "B3": "3", "B4": "TRUE",
        "C1": "north", "C2": "south", "C3": "north",
        "D1": "45291",  # 2023-12-31
    }
    for a, t in data.items():
        r, c = parse_address(a)
        s.set_input(r, c, t)
    return s


def calc(s, formula):
    s.set_input(99, 25, formula)  # Z100
    return display(s.value(99, 25))


@pytest.mark.parametrize("formula,expected", [
    ("=1+2*3", "7"), ("=-2^2", "4"), ("=2^-1", "0.5"), ("=50%", "0.5"), ("=\"a\"&1&TRUE", "a1TRUE"),
    ("=1/0", "#DIV/0!"), ("=\"x\"+1", "#VALUE!"), ("=\"3\"+1", "4"), ("=A5+1", "1"), ("=A5", "0"),
    ("=1=1.0", "TRUE"), ("=\"a\"=\"A\"", "TRUE"), ("=\"b\">\"A\"", "TRUE"), ("=1<\"a\"", "TRUE"),
    ("=SUM(A1:A5)", "60"), ("=SUM(A1:A3,\"5\",TRUE)", "66"), ("=SUM(A1:B4)", "66"),
    ("=AVERAGE(A1:A4)", "20"), ("=COUNT(A1:A5)", "3"), ("=COUNTA(A1:A5)", "4"), ("=COUNTBLANK(A1:A5)", "1"),
    ("=MAX(A1:A4)", "30"), ("=MIN(A1:A3)", "10"), ("=MEDIAN(1,3,2,4)", "2.5"),
    ("=PRODUCT(A1:A2)", "200"), ("=SUMPRODUCT(A1:A3,B1:B3)", "140"),
    ("=SUMIF(C1:C3,\"north\",A1:A3)", "40"), ("=SUMIFS(A1:A3,C1:C3,\"north\",B1:B3,\">1\")", "30"),
    ("=COUNTIF(A1:A4,\">15\")", "2"), ("=COUNTIF(C1:C3,\"n*\")", "2"), ("=COUNTIFS(C1:C3,\"north\",A1:A3,\"<>10\")", "1"),
    ("=AVERAGEIF(C1:C3,\"north\",A1:A3)", "20"), ("=MAXIFS(A1:A3,C1:C3,\"north\")", "30"),
    ("=ROUND(2.5,0)", "3"), ("=ROUND(-2.5,0)", "-3"), ("=ROUND(1.005,2)", "1.01"), ("=ROUNDUP(1.21,1)", "1.3"),
    ("=ROUNDDOWN(-1.29,1)", "-1.2"), ("=INT(-1.5)", "-2"), ("=TRUNC(-1.5)", "-1"), ("=MOD(-3,2)", "1"),
    ("=MOD(3,0)", "#DIV/0!"), ("=SQRT(-1)", "#NUM!"), ("=POWER(2,10)", "1024"), ("=LOG(8,2)", "3"),
    ("=CEILING(4.1,2)", "6"), ("=FLOOR(4.9,2)", "4"), ("=FACT(5)", "120"), ("=COMBIN(5,2)", "10"),
    ("=GCD(12,18)", "6"), ("=LCM(4,6)", "12"), ("=EVEN(3)", "4"), ("=ODD(2)", "3"), ("=ABS(-3)", "3"),
    ("=STDEV(2,4,4,4,5,5,7,9)", "2.1380899352994"), ("=STDEV.P(2,4,4,4,5,5,7,9)", "2"), ("=VAR.P(1,2,3,4)", "1.25"),
    ("=LARGE(A1:A3,1)", "30"), ("=SMALL(A1:A3,2)", "20"), ("=RANK(20,A1:A3)", "2"),
    ("=PERCENTILE(A1:A3,0.5)", "20"), ("=QUARTILE(A1:A3,1)", "15"), ("=CORREL(A1:A3,B1:B3)", "1"),
    ("=IF(A1>5,\"big\",\"small\")", "big"), ("=IF(FALSE,1/0,2)", "2"), ("=IFERROR(1/0,\"no\")", "no"),
    ("=IFNA(MATCH(99,A1:A3,0),\"none\")", "none"), ("=IFS(A1>50,\"a\",A1>5,\"b\")", "b"),
    ("=AND(A1>5,A2>5)", "TRUE"), ("=OR(A1>50,B4)", "TRUE"), ("=NOT(TRUE)", "FALSE"), ("=XOR(TRUE,TRUE)", "FALSE"),
    ("=CHOOSE(2,\"a\",\"b\",\"c\")", "b"), ("=SWITCH(B2,1,\"one\",2,\"two\",\"other\")", "two"),
    ("=ISBLANK(A5)", "TRUE"), ("=ISNUMBER(A4)", "FALSE"), ("=ISTEXT(A4)", "TRUE"), ("=ISERROR(1/0)", "TRUE"),
    ("=ISNA(NA())", "TRUE"), ("=N(B4)", "1"), ("=T(A4)", "apple"),
    ("=LEN(\"héllo\")", "5"), ("=LEFT(\"spreadsheet\",6)", "spread"), ("=RIGHT(\"abc\",2)", "bc"),
    ("=MID(\"abcdef\",2,3)", "bcd"), ("=UPPER(\"aB\")", "AB"), ("=PROPER(\"hello wORLD\")", "Hello World"),
    ("=TRIM(\"  a   b \")", "a b"), ("=SUBSTITUTE(\"a-b-c\",\"-\",\"+\",2)", "a-b+c"), ("=REPLACE(\"abcdef\",2,3,\"X\")", "aXef"),
    ("=FIND(\"b\",\"abcb\")", "2"), ("=FIND(\"B\",\"abc\")", "#VALUE!"), ("=SEARCH(\"B\",\"abc\")", "2"),
    ("=REPT(\"ab\",3)", "ababab"), ("=VALUE(\"12.5\")", "12.5"), ("=EXACT(\"a\",\"A\")", "FALSE"),
    ("=TEXTJOIN(\",\",TRUE,A1:A5)", "10,20,30,apple"), ("=CONCAT(C1:C2)", "northsouth"), ("=CHAR(65)", "A"), ("=CODE(\"a\")", "97"),
    ("=VLOOKUP(20,A1:C3,3,FALSE)", "south"), ("=VLOOKUP(25,A1:B3,2,TRUE)", "2"), ("=VLOOKUP(5,A1:B3,2,TRUE)", "#N/A"),
    ("=HLOOKUP(2,B1:B3,1,FALSE)", "#N/A"), ("=MATCH(30,A1:A3,0)", "3"), ("=MATCH(25,A1:A3,1)", "2"),
    ("=XLOOKUP(\"south\",C1:C3,A1:A3)", "20"), ("=XLOOKUP(\"west\",C1:C3,A1:A3,\"?\")", "?"),
    ("=INDEX(A1:C3,2,3)", "south"), ("=INDEX(A1:A3,3)", "30"), ("=ROWS(A1:C3)", "3"), ("=COLUMNS(A1:C3)", "3"),
    ("=ROW(B7)", "7"), ("=COLUMN(C1)", "3"), ("=ADDRESS(2,3)", "$C$2"), ("=INDIRECT(\"A\"&2)", "20"),
    ("=SUM(OFFSET(A1,1,0,2,1))", "50"), ("=SUM(INDIRECT(\"A1:A3\"))", "60"),
    ("=DATE(2024,2,29)", "45351"), ("=DATE(2024,14,1)", "45689"), ("=YEAR(D1)", "2023"), ("=MONTH(D1)", "12"),
    ("=DAY(D1)", "31"), ("=WEEKDAY(D1)", "1"), ("=EDATE(DATE(2024,1,31),1)", "45351"), ("=EOMONTH(D1,2)", "45351"),
    ("=DAYS(DATE(2024,3,1),DATE(2024,2,1))", "29"), ("=NETWORKDAYS(DATE(2024,1,1),DATE(2024,1,7))", "5"),
    ("=WORKDAY(DATE(2024,1,5),1)", "45299"), ("=HOUR(0.75)", "18"),
    ("=FOO(1)", "#NAME?"), ("=SUM(", "#NAME?"),
])
def test_functions(sheet, formula, expected):
    assert calc(sheet, formula) == expected
