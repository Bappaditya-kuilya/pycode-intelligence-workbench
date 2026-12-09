"""Regression tests for issue #85: async-generator deferred execution.

Calling an async-generator function only creates an async-generator object; the
body runs when the object is advanced. The call-cost resolver previously had
deferred branches for synchronous generators and coroutines but not for async
generators, so object creation was charged with the full callee-body cost.
"""

import ast

import pytest
from fastapi.testclient import TestClient

from app.analyzers.call_graph import CallGraph
from app.analyzers.complexity_analyzer import ComplexityAnalyzer
from app.analyzers.function_index import FunctionIndex


ASYNC_SOURCE = """
async def source(n):
    for i in range(n):
        yield i
"""

SYNC_SOURCE = """
def source(n):
    for i in range(n):
        yield i
"""


@pytest.fixture
def analyzer() -> ComplexityAnalyzer:
    return ComplexityAnalyzer()


def _function(res, name: str) -> dict:
    return next(f for f in res.function_analyses if f["name"] == name)


def _source_site(code: str):
    cg = CallGraph(FunctionIndex.from_ast(ast.parse(code)))
    sites = [s for s in cg.call_sites if s.callee_name == "source"]
    assert len(sites) == 1
    return sites[0]


def _charges_source_body(fn: dict) -> bool:
    return any("Sequential call to 'source'" in p for p in fn["patterns"])


# ------------------------------------------------------------------------------
# Function classification
# ------------------------------------------------------------------------------


def test_async_generator_flags_are_distinct():
    index = FunctionIndex.from_ast(ast.parse(ASYNC_SOURCE))
    info = next(f for f in index.functions.values() if f.name == "source")
    assert info.func_type == "async_generator"
    assert info.is_async_generator is True
    assert info.is_generator is False
    assert info.is_async is False


# ------------------------------------------------------------------------------
# Object creation (body deferred)
# ------------------------------------------------------------------------------


def test_async_generator_object_creation_defers_body(analyzer: ComplexityAnalyzer):
    """Issue reproduction: returning source(n) must not charge the O(n) body."""
    code = ASYNC_SOURCE + """
def make(n):
    return source(n)
"""
    site = _source_site(code)
    assert site.is_resolved is True
    assert site.is_consumed_generator is False
    assert site.is_awaited is False

    res = analyzer.analyze(ast.parse(code))
    make = _function(res, "make")
    assert make["time_complexity"] == "O(1)"
    assert make["analysis_status"] == "COMPLETE"
    assert not _charges_source_body(make)

    # The async generator's own body cost is still reported for the generator itself.
    assert _function(res, "source")["time_complexity"] == "O(n)"


def test_async_generator_creation_evaluates_arguments_eagerly(analyzer: ComplexityAnalyzer):
    """Arguments are evaluated at the call site even though the body is deferred.

    The generator body is quadratic, so charging it would yield O(n^2); only the
    eager sorted() argument (O(n log n)) may be charged.
    """
    code = """
async def source(n):
    for i in range(n):
        for j in range(n):
            yield i

def make(data):
    return source(sorted(data))
"""
    res = analyzer.analyze(ast.parse(code))
    assert _function(res, "source")["time_complexity"] == "O(n²)"
    assert _function(res, "make")["time_complexity"] == "O(n log n)"


def test_async_generator_creation_inside_sync_loop_is_not_multiplied_by_body(analyzer: ComplexityAnalyzer):
    """Creating n async-generator objects is O(n), not n * O(body) = O(n^2)."""
    code = ASYNC_SOURCE + """
def make_many(n):
    gens = []
    for _ in range(n):
        gens.append(source(n))
    return gens
"""
    res = analyzer.analyze(ast.parse(code))
    assert _function(res, "make_many")["time_complexity"] == "O(n)"


# ------------------------------------------------------------------------------
# One-step advancement
# ------------------------------------------------------------------------------


def test_anext_advances_async_generator(analyzer: ComplexityAnalyzer):
    """anext() advances the object, so the body cost is considered (upper bound),
    mirroring the existing next() treatment of synchronous generators."""
    code = ASYNC_SOURCE + """
async def first(n):
    return await anext(source(n))
"""
    assert _source_site(code).is_consumed_generator is True

    res = analyzer.analyze(ast.parse(code))
    first = _function(res, "first")
    assert first["time_complexity"] == "O(n)"
    assert _charges_source_body(first)
    # anext is a recognised O(1) built-in, not an unresolved external call.
    assert not any(c["callee_name"] == "anext" for c in first["unresolved_calls"])
    assert first["analysis_status"] == "COMPLETE"


# ------------------------------------------------------------------------------
# Full async iteration
# ------------------------------------------------------------------------------


def test_async_for_consumes_async_generator_with_unknown_cardinality(analyzer: ComplexityAnalyzer):
    code = ASYNC_SOURCE + """
async def drain(n):
    async for x in source(n):
        pass
"""
    assert _source_site(code).is_consumed_generator is True

    res = analyzer.analyze(ast.parse(code))
    drain = _function(res, "drain")
    assert _charges_source_body(drain)
    # Stream cardinality cannot be proven, so the bound stays Unknown and PARTIAL.
    assert "Unknown" in drain["time_complexity"]
    assert drain["analysis_status"] == "PARTIAL"
    assert any(u["context"] == "async_loop" for u in drain["unresolved_costs"])


def test_eager_async_list_comprehension_consumes_async_generator(analyzer: ComplexityAnalyzer):
    code = ASYNC_SOURCE + """
async def collect(n):
    return [x async for x in source(n)]
"""
    assert _source_site(code).is_consumed_generator is True

    res = analyzer.analyze(ast.parse(code))
    collect = _function(res, "collect")
    assert _charges_source_body(collect)
    assert "Unknown" in collect["time_complexity"]
    assert collect["analysis_status"] == "PARTIAL"


@pytest.mark.parametrize(
    "expr",
    [
        "{x async for x in source(n)}",
        "{x: x async for x in source(n)}",
    ],
)
def test_eager_async_set_and_dict_comprehensions_consume_async_generator(expr: str):
    code = ASYNC_SOURCE + f"""
async def collect(n):
    return {expr}
"""
    assert _source_site(code).is_consumed_generator is True


# ------------------------------------------------------------------------------
# Lazy async comprehension
# ------------------------------------------------------------------------------


def test_lazy_async_generator_expression_does_not_advance_async_generator(analyzer: ComplexityAnalyzer):
    """An async generator expression is lazy: it does not advance source(n)."""
    code = ASYNC_SOURCE + """
async def wrap(n):
    return (x async for x in source(n))
"""
    assert _source_site(code).is_consumed_generator is False

    res = analyzer.analyze(ast.parse(code))
    wrap = _function(res, "wrap")
    assert not _charges_source_body(wrap)
    # The existing async-comprehension policy still discloses unknown cardinality.
    assert any("asynchronous comprehension" in p for p in wrap["patterns"])


# ------------------------------------------------------------------------------
# Neighbouring behaviour stays intact
# ------------------------------------------------------------------------------


def test_coroutine_deferred_and_awaited_behaviour_unchanged(analyzer: ComplexityAnalyzer):
    code = """
async def work(n):
    for i in range(n):
        pass

def schedule(n):
    return work(n)

async def run(n):
    await work(n)
"""
    res = analyzer.analyze(ast.parse(code))
    assert _function(res, "schedule")["time_complexity"] == "O(1)"
    assert _function(res, "run")["time_complexity"] == "O(n)"


def test_sync_generator_list_comprehension_is_consumed(analyzer: ComplexityAnalyzer):
    code = SYNC_SOURCE + """
def collect(n):
    return [x for x in source(n)]
"""
    assert _source_site(code).is_consumed_generator is True
    res = analyzer.analyze(ast.parse(code))
    assert _function(res, "collect")["time_complexity"] == "O(n)"


def test_sync_generator_expression_stays_lazy(analyzer: ComplexityAnalyzer):
    code = SYNC_SOURCE + """
def wrap(n):
    return (x for x in source(n))
"""
    assert _source_site(code).is_consumed_generator is False
    res = analyzer.analyze(ast.parse(code))
    assert _function(res, "wrap")["time_complexity"] == "O(1)"


# ------------------------------------------------------------------------------
# API endpoint
# ------------------------------------------------------------------------------


def test_analyze_endpoint_reports_deferred_async_generator_creation(client: TestClient):
    response = client.post(
        "/api/analyze",
        json={
            "title": "Async generator creation",
            "code": ASYNC_SOURCE + "\ndef make(n):\n    return source(n)\n",
        },
    )
    assert response.status_code == 200
    data = response.json()
    make = next(f for f in data["function_analyses"] if f["name"] == "make")
    assert make["time_complexity"] == "O(1)"
    assert not any("Sequential call to 'source'" in p for p in make["patterns"])

    site = next(s for s in data["call_graph"]["call_sites"] if s["callee_name"] == "source")
    assert site["is_consumed_generator"] is False
