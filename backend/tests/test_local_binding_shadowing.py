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

The review of the first fix found the complementary gap: a module-level
``from module import *`` may bind a name over an already indexed global
function, and ignoring the import let ``resolve_call()`` keep linking the
earlier definition. The last section covers that model.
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
    ("named_import_of_another_name", "def run(values):", """
        from helpers import normalise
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


# ------------------------------------------------------------------------------
# Module-level wildcard imports (review follow-up)
# ------------------------------------------------------------------------------
#
# ``from module import *`` binds names that are only known at run time, so an
# indexed global function of the same name may have been replaced by the time a
# call runs. The analyser cannot know whether it was, so the call is reported
# ambiguous instead of being linked to the earlier definition. Nothing is
# invented: no lexical binding is recorded for the import, and nested
# functions, methods and definitions written after the import are unaffected.

WILDCARD_REPRODUCTION = """\
def transform(values):
    return len(values)

from external_module import *

def run(values):
    return transform(values)
"""

WILDCARD_REASON = "ambiguous_wildcard_import:transform"


# A module-level ``transform``, then the import form under test, then a ``run``
# that calls ``transform``.
WILDCARD_TEMPLATE = """\
def transform(values):
    return len(values)

{imports}

def run(values):
    return transform(values)
"""


def _wildcard_source(imports: str) -> str:
    return WILDCARD_TEMPLATE.format(imports=textwrap.dedent(imports).strip("\n"))


# Module-level positions where ``import *`` is legal, so each of these may have
# rebound ``transform`` before ``run`` is ever called.
WILDCARD_UNCERTAIN_FORMS = [
    ("plain", "from external_module import *"),
    ("relative_package", "from . import *"),
    ("relative_submodule", "from .external_module import *"),
    ("relative_parent", "from ...external_module import *"),
    ("multiple_wildcards", """
        from first_module import *
        from second_module import *
    """),
    ("beside_an_explicit_named_import", """
        from external_module import *
        from other_module import normalise
    """),
    ("conditional_if", """
        if enabled:
            from external_module import *
    """),
    ("conditional_else", """
        if enabled:
            pass
        else:
            from external_module import *
    """),
    ("try_suite", """
        try:
            from external_module import *
        except ImportError:
            pass
    """),
    ("except_suite", """
        try:
            pass
        except ImportError:
            from external_module import *
    """),
    ("finally_suite", """
        try:
            pass
        finally:
            from external_module import *
    """),
    ("with_suite", """
        with context():
            from external_module import *
    """),
    ("for_suite", """
        for name in names:
            from external_module import *
    """),
    ("while_suite", """
        while pending:
            from external_module import *
    """),
    ("match_suite", """
        match mode:
            case _:
                from external_module import *
    """),
]


@pytest.mark.parametrize(
    "imports",
    [case[1] for case in WILDCARD_UNCERTAIN_FORMS],
    ids=[case[0] for case in WILDCARD_UNCERTAIN_FORMS],
)
def test_wildcard_import_after_a_definition_leaves_the_call_unresolved(imports):
    """Every module-level position a wildcard import may occupy blocks resolution."""
    source = _wildcard_source(imports)
    compile(source, "<wildcard-case>", "exec")  # the case must be real Python

    index, graph = _build(source)
    run = _by_qualname(index, "run")
    transform = _by_qualname(index, "transform")

    assert transform.func_id not in graph.adj_list[run.func_id]
    sites = _sites(run, "transform")
    assert sites, "expected the call to be recorded"
    for site in sites:
        assert site.is_resolved is False
        assert site.callee_id is None
        assert site.unresolved_reason == WILDCARD_REASON


# Sources where the module binding is still certain, so resolution must survive.
WILDCARD_SAFE_SOURCES = [
    ("definition_after_the_wildcard_import", """
        from external_module import *

        def transform(values):
            return len(values)

        def run(values):
            return transform(values)
    """),
    ("definition_after_several_wildcard_imports", """
        from first_module import *
        from second_module import *

        def transform(values):
            return len(values)

        def run(values):
            return transform(values)
    """),
    ("definition_after_a_conditional_wildcard_import", """
        if enabled:
            from external_module import *

        def transform(values):
            return len(values)

        def run(values):
            return transform(values)
    """),
    ("explicit_named_import_without_a_wildcard", """
        def transform(values):
            return len(values)

        from external_module import normalise

        def run(values):
            return transform(values)
    """),
    ("dotted_import_without_a_wildcard", """
        def transform(values):
            return len(values)

        import external_module.transform

        def run(values):
            return transform(values)
    """),
]


@pytest.mark.parametrize(
    "source",
    [case[1] for case in WILDCARD_SAFE_SOURCES],
    ids=[case[0] for case in WILDCARD_SAFE_SOURCES],
)
def test_certain_module_binding_still_resolves(source):
    """An unconditional ``def`` after the import rebinds the name itself."""
    source = textwrap.dedent(source).strip("\n") + "\n"
    compile(source, "<wildcard-case>", "exec")

    index, graph = _build(source)
    run = _by_qualname(index, "run")
    transform = _by_qualname(index, "transform")

    assert transform.func_id in graph.adj_list[run.func_id]
    sites = _sites(run, "transform")
    assert sites
    for site in sites:
        assert site.is_resolved is True
        assert site.callee_id == transform.func_id
    assert graph.unresolved_calls == []


def test_a_wildcard_import_after_the_definition_makes_the_name_uncertain_again():
    """Certainty is re-established by a later ``def``, and lost again after it."""
    index, graph = _build("""\
from first_module import *

def transform(values):
    return len(values)

from second_module import *

def run(values):
    return transform(values)
""")
    run = _by_qualname(index, "run")
    transform = _by_qualname(index, "transform")

    # The uncertainty starts at the wildcard import that follows the def.
    assert index.wildcard_uncertain_globals == {"transform": 6}
    assert transform.func_id not in graph.adj_list[run.func_id]
    assert [s.unresolved_reason for s in _sites(run, "transform")] == [WILDCARD_REASON]


def test_conditional_definition_after_a_wildcard_import_stays_uncertain():
    """A ``def`` that may not run cannot re-establish the module binding."""
    index, graph = _build("""
        from external_module import *

        if flag:
            def transform(values):
                return len(values)

        def run(values):
            return transform(values)
    """)
    run = _by_qualname(index, "run")
    transform = _by_qualname(index, "transform")

    assert transform.is_conditional is True
    assert transform.func_id not in graph.adj_list[run.func_id]
    assert [s.unresolved_reason for s in _sites(run, "transform")] == [WILDCARD_REASON]


def test_module_level_calls_are_resolved_by_their_position():
    """Module code runs in order: only the call after the import is uncertain."""
    index, graph = _build("""\
def transform(values):
    return len(values)

transform([1])

from external_module import *

transform([2])
""")
    module = index.functions["<module>"]
    transform = _by_qualname(index, "transform")

    before, after = sorted(_sites(module, "transform"), key=lambda s: s.lineno)
    assert (before.lineno, before.is_resolved, before.callee_id) == (
        4, True, transform.func_id,
    )
    assert (after.lineno, after.is_resolved, after.unresolved_reason) == (
        8, False, WILDCARD_REASON,
    )


def test_nested_function_binding_is_not_suppressed_by_a_wildcard_import():
    """A nested ``def`` is bound in its own scope, out of the import's reach."""
    index, graph = _build("""
        from external_module import *

        def run(values):
            def transform(items):
                return len(items)

            return transform(values)
    """)
    run = _by_qualname(index, "run")
    nested = _by_qualname(index, "run.transform")

    assert index.wildcard_uncertain_globals == {}
    assert nested.func_id in graph.adj_list[run.func_id]
    assert [s.callee_id for s in _sites(run, "transform")] == [nested.func_id]
    assert graph.unresolved_calls == []


def test_method_resolution_is_not_suppressed_by_a_wildcard_import():
    """A method is bound in its class namespace, out of the import's reach."""
    index, graph = _build("""
        from external_module import *

        class Holder:
            def transform(self, values):
                return len(values)

            def run(self, values):
                return self.transform(values)
    """)
    run = _by_qualname(index, "Holder.run")
    method = _by_qualname(index, "Holder.transform")

    assert index.wildcard_uncertain_globals == {}
    assert method.func_id in graph.adj_list[run.func_id]
    assert graph.unresolved_calls == []


def test_recursion_after_a_wildcard_import_is_not_confidently_resolved():
    """A recursive call re-reads the global name, so the import reaches it too."""
    index, graph = _build("""\
def countdown(n):
    if n <= 0:
        return 0

    return countdown(n - 1)

from external_module import *
""")
    countdown = _by_qualname(index, "countdown")

    assert index.wildcard_uncertain_globals == {"countdown": 7}
    assert countdown.func_id not in graph.adj_list[countdown.func_id]
    assert countdown.is_recursive is False
    assert graph.recursion_components == []
    assert [s.unresolved_reason for s in _sites(countdown, "countdown")] == [
        "ambiguous_wildcard_import:countdown"
    ]


def test_recursion_is_unaffected_when_the_definition_follows_the_import():
    """The ``def`` rebinds the name after the import, so recursion is certain."""
    index, graph = _build("""
        from external_module import *

        def countdown(n):
            if n <= 0:
                return 0

            return countdown(n - 1)
    """)
    countdown = _by_qualname(index, "countdown")

    assert index.wildcard_uncertain_globals == {}
    assert countdown.func_id in graph.adj_list[countdown.func_id]
    assert countdown.is_recursive is True
    assert [r.functions for r in graph.recursion_components] == [[countdown.func_id]]
    assert graph.unresolved_calls == []


def test_a_wildcard_import_binds_no_lexical_name():
    """Uncertainty is recorded without inventing a binding for the import."""
    index, _ = _build(WILDCARD_REPRODUCTION)
    module = index.functions["<module>"]
    run = _by_qualname(index, "run")
    transform = _by_qualname(index, "transform")

    # No ``*`` local, no guessed export name, and nothing claimed as shadowed:
    # the module function is still indexed, it is only no longer a certain
    # target. ``shadowed_names`` keeps meaning "provably not this function".
    assert module.local_variables == set()
    assert module.shadowed_names == set()
    assert run.shadowed_names == set()
    assert transform.name == "transform"
    assert index.name_to_funcs["transform"] == [transform]
    assert index.wildcard_uncertain_globals == {"transform": 4}
    assert bound_names(_parse(WILDCARD_REPRODUCTION).body[1]) == []


def test_wildcard_reproduction_has_no_edge_to_the_global_function():
    """The reviewer's reproduction no longer links ``run`` to ``transform``."""
    index, graph = _build(WILDCARD_REPRODUCTION)
    run = _by_qualname(index, "run")
    transform = _by_qualname(index, "transform")

    assert transform.func_id not in graph.adj_list[run.func_id]
    assert f"{run.func_id} -->" not in graph.to_mermaid().replace("@", "_")
    assert [
        (site.caller_id, site.callee_name, site.unresolved_reason)
        for site in graph.unresolved_calls
    ] == [(run.func_id, "transform", WILDCARD_REASON)]


def test_wildcard_reproduction_is_reported_as_an_incomplete_call_graph():
    """Complexity analysis keeps the ambiguous call explicitly unresolved."""
    tree, error = SafeASTParser().parse_code(WILDCARD_REPRODUCTION)
    assert error is None

    result = ComplexityAnalyzer().analyze(tree)

    assert result.call_graph_complete is False
    assert result.analysis_complete is False
    assert [
        (call["callee_name"], call["unresolved_reason"])
        for call in result.unresolved_calls
    ] == [("transform", WILDCARD_REASON)]
    assert all(
        site["callee_name"] != "transform" or site["is_resolved"] is False
        for site in result.call_graph["call_sites"]
    )


def test_analyze_endpoint_reports_the_wildcard_ambiguous_call(client):
    """The reviewer's reproduction through POST /api/analyze."""
    response = client.post("/api/analyze", json={
        "title": "Wildcard import rebinding",
        "code": WILDCARD_REPRODUCTION,
    })

    assert response.status_code == 200
    data = response.json()
    assert data["success"] is True
    assert data["call_graph_complete"] is False
    assert [
        (call["callee_name"], call["unresolved_reason"])
        for call in data["unresolved_calls"]
    ] == [("transform", WILDCARD_REASON)]
    resolved_targets = {
        site["callee_name"]
        for site in data["call_graph"]["call_sites"]
        if site["is_resolved"]
    }
    assert "transform" not in resolved_targets


def test_wildcard_analysis_is_deterministic_and_leaves_the_ast_untouched():
    """Repeated analysis of one tree gives one answer and does not mutate it."""
    tree = _parse(WILDCARD_REPRODUCTION)
    before = ast.dump(tree, include_attributes=True)

    first = FunctionIndex.from_ast(tree)
    second = FunctionIndex.from_ast(tree)

    assert first.wildcard_uncertain_globals == second.wildcard_uncertain_globals
    assert ast.dump(tree, include_attributes=True) == before
    assert [
        (s.caller_id, s.callee_id, s.unresolved_reason)
        for s in CallGraph(first).call_sites
    ] == [
        (s.caller_id, s.callee_id, s.unresolved_reason)
        for s in CallGraph(second).call_sites
    ]


# ------------------------------------------------------------------------------
# Wildcard imports and module execution order (second review follow-up)
# ------------------------------------------------------------------------------
#
# Module-level calls are judged by their own position, because the module binds
# names in source order. Two shapes break the "written above the import, so it
# ran before it" shortcut: a loop reaches the call again after the import, and a
# definition placed after the import says nothing about a call that ran before
# that definition.

# Module-level loops that re-reach the call on line 5 after the import.
WILDCARD_REENTRANT_SOURCES = [
    ("for_loop", """\
def transform(values):
    return len(values)

for i in range(2):
    transform([i])
    from external_module import *
"""),
    ("while_loop", """\
def transform(values):
    return len(values)

while pending:
    transform([1])
    from external_module import *
"""),
    ("nested_loop", """\
def transform(values):
    return len(values)

for i in range(2):
    transform([i])
    for j in range(2):
        from external_module import *
"""),
    ("for_else", """\
def transform(values):
    return len(values)

for i in range(2):
    transform([i])
else:
    from external_module import *
"""),
    ("comprehension_in_loop", """\
def transform(values):
    return len(values)

for i in range(2):
    results = [transform([x]) for x in range(3)]
    from external_module import *
"""),
]


@pytest.mark.parametrize(
    "source",
    [case[1] for case in WILDCARD_REENTRANT_SOURCES],
    ids=[case[0] for case in WILDCARD_REENTRANT_SOURCES],
)
def test_module_call_reached_again_after_a_wildcard_import_is_uncertain(source):
    """A loop iteration runs the call again, after the import has executed."""
    compile(source, "<wildcard-case>", "exec")

    index, graph = _build(source)
    module = index.functions["<module>"]
    transform = _by_qualname(index, "transform")

    assert transform.func_id not in graph.adj_list["<module>"]
    sites = _sites(module, "transform")
    assert sites, "expected the module-level call to be recorded"
    for site in sites:
        assert site.is_resolved is False
        assert site.callee_id is None
        assert site.unresolved_reason == WILDCARD_REASON


def test_a_later_definition_does_not_restore_certainty_for_an_earlier_call():
    """The module ends certain, but the call on line 6 did not run there."""
    index, graph = _build("""\
def transform(values):
    return len(values)

from external_module import *

transform([1])

def transform(values):
    return len(values)
""")
    module = index.functions["<module>"]

    # The definition on line 8 makes the binding certain once the module has
    # finished, which is why the end state alone cannot judge this call.
    assert index.wildcard_uncertain_globals == {}
    assert index.wildcard_import_positions == [(4, 0)]
    assert [
        (site.lineno, site.is_resolved, site.unresolved_reason)
        for site in _sites(module, "transform")
    ] == [(6, False, WILDCARD_REASON)]
    assert graph.adj_list["<module>"] == set()


def test_a_loop_whose_wildcard_import_follows_it_keeps_resolution():
    """The loop finishes before the import runs, so its call is unaffected."""
    index, graph = _build("""\
def transform(values):
    return len(values)

for i in range(2):
    transform([i])

from external_module import *

transform([3])
""")
    module = index.functions["<module>"]
    transform = _by_qualname(index, "transform")

    assert index.wildcard_reentrant_ranges == []
    before, after = sorted(_sites(module, "transform"), key=lambda s: s.lineno)
    assert (before.lineno, before.is_resolved, before.callee_id) == (
        5, True, transform.func_id,
    )
    assert (after.lineno, after.is_resolved, after.unresolved_reason) == (
        9, False, WILDCARD_REASON,
    )


def test_a_definition_between_two_wildcard_imports_resolves_only_later_calls():
    """Certainty is established at the ``def`` and lost again at the next import."""
    index, graph = _build("""\
from first_module import *

def transform(values):
    return len(values)

transform([1])

from second_module import *

transform([2])
""")
    module = index.functions["<module>"]
    transform = _by_qualname(index, "transform")

    assert index.wildcard_import_positions == [(1, 0), (8, 0)]
    first, second = sorted(_sites(module, "transform"), key=lambda s: s.lineno)
    assert (first.lineno, first.is_resolved, first.callee_id) == (
        6, True, transform.func_id,
    )
    assert (second.lineno, second.is_resolved, second.unresolved_reason) == (
        10, False, WILDCARD_REASON,
    )


def test_a_definition_below_the_loop_does_not_clear_uncertainty_inside_it():
    """Statements under the loop have not run while the loop is still going."""
    index, graph = _build("""\
def transform(values):
    return len(values)

for i in range(2):
    transform([i])
    from external_module import *

def transform(values):
    return len(values)
""")
    module = index.functions["<module>"]

    # The module ends on the definition at line 8, so the end state is certain
    # -- but the call is reached again on iteration 2, before that line runs.
    assert index.wildcard_uncertain_globals == {}
    assert index.wildcard_reentrant_ranges == [(4, 6)]
    assert [
        (site.lineno, site.is_resolved, site.unresolved_reason)
        for site in _sites(module, "transform")
    ] == [(5, False, WILDCARD_REASON)]
    assert graph.adj_list["<module>"] == set()


# ``;`` puts statements on one line, so the column decides which ran first.
WILDCARD_SAME_LINE_SOURCES = [
    ("import_then_call", """\
def transform(values):
    return len(values)

from external_module import *; transform([1])
""", False),
    ("call_then_import", """\
def transform(values):
    return len(values)

transform([1]); from external_module import *
""", True),
]


@pytest.mark.parametrize(
    "source,resolves",
    [case[1:] for case in WILDCARD_SAME_LINE_SOURCES],
    ids=[case[0] for case in WILDCARD_SAME_LINE_SOURCES],
)
def test_same_line_statement_order_decides_the_call(source, resolves):
    """A call sharing its line with the import is ordered by column, not line."""
    compile(source, "<wildcard-case>", "exec")

    index, graph = _build(source)
    module = index.functions["<module>"]
    transform = _by_qualname(index, "transform")
    (site,) = _sites(module, "transform")

    assert site.lineno == 4
    assert site.is_resolved is resolves
    if resolves:
        assert site.callee_id == transform.func_id
        assert transform.func_id in graph.adj_list["<module>"]
    else:
        assert site.unresolved_reason == WILDCARD_REASON
        assert graph.adj_list["<module>"] == set()
