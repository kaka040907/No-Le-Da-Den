import unittest
from fizzbuzz import fizzbuzz


class TestFizzBuzz(unittest.TestCase):
    def test_one(self):
        self.assertEqual(fizzbuzz(1), ['1'])

    def test_fizz(self):
        self.assertEqual(fizzbuzz(3)[-1], 'Fizz')

    def test_buzz(self):
        self.assertEqual(fizzbuzz(5)[-1], 'Buzz')

    def test_fizzbuzz_15(self):
        expected = [
            '1', '2', 'Fizz', '4', 'Buzz',
            'Fizz', '7', '8', 'Fizz', 'Buzz',
            '11', 'Fizz', '13', '14', 'FizzBuzz',
        ]
        self.assertEqual(fizzbuzz(15), expected)

    def test_zero_and_negative(self):
        self.assertEqual(fizzbuzz(0), [])
        self.assertEqual(fizzbuzz(-5), [])

    def test_length_and_types(self):
        result = fizzbuzz(100)
        self.assertEqual(len(result), 100)
        for item in result:
            self.assertIsInstance(item, str)
        self.assertEqual(result[99], 'Buzz')

    def test_invalid_type(self):
        with self.assertRaises(TypeError):
            fizzbuzz('10')
        with self.assertRaises(TypeError):
            fizzbuzz(3.0)

    def test_bool_input(self):
        with self.assertRaises(TypeError):
            fizzbuzz(True)
        with self.assertRaises(TypeError):
            fizzbuzz(False)

    def test_none_input(self):
        with self.assertRaises(TypeError):
            fizzbuzz(None)

    def test_large_multiple_of_15(self):
        r = fizzbuzz(30)
        self.assertEqual(r[29], 'FizzBuzz')
        self.assertEqual(r[-1], 'FizzBuzz')


if __name__ == '__main__':
    unittest.main()
