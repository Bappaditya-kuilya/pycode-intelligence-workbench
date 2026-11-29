"""Regression tests for callables defined inside compound statements (issue #39).

FunctionIndex._index_scope() used to index ``def``/``class`` statements only
when they appeared directly in a function, class or module body. A callable
defined inside an ``if``/loop/``with``/``try``/``match`` suite was missing from
the index, so ScopeDiscovery skipped it, its body was never analysed as a
scope, and calls to it were reported as unresolved externals.
"""

import ast
import sys
import textwrap

import pytest

from app.analyzers.call_graph import CallGraph
from app.analyzers.cfg_builder import CFGBuilder
from app.analyzers.complexity_analyzer import ComplexityAnalyzer
from app.analyzers.function_index import FunctionIndex, iter_compound_suites
from app.analyzers.scope_discovery import discover_scopes


def _parse(source: str) -> ast.Module:
    return ast.parse(textwrap.dedent(source))


def _by_qualname(index: FunctionIndex, qualname: str):
    matches = [f for f in index.functions.values() if f.qualified_name == qualname]
    assert len(matches) == 1, f"expected one {qualname!r}, got {[f.func_id for f in matches]}"
    return matches[0]


def _assert_inventories_agree(tree: ast.Module) -> None:
    """Function index, scope discovery and CFG inventory describe the same scopes."""
    index = FunctionIndex.from_ast(tree)
    scopes = discover_scopes(tree)
    cfgs = CFGBuilder.build_all(tree)

    scope_ids = {s.scope_id for s in scopes}
    assert scope_ids == set(cfgs.keys())

    procedural_scope_ids = {s.scope_id for s in scopes if s.scope_type in ("function", "method")}
    assert procedural_scope_ids == set(index.functions) - {"<module>"}

    # Parent links agree too (class parents use different id prefixes, so only
    # compare procedural parents).
    for scope in scopes:
        if scope.scope_type in ("function", "method"):
            info = index.functions[scope.scope_id]
            if info.parent_scope_id in index.functions:
                assert scope.parent_scope_id == info.parent_scope_id


# One entry per suite kind: (label, function header, body with ``helper``
# defined in the suite under test). Each body calls ``helper(values)`` from
# the suite so the call can be resolved.
SUITE_CASES = [
    ("if", "def outer(values, enabled):", """
        if enabled:
            def helper(items):
                return sum(items)
            return helper(values)
        return 0
    """),
    ("elif", "def outer(values, mode):", """
        if mode == 1:
            return 1
        elif mode == 2:
            def helper(items):
                return sum(items)
            return helper(values)
        return 0
    """),
    ("else", "def outer(values, enabled):", """
        if enabled:
            return 0
        else:
            def helper(items):
                return sum(items)
            return helper(values)
    """),
    ("for", "def outer(values, rounds):", """
        total = 0
        for _ in rounds:
            def helper(items):
                return sum(items)
            total += helper(values)
        return total
    """),
    ("for-else", "def outer(values, rounds):", """
        for _ in rounds:
            pass
        else:
            def helper(items):
                return sum(items)
            return helper(values)
    """),
    ("while", "def outer(values, flag):", """
        while flag:
            def helper(items):
                return sum(items)
            return helper(values)
        return 0
    """),
    ("while-else", "def outer(values, flag):", """
        while flag:
            flag = False
        else:
            def helper(items):
                return sum(items)
            return helper(values)
    """),
    ("with", "def outer(values, ctx):", """
        with ctx:
            def helper(items):
                return sum(items)
            return helper(values)
    """),
    ("try", "def outer(values):", """
        try:
            def helper(items):
                return sum(items)
            return helper(values)
        except ValueError:
            return 0
    """),
    ("except", "def outer(values):", """
        try:
            return 0
        except ValueError:
            def helper(items):
                return sum(items)
            return helper(values)
    """),
    ("try-else", "def outer(values):", """
        try:
            pass
        except ValueError:
            return 0
        else:
            def helper(items):
                return sum(items)
            return helper(values)
    """),
    ("finally", "def outer(values):", """
        try:
            pass
        finally:
            def helper(items):
                return sum(items)
            return helper(values)
    """),
    ("match", "def outer(values, command):", """
        match command:
            case "sum":
                def helper(items):
                    return sum(items)
                return helper(values)
            case _:
                return 0
    """),
    ("async-for", "async def outer(values, stream):", """
        async for _ in stream:
            def helper(items):
                return sum(items)
            return helper(values)
        return 0
    """),
    ("async-with", "async def outer(values, ctx):", """
        async with ctx:
            def helper(items):
                return sum(items)
            return helper(values)
    """),
]

if sys.version_info >= (3, 11):
    SUITE_CASES.append(("except*", "def outer(values):", """
        try:
            return 0
        except* ValueError:
            def helper(items):
                return sum(items)
            helper(values)
    """))


def _suite_source(header: str, body: str) -> str:
    return header + "\n" + textwrap.indent(textwrap.dedent(body).strip("\n"), "    ") + "\n"


@pytest.fixture(params=SUITE_CASES, ids=[c[0] for c in SUITE_CASES])
def suite_tree(request):
    _, header, body = request.param
    return ast.parse(_suite_source(header, body))


# ------------------------------------------------------------------------------
# Every supported suite kind
# ------------------------------------------------------------------------------

def test_callable_in_suite_is_indexed_with_lexical_parent(suite_tree):
    index = FunctionIndex.from_ast(suite_tree)
    outer = _by_qualname(index, "outer")
    helper = _by_qualname(index, "outer.helper")

    assert helper.func_id == f"outer.helper@{helper.lineno}"
    assert helper.parent_scope_id == outer.func_id
    assert helper.func_type == "function"
    assert helper.is_conditional is True
    assert outer.is_conditional is False


def test_callable_in_suite_is_a_discovered_scope(suite_tree):
    index = FunctionIndex.from_ast(suite_tree)
    helper = _by_qualname(index, "outer.helper")
    scopes = {s.scope_id: s for s in discover_scopes(suite_tree)}

    assert helper.func_id in scopes
    assert scopes[helper.func_id].scope_type == "function"
    assert scopes[helper.func_id].parent_scope_id == _by_qualname(index, "outer").func_id
    assert scopes[helper.func_id].node is helper.node


def test_callable_in_suite_inventories_agree(suite_tree):
    _assert_inventories_agree(suite_tree)


def test_call_to_callable_in_suite_resolves(suite_tree):
    index = FunctionIndex.from_ast(suite_tree)
    cg = CallGraph(index)
    outer = _by_qualname(index, "outer")
    helper = _by_qualname(index, "outer.helper")

    assert helper.func_id in cg.adj_list[outer.func_id]
    assert not [c for c in cg.unresolved_calls if c.callee_name == "helper"]


def test_callable_in_suite_gets_its_own_function_analysis(suite_tree):
    result = ComplexityAnalyzer().analyze(suite_tree)
    names = [fa["name"] for fa in result.function_analyses]
    assert names.count("helper") == 1
    assert names.count("outer") == 1
    assert not [c for c in result.unresolved_calls if "helper" in str(c)]


def test_iter_compound_suites_covers_every_case_body(suite_tree):
    """The shared helper yields the suite that contains ``helper``."""
    outer = suite_tree.body[0]

    def contains_helper(stmts):
        for stmt in stmts:
            if isinstance(stmt, ast.FunctionDef) and stmt.name == "helper":
                return True
            if any(contains_helper(s) for s in iter_compound_suites(stmt)):
                return True
        return False

    assert contains_helper(outer.body)


# ------------------------------------------------------------------------------
# The reproduction from the issue
# ------------------------------------------------------------------------------

ISSUE_SOURCE = """
def outer(values, enabled):
    if enabled:
        def helper(items):
            total = 0
            for item in items:
                total += item
            return total
        return helper(values)
    return 0
"""


def test_issue_reproduction_helper_body_is_analysed_separately():
    tree = _parse(ISSUE_SOURCE)
    result = ComplexityAnalyzer().analyze(tree)
    analyses = {fa["name"]: fa for fa in result.function_analyses}

    assert set(analyses) == {"outer", "helper"}
    assert analyses["helper"]["loops_count"] == 1
    assert analyses["helper"]["time_complexity"] == "O(n)"
    assert analyses["helper"]["unresolved_calls"] == []
    # outer calls helper once, so its cost composes from helper's.
    assert analyses["outer"]["time_complexity"] == "O(n)"


def test_issue_reproduction_via_analyze_endpoint():
    from fastapi.testclient import TestClient
    from app.main import app

    with TestClient(app) as client:
        response = client.post("/api/analyze", json={"title": "Issue 39", "code": ISSUE_SOURCE})
    assert response.status_code == 200
    data = response.json()
    assert data["success"] is True

    def collect(obj, key):
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k == key:
                    yield v
                else:
                    yield from collect(v, key)
        elif isinstance(obj, list):
            for item in obj:
                yield from collect(item, key)

    scope_ids = [s["scope_id"] for metrics in collect(data, "scope_metrics") for s in metrics]
    assert "outer.helper@4" in scope_ids
    analysed = [fa["func_id"] for fas in collect(data, "function_analyses") for fa in fas]
    assert "outer.helper@4" in analysed
    unresolved = [c for calls in collect(data, "unresolved_calls") for c in calls]
    assert not [c for c in unresolved if "helper" in str(c)]


# ------------------------------------------------------------------------------
# Binding rules
# ------------------------------------------------------------------------------

def test_alternative_definitions_are_reported_as_ambiguous():
    """Different definitions in the if/else branches: the bound one depends on runtime."""
    tree = _parse("""
        def outer(values, fast):
            if fast:
                def helper(items):
                    return len(items)
            else:
                def helper(items):
                    return sum(items)
            return helper(values)
    """)
    index = FunctionIndex.from_ast(tree)
    helpers = [f for f in index.functions.values() if f.name == "helper"]
    assert len(helpers) == 2
    assert len({h.func_id for h in helpers}) == 2

    cg = CallGraph(index)
    site = next(c for c in cg.call_sites if c.callee_name == "helper")
    assert site.is_resolved is False
    assert site.unresolved_reason == "ambiguous_candidates:helper"
    assert site in cg.unresolved_calls
    _assert_inventories_agree(tree)


def test_single_conditional_definition_resolves_outside_its_branch():
    """With only one possible binding, the call target is unambiguous."""
    tree = _parse("""
        def outer(values, enabled):
            if enabled:
                def helper(items):
                    return sum(items)
            return helper(values)
    """)
    index = FunctionIndex.from_ast(tree)
    cg = CallGraph(index)
    helper = _by_qualname(index, "outer.helper")
    assert helper.func_id in cg.adj_list[_by_qualname(index, "outer").func_id]


def test_unconditional_nested_definition_is_not_marked_conditional():
    index = FunctionIndex.from_ast(_parse("""
        def outer():
            def helper():
                return 1
            return helper()
    """))
    assert _by_qualname(index, "outer.helper").is_conditional is False


def test_calls_inside_conditional_callable_belong_to_it():
    tree = _parse("""
        def work(items):
            return sorted(items)

        def outer(values, enabled):
            if enabled:
                def helper(items):
                    return work(items)
                return helper(values)
            return values
    """)
    index = FunctionIndex.from_ast(tree)
    cg = CallGraph(index)
    helper = _by_qualname(index, "outer.helper")
    work = _by_qualname(index, "work")
    outer = _by_qualname(index, "outer")

    assert cg.adj_list[helper.func_id] == {work.func_id}
    assert work.func_id not in cg.adj_list[outer.func_id]


def test_recursion_in_conditional_callable_is_detected():
    tree = _parse("""
        def outer(n, enabled):
            if enabled:
                def countdown(k):
                    return 0 if k == 0 else countdown(k - 1)
                return countdown(n)
            return 0
    """)
    index = FunctionIndex.from_ast(tree)
    cg = CallGraph(index)
    countdown = _by_qualname(index, "outer.countdown")
    assert countdown.is_recursive is True
    assert [[index.functions[f].name for f in comp.functions] for comp in cg.recursion_components] == [["countdown"]]


def test_conditional_callable_locals_do_not_leak_into_enclosing_scope():
    """Names assigned inside the nested body are its locals, not the parent's."""
    tree = _parse("""
        def fmt(value):
            return str(value)

        def outer(values, enabled):
            if enabled:
                def helper(items):
                    fmt = ", "
                    return fmt.join(items)
                helper(values)
            return fmt(values)
    """)
    index = FunctionIndex.from_ast(tree)
    outer = _by_qualname(index, "outer")
    helper = _by_qualname(index, "outer.helper")

    assert "fmt" not in outer.local_variables
    assert "fmt" not in outer.shadowed_names
    assert "fmt" in helper.shadowed_names

    cg = CallGraph(index)
    assert _by_qualname(index, "fmt").func_id in cg.adj_list[outer.func_id]


# ------------------------------------------------------------------------------
# Other scope kinds and nesting
# ------------------------------------------------------------------------------

def test_module_level_conditional_callable():
    tree = _parse("""
        import sys

        if sys.version_info >= (3, 11):
            def compat(items):
                return list(items)
        else:
            pass

        result = compat([3, 1, 2])
    """)
    index = FunctionIndex.from_ast(tree)
    compat = _by_qualname(index, "compat")
    assert compat.parent_scope_id == "<module>"
    assert compat.is_conditional is True

    cg = CallGraph(index)
    assert compat.func_id in cg.adj_list["<module>"]
    _assert_inventories_agree(tree)


def test_method_defined_in_class_body_suite_is_a_method():
    tree = _parse("""
        import sys

        class Store:
            if sys.version_info >= (3, 11):
                def load(self, key):
                    return self.read(key)
            def read(self, key):
                return key
    """)
    index = FunctionIndex.from_ast(tree)
    load = _by_qualname(index, "Store.load")
    assert load.func_type == "method"
    assert load.parent_scope_id == "class:Store@4"

    scopes = {s.scope_id: s for s in discover_scopes(tree)}
    assert scopes[load.func_id].scope_type == "method"
    assert scopes[load.func_id].parent_scope_id == "class_body:Store@4"

    cg = CallGraph(index)
    assert _by_qualname(index, "Store.read").func_id in cg.adj_list[load.func_id]
    _assert_inventories_agree(tree)


def test_class_defined_in_function_suite_and_its_methods():
    tree = _parse("""
        def build(kind):
            if kind == "stack":
                class Stack:
                    def push(self, item):
                        return item
                return Stack()
            return None
    """)
    index = FunctionIndex.from_ast(tree)
    push = _by_qualname(index, "build.Stack.push")
    assert push.func_type == "method"
    assert push.parent_scope_id == "class:build.Stack@4"

    scopes = {s.scope_id: s for s in discover_scopes(tree)}
    assert "class_body:Stack@4" in scopes
    assert scopes["class_body:Stack@4"].parent_scope_id == _by_qualname(index, "build").func_id
    assert scopes[push.func_id].parent_scope_id == "class_body:Stack@4"
    _assert_inventories_agree(tree)


def test_deeply_nested_suites():
    tree = _parse("""
        def outer(rows, enabled):
            if enabled:
                try:
                    for row in rows:
                        with row:
                            match row:
                                case _:
                                    def helper(item):
                                        def inner():
                                            return item
                                        return inner()
                                    helper(row)
                except ValueError:
                    pass
    """)
    index = FunctionIndex.from_ast(tree)
    helper = _by_qualname(index, "outer.helper")
    inner = _by_qualname(index, "outer.helper.inner")
    assert helper.parent_scope_id == _by_qualname(index, "outer").func_id
    assert inner.parent_scope_id == helper.func_id
    assert inner.is_conditional is False  # unconditional within helper

    cg = CallGraph(index)
    assert cg.unresolved_calls == []
    _assert_inventories_agree(tree)


def test_scope_order_stays_lexical_preorder():
    tree = _parse("""
        def first():
            if True:
                def a():
                    pass
            def b():
                pass

        def second():
            pass
    """)
    assert [s.name for s in discover_scopes(tree)] == ["<module>", "first", "a", "b", "second"]
