"""Regression tests: an empty list literal repeated n times allocates nothing (issue #121).

OperationAnalyzer._inspect_allocations() recorded a ``Linear Array Allocation``
for any list literal multiplied by a name or call. ``[] * n`` is always the
empty list, so it was wrongly reported as O(n) space (and, through the
allocation cost, O(n) time).
"""

import ast
import textwrap

import pytest

from app.analyzers.complexity_analyzer import ComplexityAnalyzer
from app.analyzers.operation_analyzer import OperationAnalyzer


def _source(expr: str) -> str:
    return textwrap.dedent(
        f"""
        def process(n, arr):
            return {expr}
        """
    )


def _allocations(expr: str):
    func = ast.parse(_source(expr)).body[0]
    report = OperationAnalyzer().analyze(func)
    return report.space_complexity_from_allocations, [a["type"] for a in report.detected_allocations]


def _analysis(expr: str):
    return ComplexityAnalyzer().analyze(ast.parse(_source(expr)))


@pytest.mark.parametrize("expr", ["[] * n", "n * []", "[] * len(arr)"])
def test_empty_list_repetition_is_constant(expr):
    space, allocations = _allocations(expr)
    assert space == "O(1)"
    assert "Linear Array Allocation" not in allocations

    result = _analysis(expr)
    assert result.time_complexity == "O(1)"
    assert result.space_complexity == "O(1)"


@pytest.mark.parametrize(
    "expr",
    [
        "[0] * n",
        "n * [0]",
        "[0, 1] * n",
        "[None] * len(arr)",
        # n references to one shared inner list: linear, not a matrix
        "[[]] * n",
    ],
)
def test_nonempty_list_repetition_stays_linear(expr):
    space, allocations = _allocations(expr)
    assert space == "O(n)"
    assert allocations == ["Linear Array Allocation"]

    result = _analysis(expr)
    assert result.time_complexity == "O(n)"
    assert result.space_complexity == "O(n)"


@pytest.mark.parametrize("expr", ["[0] * 3", "[] * 3", "[0, 1] * 2"])
def test_fixed_multiplier_is_constant(expr):
    space, allocations = _allocations(expr)
    assert space == "O(1)"
    assert allocations == []


def test_empty_repetition_inside_comprehension_is_not_a_matrix():
    result = _analysis("[[] * n for _ in range(n)]")
    assert result.space_complexity == "O(n)"


@pytest.mark.parametrize("expr", ["[*[]] * n", "[*(), *[]] * n", "[*'', *{}] * n", "[*[*[]]] * n"])
def test_starred_unpacking_of_empty_literals_is_constant(expr):
    space, allocations = _allocations(expr)
    assert space == "O(1)"
    assert "Linear Array Allocation" not in allocations
    assert _analysis(expr).space_complexity == "O(1)"


@pytest.mark.parametrize("expr", ["[*arr] * n", "[*[0]] * n", "[*{'a': 1}] * n", "[*[], 0] * n"])
def test_starred_unpacking_that_may_yield_items_stays_linear(expr):
    space, allocations = _allocations(expr)
    assert space == "O(n)"
    assert allocations == ["Linear Array Allocation"]
