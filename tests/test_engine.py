from sheet.check import run
from sheet.engine import Sheet
from sheet.formula import parse_address
from sheet.history import Workbook
from sheet.values import display


def put(s, a, t):
    r, c = parse_address(a)
    return s.set_input(r, c, t)


def val(s, a):
    return display(s.value(*parse_address(a)))


def test_only_dependents_recalculate():
    s = Sheet()
    for i in range(1, 101):
        put(s, f"A{i}", str(i))
    put(s, "B1", "=SUM(A1:A100)")
    put(s, "C1", "=A1*2")
    put(s, "D1", "=B1+1")
    dirty = put(s, "A50", "0")
    assert {"B1", "D1"} == {f"{chr(65 + c)}{r + 1}" for r, c in dirty}
    assert val(s, "B1") == str(5050 - 50) and val(s, "D1") == str(5050 - 50 + 1)


def test_circular_references_and_recovery():
    s = Sheet()
    put(s, "A1", "=B1+1")
    put(s, "B1", "=A1+1")
    put(s, "C1", "=A1*2")
    assert [val(s, a) for a in ("A1", "B1", "C1")] == ["#CYCLE!"] * 3
    put(s, "B1", "5")
    assert [val(s, a) for a in ("A1", "B1", "C1")] == ["6", "5", "12"]
    put(s, "D1", "=D1")
    assert val(s, "D1") == "#CYCLE!"


def test_indirect_follows_its_target():
    s = Sheet()
    put(s, "A1", "1")
    put(s, "A2", "2")
    put(s, "B1", "1")
    put(s, "C1", "=INDIRECT(\"A\"&B1)*10")
    assert val(s, "C1") == "10"
    put(s, "B1", "2")
    assert val(s, "C1") == "20"
    put(s, "A2", "7")  # C1 now depends on A2 only through INDIRECT
    assert val(s, "C1") == "70"
    put(s, "A1", "100")  # no longer read
    assert val(s, "C1") == "70"


def test_offset_range_dependencies():
    s = Sheet()
    for i in range(1, 6):
        put(s, f"A{i}", str(i))
    put(s, "B1", "2")
    put(s, "C1", "=SUM(OFFSET(A1,B1,0,2,1))")
    assert val(s, "C1") == "7"
    put(s, "A4", "10")
    assert val(s, "C1") == "13"


def test_deleting_and_bad_formulas():
    s = Sheet()
    put(s, "A1", "5")
    put(s, "B1", "=A1+1")
    put(s, "A1", "")
    assert val(s, "B1") == "1"
    put(s, "C1", "=1+")
    assert val(s, "C1") == "#NAME?"


def test_random_edits_match_full_recalculation():
    ok, mismatches, history_bad = run(400, seed=5, show=0)
    assert ok, (mismatches, history_bad)


def test_history_past_states(tmp_path):
    path = str(tmp_path / "book.db")
    wb = Workbook(path)
    wb.edit(0, 0, "1")
    wb.edit(0, 1, "=A1*10")
    wb.edit(0, 0, "2")
    assert wb.window(0, 0, 0, 1, at=2)[(0, 1)] == ("=A1*10", 10.0)
    assert wb.window(0, 0, 0, 1, at=3)[(0, 1)] == ("=A1*10", 20.0)
    assert wb.window(0, 0, 0, 1, at=1) == {(0, 0): ("1", 1.0)}
    assert wb.history.inputs_at(2) == wb.history.replay(2)
    # Reopening the file brings back the latest state.
    again = Workbook(path)
    assert again.version == 3 and again.sheet.value(0, 1) == 20.0
