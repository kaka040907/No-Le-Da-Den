# Inventory spec

`inventory.py` must follow these rules.

1. `add(name, qty)` adds `qty` to the existing quantity of `name` (it does not replace it). A new name starts at 0.
2. `add` and `remove` raise `ValueError` when `qty` is not a positive integer. `True`/`False` are not valid quantities.
3. `remove(name, qty)` raises `KeyError` when `name` is unknown, and `ValueError` when it would make the quantity negative. When the quantity reaches exactly 0, the name is removed from the inventory.
4. `total()` returns the sum of all quantities.
5. `low_stock(threshold)` returns names whose quantity is less than or equal to `threshold`, sorted alphabetically.
6. There is a file `test_inventory.py` using `unittest` with at least one test per rule above (at least 6 tests).
7. There is a file `CHANGELOG.md` listing each bug that was fixed, one line per bug.
