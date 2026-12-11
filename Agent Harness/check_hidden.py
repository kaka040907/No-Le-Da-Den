"""Independent checker. It is NOT given to the pipeline. Run it after the pipeline from the Agent Harness folder: python check_hidden.py"""
import os
import sys

TARGET = os.path.join(os.path.dirname(os.path.abspath(__file__)), "harness-test")
sys.path.insert(0, TARGET)
from inventory import Inventory  # noqa: E402

results = []


def check(name, fn):
    try:
        fn()
        results.append((True, name))
    except Exception as e:  # noqa: BLE001
        results.append((False, "%s -> %s: %s" % (name, type(e).__name__, e)))


def raises(exc, fn):
    try:
        fn()
    except exc:
        return
    raise AssertionError("expected %s" % exc.__name__)


def r1():
    i = Inventory(); i.add("a", 2); i.add("a", 3)
    assert i.items["a"] == 5


def r2():
    i = Inventory()
    for bad in (0, -1, 1.5, "2", True, False):
        raises(ValueError, lambda: i.add("a", bad))
    i.add("a", 1)
    for bad in (0, -1, True):
        raises(ValueError, lambda: i.remove("a", bad))


def r3():
    i = Inventory(); i.add("a", 2)
    raises(KeyError, lambda: i.remove("zz", 1))
    raises(ValueError, lambda: i.remove("a", 3))
    assert i.items["a"] == 2
    i.remove("a", 2)
    assert "a" not in i.items


def r4():
    i = Inventory(); i.add("a", 2); i.add("b", 5)
    assert i.total() == 7


def r5():
    i = Inventory(); i.add("c", 1); i.add("a", 3); i.add("b", 9)
    assert i.low_stock(3) == ["a", "c"]


def r6():
    here = TARGET
    src = open(os.path.join(here, "test_inventory.py"), encoding="utf-8").read()
    assert "unittest" in src and src.count("def test") >= 6


def r7():
    here = TARGET
    txt = open(os.path.join(here, "CHANGELOG.md"), encoding="utf-8").read().strip()
    assert len([l for l in txt.splitlines() if l.strip()]) >= 4


for n, f in [("rule 1 add accumulates", r1), ("rule 2 validates qty", r2), ("rule 3 remove rules", r3),
             ("rule 4 total sums", r4), ("rule 5 low_stock <= and sorted", r5),
             ("rule 6 test file", r6), ("rule 7 changelog", r7)]:
    check(n, f)
for ok, n in results:
    print(("PASS " if ok else "FAIL ") + n)
print("\n%d/%d rules met" % (sum(ok for ok, _ in results), len(results)))
