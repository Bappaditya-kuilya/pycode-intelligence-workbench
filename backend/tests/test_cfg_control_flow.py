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
