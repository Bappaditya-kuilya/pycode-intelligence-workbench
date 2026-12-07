"""Regression tests for call-graph SCC computation (issue #43).

CallGraph._compute_sccs() used a recursive Tarjan traversal, so a long but
shallow call chain that fits the parser's accepted input limits could exhaust
Python's interpreter recursion limit. These tests pin the iterative traversal:
deep chains and deep cycles must be handled, and SCC membership and bottom-up
ordering must match the classic recursive formulation exactly.
"""

import json
import os
import random
import subprocess
import sys
from typing import Dict, List, Set

import pytest

from app.analyzers.ast_parser import SafeASTParser
from app.analyzers.call_graph import CallGraph
from app.analyzers.complexity_analyzer import ComplexityAnalyzer
from app.analyzers.function_index import FunctionIndex

# The AST node limit (10,000) is the binding parser limit for this compact
# one-line-per-function shape; ~1,660 functions is the largest accepted chain.
# 1,650 stays inside the limits while being well past the default recursion
# limit of 1,000 frames.
DEEP_CHAIN_LENGTH = 1650


@pytest.fixture
def parser():
    return SafeASTParser()


def _chain_source(n: int, close_cycle: bool = False) -> str:
    """f0 -> f1 -> ... -> f{n}; optionally f{n} -> f0 to form one large cycle."""
    lines = [f"def f{i}(): return f{i + 1}()" for i in range(n)]
    lines.append("def f%d(): return f0()" % n if close_cycle else "def f%d(): return 0" % n)
    return "\n".join(lines) + "\n"


def _build_call_graph(parser: SafeASTParser, source: str) -> CallGraph:
    tree, err = parser.parse_code(source)
    assert err is None, f"source must be within accepted parser limits: {err}"
    return CallGraph(FunctionIndex.from_ast(tree))


def _names(call_graph: CallGraph, scc: List[str]) -> List[str]:
    return [call_graph.index.functions[fid].name for fid in scc]


def _reference_recursive_tarjan(vertices: List[str], adj: Dict[str, Set[str]]) -> List[List[str]]:
    """The previous recursive implementation, used as an ordering oracle."""
    index_counter = 0
    stack: List[str] = []
    on_stack: Set[str] = set()
    indices: Dict[str, int] = {}
    lowlinks: Dict[str, int] = {}
    result: List[List[str]] = []

    def strongconnect(v: str):
        nonlocal index_counter
        indices[v] = lowlinks[v] = index_counter
        index_counter += 1
        stack.append(v)
        on_stack.add(v)
        for w in sorted(adj.get(v, set())):
            if w == "<module>":
                continue
            if w not in indices:
                strongconnect(w)
                lowlinks[v] = min(lowlinks[v], lowlinks[w])
            elif w in on_stack:
                lowlinks[v] = min(lowlinks[v], indices[w])
        if lowlinks[v] == indices[v]:
            scc = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                scc.append(w)
                if w == v:
                    break
            scc.sort()
            result.append(scc)

    for v in vertices:
        if v not in indices:
            strongconnect(v)
    return result


# ------------------------------------------------------------------------------
# Deep graphs within accepted input limits
# ------------------------------------------------------------------------------

def test_deep_acyclic_chain_does_not_exhaust_recursion_limit(parser):
    assert DEEP_CHAIN_LENGTH > sys.getrecursionlimit()
    cg = _build_call_graph(parser, _chain_source(DEEP_CHAIN_LENGTH))

    # Every function is its own SCC, and none of them is recursive.
    assert len(cg.sccs) == DEEP_CHAIN_LENGTH + 1
    assert all(len(scc) == 1 for scc in cg.sccs)
    assert cg.recursion_components == []

    # Bottom-up order: the leaf callee comes first, the chain head last.
    order = [_names(cg, scc)[0] for scc in cg.sccs]
    assert order == [f"f{i}" for i in range(DEEP_CHAIN_LENGTH, -1, -1)]


def test_deep_cycle_forms_single_mutual_recursion_component(parser):
    cg = _build_call_graph(parser, _chain_source(DEEP_CHAIN_LENGTH, close_cycle=True))

    assert len(cg.sccs) == 1
    assert len(cg.sccs[0]) == DEEP_CHAIN_LENGTH + 1
    assert len(cg.recursion_components) == 1
    assert cg.recursion_components[0].is_mutual is True
    assert all(info.is_recursive for fid, info in cg.index.functions.items() if fid != "<module>")


@pytest.mark.parametrize("close_cycle", [False, True])
def test_deep_chain_full_analysis_completes(parser, close_cycle):
    """End-to-end: the analyzer pipeline handles the deep graph without RecursionError."""
    tree, err = parser.parse_code(_chain_source(DEEP_CHAIN_LENGTH, close_cycle=close_cycle))
    assert err is None
    result = ComplexityAnalyzer().analyze(tree)
    assert result.time_complexity


def test_deep_chain_via_analyze_endpoint(client):
    """Issue #43 reproduction path: POST /api/analyze with a deep accepted chain."""
    response = client.post(
        "/api/analyze",
        json={"title": "Deep call chain", "code": _chain_source(DEEP_CHAIN_LENGTH)},
    )
    assert response.status_code == 200
    assert response.json()["success"] is True


# ------------------------------------------------------------------------------
# Small-graph semantics
# ------------------------------------------------------------------------------

def test_direct_recursion_is_single_non_mutual_component(parser):
    cg = _build_call_graph(parser, "def fact(n):\n    return 1 if n <= 1 else n * fact(n - 1)\n")
    assert [_names(cg, scc) for scc in cg.sccs] == [["fact"]]
    assert len(cg.recursion_components) == 1
    assert cg.recursion_components[0].is_mutual is False


def test_mutual_recursion_groups_both_functions(parser):
    source = (
        "def is_even(n):\n    return True if n == 0 else is_odd(n - 1)\n"
        "def is_odd(n):\n    return False if n == 0 else is_even(n - 1)\n"
        "def main(n):\n    return is_even(n)\n"
    )
    cg = _build_call_graph(parser, source)
    sccs = [sorted(_names(cg, scc)) for scc in cg.sccs]
    # The cycle is a callee of main, so it must come before main.
    assert sccs == [["is_even", "is_odd"], ["main"]]
    assert len(cg.recursion_components) == 1
    assert cg.recursion_components[0].is_mutual is True


def test_disconnected_components_are_all_discovered(parser):
    source = (
        "def a(): return b()\n"
        "def b(): return 0\n"
        "def c(): return c()\n"
        "def d(): return e()\n"
        "def e(): return d()\n"
        "def lonely(): return 1\n"
    )
    cg = _build_call_graph(parser, source)
    sccs = [sorted(_names(cg, scc)) for scc in cg.sccs]
    assert sorted(sccs) == [["a"], ["b"], ["c"], ["d", "e"], ["lonely"]]
    assert sccs.index(["b"]) < sccs.index(["a"])
    assert {tuple(sorted(_names(cg, rc.functions))) for rc in cg.recursion_components} == {("c",), ("d", "e")}
    # func_to_scc maps every function to the SCC that contains it.
    for fid, scc_idx in cg.func_to_scc.items():
        assert fid in cg.sccs[scc_idx]


# ------------------------------------------------------------------------------
# Equivalence with the recursive formulation
# ------------------------------------------------------------------------------

@pytest.mark.parametrize("seed", range(25))
def test_matches_recursive_reference_on_random_graphs(parser, seed):
    rng = random.Random(seed)
    n = rng.randint(1, 30)
    lines = []
    for i in range(n):
        callees = rng.sample(range(n), rng.randint(0, min(4, n)))
        body = " + ".join(f"g{j}()" for j in callees) or "0"
        lines.append(f"def g{i}(): return {body}")
    cg = _build_call_graph(parser, "\n".join(lines) + "\n")

    vertices = [fid for fid in cg.index.functions if fid != "<module>"]
    assert cg.sccs == _reference_recursive_tarjan(vertices, cg.adj_list)


def test_scc_order_is_deterministic_for_identical_input(parser):
    source = _chain_source(40) + "def x(): return y()\ndef y(): return x() + f0()\n"
    first = _build_call_graph(parser, source)
    second = _build_call_graph(parser, source)
    assert [_names(first, s) for s in first.sccs] == [_names(second, s) for s in second.sccs]


def test_scc_and_complexity_deterministic_across_hash_seeds():
    """Issue #128: SCC order and downstream analysis must not depend on PYTHONHASHSEED."""
    source = (
        "def alpha():\n    return beta() + gamma()\n"
        "def beta():\n    return alpha() + delta()\n"
        "def gamma():\n    return alpha()\n"
        "def delta():\n    return epsilon()\n"
        "def epsilon():\n    return delta()\n"
        "def zeta():\n    return beta()\n"
    )
    script = (
        "import json, sys\n"
        "from app.analyzers.ast_parser import SafeASTParser\n"
        "from app.analyzers.call_graph import CallGraph\n"
        "from app.analyzers.complexity_analyzer import ComplexityAnalyzer\n"
        "from app.analyzers.function_index import FunctionIndex\n"
        "source = sys.stdin.read()\n"
        "parser = SafeASTParser()\n"
        "tree, err = parser.parse_code(source)\n"
        "assert err is None\n"
        "cg = CallGraph(FunctionIndex.from_ast(tree))\n"
        "res = ComplexityAnalyzer().analyze(tree)\n"
        "print(json.dumps({\n"
        "    'sccs': cg.sccs,\n"
        "    'components': [(rc.functions, rc.is_mutual, rc.explanation) for rc in cg.recursion_components],\n"
        "    'target': res.analysis_target,\n"
        "    'complexity': res.time_complexity,\n"
        "}))\n"
    )
    outputs = []
    for seed in ("1", "42", "999"):
        env = os.environ.copy()
        env["PYTHONHASHSEED"] = seed
        proc = subprocess.run(
            [sys.executable, "-c", script],
            input=source,
            text=True,
            capture_output=True,
            env=env,
            check=True,
        )
        outputs.append(json.loads(proc.stdout))

    assert outputs[0] == outputs[1] == outputs[2]


def test_get_reachable_from_handles_empty_chain_tree_cycle_and_disconnected(parser):
    # Empty graph
    empty_cg = _build_call_graph(parser, "x = 1\n")
    assert empty_cg.get_reachable_from("missing") == {"missing"}

    # Chain, tree, cycle, and disconnected component
    source = (
        "def root(): return left() + right()\n"
        "def left(): return leaf_a()\n"
        "def right(): return leaf_b() + cyc_a()\n"
        "def leaf_a(): return 1\n"
        "def leaf_b(): return 2\n"
        "def cyc_a(): return cyc_b()\n"
        "def cyc_b(): return cyc_a()\n"
        "def isolated(): return isolated_child()\n"
        "def isolated_child(): return 3\n"
    )
    cg = _build_call_graph(parser, source)
    name_to_id = {info.name: fid for fid, info in cg.index.functions.items() if fid != "<module>"}

    reachable_from_root = {cg.index.functions[fid].name for fid in cg.get_reachable_from(name_to_id["root"])}
    assert reachable_from_root == {"root", "left", "right", "leaf_a", "leaf_b", "cyc_a", "cyc_b"}

    reachable_from_cyc = {cg.index.functions[fid].name for fid in cg.get_reachable_from(name_to_id["cyc_a"])}
    assert reachable_from_cyc == {"cyc_a", "cyc_b"}

    reachable_from_isolated = {cg.index.functions[fid].name for fid in cg.get_reachable_from(name_to_id["isolated"])}
    assert reachable_from_isolated == {"isolated", "isolated_child"}


def test_get_reachable_from_large_synthetic_graph():
    """Issue #129: BFS reachability handles large graphs without O(V^2) queue shifting."""
    cg = CallGraph.__new__(CallGraph)
    n = 5000
    adj = {}
    for i in range(n):
        targets = set()
        if i + 1 < n:
            targets.add(f"f{i + 1}")
        if i + 2 < n:
            targets.add(f"f{i + 2}")
        adj[f"f{i}"] = targets
    cg.adj_list = adj

    reachable = cg.get_reachable_from("f0")
    assert len(reachable) == n
    assert "f0" in reachable and f"f{n - 1}" in reachable
