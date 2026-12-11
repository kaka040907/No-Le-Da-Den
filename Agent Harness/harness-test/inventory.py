"""Small inventory module used to test the agent-harness pipeline."""


def _validate_qty(qty):
    if not (isinstance(qty, int) and not isinstance(qty, bool) and qty > 0):
        raise ValueError("qty must be a positive integer")


class Inventory:
    def __init__(self):
        self.items = {}

    def add(self, name, qty):
        _validate_qty(qty)
        self.items[name] = self.items.get(name, 0) + qty

    def remove(self, name, qty):
        _validate_qty(qty)
        if name not in self.items:
            raise KeyError(name)
        new = self.items[name] - qty
        if new < 0:
            raise ValueError("cannot remove more than available quantity")
        if new == 0:
            del self.items[name]
        else:
            self.items[name] = new

    def total(self):
        return sum(self.items.values())

    def low_stock(self, threshold):
        return sorted(n for n, q in self.items.items() if q <= threshold)
