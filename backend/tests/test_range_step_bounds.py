"""Regression tests: range() bounds account for start, stop and step (issue #120).

LoopAnalyzer._inspect_for_iterable() read the iteration count from the stop
argument alone. A countdown such as ``range(n, 0, -1)`` was reported as a fixed
loop of zero iterations, and ``range(0, n, -1)``, which never runs, as O(n).
"""

import ast
import textwrap

import pytest

from app.analyzers.complexity_analyzer import ComplexityAnalyzer
from app.analyzers.loop_analyzer import LoopAnalyzer


def _source(iterable: str) -> str:
    return textwrap.dedent(
        f"""
        def process(n, m, k, arr):
            total = 0
            for i in {iterable}:
                total += i
            return total
        """
    )


def _loop(iterable: str):
    tree = ast.parse(_source(iterable))
    func = tree.body[0]
    return LoopAnalyzer().analyze(func, skip_nested_functions=True)[0]


def _time(source: str) -> str:
    return ComplexityAnalyzer().analyze(ast.parse(textwrap.dedent(source))).time_complexity


@pytest.mark.parametrize(
    "iterable, symbol",
    [
        ("range(n)", "n"),
        ("range(0, n)", "n"),
        ("range(0, n, 2)", "n"),
        ("range(n, 0, -1)", "n"),
        ("range(n, 0, -2)", "n"),
        ("range(n - 1, -1, -1)", "n"),
        ("range(len(arr) - 1, -1, -1)", "arr"),
    ],
)
def test_input_sized_ranges_are_linear(iterable, symbol):
    loop = _loop(iterable)
    assert loop.complexity_class == "O(n)"
    assert loop.bound_symbol == symbol
    assert _time(_source(iterable)) == "O(n)"


def test_countdown_from_input_is_not_constant():
    loop = _loop("range(n, 0, -1)")
    assert loop.bound_symbol == "n"
    assert "Fixed range" not in loop.reasoning


@pytest.mark.parametrize(
    "iterable, count",
    [
        ("range(10)", 10),
        ("range(2, 10)", 8),
        ("range(0, 10, 3)", 4),
        ("range(10, 0, -1)", 10),
        ("range(10, 0, -3)", 4),
        ("range(0, 10, -1)", 0),
        ("range(10, 0)", 0),
    ],
)
def test_literal_ranges_use_exact_count(iterable, count):
    loop = _loop(iterable)
    assert loop.complexity_class == "O(1)"
    assert loop.reasoning == f"Fixed range of {count} iterations."


@pytest.mark.parametrize(
    "iterable, reasoning",
    [
        # Descending from 0 towards a non-negative stop never iterates
        ("range(0, n, -1)", "Fixed range of at most 0 iterations (descending)."),
        ("range(10, n, -1)", "Fixed range of at most 10 iterations (descending)."),
        ("range(n, 10)", "Fixed range of at most 10 iterations."),
        ("range(0, 10, k)", "Fixed range of at most 10 iterations."),
    ],
)
def test_fixed_end_in_step_direction_is_constant(iterable, reasoning):
    loop = _loop(iterable)
    assert loop.complexity_class == "O(1)"
    assert loop.reasoning == reasoning
    assert _time(_source(iterable)) == "O(1)"


@pytest.mark.parametrize("iterable", ["range(0, n, k)", "range(n, 0, k)"])
def test_unknown_step_sign_is_bounded_by_the_symbolic_end(iterable):
    # Whatever the sign of k, the loop runs at most about n times
    loop = _loop(iterable)
    assert loop.complexity_class == "O(n)"
    assert loop.bound_symbol == "n"


@pytest.mark.parametrize("iterable", ["range(0, n, 0)", "range()", "range(*arr)", "range(0, n, 1, 2)"])
def test_unreadable_ranges_are_unknown(iterable):
    loop = _loop(iterable)
    assert loop.bound_symbol == "unknown"
    assert loop.complexity_class == "Unknown"
    result = ComplexityAnalyzer().analyze(ast.parse(_source(iterable)))
    assert result.time_complexity.startswith("Unknown")
    assert result.confidence != "HIGH"


def test_nested_countdown_on_outer_variable_is_quadratic():
    source = """
    def process(n):
        for i in range(n):
            for j in range(i, 0, -1):
                pass
    """
    assert _time(source) == "O(n²)"


def test_nested_countdown_from_zero_adds_nothing():
    source = """
    def process(n):
        for i in range(n):
            for j in range(0, i, -1):
                pass
    """
    assert _time(source) == "O(n)"


@pytest.mark.parametrize("iterable, symbol", [("range(m, n, k)", "m+n"), ("range(n, m, k)", "n+m")])
def test_two_symbolic_ends_with_unknown_step_sign_bound_by_both(iterable, symbol):
    # A negative k makes range(m, n, k) run about m times, a positive one about n times
    loop = _loop(iterable)
    assert loop.bound_symbol == symbol
    assert _time(_source(iterable)) == f"O({symbol})"


def test_two_ends_on_the_same_symbol_stay_linear():
    loop = _loop("range(n - 1, n + 5, k)")
    assert loop.bound_symbol == "n"
    assert loop.complexity_class == "O(n)"


def test_symbolic_step_on_outer_variable_keeps_the_nest_quadratic():
    source = """
    def process(n):
        for i in range(2, n):
            for j in range(i * i, n + 1, i):
                pass
    """
    assert _time(source) == "O(n²)"


@pytest.mark.parametrize("iterable", ["range(3.0)", "range(0, n, 1.5)", "range(-2.0, n)", "range(0, 'n')"])
def test_non_integer_literal_arguments_are_unknown(iterable):
    # range() raises TypeError for these, so no iteration count applies
    loop = _loop(iterable)
    assert loop.bound_symbol == "unknown"
    assert "non-integer" in loop.reasoning


@pytest.mark.parametrize("iterable", ["range(stop=5)", "range(0, stop=n)", "range(n, step=-1)"])
def test_keyword_arguments_are_unknown(iterable):
    # range() takes no keyword arguments
    loop = _loop(iterable)
    assert loop.bound_symbol == "unknown"
    assert loop.complexity_class == "Unknown"
