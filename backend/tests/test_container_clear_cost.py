"""Regression tests: clear() on a built-in container is linear (issue #126).

The container method resolver and BUILTIN_METHOD_COST_MODEL both modelled
``clear()`` as O(1). Clearing a list, dict or set releases every retained
entry, so it is O(n) in the number of entries. A fixed-size literal stays
O(1), and a receiver declared as a non-built-in type stays unresolved
instead of receiving built-in semantics by method name alone.
"""

import ast
import textwrap

import pytest

from app.analyzers.complexity_analyzer import ComplexityAnalyzer
from app.analyzers.complexity_classes import ComplexityClass
from app.analyzers.cost_composer import BUILTIN_METHOD_COST_MODEL


def _process(source: str):
    result = ComplexityAnalyzer().analyze(ast.parse(textwrap.dedent(source)))
    return {fa["name"]: fa for fa in result.function_analyses}["process"]


@pytest.mark.parametrize(
    "source",
    [
        """
        def process(items):
            items.clear()
        """,
        """
        def process(items: list):
            items.clear()
        """,
        """
        from typing import List

        def process(items: List[int]):
            items.clear()
        """,
        """
        def process(mapping: dict):
            mapping.clear()
        """,
        """
        def process(values: set):
            values.clear()
        """,
        """
        def process(n):
            buf = [0] * n
            buf.clear()
        """,
        """
        def process(n):
            buf = [1]
            for i in range(n):
                buf.append(i)
            buf.clear()
        """,
    ],
)
def test_clear_on_builtin_container_is_linear(source):
    analysis = _process(source)
    assert analysis["time_complexity"] == "O(n)"
    assert analysis["analysis_status"] == "COMPLETE"


def test_clear_inside_input_loop_scales_with_the_loop():
    analysis = _process(
        """
        def process(items, n):
            for _ in range(n):
                items.clear()
        """
    )
    assert analysis["time_complexity"] == "O(n²)"


@pytest.mark.parametrize(
    "source",
    [
        """
        def process(n):
            buf = [1, 2, 3]
            buf.clear()
        """,
        """
        def process(n):
            lookup = {"a": 1, "b": 2}
            if len(lookup) > 1:
                lookup.clear()
        """,
        """
        def process(n):
            [1, 2].clear()
        """,
    ],
)
def test_clear_on_fixed_size_literal_is_constant(source):
    analysis = _process(source)
    assert analysis["time_complexity"] == "O(1)"


@pytest.mark.parametrize(
    "body",
    [
        # Rebound to the input collection
        "buf = []\n    buf = data",
        # Grown by the input with an augmented assignment
        "buf = []\n    buf += data",
        # Grown through an alias
        "buf = []\n    alias = buf\n    alias += data",
    ],
)
def test_literal_that_can_grow_is_not_treated_as_fixed(body):
    analysis = _process(f"def process(data):\n    {body}\n    buf.clear()\n")
    assert analysis["time_complexity"] == "O(n)"


@pytest.mark.parametrize(
    "source",
    [
        """
        class Box:
            def clear(self):
                pass

        def process(box: Box):
            box.clear()
        """,
        """
        def process(queue: "Queue"):
            queue.clear()
        """,
    ],
)
def test_clear_on_non_builtin_receiver_stays_unresolved(source):
    analysis = _process(source)
    assert analysis["time_complexity"].startswith("Unknown")
    assert analysis["analysis_status"] == "PARTIAL"
    assert analysis["confidence"] == "LOW"


def test_fallback_cost_model_agrees_with_resolver():
    assert BUILTIN_METHOD_COST_MODEL["clear"] == ComplexityClass.linear()


@pytest.mark.parametrize(
    "rebind",
    [
        "match data:\n        case buf:\n            pass",
        "match data:\n        case [*buf]:\n            pass",
        "match data:\n        case {**buf}:\n            pass",
        "match data:\n        case list() as buf:\n            pass",
        "try:\n        pass\n    except Exception as buf:\n        pass",
        "from somewhere import buf",
        "def buf():\n        pass",
        "f = lambda buf: buf.append(1)",
    ],
)
def test_rebinding_outside_plain_assignment_is_not_treated_as_fixed(rebind):
    # Each form rebinds (or shadows) `buf`, so the fixed-size proof must not hold
    analysis = _process(f"def process(data):\n    buf = [1, 2]\n    {rebind}\n    buf.clear()\n")
    assert analysis["time_complexity"] != "O(1)"


def test_match_capture_rebinding_before_clear_is_linear():
    analysis = _process(
        """
        def process(data):
            buf = [1, 2]
            match data:
                case buf:
                    pass
            buf.clear()
        """
    )
    assert analysis["time_complexity"] == "O(n)"


def test_match_on_other_names_keeps_the_literal_fixed():
    analysis = _process(
        """
        def process(data):
            buf = [1, 2]
            match data:
                case [first, *rest]:
                    pass
            buf.clear()
        """
    )
    assert analysis["time_complexity"] == "O(1)"
