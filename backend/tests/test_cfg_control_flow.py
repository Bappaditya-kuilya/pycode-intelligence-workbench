import ast
import pytest
from app.analyzers.cfg_builder import CFGBuilder


class TestCFGControlFlow:
    """Verifies control flow semantics for branches, loops, and expression-level branching."""

    def test_simple_if_without_else(self):
        code = """
def check(x):
    y = 0
    if x > 0:
        y = 1
    return y
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["check@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.cyclomatic_complexity == 2
        assert cfg.graph_cyclomatic == 2
        assert cfg.decision_cyclomatic == 2
        assert cfg.decision_points == {"if": 1}

        # Check edge labels: must have branch_true and branch_false
        edge_types = [e.edge_type for e in cfg.edges]
        assert "branch_true" in edge_types
        assert "branch_false" in edge_types

    def test_if_else_branching(self):
        code = """
def sign(x):
    if x > 0:
        return 1
    else:
        return -1
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["sign@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.cyclomatic_complexity == 2
        assert cfg.reachable_nodes == 5  # entry, header, then, else, exit
        assert cfg.reachable_edges == 5

    def test_elif_chain(self):
        code = """
def classify(x):
    if x > 10:
        return "high"
    elif x > 0:
        return "mid"
    else:
        return "low"
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["classify@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.cyclomatic_complexity == 3
        assert cfg.graph_cyclomatic == 3
        assert cfg.decision_cyclomatic == 3
        assert cfg.decision_points == {"if": 2}

    def test_nested_conditionals(self):
        code = """
def nested(x, y):
    if x > 0:
        if y > 0:
            return 1
        else:
            return 2
    else:
        return 0
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["nested@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.cyclomatic_complexity == 3
        assert cfg.decision_points == {"if": 2}

    def test_while_loop_with_back_and_exit_edges(self):
        code = """
def countdown(n):
    while n > 0:
        n -= 1
    return n
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["countdown@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.cyclomatic_complexity == 2
        assert cfg.reachable_nodes == 5
        assert cfg.reachable_edges == 5

        edge_types = [e.edge_type for e in cfg.edges]
        assert "loop_body" in edge_types
        assert "loop_back" in edge_types
        assert "loop_exit" in edge_types

    def test_for_loop(self):
        code = """
def sum_items(items):
    total = 0
    for item in items:
        total += item
    return total
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["sum_items@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.cyclomatic_complexity == 2
        assert cfg.decision_points == {"for": 1}

    def test_async_for_loop(self):
        code = """
async def async_iter(stream):
    total = 0
    async for item in stream:
        total += item
    return total
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["async_iter@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.cyclomatic_complexity == 2
        assert cfg.decision_points == {"for": 1}

    def test_nested_loops_and_context(self):
        code = """
def matrix_scan(n, m):
    for i in range(n):
        for j in range(m):
            step()
    return 0
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["matrix_scan@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.cyclomatic_complexity == 3
        assert cfg.decision_points == {"for": 2}

    def test_for_loop_else(self):
        code = """
def find_item(items, target):
    for item in items:
        if item == target:
            break
    else:
        return "not_found"
    return "found"
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["find_item@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.cyclomatic_complexity == 3  # for (+1), if (+1), total 3
        assert cfg.decision_points == {"for": 1, "if": 1}

        edge_types = [e.edge_type for e in cfg.edges]
        assert "break" in edge_types
        assert "loop_exit" in edge_types

    def test_break_and_continue_targets(self):
        code = """
def loop_controls(items):
    for x in items:
        if x < 0:
            continue
        if x == 100:
            break
        process(x)
    return "done"
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["loop_controls@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.cyclomatic_complexity == 4  # for (+1), if (+1), if (+1), total 4
        edge_types = [e.edge_type for e in cfg.edges]
        assert "continue" in edge_types
        assert "break" in edge_types

    def test_nested_break_targets_innermost_loop(self):
        code = """
def nested_breaks(outer_list, inner_list):
    for x in outer_list:
        for y in inner_list:
            if y == 0:
                break
            step()
    return True
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["nested_breaks@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.cyclomatic_complexity == 4  # for outer (+1), for inner (+1), if (+1)
        # Verify break edge connects to inner loop exit, not outer
        break_edges = [e for e in cfg.edges if e.edge_type == "break"]
        assert len(break_edges) == 1

    def test_boolean_and_short_circuit_sub_blocks(self):
        code = """
def check_and(a, b):
    if a and b:
        return 1
    return 0
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["check_and@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.cyclomatic_complexity == 3  # if (+1), and (+1)
        assert cfg.decision_points == {"if": 1, "and": 1}
        assert cfg.graph_cyclomatic == 3
        assert cfg.decision_cyclomatic == 3

    def test_boolean_or_short_circuit_sub_blocks(self):
        code = """
def check_or(a, b):
    if a or b:
        return 1
    return 0
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["check_or@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.cyclomatic_complexity == 3
        assert cfg.decision_points == {"if": 1, "or": 1}

    def test_nested_boolean_expression(self):
        code = """
def check_nested(a, b, c):
    if a and (b or c):
        return 1
    return 0
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["check_nested@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.cyclomatic_complexity == 4  # if (+1), and (+1), or (+1)
        assert cfg.decision_points == {"if": 1, "and": 1, "or": 1}

    def test_chained_comparison_two_part_short_circuit(self):
        code = """
def check_chained(a, b, c):
    if a < b < c:
        return 1
    return 0
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["check_chained@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.limitations == []
        assert cfg.decision_points == {"if": 1, "chained_comparison": 1}
        assert cfg.cyclomatic_complexity == 3  # if (+1), chained_comparison (+1)
        assert cfg.graph_cyclomatic == 3
        assert cfg.decision_cyclomatic == 3
        assert cfg.cyclomatic_discrepancy == 0
        assert cfg.unreachable_basic_blocks == 0

        # Source-ordered short-circuit comparison blocks: a < b first, then b < c
        cmp_blocks = [
            n for n in cfg.nodes.values()
            if n.block_type == "short_circuit_header"
        ]
        assert len(cmp_blocks) == 2
        assert cmp_blocks[0].statement_snippets() == ["a < b"]
        assert cmp_blocks[1].statement_snippets() == ["b < c"]

        first_cmp, second_cmp = cmp_blocks
        then_block = next(n for n in cfg.nodes.values() if n.statement_snippets() == ["return 1"])
        false_block = next(n for n in cfg.nodes.values() if n.statement_snippets() == ["return 0"])

        # First comparison: True -> second comparison, False -> false target directly
        assert any(
            e.source == first_cmp.block_id
            and e.target == second_cmp.block_id
            and e.edge_type == "branch_true"
            for e in cfg.edges
        )
        assert any(
            e.source == first_cmp.block_id
            and e.target == false_block.block_id
            and e.edge_type == "branch_false"
            for e in cfg.edges
        )

        # Second comparison: True -> then body, False -> false target
        assert any(
            e.source == second_cmp.block_id
            and e.target == then_block.block_id
            and e.edge_type == "branch_true"
            for e in cfg.edges
        )
        assert any(
            e.source == second_cmp.block_id
            and e.target == false_block.block_id
            and e.edge_type == "branch_false"
            for e in cfg.edges
        )

    def test_chained_comparison_eval_order_and_single_intermediate_eval(self):
        code = """
def check_calls():
    if first() < middle() < last():
        return 1
    return 0
"""
        tree = ast.parse(code)
        before_dump = ast.dump(tree, include_attributes=True)
        cfg = CFGBuilder.build_all(tree)["check_calls@2"]

        assert ast.dump(tree, include_attributes=True) == before_dump
        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.decision_points == {"if": 1, "chained_comparison": 1}
        assert cfg.cyclomatic_complexity == 3
        assert cfg.graph_cyclomatic == 3
        assert cfg.decision_cyclomatic == 3
        assert cfg.cyclomatic_discrepancy == 0

        cmp_blocks = [n for n in cfg.nodes.values() if n.block_type == "short_circuit_header"]
        assert len(cmp_blocks) == 2
        first_cmp, second_cmp = cmp_blocks

        # Block 0 evaluates first(), then middle() once, then compares their temps
        assert len(first_cmp.statements) == 3
        assign_left, assign_mid, cmp_0 = first_cmp.statements
        assert isinstance(assign_left, ast.Assign) and getattr(assign_left, "is_synthetic", False) is True
        assert isinstance(assign_mid, ast.Assign) and getattr(assign_mid, "is_synthetic", False) is True
        assert ast.unparse(assign_left.value) == "first()"
        assert ast.unparse(assign_mid.value) == "middle()"
        assert isinstance(cmp_0, ast.Compare)
        assert cmp_0.left.id == assign_left.targets[0].id
        assert cmp_0.comparators[0].id == assign_mid.targets[0].id

        # Block 1 reuses middle()'s temp and evaluates last() only on first_cmp True
        assert len(second_cmp.statements) == 1
        cmp_1 = second_cmp.statements[0]
        assert isinstance(cmp_1, ast.Compare)
        assert cmp_1.left.id == assign_mid.targets[0].id
        assert ast.unparse(cmp_1.comparators[0]) == "last()"

        # middle() is evaluated once across the CFG, and serialized output hides synthetic temps
        middle_calls = [
            n for block in cfg.nodes.values()
            for stmt in block.statements
            for n in ast.walk(stmt)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "middle"
        ]
        assert len(middle_calls) == 1
        serialized = cfg.to_dict()
        for node in serialized["nodes"]:
            for s in node["statements"]:
                assert "__cfg_tmp_" not in s
        assert first_cmp.statement_snippets() == ["first() < middle()"]
        assert second_cmp.statement_snippets() == ["middle() < last()"]
        assert first_cmp.statement_count == 0
        assert second_cmp.statement_count == 0

    def test_chained_comparison_atomic_names_no_synthetic_temps(self):
        code = """
def check_names(a, b, c):
    if a < b < c:
        return 1
    return 0
"""
        cfg = CFGBuilder.build_all(ast.parse(code))["check_names@2"]
        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.cyclomatic_complexity == 3
        assert cfg.cyclomatic_discrepancy == 0

        cmp_blocks = [n for n in cfg.nodes.values() if n.block_type == "short_circuit_header"]
        assert len(cmp_blocks) == 2
        assert len(cmp_blocks[0].statements) == 1
        assert len(cmp_blocks[1].statements) == 1
        assert not any(
            getattr(s, "is_synthetic", False)
            for block in cfg.nodes.values()
            for s in block.statements
        )

    def test_chained_comparison_three_part_short_circuit(self):
        code = """
def check_three(a, b, c, d):
    if a < b < c < d:
        return 1
    return 0
"""
        cfg = CFGBuilder.build_all(ast.parse(code))["check_three@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.limitations == []
        assert cfg.decision_points == {"if": 1, "chained_comparison": 2}
        assert cfg.cyclomatic_complexity == 4
        assert cfg.graph_cyclomatic == 4
        assert cfg.decision_cyclomatic == 4
        assert cfg.cyclomatic_discrepancy == 0

        cmp_blocks = [n for n in cfg.nodes.values() if n.block_type == "short_circuit_header"]
        assert [b.statement_snippets()[0] for b in cmp_blocks] == ["a < b", "b < c", "c < d"]

        b0, b1, b2 = cmp_blocks
        then_block = next(n for n in cfg.nodes.values() if n.statement_snippets() == ["return 1"])
        false_block = next(n for n in cfg.nodes.values() if n.statement_snippets() == ["return 0"])

        assert any(e.source == b0.block_id and e.target == b1.block_id and e.edge_type == "branch_true" for e in cfg.edges)
        assert any(e.source == b1.block_id and e.target == b2.block_id and e.edge_type == "branch_true" for e in cfg.edges)
        assert any(e.source == b2.block_id and e.target == then_block.block_id and e.edge_type == "branch_true" for e in cfg.edges)
        for b in (b0, b1, b2):
            assert any(e.source == b.block_id and e.target == false_block.block_id and e.edge_type == "branch_false" for e in cfg.edges)

    def test_chained_comparison_with_embedded_ifexp_remains_partial(self):
        code = """
def m(a, cond, b, x):
    if 0 < x < (a if cond else b):
        return 1
    return 0
"""
        tree = ast.parse(code)
        before_dump = ast.dump(tree)
        cfg = CFGBuilder.build_all(tree)["m@2"]

        assert cfg.cyclomatic_status == "PARTIAL"
        assert (
            "Embedded branching expressions inside chained comparison operands are summarized at basic-block level"
            in cfg.limitations
        )

        # Conditional expression must NOT be extracted into branch blocks ahead of 0 < x
        assert not any(
            n.block_type == "branch_header" or n.label.startswith("if_exp")
            for n in cfg.nodes.values()
        )

        cmp_blocks = [n for n in cfg.nodes.values() if n.block_type == "short_circuit_header"]
        assert len(cmp_blocks) == 2
        first_cmp, second_cmp = cmp_blocks

        assert first_cmp.label == "test 0 < x"
        assert first_cmp.statement_snippets() == ["0 < x"]
        assert second_cmp.label == "test x < (a if cond else b)"
        assert second_cmp.statement_snippets() == ["x < (a if cond else b)"]

        for cmp_block in cmp_blocks:
            assert cmp_block.label.strip() != ""
            snippets = cmp_block.statement_snippets()
            assert snippets and all(snippet.strip() != "" for snippet in snippets)

        # Second comparison must be reachable only via first comparison's true edge
        incoming_to_second = [e for e in cfg.edges if e.target == second_cmp.block_id]
        assert len(incoming_to_second) == 1
        assert incoming_to_second[0].source == first_cmp.block_id
        assert incoming_to_second[0].edge_type == "branch_true"

        then_block = next(n for n in cfg.nodes.values() if n.statement_snippets() == ["return 1"])
        false_block = next(n for n in cfg.nodes.values() if n.statement_snippets() == ["return 0"])
        assert any(
            e.source == first_cmp.block_id
            and e.target == false_block.block_id
            and e.edge_type == "branch_false"
            for e in cfg.edges
        )
        assert any(
            e.source == second_cmp.block_id
            and e.target == then_block.block_id
            and e.edge_type == "branch_true"
            for e in cfg.edges
        )
        assert any(
            e.source == second_cmp.block_id
            and e.target == false_block.block_id
            and e.edge_type == "branch_false"
            for e in cfg.edges
        )

        assert ast.dump(tree) == before_dump

    def test_while_chained_comparison_two_part_short_circuit(self):
        code = """
def poll_while(a, b, c):
    while a < b < c:
        process()
    return 0
"""
        tree = ast.parse(code)
        before_dump = ast.dump(tree)
        cfg = CFGBuilder.build_all(tree)["poll_while@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.limitations == []
        assert cfg.decision_points == {"while": 1, "chained_comparison": 1}
        assert cfg.cyclomatic_complexity == 3  # while (+1) + chained_comparison (+1)
        assert cfg.graph_cyclomatic == 3
        assert cfg.decision_cyclomatic == 3
        assert cfg.cyclomatic_discrepancy == 0
        assert cfg.unreachable_basic_blocks == 0

        cmp_blocks = [n for n in cfg.nodes.values() if n.block_type == "short_circuit_header"]
        assert len(cmp_blocks) == 2
        first_cmp, second_cmp = cmp_blocks
        assert first_cmp.label == "test a < b"
        assert first_cmp.statement_snippets() == ["a < b"]
        assert second_cmp.label == "test b < c"
        assert second_cmp.statement_snippets() == ["b < c"]

        body_block = next(n for n in cfg.nodes.values() if n.statement_snippets() == ["process()"])
        exit_block = next(n for n in cfg.nodes.values() if n.statement_snippets() == ["return 0"])

        assert any(
            e.source == first_cmp.block_id and e.target == second_cmp.block_id and e.edge_type == "branch_true"
            for e in cfg.edges
        )
        assert any(
            e.source == second_cmp.block_id and e.target == body_block.block_id and e.edge_type == "branch_true"
            for e in cfg.edges
        )
        for cmp_block in cmp_blocks:
            assert any(
                e.source == cmp_block.block_id and e.target == exit_block.block_id and e.edge_type == "branch_false"
                for e in cfg.edges
            )

        # Loop body loops back directly to the first comparison block
        assert any(
            e.source == body_block.block_id and e.target == first_cmp.block_id and e.edge_type == "loop_back"
            for e in cfg.edges
        )

        serialized = cfg.to_dict()
        assert serialized["cyclomatic_status"] == "COMPLETE"
        assert ast.dump(tree) == before_dump

    def test_while_chained_comparison_three_part_short_circuit(self):
        code = """
def loop_three(a, b, c, d):
    while a < b < c < d:
        if skip():
            continue
        work()
    return 0
"""
        tree = ast.parse(code)
        cfg = CFGBuilder.build_all(tree)["loop_three@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.limitations == []
        assert cfg.decision_points == {"while": 1, "chained_comparison": 2, "if": 1}
        assert cfg.cyclomatic_complexity == 5  # 1 + while(1) + chained(2) + if(1)
        assert cfg.graph_cyclomatic == 5
        assert cfg.decision_cyclomatic == 5
        assert cfg.cyclomatic_discrepancy == 0

        cmp_blocks = [n for n in cfg.nodes.values() if n.block_type == "short_circuit_header"]
        assert [b.statement_snippets()[0] for b in cmp_blocks] == ["a < b", "b < c", "c < d"]
        b0, b1, b2 = cmp_blocks

        body_start = next(n for n in cfg.nodes.values() if n.label == "if skip()")
        work_block = next(n for n in cfg.nodes.values() if n.statement_snippets() == ["work()"])
        continue_block = next(n for n in cfg.nodes.values() if n.statement_snippets() == ["continue"])
        exit_block = next(n for n in cfg.nodes.values() if n.statement_snippets() == ["return 0"])

        assert any(e.source == b0.block_id and e.target == b1.block_id and e.edge_type == "branch_true" for e in cfg.edges)
        assert any(e.source == b1.block_id and e.target == b2.block_id and e.edge_type == "branch_true" for e in cfg.edges)
        assert any(e.source == b2.block_id and e.target == body_start.block_id and e.edge_type == "branch_true" for e in cfg.edges)
        for b in (b0, b1, b2):
            assert any(e.source == b.block_id and e.target == exit_block.block_id and e.edge_type == "branch_false" for e in cfg.edges)

        assert any(e.source == work_block.block_id and e.target == b0.block_id and e.edge_type == "loop_back" for e in cfg.edges)
        assert any(e.source == continue_block.block_id and e.target == b0.block_id and e.edge_type == "continue" for e in cfg.edges)

    def test_while_chained_comparison_eval_order_and_single_intermediate_eval(self):
        code = """
def poll_calls():
    while first() < middle() < last():
        step()
    return 0
"""
        tree = ast.parse(code)
        before_dump = ast.dump(tree)
        cfg = CFGBuilder.build_all(tree)["poll_calls@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.limitations == []
        assert cfg.decision_points == {"while": 1, "chained_comparison": 1}
        assert cfg.cyclomatic_complexity == 3
        assert cfg.cyclomatic_discrepancy == 0

        cmp_blocks = [n for n in cfg.nodes.values() if n.block_type == "short_circuit_header"]
        assert len(cmp_blocks) == 2
        b0, b1 = cmp_blocks

        # b0 evaluates first() then middle() once before comparing
        assert len(b0.statements) == 3
        first_assign, mid_assign, cmp0 = b0.statements
        assert isinstance(first_assign, ast.Assign) and isinstance(mid_assign, ast.Assign)
        assert ast.unparse(first_assign.value) == "first()"
        assert ast.unparse(mid_assign.value) == "middle()"
        assert isinstance(cmp0, ast.Compare)
        assert b0.statement_snippets() == ["first() < middle()"]

        # b1 reuses the synthetic temp for middle() without re-evaluating middle()
        assert len(b1.statements) == 1
        cmp1 = b1.statements[0]
        assert isinstance(cmp1, ast.Compare)
        assert cmp1.left.id == mid_assign.targets[0].id
        assert b1.statement_snippets() == ["middle() < last()"]

        body_block = next(n for n in cfg.nodes.values() if n.statement_snippets() == ["step()"])
        assert any(e.source == body_block.block_id and e.target == b0.block_id and e.edge_type == "loop_back" for e in cfg.edges)

        serialized = cfg.to_dict()
        for node in serialized["nodes"]:
            assert "__cfg_tmp_" not in node["label"]
            for snippet in node["statements"]:
                assert "__cfg_tmp_" not in snippet
        assert ast.dump(tree) == before_dump

    def test_while_chained_comparison_with_embedded_ifexp_remains_partial(self):
        code = """
def loop_embedded_ifexp(a, cond, b, x):
    while 0 < x < (a if cond else b):
        x = step(x)
    return x
"""
        tree = ast.parse(code)
        before_dump = ast.dump(tree)
        cfg = CFGBuilder.build_all(tree)["loop_embedded_ifexp@2"]

        assert cfg.cyclomatic_status == "PARTIAL"
        assert (
            "Embedded branching expressions inside chained comparison operands are summarized at basic-block level"
            in cfg.limitations
        )

        # Conditional expression must NOT be extracted ahead of 0 < x
        assert not any(
            n.block_type == "branch_header" or n.label.startswith("if_exp")
            for n in cfg.nodes.values()
        )

        cmp_blocks = [n for n in cfg.nodes.values() if n.block_type == "short_circuit_header"]
        assert len(cmp_blocks) == 2
        first_cmp, second_cmp = cmp_blocks

        assert first_cmp.label == "test 0 < x"
        assert first_cmp.statement_snippets() == ["0 < x"]
        assert second_cmp.label == "test x < (a if cond else b)"
        assert second_cmp.statement_snippets() == ["x < (a if cond else b)"]

        for cmp_block in cmp_blocks:
            assert cmp_block.label.strip() != ""
            snippets = cmp_block.statement_snippets()
            assert snippets and all(snippet.strip() != "" for snippet in snippets)

        incoming_to_second = [e for e in cfg.edges if e.target == second_cmp.block_id]
        assert len(incoming_to_second) == 1
        assert incoming_to_second[0].source == first_cmp.block_id
        assert incoming_to_second[0].edge_type == "branch_true"

        body_block = next(n for n in cfg.nodes.values() if n.statement_snippets() == ["x = step(x)"])
        exit_block = next(n for n in cfg.nodes.values() if n.statement_snippets() == ["return x"])
        assert any(
            e.source == second_cmp.block_id and e.target == body_block.block_id and e.edge_type == "branch_true"
            for e in cfg.edges
        )
        for cmp_block in cmp_blocks:
            assert any(
                e.source == cmp_block.block_id and e.target == exit_block.block_id and e.edge_type == "branch_false"
                for e in cfg.edges
            )
        assert any(
            e.source == body_block.block_id and e.target == first_cmp.block_id and e.edge_type == "loop_back"
            for e in cfg.edges
        )

        assert ast.dump(tree) == before_dump

    def test_while_chained_comparison_else_break_and_continue(self):
        code = """
def search_window(a, b, c):
    while a < b < c:
        if skip():
            continue
        if found():
            break
        work()
    else:
        fallback()
    return 0
"""
        tree = ast.parse(code)
        before_dump = ast.dump(tree)
        cfg = CFGBuilder.build_all(tree)["search_window@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.limitations == []
        assert cfg.decision_points == {"while": 1, "chained_comparison": 1, "if": 2}
        assert cfg.cyclomatic_complexity == 5  # 1 + while(1) + chained(1) + if(2)
        assert cfg.graph_cyclomatic == 5
        assert cfg.decision_cyclomatic == 5
        assert cfg.cyclomatic_discrepancy == 0

        cmp_blocks = [n for n in cfg.nodes.values() if n.block_type == "short_circuit_header"]
        assert [b.statement_snippets()[0] for b in cmp_blocks] == ["a < b", "b < c"]
        first_cmp, second_cmp = cmp_blocks

        body_entry = next(n for n in cfg.nodes.values() if n.label == "if skip()")
        else_block = next(n for n in cfg.nodes.values() if n.statement_snippets() == ["fallback()"])
        join_block = next(n for n in cfg.nodes.values() if n.statement_snippets() == ["return 0"])
        continue_block = next(n for n in cfg.nodes.values() if n.statement_snippets() == ["continue"])
        break_block = next(n for n in cfg.nodes.values() if n.statement_snippets() == ["break"])
        work_block = next(n for n in cfg.nodes.values() if n.statement_snippets() == ["work()"])

        assert any(
            e.source == first_cmp.block_id and e.target == second_cmp.block_id and e.edge_type == "branch_true"
            for e in cfg.edges
        )
        assert any(
            e.source == second_cmp.block_id and e.target == body_entry.block_id and e.edge_type == "branch_true"
            for e in cfg.edges
        )

        # Every comparison's false edge goes directly to the loop-else entry
        for cmp_block in cmp_blocks:
            false_edges = [
                e for e in cfg.edges
                if e.source == cmp_block.block_id and e.edge_type == "branch_false"
            ]
            assert len(false_edges) == 1
            assert false_edges[0].target == else_block.block_id

        # Normal loop-else completion falls through to Loop Exit Join
        assert any(
            e.source == else_block.block_id and e.target == join_block.block_id and e.edge_type == "fallthrough"
            for e in cfg.edges
        )

        # break exits directly to Loop Exit Join, bypassing the else block
        break_edges = [e for e in cfg.edges if e.source == break_block.block_id and e.edge_type == "break"]
        assert len(break_edges) == 1
        assert break_edges[0].target == join_block.block_id
        assert break_edges[0].target != else_block.block_id

        # Normal loop-body completion and continue both return to the first comparison
        assert any(
            e.source == work_block.block_id and e.target == first_cmp.block_id and e.edge_type == "loop_back"
            for e in cfg.edges
        )
        assert any(
            e.source == continue_block.block_id and e.target == first_cmp.block_id and e.edge_type == "continue"
            for e in cfg.edges
        )
        assert ast.dump(tree) == before_dump

    def test_if_and_chained_comparison_short_circuit(self):
        code = """
def check_and_chain(flag, a, b, c):
    if flag and a < b < c:
        process()
    return 0
"""
        tree = ast.parse(code)
        before_dump = ast.dump(tree)
        cfg = CFGBuilder.build_all(tree)["check_and_chain@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.limitations == []
        assert cfg.decision_points == {"if": 1, "and": 1, "chained_comparison": 1}
        assert cfg.cyclomatic_complexity == 4
        assert cfg.graph_cyclomatic == 4
        assert cfg.decision_cyclomatic == 4
        assert cfg.cyclomatic_discrepancy == 0

        flag_block = next(n for n in cfg.nodes.values() if n.label == "test flag")
        cmp1 = next(n for n in cfg.nodes.values() if n.label == "test a < b")
        cmp2 = next(n for n in cfg.nodes.values() if n.label == "test b < c")
        then_block = next(n for n in cfg.nodes.values() if n.statement_snippets() == ["process()"])
        join_block = next(n for n in cfg.nodes.values() if n.statement_snippets() == ["return 0"])
        start_block = next(n for n in cfg.nodes.values() if n.label == "Start")

        assert any(e.source == start_block.block_id and e.target == flag_block.block_id and e.edge_type == "fallthrough" for e in cfg.edges)
        assert any(e.source == flag_block.block_id and e.target == cmp1.block_id and e.edge_type == "branch_true" for e in cfg.edges)
        assert any(e.source == flag_block.block_id and e.target == join_block.block_id and e.edge_type == "branch_false" for e in cfg.edges)
        assert any(e.source == cmp1.block_id and e.target == cmp2.block_id and e.edge_type == "branch_true" for e in cfg.edges)
        assert any(e.source == cmp1.block_id and e.target == join_block.block_id and e.edge_type == "branch_false" for e in cfg.edges)
        assert any(e.source == cmp2.block_id and e.target == then_block.block_id and e.edge_type == "branch_true" for e in cfg.edges)
        assert any(e.source == cmp2.block_id and e.target == join_block.block_id and e.edge_type == "branch_false" for e in cfg.edges)
        assert ast.dump(tree) == before_dump

    def test_if_or_chained_comparison_short_circuit(self):
        code = """
def check_or_chain(flag, a, b, c):
    if flag or a < b < c:
        process()
    return 0
"""
        tree = ast.parse(code)
        before_dump = ast.dump(tree)
        cfg = CFGBuilder.build_all(tree)["check_or_chain@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.limitations == []
        assert cfg.decision_points == {"if": 1, "or": 1, "chained_comparison": 1}
        assert cfg.cyclomatic_complexity == 4
        assert cfg.graph_cyclomatic == 4
        assert cfg.decision_cyclomatic == 4
        assert cfg.cyclomatic_discrepancy == 0

        flag_block = next(n for n in cfg.nodes.values() if n.label == "test flag")
        cmp1 = next(n for n in cfg.nodes.values() if n.label == "test a < b")
        cmp2 = next(n for n in cfg.nodes.values() if n.label == "test b < c")
        then_block = next(n for n in cfg.nodes.values() if n.statement_snippets() == ["process()"])
        join_block = next(n for n in cfg.nodes.values() if n.statement_snippets() == ["return 0"])

        # True flag short-circuits past the chained comparison directly to Then
        assert any(e.source == flag_block.block_id and e.target == then_block.block_id and e.edge_type == "branch_true" for e in cfg.edges)
        assert any(e.source == flag_block.block_id and e.target == cmp1.block_id and e.edge_type == "branch_false" for e in cfg.edges)
        assert any(e.source == cmp1.block_id and e.target == cmp2.block_id and e.edge_type == "branch_true" for e in cfg.edges)
        assert any(e.source == cmp1.block_id and e.target == join_block.block_id and e.edge_type == "branch_false" for e in cfg.edges)
        assert any(e.source == cmp2.block_id and e.target == then_block.block_id and e.edge_type == "branch_true" for e in cfg.edges)
        assert any(e.source == cmp2.block_id and e.target == join_block.block_id and e.edge_type == "branch_false" for e in cfg.edges)
        assert ast.dump(tree) == before_dump

    def test_if_and_two_chained_comparisons_and_eval_order(self):
        code = """
def check_two_chains(a, b, c, x, y, z):
    if (a < b < c) and (x < y < z):
        process()
    return 0

def check_two_call_chains():
    if (first() < middle() < last()) and (left() < mid2() < right()):
        process()
    return 0
"""
        tree = ast.parse(code)
        before_dump = ast.dump(tree)
        cfgs = CFGBuilder.build_all(tree)

        cfg = cfgs["check_two_chains@2"]
        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.limitations == []
        assert cfg.decision_points == {"if": 1, "and": 1, "chained_comparison": 2}
        assert cfg.cyclomatic_complexity == 5
        assert cfg.graph_cyclomatic == 5
        assert cfg.decision_cyclomatic == 5
        assert cfg.cyclomatic_discrepancy == 0

        cmp_a1 = next(n for n in cfg.nodes.values() if n.label == "test a < b")
        cmp_a2 = next(n for n in cfg.nodes.values() if n.label == "test b < c")
        cmp_x1 = next(n for n in cfg.nodes.values() if n.label == "test x < y")
        cmp_x2 = next(n for n in cfg.nodes.values() if n.label == "test y < z")
        then_block = next(n for n in cfg.nodes.values() if n.statement_snippets() == ["process()"])
        join_block = next(n for n in cfg.nodes.values() if n.statement_snippets() == ["return 0"])

        assert any(e.source == cmp_a1.block_id and e.target == cmp_a2.block_id and e.edge_type == "branch_true" for e in cfg.edges)
        assert any(e.source == cmp_a2.block_id and e.target == cmp_x1.block_id and e.edge_type == "branch_true" for e in cfg.edges)
        assert any(e.source == cmp_x1.block_id and e.target == cmp_x2.block_id and e.edge_type == "branch_true" for e in cfg.edges)
        assert any(e.source == cmp_x2.block_id and e.target == then_block.block_id and e.edge_type == "branch_true" for e in cfg.edges)
        for cmp_block in (cmp_a1, cmp_a2, cmp_x1, cmp_x2):
            assert any(e.source == cmp_block.block_id and e.target == join_block.block_id and e.edge_type == "branch_false" for e in cfg.edges)

        # Separate non-atomic chains use distinct synthetic temps and preserve eval order
        call_cfg = cfgs["check_two_call_chains@7"]
        assert call_cfg.cyclomatic_status == "COMPLETE"
        assert call_cfg.decision_points == {"if": 1, "and": 1, "chained_comparison": 2}
        assert call_cfg.cyclomatic_complexity == 5
        assert call_cfg.cyclomatic_discrepancy == 0

        c1_first = next(n for n in call_cfg.nodes.values() if n.label == "test first() < middle()")
        c1_second = next(n for n in call_cfg.nodes.values() if n.label == "test middle() < last()")
        c2_first = next(n for n in call_cfg.nodes.values() if n.label == "test left() < mid2()")
        c2_second = next(n for n in call_cfg.nodes.values() if n.label == "test mid2() < right()")

        assert [ast.unparse(s.value) for s in c1_first.statements[:2]] == ["first()", "middle()"]
        assert c1_second.statements[0].left.id == c1_first.statements[1].targets[0].id
        assert [ast.unparse(s.value) for s in c2_first.statements[:2]] == ["left()", "mid2()"]
        assert c2_second.statements[0].left.id == c2_first.statements[1].targets[0].id
        assert c1_first.statements[1].targets[0].id != c2_first.statements[1].targets[0].id

        for node in call_cfg.to_dict()["nodes"]:
            assert "__cfg_tmp_" not in node["label"]
            for snippet in node["statements"]:
                assert "__cfg_tmp_" not in snippet

        assert ast.dump(tree) == before_dump

    def test_while_boolop_chained_comparison_and_controls(self):
        code = """
def loop_and_chain(flag, a, b, c):
    while flag and a < b < c:
        process()
    return 0

def loop_or_chain_controls(flag, a, b, c):
    while flag or a < b < c:
        if skip():
            continue
        if stop():
            break
        work()
    else:
        fallback()
    return 0
"""
        tree = ast.parse(code)
        before_dump = ast.dump(tree)
        cfgs = CFGBuilder.build_all(tree)

        cfg = cfgs["loop_and_chain@2"]
        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.limitations == []
        assert cfg.decision_points == {"while": 1, "and": 1, "chained_comparison": 1}
        assert cfg.cyclomatic_complexity == 4
        assert cfg.graph_cyclomatic == 4
        assert cfg.decision_cyclomatic == 4
        assert cfg.cyclomatic_discrepancy == 0

        flag_block = next(n for n in cfg.nodes.values() if n.label == "test flag")
        cmp1 = next(n for n in cfg.nodes.values() if n.label == "test a < b")
        cmp2 = next(n for n in cfg.nodes.values() if n.label == "test b < c")
        body_block = next(n for n in cfg.nodes.values() if n.statement_snippets() == ["process()"])
        exit_block = next(n for n in cfg.nodes.values() if n.statement_snippets() == ["return 0"])

        assert any(e.source == flag_block.block_id and e.target == cmp1.block_id and e.edge_type == "branch_true" for e in cfg.edges)
        assert any(e.source == cmp1.block_id and e.target == cmp2.block_id and e.edge_type == "branch_true" for e in cfg.edges)
        assert any(e.source == cmp2.block_id and e.target == body_block.block_id and e.edge_type == "branch_true" for e in cfg.edges)
        for src in (flag_block, cmp1, cmp2):
            assert any(e.source == src.block_id and e.target == exit_block.block_id and e.edge_type == "branch_false" for e in cfg.edges)
        assert any(e.source == body_block.block_id and e.target == flag_block.block_id and e.edge_type == "loop_back" for e in cfg.edges)

        # while ... or (a < b < c) with continue, break, and else
        ctrl_cfg = cfgs["loop_or_chain_controls@7"]
        assert ctrl_cfg.cyclomatic_status == "COMPLETE"
        assert ctrl_cfg.decision_points == {"while": 1, "or": 1, "chained_comparison": 1, "if": 2}
        assert ctrl_cfg.cyclomatic_complexity == 6
        assert ctrl_cfg.cyclomatic_discrepancy == 0

        o_flag = next(n for n in ctrl_cfg.nodes.values() if n.label == "test flag")
        o_cmp1 = next(n for n in ctrl_cfg.nodes.values() if n.label == "test a < b")
        o_cmp2 = next(n for n in ctrl_cfg.nodes.values() if n.label == "test b < c")
        o_body_entry = next(n for n in ctrl_cfg.nodes.values() if n.label == "if skip()")
        o_else = next(n for n in ctrl_cfg.nodes.values() if n.statement_snippets() == ["fallback()"])
        o_join = next(n for n in ctrl_cfg.nodes.values() if n.statement_snippets() == ["return 0"])
        o_cont = next(n for n in ctrl_cfg.nodes.values() if n.statement_snippets() == ["continue"])
        o_brk = next(n for n in ctrl_cfg.nodes.values() if n.statement_snippets() == ["break"])
        o_work = next(n for n in ctrl_cfg.nodes.values() if n.statement_snippets() == ["work()"])

        assert any(e.source == o_flag.block_id and e.target == o_body_entry.block_id and e.edge_type == "branch_true" for e in ctrl_cfg.edges)
        assert any(e.source == o_flag.block_id and e.target == o_cmp1.block_id and e.edge_type == "branch_false" for e in ctrl_cfg.edges)
        assert any(e.source == o_cmp1.block_id and e.target == o_else.block_id and e.edge_type == "branch_false" for e in ctrl_cfg.edges)
        assert any(e.source == o_cmp2.block_id and e.target == o_else.block_id and e.edge_type == "branch_false" for e in ctrl_cfg.edges)
        assert any(e.source == o_work.block_id and e.target == o_flag.block_id and e.edge_type == "loop_back" for e in ctrl_cfg.edges)
        assert any(e.source == o_cont.block_id and e.target == o_flag.block_id and e.edge_type == "continue" for e in ctrl_cfg.edges)
        assert any(e.source == o_brk.block_id and e.target == o_join.block_id and e.edge_type == "break" for e in ctrl_cfg.edges)

        assert ast.dump(tree) == before_dump

    def test_boolop_chained_comparison_partial_and_scope_boundaries(self):
        code = """
def if_embedded_ifexp(flag, a, cond, b, x):
    if flag and 0 < x < (a if cond else b):
        return 1
    return 0

def while_embedded_ifexp(flag, a, cond, b, x):
    while flag and 0 < x < (a if cond else b):
        x = step(x)
    return x

def if_sibling_ifexp_and_chain(a, cond, b, x):
    if (a if cond else b) and 0 < x < 10:
        return 1
    return 0

def if_not_chain_sibling(a, b, c, x):
    if (not a < b < c) and 0 < x < 10:
        return 1
    return 0

def ordinary_while_boolop(a, b):
    while a and b:
        step()
    return 0

def assert_and_match_untouched(flag, a, b, c, val):
    assert flag and a < b < c
    match val:
        case v if flag and a < b < c:
            return v
    return 0
"""
        tree = ast.parse(code)
        before_dump = ast.dump(tree)
        cfgs = CFGBuilder.build_all(tree)

        for name in ("if_embedded_ifexp@2", "while_embedded_ifexp@7"):
            c = cfgs[name]
            assert c.cyclomatic_status == "PARTIAL"
            assert (
                "Embedded branching expressions inside chained comparison operands are summarized at basic-block level"
                in c.limitations
            )
            assert not any(n.block_type == "branch_header" or n.label.startswith("if_exp") for n in c.nodes.values())
            assert any(n.label == "test flag" for n in c.nodes.values())
            assert any(n.label == "test 0 < x" for n in c.nodes.values())
            assert any(n.label == "test x < (a if cond else b)" for n in c.nodes.values())

        sib_ifexp = cfgs["if_sibling_ifexp_and_chain@12"]
        assert sib_ifexp.cyclomatic_status == "PARTIAL"
        assert (
            "Embedded branching expressions inside boolean operands are summarized at basic-block level"
            in sib_ifexp.limitations
        )

        not_sib = cfgs["if_not_chain_sibling@17"]
        assert not_sib.cyclomatic_status == "PARTIAL"
        assert "Chained comparison short-circuiting is summarized at basic-block level" in not_sib.limitations
        # The negated comparison stays as a single summarized leaf while 0 < x < 10 decomposes cleanly
        assert any(n.label == "test not a < b < c" for n in not_sib.nodes.values())
        assert any(n.label == "test 0 < x" for n in not_sib.nodes.values())
        assert any(n.label == "test x < 10" for n in not_sib.nodes.values())

        # Ordinary while BoolOp without chained comparison preserves existing monolithic loop_header behavior
        ord_while = cfgs["ordinary_while_boolop@22"]
        assert ord_while.decision_points == {"while": 1}
        assert ord_while.cyclomatic_complexity == 2
        assert any(n.block_type == "loop_header" and n.label == "while a and b" for n in ord_while.nodes.values())

        # Assertions and match guards keep decompose_chained_compares=False
        am_cfg = cfgs["assert_and_match_untouched@27"]
        assert not any(n.label in ("test a < b", "test b < c") for n in am_cfg.nodes.values())

        assert ast.dump(tree) == before_dump

    def test_boolop_isolated_not_chained_comparison_is_partial(self):
        code = """
def check(flag, a, b, c):
    if flag and not (a < b < c):
        process()
"""
        tree = ast.parse(code)
        before_dump = ast.dump(tree)
        cfg = CFGBuilder.build_all(tree)["check@2"]

        assert cfg.cyclomatic_status == "PARTIAL"
        assert "Chained comparison short-circuiting is summarized at basic-block level" in cfg.limitations
        assert cfg.decision_points == {"if": 1, "and": 1, "chained_comparison": 1}
        assert cfg.decision_cyclomatic == 4
        assert cfg.graph_cyclomatic == 3
        assert cfg.cyclomatic_discrepancy == 1

        flag_block = next(n for n in cfg.nodes.values() if n.label == "test flag")
        not_block = next(n for n in cfg.nodes.values() if n.label == "test not a < b < c")
        assert any(
            e.source == flag_block.block_id and e.target == not_block.block_id and e.edge_type == "branch_true"
            for e in cfg.edges
        )
        assert not any(n.label in ("test a < b", "test b < c") for n in cfg.nodes.values())
        assert ast.dump(tree) == before_dump

    def test_boolop_wrapped_nested_chained_comparisons_are_partial(self):
        code = """
def call_wrapped(flag, a, b, c):
    if flag and fn(a < b < c):
        process()

def eq_wrapped(flag, a, b, c):
    if flag and ((a < b < c) == True):
        process()

def ifexp_wrapped(flag, cond, a, b, c):
    if flag and (a < b < c if cond else False):
        process()

def nested_bool_inside_not(flag, x, a, b, c):
    if flag and not (x or a < b < c):
        process()

def while_and_not_chain(flag, a, b, c):
    while flag and not (a < b < c):
        process()

def while_not_chain(a, b, c):
    while not (a < b < c):
        process()

def ordinary_single_compare_boolop(flag, a, b):
    if flag and a < b:
        process()

def lambda_with_chain_and_sibling(a, b, c):
    if (a < b < c) and fn(lambda x: 0 < x < 10):
        process()
    return 0

def flag_and_lambda_with_chain(flag):
    if flag and fn(lambda x: 0 < x < 10):
        process()
    return 0

def lambda_with_branch_and_chain_sibling(a, b, c, cond, flag):
    if (a < b < c) and fn(lambda x: x if cond else 0, lambda y: y and flag):
        process()
    return 0
"""
        tree = ast.parse(code)
        before_dump = ast.dump(tree)
        cfgs = CFGBuilder.build_all(tree)

        call_cfg = cfgs["call_wrapped@2"]
        assert call_cfg.cyclomatic_status == "PARTIAL"
        assert "Chained comparison short-circuiting is summarized at basic-block level" in call_cfg.limitations
        assert call_cfg.decision_points == {"if": 1, "and": 1, "chained_comparison": 1}

        eq_cfg = cfgs["eq_wrapped@6"]
        assert eq_cfg.cyclomatic_status == "PARTIAL"
        assert "Chained comparison short-circuiting is summarized at basic-block level" in eq_cfg.limitations
        assert eq_cfg.decision_points == {"if": 1, "and": 1, "chained_comparison": 1}

        ifexp_cfg = cfgs["ifexp_wrapped@10"]
        assert ifexp_cfg.cyclomatic_status == "PARTIAL"
        assert "Chained comparison short-circuiting is summarized at basic-block level" in ifexp_cfg.limitations
        assert (
            "Embedded branching expressions inside boolean operands are summarized at basic-block level"
            in ifexp_cfg.limitations
        )

        not_bool_cfg = cfgs["nested_bool_inside_not@14"]
        assert not_bool_cfg.cyclomatic_status == "PARTIAL"
        assert "Chained comparison short-circuiting is summarized at basic-block level" in not_bool_cfg.limitations

        w_and_not = cfgs["while_and_not_chain@18"]
        assert w_and_not.cyclomatic_status == "PARTIAL"
        assert "Chained comparison short-circuiting is summarized at basic-block level" in w_and_not.limitations
        assert w_and_not.decision_points == {"while": 1, "and": 1, "chained_comparison": 1}
        assert w_and_not.decision_cyclomatic == 4
        assert w_and_not.graph_cyclomatic == 3

        w_not = cfgs["while_not_chain@22"]
        assert w_not.cyclomatic_status == "PARTIAL"
        assert "Chained comparison short-circuiting is summarized at basic-block level" in w_not.limitations
        assert w_not.decision_points == {"while": 1, "chained_comparison": 1}

        ord_single = cfgs["ordinary_single_compare_boolop@26"]
        assert ord_single.cyclomatic_status == "COMPLETE"
        assert ord_single.limitations == []
        assert ord_single.decision_points == {"if": 1, "and": 1}

        lam_sib = cfgs["lambda_with_chain_and_sibling@30"]
        assert lam_sib.cyclomatic_status == "COMPLETE"
        assert lam_sib.limitations == []
        assert lam_sib.decision_points == {"if": 1, "and": 1, "chained_comparison": 1}
        assert lam_sib.cyclomatic_complexity == 4
        assert lam_sib.cyclomatic_discrepancy == 0

        lam_only = cfgs["flag_and_lambda_with_chain@35"]
        assert lam_only.cyclomatic_status == "COMPLETE"
        assert lam_only.limitations == []
        assert lam_only.decision_points == {"if": 1, "and": 1}
        assert lam_only.cyclomatic_complexity == 3

        lam_branch = cfgs["lambda_with_branch_and_chain_sibling@40"]
        assert lam_branch.cyclomatic_status == "COMPLETE"
        assert lam_branch.limitations == []
        assert lam_branch.decision_points == {"if": 1, "and": 1, "chained_comparison": 1}
        assert lam_branch.cyclomatic_complexity == 4
        assert lam_branch.cyclomatic_discrepancy == 0

        assert ast.dump(tree) == before_dump

    def test_boolean_op_in_assignment(self):
        code = """
def assign_bool(a, b):
    x = a and b
    return x
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["assign_bool@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.cyclomatic_complexity == 2  # and (+1)
        assert cfg.decision_points == {"and": 1}

    def test_boolean_op_in_return(self):
        code = """
def ret_bool(a, b):
    return a or b
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["ret_bool@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.cyclomatic_complexity == 2  # or (+1)
        assert cfg.decision_points == {"or": 1}

    def test_if_exp_in_assignment(self):
        code = """
def tern_assign(c):
    val = 10 if c else 20
    return val
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["tern_assign@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.cyclomatic_complexity == 2  # if_exp (+1)
        assert cfg.decision_points == {"if_exp": 1}

    def test_if_exp_in_return(self):
        code = """
def tern_ret(c):
    return 10 if c else 20
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["tern_ret@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.cyclomatic_complexity == 2  # if_exp (+1)
        assert cfg.decision_points == {"if_exp": 1}

    def test_assert_statement(self):
        code = """
def check_val(x):
    assert x > 0, "must be positive"
    return x * 2
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["check_val@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.cyclomatic_complexity == 2  # assert (+1)
        assert cfg.decision_points == {"assert": 1}

    def test_with_and_async_with(self):
        code = """
def context_use(filepath):
    with open(filepath) as f:
        data = f.read()
    return data
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["context_use@2"]

        # with does not add decision points (+0)
        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.cyclomatic_complexity == 1

    def test_embedded_bool_op_in_call_return(self):
        code = """
def calc_bool(a, b):
    return calculate(a and b)
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["calc_bool@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.cyclomatic_complexity == 2
        assert cfg.graph_cyclomatic == 2
        assert cfg.decision_cyclomatic == 2
        assert cfg.decision_points == {"and": 1}

    def test_embedded_if_exp_in_call_return(self):
        code = """
def calc_ifexp(a, b, c):
    return calculate(a if b else c)
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["calc_ifexp@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.cyclomatic_complexity == 2
        assert cfg.graph_cyclomatic == 2
        assert cfg.decision_cyclomatic == 2
        assert cfg.decision_points == {"if_exp": 1}

    def test_assert_with_bool_op_short_circuit(self):
        code = """
def check_assert_or(a, b):
    assert a or b
    return 1
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["check_assert_or@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.cyclomatic_complexity == 3  # assert (+1), or (+1)
        assert cfg.graph_cyclomatic == 3
        assert cfg.decision_cyclomatic == 3
        assert cfg.decision_points == {"assert": 1, "or": 1}

    def test_nested_bool_op_in_assignment(self):
        code = """
def nested_assign_bool(a, b, c):
    x = a and (b or c)
    return x
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["nested_assign_bool@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.cyclomatic_complexity == 3  # and (+1), or (+1)
        assert cfg.graph_cyclomatic == 3
        assert cfg.decision_cyclomatic == 3
        assert cfg.decision_points == {"and": 1, "or": 1}

    def test_nested_if_exp_combinations(self):
        code = """
def nested_ternary(a, b, c, d, e):
    x = (a if b else c) if d else e
    return x
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["nested_ternary@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.cyclomatic_complexity == 3  # if_exp (+1), if_exp (+1)
        assert cfg.graph_cyclomatic == 3
        assert cfg.decision_cyclomatic == 3
        assert cfg.decision_points == {"if_exp": 2}

    def test_if_exp_with_bool_op_condition(self):
        code = """
def ternary_bool_cond(a, b, c, d):
    x = a if (b and c) else d
    return x
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["ternary_bool_cond@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.cyclomatic_complexity == 3  # if_exp (+1), and (+1)
        assert cfg.graph_cyclomatic == 3
        assert cfg.decision_cyclomatic == 3
        assert cfg.decision_points == {"if_exp": 1, "and": 1}

    def test_eval_order_case_a_side_effecting_left_operand(self):
        code = """
def f():
    return consume(next_value() and fallback())
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["f@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.cyclomatic_complexity == 2
        assert cfg.graph_cyclomatic == 2
        assert cfg.decision_cyclomatic == 2
        assert cfg.decision_points == {"and": 1}

    def test_eval_order_case_b_short_circuit_or(self):
        code = """
def f():
    return consume(next_value() or fallback())
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["f@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.cyclomatic_complexity == 2
        assert cfg.graph_cyclomatic == 2
        assert cfg.decision_cyclomatic == 2
        assert cfg.decision_points == {"or": 1}

    def test_eval_order_case_c_earlier_call_arguments(self):
        code = """
def f():
    return consume(prepare(), next_value() and fallback())
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["f@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.cyclomatic_complexity == 2
        assert cfg.graph_cyclomatic == 2
        assert cfg.decision_cyclomatic == 2
        assert cfg.decision_points == {"and": 1}

    def test_eval_order_case_d_later_call_arguments(self):
        code = """
def f():
    return consume(next_value() and fallback(), finish())
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["f@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.cyclomatic_complexity == 2
        assert cfg.graph_cyclomatic == 2
        assert cfg.decision_cyclomatic == 2
        assert cfg.decision_points == {"and": 1}

    def test_eval_order_case_e_callable_expression(self):
        code = """
def f():
    return make_callable()(next_value() and fallback())
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["f@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.cyclomatic_complexity == 2
        assert cfg.graph_cyclomatic == 2
        assert cfg.decision_cyclomatic == 2
        assert cfg.decision_points == {"and": 1}

    def test_eval_order_case_f_conditional_in_call_args(self):
        code = """
def f():
    return make_callable()(prepare(), value if condition() else fallback(), finish())
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["f@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.cyclomatic_complexity == 2
        assert cfg.graph_cyclomatic == 2
        assert cfg.decision_cyclomatic == 2
        assert cfg.decision_points == {"if_exp": 1}

    def test_eval_order_case_g_attribute_and_subscript_operands(self):
        code = """
def f_subscript(items):
    return consume(items[next_index()] and fallback())

def f_attr(obj):
    return consume(obj.value and fallback())
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)

        cfg_sub = cfgs["f_subscript@2"]
        assert cfg_sub.cyclomatic_status == "COMPLETE"
        assert cfg_sub.cyclomatic_complexity == 2
        assert cfg_sub.decision_points == {"and": 1}

        cfg_attr = cfgs["f_attr@5"]
        assert cfg_attr.cyclomatic_status == "COMPLETE"
        assert cfg_attr.cyclomatic_complexity == 2
        assert cfg_attr.decision_points == {"and": 1}

    def test_eval_order_case_h_multiple_branching_args(self):
        code = """
def f():
    return consume(first() and second(), third() or fourth())
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["f@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.cyclomatic_complexity == 3
        assert cfg.graph_cyclomatic == 3
        assert cfg.decision_cyclomatic == 3
        assert cfg.decision_points == {"and": 1, "or": 1}

    def test_nested_assertion_inverted_not_bool_op(self):
        code = """
def f_not_and(a, b):
    assert not (a and b)

def f_not_or(a, b):
    assert not (a or b)
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)

        cfg_and = cfgs["f_not_and@2"]
        assert cfg_and.cyclomatic_status == "COMPLETE"
        assert cfg_and.cyclomatic_complexity == 3
        assert cfg_and.graph_cyclomatic == 3
        assert cfg_and.decision_cyclomatic == 3
        assert cfg_and.decision_points == {"assert": 1, "and": 1}

        cfg_or = cfgs["f_not_or@5"]
        assert cfg_or.cyclomatic_status == "COMPLETE"
        assert cfg_or.cyclomatic_complexity == 3
        assert cfg_or.graph_cyclomatic == 3
        assert cfg_or.decision_cyclomatic == 3
        assert cfg_or.decision_points == {"assert": 1, "or": 1}

    def test_nested_assertion_call_bool_op(self):
        code = """
def f(a, b):
    assert check(a and b)
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["f@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.cyclomatic_complexity == 3
        assert cfg.graph_cyclomatic == 3
        assert cfg.decision_cyclomatic == 3
        assert cfg.decision_points == {"and": 1, "assert": 1}

    def test_nested_assertion_bool_op_combination(self):
        code = """
def f(a, b, c):
    assert a and (b or c)
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["f@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.cyclomatic_complexity == 4
        assert cfg.graph_cyclomatic == 4
        assert cfg.decision_cyclomatic == 4
        assert cfg.decision_points == {"assert": 1, "and": 1, "or": 1}

    def test_nested_assertion_compare_bool_op(self):
        code = """
def f(a, b):
    assert (a or b) is True
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["f@2"]

        assert cfg.cyclomatic_status == "COMPLETE"
        assert cfg.cyclomatic_complexity == 3
        assert cfg.graph_cyclomatic == 3
        assert cfg.decision_cyclomatic == 3
        assert cfg.decision_points == {"or": 1, "assert": 1}


    @staticmethod
    def _reachable_from(cfg, start_id: str) -> set:
        visited = set()
        queue = [start_id]
        while queue:
            curr = queue.pop(0)
            if curr in visited:
                continue
            visited.add(curr)
            for edge in cfg.edges:
                if edge.source == curr and edge.target not in visited:
                    queue.append(edge.target)
        return visited

    def test_try_finally_routes_return_and_raise_through_finally(self):
        code = """
def f(x):
    try:
        if x < 0:
            raise ValueError("neg")
        return x
    finally:
        cleanup()
    after_try()
"""
        tree = ast.parse(code)
        before_dump = ast.dump(tree)
        cfgs = CFGBuilder.build_all(tree)
        assert ast.dump(tree) == before_dump

        cfg = cfgs["f@2"]
        fin_return = [b for b in cfg.nodes.values() if b.label == "Finally (return)"]
        fin_raise = [b for b in cfg.nodes.values() if b.label == "Finally (raise (unhandled))"]
        assert len(fin_return) == 1
        assert len(fin_raise) == 1

        assert any(
            e.source == fin_return[0].block_id and e.target == cfg.exit_id and e.edge_type == "return"
            for e in cfg.edges
        )
        assert any(
            e.source == fin_raise[0].block_id and e.target == cfg.exit_id and e.edge_type == "raise"
            for e in cfg.edges
        )

        # Impossible continuation path check: Try Join must NOT be reachable from specialized abrupt finally blocks
        join_blocks = [b for b in cfg.nodes.values() if b.label == "Try Join"]
        assert len(join_blocks) == 1
        join_id = join_blocks[0].block_id
        assert join_id not in self._reachable_from(cfg, fin_return[0].block_id)
        assert join_id not in self._reachable_from(cfg, fin_raise[0].block_id)

    def test_try_finally_routes_break_and_continue_in_loop(self):
        code = """
def loop_try(items):
    for item in items:
        try:
            if item == 0:
                continue
            if item < 0:
                break
        finally:
            cleanup()
    return 1
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["loop_try@2"]

        fin_continue = [b for b in cfg.nodes.values() if b.label == "Finally (continue)"]
        fin_break = [b for b in cfg.nodes.values() if b.label == "Finally (break)"]
        assert len(fin_continue) == 1
        assert len(fin_break) == 1

        assert any(e.source == fin_continue[0].block_id and e.edge_type == "continue" for e in cfg.edges)
        assert any(e.source == fin_break[0].block_id and e.edge_type == "break" for e in cfg.edges)

        join_blocks = [b for b in cfg.nodes.values() if b.label == "Try Join"]
        assert len(join_blocks) == 1
        join_id = join_blocks[0].block_id
        assert join_id not in self._reachable_from(cfg, fin_break[0].block_id)

    def test_nested_try_finally_chains_cleanup_in_order(self):
        code = """
def nested(x):
    try:
        try:
            return x
        finally:
            inner_cleanup()
    finally:
        outer_cleanup()
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["nested@2"]

        fin_returns = [b for b in cfg.nodes.values() if b.label == "Finally (return)"]
        assert len(fin_returns) == 2
        inner_fin, outer_fin = fin_returns[0], fin_returns[1]

        assert any(
            e.source == inner_fin.block_id and e.target == outer_fin.block_id and e.edge_type == "finally_cleanup"
            for e in cfg.edges
        )
        assert any(
            e.source == outer_fin.block_id and e.target == cfg.exit_id and e.edge_type == "return"
            for e in cfg.edges
        )

    def test_finally_return_and_raise_override_pending_transfers(self):
        code = """
def override_break(items):
    for item in items:
        try:
            break
        finally:
            return 99
    return 0

def override_raise(x):
    try:
        return x
    finally:
        raise RuntimeError("override")
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)

        cfg_break = cfgs["override_break@2"]
        fin_break = [b for b in cfg_break.nodes.values() if b.label == "Finally (break)"]
        assert len(fin_break) == 1
        outgoing_break = [e for e in cfg_break.edges if e.source == fin_break[0].block_id]
        assert any(e.target == cfg_break.exit_id and e.edge_type == "return" for e in outgoing_break)
        assert not any(e.edge_type == "break" for e in outgoing_break)

        cfg_raise = cfgs["override_raise@10"]
        fin_ret = [b for b in cfg_raise.nodes.values() if b.label == "Finally (return)"]
        assert len(fin_ret) == 1
        outgoing_raise = [e for e in cfg_raise.edges if e.source == fin_ret[0].block_id]
        assert any(e.target == cfg_raise.exit_id and e.edge_type == "raise" for e in outgoing_raise)
        assert not any(e.edge_type == "return" for e in outgoing_raise)

    def test_with_cleanup_on_return_raise_break_and_continue(self):
        code = """
def with_exits(items, flag):
    for item in items:
        with open("x") as f:
            if item == 0:
                continue
            if item < 0:
                break
            if flag:
                raise RuntimeError("boom")
            return f.read()
        after_with()
    return None
"""
        tree = ast.parse(code)
        before_dump = ast.dump(tree)
        cfgs = CFGBuilder.build_all(tree)
        assert ast.dump(tree) == before_dump

        cfg = cfgs["with_exits@2"]
        for expected_label, expected_edge_type in [
            ("With Cleanup (continue)", "continue"),
            ("With Cleanup (break)", "break"),
            ("With Cleanup (raise)", "raise"),
            ("With Cleanup (return)", "return"),
        ]:
            blocks = [b for b in cfg.nodes.values() if b.label == expected_label]
            assert len(blocks) == 1
            bid = blocks[0].block_id
            assert any(e.target == bid and e.edge_type == "with_cleanup" for e in cfg.edges)
            assert any(e.source == bid and e.edge_type == expected_edge_type for e in cfg.edges)
            assert not any(e.source == bid and e.edge_type == "fallthrough" for e in cfg.edges)

        assert cfg.cyclomatic_status == "PARTIAL"
        assert any("__exit__/__aexit__" in lim for lim in cfg.limitations)

    def test_async_with_and_nested_context_managers_cleanup_order(self):
        code = """
async def async_nested(cm1, cm2):
    async with cm1() as a:
        with cm2() as b:
            return (a, b)
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["async_nested@2"]

        outer_cleanups = [b for b in cfg.nodes.values() if b.label == "AsyncWith Cleanup (return)"]
        inner_cleanups = [b for b in cfg.nodes.values() if b.label == "With Cleanup (return)"]
        assert len(outer_cleanups) == 1
        assert len(inner_cleanups) == 1

        outer_id = outer_cleanups[0].block_id
        inner_id = inner_cleanups[0].block_id

        assert any(
            e.source == inner_id and e.target == outer_id and e.edge_type == "with_cleanup"
            for e in cfg.edges
        )
        assert any(
            e.source == outer_id and e.target == cfg.exit_id and e.edge_type == "return"
            for e in cfg.edges
        )

    def test_with_nested_try_except_handled_keeps_normal_continuation(self):
        code = """
def with_handled(cm):
    with cm():
        try:
            risky()
        except ValueError:
            recover()
    return 1
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["with_handled@2"]

        normal_cleanups = [b for b in cfg.nodes.values() if b.label == "With Cleanup"]
        assert len(normal_cleanups) == 1
        cleanup_id = normal_cleanups[0].block_id

        # Normal fallthrough from try/except reaches With Cleanup and continues to return 1
        assert any(e.target == cleanup_id and e.edge_type == "fallthrough" for e in cfg.edges)
        assert any(e.source == cleanup_id and e.target == cfg.exit_id and e.edge_type == "return" for e in cfg.edges)


    def test_outer_try_except_around_with_routes_raise_through_cleanup(self):
        code = """
def process(cm):
    try:
        with cm:
            raise ValueError()
    except ValueError:
        handle()
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["process@2"]

        except_handlers = [b for b in cfg.nodes.values() if b.block_type == "except_handler"]
        assert len(except_handlers) == 1
        handler_id = except_handlers[0].block_id

        raise_blocks = [b for b in cfg.nodes.values() if b.terminator_type == "raise"]
        assert len(raise_blocks) == 1
        raise_id = raise_blocks[0].block_id

        # Raise inside `with` must NOT have a direct edge to the outer except handler
        assert not any(
            e.source == raise_id and e.target == handler_id
            for e in cfg.edges
        )

        # Instead, raise routes through With Cleanup -> outer except handler
        cleanup_blocks = [b for b in cfg.nodes.values() if b.label == "With Cleanup (except_dispatch (candidate))"]
        assert len(cleanup_blocks) == 1
        cleanup_id = cleanup_blocks[0].block_id
        assert any(e.source == raise_id and e.target == cleanup_id and e.edge_type == "with_cleanup" for e in cfg.edges)
        assert any(e.source == cleanup_id and e.target == handler_id and e.edge_type == "except_dispatch" for e in cfg.edges)

    def test_outer_try_except_around_async_with_routes_raise_through_cleanup(self):
        code = """
async def process_async(cm):
    try:
        async with cm:
            raise ValueError()
    except ValueError:
        handle()
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["process_async@2"]

        except_handlers = [b for b in cfg.nodes.values() if b.block_type == "except_handler"]
        assert len(except_handlers) == 1
        handler_id = except_handlers[0].block_id

        raise_blocks = [b for b in cfg.nodes.values() if b.terminator_type == "raise"]
        assert len(raise_blocks) == 1
        raise_id = raise_blocks[0].block_id

        assert not any(e.source == raise_id and e.target == handler_id for e in cfg.edges)

        cleanup_blocks = [b for b in cfg.nodes.values() if b.label == "AsyncWith Cleanup (except_dispatch (candidate))"]
        assert len(cleanup_blocks) == 1
        cleanup_id = cleanup_blocks[0].block_id
        assert any(e.source == raise_id and e.target == cleanup_id and e.edge_type == "with_cleanup" for e in cfg.edges)
        assert any(e.source == cleanup_id and e.target == handler_id and e.edge_type == "except_dispatch" for e in cfg.edges)


    def test_try_with_except_finally_preserves_cleanup_then_handler_then_finally_order(self):
        code = """
def process(cm):
    try:
        with cm:
            raise ValueError()
    except ValueError:
        recover()
    finally:
        cleanup()
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["process@2"]

        handler_id = [b for b in cfg.nodes.values() if b.block_type == "except_handler"][0].block_id
        with_cleanup_id = [
            b for b in cfg.nodes.values() if b.label == "With Cleanup (except_dispatch (candidate))"
        ][0].block_id
        normal_finally_id = [b for b in cfg.nodes.values() if b.label == "Finally"][0].block_id

        # With Cleanup routes directly to except handler, NOT to Finally first
        assert any(
            e.source == with_cleanup_id and e.target == handler_id and e.edge_type == "except_dispatch"
            for e in cfg.edges
        )
        assert not any(
            e.source == with_cleanup_id and e.target == normal_finally_id
            for e in cfg.edges
        )
        # Exception handler falls through to Finally
        assert any(
            e.source == handler_id and e.target == normal_finally_id and e.edge_type == "fallthrough"
            for e in cfg.edges
        )

    def test_async_try_with_except_finally_preserves_cleanup_then_handler_then_finally_order(self):
        code = """
async def process_async(cm):
    try:
        async with cm:
            raise ValueError()
    except ValueError:
        recover()
    finally:
        cleanup()
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["process_async@2"]

        handler_id = [b for b in cfg.nodes.values() if b.block_type == "except_handler"][0].block_id
        with_cleanup_id = [
            b for b in cfg.nodes.values() if b.label == "AsyncWith Cleanup (except_dispatch (candidate))"
        ][0].block_id
        normal_finally_id = [b for b in cfg.nodes.values() if b.label == "Finally"][0].block_id

        assert any(
            e.source == with_cleanup_id and e.target == handler_id and e.edge_type == "except_dispatch"
            for e in cfg.edges
        )
        assert not any(
            e.source == with_cleanup_id and e.target == normal_finally_id
            for e in cfg.edges
        )
        assert any(
            e.source == handler_id and e.target == normal_finally_id and e.edge_type == "fallthrough"
            for e in cfg.edges
        )

    def test_nested_with_catching_exception_inside_outer_with(self):
        code = """
def nested_caught(outer_cm, inner_cm):
    with outer_cm:
        try:
            with inner_cm:
                raise ValueError()
        except ValueError:
            recover()
    return 1
"""
        tree = ast.parse(code)
        cfgs = CFGBuilder.build_all(tree)
        cfg = cfgs["nested_caught@2"]

        handler_id = [b for b in cfg.nodes.values() if b.block_type == "except_handler"][0].block_id
        inner_cleanup_id = [
            b for b in cfg.nodes.values() if b.label == "With Cleanup (except_dispatch (candidate))"
        ][0].block_id
        outer_normal_cleanup_id = [
            b for b in cfg.nodes.values() if b.label == "With Cleanup"
        ][-1].block_id

        # Inner with cleanup routes to except handler, which falls through to Try Join -> outer With Cleanup
        assert any(
            e.source == inner_cleanup_id and e.target == handler_id and e.edge_type == "except_dispatch"
            for e in cfg.edges
        )
        assert outer_normal_cleanup_id in self._reachable_from(cfg, handler_id)
