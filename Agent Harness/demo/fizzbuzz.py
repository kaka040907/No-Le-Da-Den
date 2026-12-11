"""FizzBuzz module."""


def fizzbuzz(n: int) -> list[str]:
    """Return a list of FizzBuzz strings for integers from 1 to n.

    Args:
        n: Upper bound integer (inclusive).

    Returns:
        A list of strings of length n (or empty list if n <= 0).

    Raises:
        TypeError: If n is not an int or is a bool.
    """
    if isinstance(n, bool) or not isinstance(n, int):
        raise TypeError("n must be an integer")
    if n <= 0:
        return []

    result: list[str] = []
    for i in range(1, n + 1):
        if i % 15 == 0:
            result.append("FizzBuzz")
        elif i % 3 == 0:
            result.append("Fizz")
        elif i % 5 == 0:
            result.append("Buzz")
        else:
            result.append(str(i))
    return result


if __name__ == "__main__":
    for item in fizzbuzz(15):
        print(item)
