import unittest
from inventory import Inventory


class TestInventory(unittest.TestCase):
    def setUp(self):
        self.inv = Inventory()

    # Rule 1: add(name, qty) adds qty to existing quantity; new name starts at 0.
    def test_add_new_name_starts_at_zero(self):
        self.inv.add('a', 3)
        self.assertEqual(self.inv.items['a'], 3)

    def test_add_accumulates(self):
        self.inv.add('a', 2)
        self.inv.add('a', 3)
        self.assertEqual(self.inv.items['a'], 5)

    # Rule 2: add and remove raise ValueError when qty is not a positive integer (bools excluded).
    def test_add_rejects_invalid_qty(self):
        for invalid in (0, -1, 1.5, '2', None, True, False):
            with self.subTest(qty=invalid):
                with self.assertRaises(ValueError):
                    self.inv.add('a', invalid)

    def test_remove_rejects_invalid_qty(self):
        self.inv.add('a', 5)
        for invalid in (0, -1, 1.5, '2', None, True, False):
            with self.subTest(qty=invalid):
                with self.assertRaises(ValueError):
                    self.inv.remove('a', invalid)
        self.assertEqual(self.inv.items['a'], 5)

    # Rule 3: remove raises KeyError for unknown name, ValueError if negative, deletes at 0.
    def test_remove_unknown_name_raises_keyerror(self):
        with self.assertRaises(KeyError):
            self.inv.remove('zzz', 1)

    def test_remove_below_zero_raises_valueerror(self):
        self.inv.add('a', 2)
        with self.assertRaises(ValueError):
            self.inv.remove('a', 3)
        self.assertEqual(self.inv.items['a'], 2)

    def test_remove_to_zero_deletes_name(self):
        self.inv.add('a', 2)
        self.inv.remove('a', 2)
        self.assertNotIn('a', self.inv.items)

    def test_remove_partial(self):
        self.inv.add('a', 5)
        self.inv.remove('a', 2)
        self.assertEqual(self.inv.items['a'], 3)

    # Rule 4: total() returns the sum of all quantities.
    def test_total_sums_quantities(self):
        self.inv.add('a', 2)
        self.inv.add('b', 3)
        self.inv.add('a', 1)
        self.assertEqual(self.inv.total(), 6)

    def test_total_empty(self):
        self.assertEqual(self.inv.total(), 0)

    # Rule 5: low_stock(threshold) returns names with qty <= threshold, sorted alphabetically.
    def test_low_stock_inclusive_and_sorted(self):
        self.inv.add('c', 1)
        self.inv.add('a', 5)
        self.inv.add('b', 3)
        self.inv.add('d', 10)
        self.assertEqual(self.inv.low_stock(5), ['a', 'b', 'c'])

    def test_low_stock_excludes_removed(self):
        self.inv.add('a', 1)
        self.inv.remove('a', 1)
        self.assertEqual(self.inv.low_stock(10), [])


if __name__ == '__main__':
    unittest.main()
