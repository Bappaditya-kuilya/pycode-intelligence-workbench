"""Regression tests for local binding forms in shadowing analysis (issue #119).

``FunctionIndex._detect_locals_and_shadowing()`` used to look for local
bindings in five node types only (``Assign``, ``AnnAssign``, ``AugAssign``,
``For`` and ``AsyncFor``), and ``_extract_assignment_targets()`` unpacked bare
``Name`` targets plus one flat ``for`` tuple. Every other binding construct --
``with ... as``, ``except ... as``, ``:=``, ``match`` captures, ``import``
aliases, nested/list/starred destructuring -- was invisible, so
``resolve_call()`` saw the module-level function as an unshadowed candidate and
``CallGraph`` linked an edge to an unrelated global function.

The issue reproduction linked ``run()`` to the module-level ``transform()``
even though ``with manager as transform`` binds ``transform`` locally.
"""

import ast
import sys
import textwrap

import pytest

from app.analyzers.ast_parser import SafeASTParser
from app.analyzers.call_graph import CallGraph
from app.analyzers.complexity_analyzer import ComplexityAnalyzer
from app.analyzers.function_index import FunctionIndex, bound_names


def _parse(source: str) -> ast.Module:
    return ast.parse(textwrap.dedent(source))


def _by_qualname(index: FunctionIndex, qualname: str):
    matches = [f for f in index.functions.values() if f.qualified_name == qualname]
    assert len(matches) == 1, f"expected one {qualname!r}, got {[f.func_id for f in matches]}"
    return matches[0]


def _build(source: str):
    tree = _parse(source)
    index = FunctionIndex.from_ast(tree)
    return index, CallGraph(index)


def _sites(func_info, callee_name: str):
    return [s for s in func_info.call_sites if s.callee_name == callee_name]


# A module-level ``transform`` plus a ``run`` that binds ``transform`` in its
# own scope through the binding form under test and then calls that name.
MODULE_TEMPLATE = """\
def transform(values):
    return len(values)


{header}
{body}
"""


def _module_source(header: str, body: str) -> str:
    indented = textwrap.indent(textwrap.dedent(body).strip("\n"), "    ")
    return MODULE_TEMPLATE.format(header=header, body=indented)


# ------------------------------------------------------------------------------
# Binding forms that shadow a module-level function
# ------------------------------------------------------------------------------

# (label, def header, body binding and then calling ``transform``)
SHADOWING_CASES = [
    ("with_as", "def run(manager, values):", """
        with manager as transform:
            return transform(values)
    """),
    ("with_multiple_managers", "def run(first, second, values):", """
        with first as handle, second as transform:
            return transform(values)
    """),
    ("with_nested_destructuring", "def run(manager, values):", """
        with manager as (handle, (transform, extra)):
            return transform(values)
    """),
    ("async_with_as", "async def run(manager, values):", """
        async with manager as transform:
            return transform(values)
    """),
    ("except_as", "def run(values):", """
        try:
            return len(values)
        except ValueError as transform:
            return transform(values)
    """),
    ("except_star_as", "def run(values):", """
        try:
            return len(values)
        except* ValueError as transform:
            return transform(values)
    """),
    ("walrus", "def run(factory, values):", """
        if (transform := factory(values)) is not None:
            return transform(values)
        return 0
    """),
    ("walrus_in_conditional_expression", "def run(factory, values):", """
        size = 0 if (transform := factory(values)) is None else 1
        return transform(values) + size
    """),
    ("walrus_in_comprehension", "def run(factory, values):", """
        seen = [(transform := factory(v)) for v in values]
        return transform(seen)
    """),
    ("match_mapping_capture", "def run(command, values):", """
        match command:
            case {"op": transform}:
                return transform(values)
        return 0
    """),
    ("match_as_pattern", "def run(command, values):", """
        match command:
            case [1, 2] as transform:
                return transform(values)
        return 0
    """),
    ("match_star_capture", "def run(command, values):", """
        match command:
            case [first, *transform]:
                return transform(values)
        return 0
    """),
    ("match_mapping_rest_capture", "def run(command, values):", """
        match command:
            case {"op": op, **transform}:
                return transform(values)
        return 0
    """),
    ("match_nested_capture", "def run(command, values):", """
        match command:
            case {"payload": [{"fn": transform}]}:
                return transform(values)
        return 0
    """),
    ("match_alternative_patterns", "def run(command, values):", """
        match command:
            case [transform] | {"fn": transform}:
                return transform(values)
        return 0
    """),
    ("match_class_capture", "def run(command, values):", """
        match command:
            case ValueError(args=transform):
                return transform(values)
        return 0
    """),
    ("import_as", "def run(values):", """
        import json as transform
        return transform(values)
    """),
    ("import_dotted_top_level_name", "def run(values):", """
        import transform.helpers
        return transform(values)
    """),
    ("from_import", "def run(values):", """
        from helpers import transform
        return transform(values)
    """),
    ("from_import_as", "def run(values):", """
        from json import dumps as transform
        return transform(values)
    """),
    ("relative_from_import", "def run(values):", """
        from . import transform
        return transform(values)
    """),
    ("nested_tuple_destructuring", "def run(pair, values):", """
        first, (transform, last) = pair
        return transform(values)
    """),
    ("list_destructuring", "def run(pair, values):", """
        [transform, last] = pair
        return transform(values)
    """),
    ("starred_destructuring", "def run(items, values):", """
        first, *transform = items
        return transform(values)
    """),
    ("nested_starred_destructuring", "def run(items, values):", """
        first, (second, *transform) = items
        return transform(values)
    """),
    ("annotated_assignment", "def run(factory, values):", """
        transform: object = factory
        return transform(values)
    """),
    ("bare_annotation", "def run(values):", """
        transform: object
        return transform(values)
    """),
    ("walrus_in_nested_default", "def run(factory, values):", """
        def inner(arg=(transform := factory)):
            return arg
        return transform(values)
    """),
    ("walrus_in_with_context_expression", "def run(factory, values):", """
        with (transform := factory()) as handle:
            return transform(handle)
    """),
    ("walrus_in_match_guard", "def run(command, factory, values):", """
        match command:
            case [item] if (transform := factory(item)):
                return transform(values)
        return 0
    """),
    ("augmented_assignment", "def run(factory, values):", """
        transform = factory
        transform += factory
        return transform(values)
    """),
    ("for_nested_destructuring", "def run(pairs, values):", """
        for key, (transform, extra) in pairs:
            return transform(values)
        return 0
    """),
    ("for_starred_destructuring", "def run(rows, values):", """
        for key, *transform in rows:
            return transform(values)
        return 0
    """),
    ("async_for_nested_destructuring", "async def run(pairs, values):", """
        async for key, (transform, extra) in pairs:
            return transform(values)
        return 0
    """),
    ("binding_after_the_call", "def run(factory, values):", """
        result = transform(values)
        with factory as transform:
            return result
    """),
    ("binding_in_nested_suite", "def run(factory, values, flag):", """
        if flag:
            while flag:
                try:
                    with factory as transform:
                        flag = False
                except OSError:
                    flag = False
        return transform(values)
    """),
]


@pytest.mark.parametrize(
    "header,body",
    [case[1:] for case in SHADOWING_CASES],
    ids=[case[0] for case in SHADOWING_CASES],
)
def test_local_binding_shadows_module_level_function(header, body):
    """A locally bound name never resolves to the module-level function."""
    index, graph = _build(_module_source(header, body))
    run = _by_qualname(index, "run")
    transform = _by_qualname(index, "transform")

    assert "transform" in run.local_variables
    assert "transform" in run.shadowed_names

    sites = _sites(run, "transform")
    assert sites, "expected the shadowed call to be recorded as a call site"
    for site in sites:
        assert site.is_resolved is False
        assert site.callee_id is None
        assert site.unresolved_reason == "shadowed_name:transform"

    # No incorrect edge anywhere in the graph, and the unresolved call is
    # reported through the existing unresolved-call inventory.
    assert transform.func_id not in graph.adj_list[run.func_id]
    assert run.func_id not in graph.reverse_adj_list[transform.func_id]
    assert all(site.callee_id != transform.func_id for site in graph.call_sites)
    assert [
        s.unresolved_reason
        for s in graph.unresolved_calls
        if s.callee_name == "transform"
    ] == ["shadowed_name:transform"] * len(sites)


def test_del_target_is_a_local_binding():
    """``del x`` makes x local to the scope, so the global is not the target.

    The call below raises ``UnboundLocalError`` at run time precisely because
    ``transform`` is local; resolving it to the module-level function would
    describe a call that can never happen.
    """
    index, graph = _build("""
        def transform(values):
            return len(values)

        def run(values, flag):
            if flag:
                del transform
            return transform(values)
    """)
    run = _by_qualname(index, "run")

    assert "transform" in run.local_variables
    assert "transform" in run.shadowed_names
    assert _by_qualname(index, "transform").func_id not in graph.adj_list[run.func_id]


def test_module_level_binding_form_shadows_module_function():
    """Module scope follows the same binding rules as a function scope."""
    index, graph = _build("""
        def transform(values):
            return len(values)

        VALUES = [1, 2]

        if VALUES:
            with open("data") as transform:
                pass

        transform(VALUES)
    """)
    module = index.functions["<module>"]

    assert "transform" in module.local_variables
    assert "transform" in module.shadowed_names
    assert _by_qualname(index, "transform").func_id not in graph.adj_list["<module>"]
    assert [s.unresolved_reason for s in _sites(module, "transform")] == [
        "shadowed_name:transform"
    ]


# ------------------------------------------------------------------------------
# Negative controls: bindings that must NOT be reported as shadowing
# ------------------------------------------------------------------------------

# (label, def header, body that calls ``transform`` expecting the global)
NON_SHADOWING_CASES = [
    ("plain_global_call", "def run(values):", """
        return transform(values)
    """),
    ("comprehension_iteration_variable", "def run(values):", """
        sizes = [transform for transform in values]
        return transform(sizes)
    """),
    ("nested_comprehension_iteration_variable", "def run(rows):", """
        sizes = [[transform for transform in row] for row in rows]
        return transform(sizes)
    """),
    ("generator_iteration_variable", "def run(values):", """
        sizes = sum(1 for transform in values)
        return transform(sizes)
    """),
    ("dict_comprehension_iteration_variable", "def run(values):", """
        sizes = {transform: 1 for transform in values}
        return transform(sizes)
    """),
    ("global_declaration", "def run(values):", """
        global transform
        return transform(values)
    """),
    ("attribute_assignment_target", "def run(box, values):", """
        box.transform = 1
        return transform(values)
    """),
    ("subscript_assignment_target", "def run(mapping, values):", """
        mapping["transform"] = 1
        return transform(values)
    """),
    ("attribute_with_target", "def run(box, values):", """
        with open("data") as box.transform:
            pass
        return transform(values)
    """),
    ("match_wildcard_pattern", "def run(command, values):", """
        match command:
            case _:
                return transform(values)
    """),
    ("star_import", "def run(values):", """
        from helpers import *
        return transform(values)
    """),
    ("dotted_import_submodule_name", "def run(values):", """
        import helpers.transform
        return transform(values)
    """),
    ("lambda_parameter", "def run(values):", """
        pick = lambda transform: transform
        return transform(values)
    """),
    ("lambda_body_assignment_expression", "def run(values):", """
        pick = lambda: (transform := 1)
        return transform(values)
    """),
    ("nested_function_local", "def run(values):", """
        def inner(manager):
            with manager as transform:
                return transform(values)
        return transform(values)
    """),
    ("nested_async_function_local", "def run(values):", """
        async def inner(manager):
            async with manager as transform:
                return transform(values)
        return transform(values)
    """),
    ("class_body_binding", "def run(values):", """
        class Holder:
            transform = 1
        return transform(values)
    """),
]


@pytest.mark.parametrize(
    "header,body",
    [case[1:] for case in NON_SHADOWING_CASES],
    ids=[case[0] for case in NON_SHADOWING_CASES],
)
def test_non_binding_or_other_scope_keeps_global_resolution(header, body):
    """Names bound in another scope, or not bound at all, do not shadow."""
    index, graph = _build(_module_source(header, body))
    run = _by_qualname(index, "run")
    transform = _by_qualname(index, "transform")

    assert "transform" not in run.shadowed_names
    sites = _sites(run, "transform")
    assert sites, "expected the call to the global function to be recorded"
    for site in sites:
        assert site.is_resolved is True
        assert site.callee_id == transform.func_id
    assert transform.func_id in graph.adj_list[run.func_id]


def test_nested_scope_shadowing_stays_in_the_nested_scope():
    """The inner function shadows the global; the enclosing one still resolves."""
    index, graph = _build("""
        def transform(values):
            return len(values)

        def run(manager, values):
            def inner():
                with manager as transform:
                    return transform(values)
            return inner() + transform(values)
    """)
    run = _by_qualname(index, "run")
    inner = _by_qualname(index, "run.inner")
    transform = _by_qualname(index, "transform")

    assert "transform" not in run.local_variables
    assert "transform" not in run.shadowed_names
    assert "transform" in inner.local_variables
    assert "transform" in inner.shadowed_names

    assert transform.func_id in graph.adj_list[run.func_id]
    assert transform.func_id not in graph.adj_list[inner.func_id]
    assert [s.unresolved_reason for s in _sites(inner, "transform")] == [
        "shadowed_name:transform"
    ]


def test_nonlocal_name_does_not_resolve_to_the_module_function():
    """``nonlocal x`` binds an enclosing function's variable, never the global."""
    index, graph = _build("""
        def transform(values):
            return len(values)

        def outer(values, manager):
            transform = None
            def inner():
                nonlocal transform
                with manager as transform:
                    return transform(values)
            return inner()
    """)
    outer = _by_qualname(index, "outer")
    inner = _by_qualname(index, "outer.inner")
    transform = _by_qualname(index, "transform")

    assert "transform" in outer.shadowed_names
    assert "transform" in inner.shadowed_names
    # The name is the enclosing function's variable, not a local of ``inner``.
    assert "transform" not in inner.local_variables
    assert transform.func_id not in graph.adj_list[inner.func_id]
    assert [s.unresolved_reason for s in _sites(inner, "transform")] == [
        "shadowed_name:transform"
    ]


# ------------------------------------------------------------------------------
# `global`: declaration selects the namespace, rebinding replaces the value
# ------------------------------------------------------------------------------

# Each body declares ``global transform`` and then rebinds (or unbinds) it
# before calling the name, so the module-level function is no longer what the
# name denotes at the call site.
GLOBAL_REBINDING_CASES = [
    ("assignment", "def run(callback, values):", """
        global transform
        transform = callback
        return transform(values)
    """),
    ("context_manager_target", "def run(factory, values):", """
        global transform
        with factory as transform:
            return transform(values)
    """),
    ("async_context_manager_target", "async def run(factory, values):", """
        global transform
        async with factory as transform:
            return transform(values)
    """),
    ("import_alias", "def run(values):", """
        global transform
        import json as transform
        return transform(values)
    """),
    ("deletion", "def run(values):", """
        global transform
        del transform
        return transform(values)
    """),
    ("conditional_rebinding", "def run(callback, values, flag):", """
        global transform
        if flag:
            transform = callback
        return transform(values)
    """),
    ("rebinding_after_the_call", "def run(callback, values):", """
        global transform
        result = transform(values)
        transform = callback
        return result
    """),
    ("walrus_rebinding", "def run(factory, values):", """
        global transform
        if (transform := factory(values)) is not None:
            return transform(values)
        return 0
    """),
]


@pytest.mark.parametrize(
    "header,body",
    [case[1:] for case in GLOBAL_REBINDING_CASES],
    ids=[case[0] for case in GLOBAL_REBINDING_CASES],
)
def test_rebound_global_does_not_resolve_to_the_module_function(header, body):
    """A rebound global is not a local, but it no longer names the function.

    ``global x`` only chooses which namespace the binding writes to. Once the
    scope binds x, the module-level function is no longer the value reached by
    that name, so the call target is unknown and must stay unresolved rather
    than producing an edge to the original function.
    """
    index, graph = _build(_module_source(header, body))
    run = _by_qualname(index, "run")
    transform = _by_qualname(index, "transform")

    # Lexical classification is unchanged: a global is never a local.
    assert "transform" not in run.local_variables
    # Resolution is blocked all the same.
    assert "transform" in run.shadowed_names

    sites = _sites(run, "transform")
    assert sites, "expected the call through the rebound global to be recorded"
    for site in sites:
        assert site.is_resolved is False
        assert site.callee_id is None
        assert site.unresolved_reason == "shadowed_name:transform"

    assert transform.func_id not in graph.adj_list[run.func_id]
    assert run.func_id not in graph.reverse_adj_list[transform.func_id]
    assert all(site.callee_id != transform.func_id for site in graph.call_sites)


def test_global_declaration_without_rebinding_still_resolves():
    """Declaring a global without binding it leaves the function reachable."""
    index, graph = _build("""
        def transform(values):
            return len(values)

        COUNTER = 0

        def run(values):
            global COUNTER
            COUNTER = COUNTER + 1
            return transform(values)
    """)
    run = _by_qualname(index, "run")
    transform = _by_qualname(index, "transform")

    # COUNTER is rebound, but it is not a function name and `transform` is
    # neither declared global nor bound here.
    assert "COUNTER" not in run.local_variables
    assert "transform" not in run.shadowed_names
    assert transform.func_id in graph.adj_list[run.func_id]
    assert [s.is_resolved for s in _sites(run, "transform")] == [True]


def test_rebinding_own_name_through_global_is_not_recursion():
    """A function that rebinds its own global name does not call itself."""
    index, graph = _build("""
        def countdown(n, callback):
            global countdown
            countdown = callback
            return countdown(n - 1)
    """)
    countdown = _by_qualname(index, "countdown")

    assert "countdown" not in countdown.local_variables
    assert "countdown" in countdown.shadowed_names
    assert countdown.is_recursive is False
    assert countdown.func_id not in graph.adj_list[countdown.func_id]
    assert graph.recursion_components == []
    assert [s.unresolved_reason for s in _sites(countdown, "countdown")] == [
        "shadowed_name:countdown"
    ]


def test_comprehension_target_does_not_rebind_a_declared_global():
    """A comprehension's iteration variable has its own scope.

    An enclosing ``global`` declaration does not reach into it, so the module
    function is still what the name denotes after the comprehension.
    """
    index, graph = _build("""
        def transform(values):
            return len(values)

        def run(values):
            global transform
            data = [transform for transform in values]
            return transform(values)
    """)
    run = _by_qualname(index, "run")
    transform = _by_qualname(index, "transform")

    assert "transform" not in run.local_variables
    assert "transform" not in run.shadowed_names
    assert transform.func_id in graph.adj_list[run.func_id]


def test_assignment_expression_in_a_comprehension_honours_a_global_declaration():
    """A walrus in a comprehension binds in the containing scope (PEP 572).

    With ``global transform`` in force that containing binding is the module
    global, so the original function is replaced and the call is unresolved.
    """
    index, graph = _build("""
        def transform(values):
            return len(values)

        def run(values):
            global transform
            data = [(transform := v) for v in values]
            return transform(values)
    """)
    run = _by_qualname(index, "run")
    transform = _by_qualname(index, "transform")

    # Not a local -- the walrus wrote the module global, not a local slot.
    assert "transform" not in run.local_variables
    assert "transform" in run.shadowed_names
    assert transform.func_id not in graph.adj_list[run.func_id]
    assert [s.unresolved_reason for s in _sites(run, "transform")] == [
        "shadowed_name:transform"
    ]


def test_global_rebinding_in_one_scope_does_not_affect_another():
    """The rebinding judgement is per scope, not global to the module."""
    index, graph = _build("""
        def transform(values):
            return len(values)

        def rebinds(callback):
            global transform
            transform = callback

        def uses(values):
            return transform(values)
    """)
    rebinds = _by_qualname(index, "rebinds")
    uses = _by_qualname(index, "uses")
    transform = _by_qualname(index, "transform")

    assert "transform" in rebinds.shadowed_names
    assert "transform" not in uses.shadowed_names
    assert transform.func_id in graph.adj_list[uses.func_id]
    assert transform.func_id not in graph.adj_list[rebinds.func_id]


def test_nested_function_and_recursive_calls_still_resolve():
    """Shadowing discovery must not swallow nested-definition or self calls."""
    index, graph = _build("""
        def transform(values):
            return len(values)

        def run(values, manager):
            def transform(items):
                with manager as handle:
                    return len(items) + handle
            return transform(values)

        def countdown(n):
            if n <= 0:
                return 0
            with open("log") as handle:
                return countdown(n - 1) + handle
    """)
    run = _by_qualname(index, "run")
    local_transform = _by_qualname(index, "run.transform")
    global_transform = _by_qualname(index, "transform")
    countdown = _by_qualname(index, "countdown")

    # The nested definition wins; the global function is not linked.
    assert local_transform.func_id in graph.adj_list[run.func_id]
    assert global_transform.func_id not in graph.adj_list[run.func_id]
    assert "transform" not in run.shadowed_names

    # ``handle`` is a local of both inner scopes, and recursion still holds.
    assert "handle" in local_transform.local_variables
    assert "handle" in countdown.local_variables
    assert countdown.is_recursive is True
    assert countdown.func_id in graph.adj_list[countdown.func_id]


def test_own_name_rebound_locally_is_not_recursion():
    """A function that rebinds its own name calls the local value, not itself."""
    index, graph = _build("""
        def transform(values, manager):
            with manager as transform:
                return transform(values)
    """)
    transform = _by_qualname(index, "transform")

    assert "transform" in transform.shadowed_names
    assert transform.is_recursive is False
    assert transform.func_id not in graph.adj_list[transform.func_id]
    assert graph.recursion_components == []


@pytest.mark.skipif(
    sys.version_info >= (3, 14),
    reason="an assignment expression in an annotation is a syntax error from 3.14 (PEP 649)",
)
def test_assignment_expression_in_an_eager_annotation_binds_in_the_enclosing_scope():
    """Eager annotations run where the ``def`` is written (Python 3.11-3.13)."""
    index, graph = _build("""
        def transform(values):
            return len(values)

        def run(values):
            def inner(arg: (transform := object)):
                return arg
            return transform(values)
    """)
    run = _by_qualname(index, "run")

    assert "transform" in run.local_variables
    assert "transform" in run.shadowed_names
    assert _by_qualname(index, "transform").func_id not in graph.adj_list[run.func_id]


@pytest.mark.skipif(
    sys.version_info >= (3, 14),
    reason="an assignment expression in an annotation is a syntax error from 3.14 (PEP 649)",
)
def test_postponed_annotations_are_never_evaluated_so_they_bind_nothing():
    """With PEP 563 the annotation is a string, so nothing runs and nothing binds."""
    index, graph = _build("""
        from __future__ import annotations

        def transform(values):
            return len(values)

        def run(values):
            def inner(arg: "(transform := object)"):
                return arg
            return transform(values)
    """)
    run = _by_qualname(index, "run")
    transform = _by_qualname(index, "transform")

    assert "transform" not in run.shadowed_names
    assert transform.func_id in graph.adj_list[run.func_id]


def test_module_level_bare_annotation_does_not_shadow():
    """``x: T`` binds nothing at module scope, so the function stays the target."""
    index, graph = _build("""
        def transform(values):
            return len(values)

        transform: object

        transform([1, 2])
    """)
    module = index.functions["<module>"]
    transform = _by_qualname(index, "transform")

    assert "transform" not in module.shadowed_names
    assert transform.func_id in graph.adj_list["<module>"]


@pytest.mark.skipif(
    not hasattr(ast, "TypeAlias"), reason="PEP 695 type aliases require Python 3.12+"
)
def test_type_alias_statement_shadows_module_function():
    """``type X = ...`` binds X where it is written (PEP 695)."""
    index, graph = _build("""
        def transform(values):
            return len(values)

        def run(values):
            type transform = int
            return transform(values)
    """)
    run = _by_qualname(index, "run")

    assert "transform" in run.local_variables
    assert "transform" in run.shadowed_names
    assert _by_qualname(index, "transform").func_id not in graph.adj_list[run.func_id]


@pytest.mark.skipif(
    not hasattr(ast, "TypeAlias"), reason="PEP 695 type parameters require Python 3.12+"
)
def test_pep695_type_parameters_are_not_enclosing_scope_locals():
    """A ``def f[T]`` type parameter lives in its own scope, not the caller's."""
    index, graph = _build("""
        def transform(values):
            return len(values)

        def run(values):
            def inner[transform](item: transform) -> transform:
                return item
            return transform(values)
    """)
    run = _by_qualname(index, "run")
    transform = _by_qualname(index, "transform")

    assert "transform" not in run.local_variables
    assert "transform" not in run.shadowed_names
    assert transform.func_id in graph.adj_list[run.func_id]


# ------------------------------------------------------------------------------
# bound_names(): the binding-extraction contract
# ------------------------------------------------------------------------------

@pytest.mark.parametrize("source,expected", [
    ("a = 1", ["a"]),
    ("a = b = 1", ["a", "b"]),
    ("a, (b, c) = x", ["a", "b", "c"]),
    ("[a, b] = x", ["a", "b"]),
    ("a, *b = x", ["a", "b"]),
    ("a: int = 1", ["a"]),
    ("a += 1", ["a"]),
    ("obj.attr = 1", []),
    ("obj[key] = 1", []),
    ("obj.attr, a = x", ["a"]),
    ("del a, obj.attr", ["a"]),
    ("import a.b.c", ["a"]),
    ("import a.b as c", ["c"]),
    ("from m import a", ["a"]),
    ("from m import a as b", ["b"]),
    ("from m import *", []),
    ("from . import a", ["a"]),
    ("import a, b.c as d", ["a", "d"]),
])
def test_bound_names_extraction(source, expected):
    """Binding extraction is driven by the construct, not by node type alone."""
    statement = _parse(source).body[0]
    assert bound_names(statement) == expected


@pytest.mark.parametrize("source,expected", [
    ("with ctx as a: pass", ["a"]),
    ("with ctx as (a, b): pass", ["a", "b"]),
    ("with one as a, two as b: pass", ["a", "b"]),
    ("with ctx as obj.attr: pass", []),
    ("with ctx: pass", []),
])
def test_bound_names_for_with_items(source, expected):
    assert bound_names(_parse(source).body[0]) == expected


def test_bound_names_ignores_definitions():
    """``def``/``class`` names are tracked as callables, not shadowing bindings."""
    module = _parse("""
        def helper():
            pass

        class Holder:
            pass

        lambda x: x
    """)
    assert bound_names(module.body[0]) == []
    assert bound_names(module.body[1]) == []
    assert bound_names(module.body[2]) == []


# ------------------------------------------------------------------------------
# Downstream effect: call graph and complexity reporting
# ------------------------------------------------------------------------------

ISSUE_REPRODUCTION = """\
def transform(values):
    return len(values)

class Manager:
    def __enter__(self):
        return lambda value: value

    def __exit__(self, *args):
        return False

def run(manager, values):
    with manager as transform:
        return transform(values)
"""


def test_issue_reproduction_has_no_edge_to_the_global_function():
    """The reported reproduction no longer links ``run`` to ``transform``."""
    index, graph = _build(ISSUE_REPRODUCTION)
    run = _by_qualname(index, "run")
    transform = _by_qualname(index, "transform")

    assert transform.func_id not in graph.adj_list[run.func_id]
    assert f"{run.func_id} -->" not in graph.to_mermaid().replace("@", "_")
    assert [
        (site.caller_id, site.callee_name, site.unresolved_reason)
        for site in graph.unresolved_calls
    ] == [(run.func_id, "transform", "shadowed_name:transform")]


def test_issue_reproduction_is_reported_as_an_incomplete_call_graph():
    """Complexity analysis keeps the shadowed call explicitly unresolved."""
    tree, error = SafeASTParser().parse_code(ISSUE_REPRODUCTION)
    assert error is None

    result = ComplexityAnalyzer().analyze(tree)

    assert result.call_graph_complete is False
    assert [
        (call["callee_name"], call["unresolved_reason"])
        for call in result.unresolved_calls
    ] == [("transform", "shadowed_name:transform")]
    assert all(
        site["callee_name"] != "transform" or site["is_resolved"] is False
        for site in result.call_graph["call_sites"]
    )


def test_analyze_endpoint_reports_the_shadowed_call(client):
    """The documented reproduction through POST /api/analyze (issue #119)."""
    response = client.post("/api/analyze", json={
        "title": "Context manager alias shadowing",
        "code": ISSUE_REPRODUCTION,
    })

    assert response.status_code == 200
    data = response.json()
    assert data["success"] is True
    assert data["call_graph_complete"] is False
    assert [
        (call["callee_name"], call["unresolved_reason"])
        for call in data["unresolved_calls"]
    ] == [("transform", "shadowed_name:transform")]
    resolved_targets = {
        site["callee_name"]
        for site in data["call_graph"]["call_sites"]
        if site["is_resolved"]
    }
    assert "transform" not in resolved_targets
