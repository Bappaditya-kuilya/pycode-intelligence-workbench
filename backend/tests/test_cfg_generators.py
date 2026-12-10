import ast

from app.analyzers.cfg_builder import CFGBuilder


def build_generator(source):
    tree = ast.parse(source)
    cfgs = CFGBuilder.build_all(tree)
    function_name = next(
        node.name for node in tree.body if isinstance(node, ast.FunctionDef)
    )
    return tree, cfgs[f"{function_name}@2"]


def edge_types(cfg):
    return [edge.edge_type for edge in cfg.edges]


def test_single_yield_has_suspend_and_resume_edges():
    _, cfg = build_generator("""
def gen():
    yield 1
""")

    assert cfg.cyclomatic_status == "COMPLETE"
    assert edge_types(cfg).count("yield_suspend") == 1
    assert edge_types(cfg).count("yield_resume") == 1
    suspension_blocks = [
        node for node in cfg.nodes.values()
        if node.block_type == "yield_suspension"
    ]
    assert len(suspension_blocks) == 1
    assert all(not node.is_unreachable for node in suspension_blocks)
    assert cfg.decision_points == {}


def test_multiple_yields_have_separate_suspension_points():
    _, cfg = build_generator("""
def gen():
    yield 1
    yield 2
    yield 3
""")

    assert cfg.cyclomatic_status == "COMPLETE"
    assert edge_types(cfg).count("yield_suspend") == 3
    assert edge_types(cfg).count("yield_resume") == 3


def test_yield_in_branch_preserves_branch_decision():
    _, cfg = build_generator("""
def gen(flag):
    if flag:
        yield 1
    else:
        yield 2
""")

    assert cfg.cyclomatic_status == "COMPLETE"
    assert cfg.decision_points == {"if": 1}
    assert edge_types(cfg).count("yield_suspend") == 2
    assert edge_types(cfg).count("yield_resume") == 2
    assert "branch_true" in edge_types(cfg)
    assert "branch_false" in edge_types(cfg)


def test_yield_in_loop_preserves_loop_edges():
    _, cfg = build_generator("""
def gen(items):
    for item in items:
        yield item
""")

    assert cfg.cyclomatic_status == "COMPLETE"
    assert edge_types(cfg).count("yield_suspend") == 1
    assert edge_types(cfg).count("yield_resume") == 1
    assert "loop_back" in edge_types(cfg)
    assert "loop_exit" in edge_types(cfg)


def test_yield_from_has_conservative_delegation_model():
    _, cfg = build_generator("""
def gen(items):
    yield from items
""")

    assert cfg.cyclomatic_status == "PARTIAL"
    assert edge_types(cfg).count("yield_suspend") == 1
    assert edge_types(cfg).count("yield_resume") == 1
    assert any("yield from delegation" in item for item in cfg.limitations)


def test_yield_expression_inside_return_resumes_before_return():
    _, cfg = build_generator("""
def gen():
    return (yield 1)
""")

    assert cfg.cyclomatic_status == "COMPLETE"
    assert "yield_suspend" in edge_types(cfg)
    assert "yield_resume" in edge_types(cfg)
    assert "return" in edge_types(cfg)


def test_generator_return_after_yield_preserves_return_exit():
    _, cfg = build_generator("""
def gen():
    yield 1
    return 42
""")

    assert cfg.cyclomatic_status == "COMPLETE"
    assert "yield_resume" in edge_types(cfg)
    assert "return" in edge_types(cfg)


def test_generator_raise_after_yield_preserves_raise_exit():
    _, cfg = build_generator("""
def gen():
    yield 1
    raise RuntimeError("stop")
""")

    assert cfg.cyclomatic_status == "COMPLETE"
    assert "yield_resume" in edge_types(cfg)
    assert "raise" in edge_types(cfg)


def test_yield_analysis_does_not_mutate_source_ast():
    tree = ast.parse("""
def gen():
    value = (yield 1)
    yield value
""")
    before = ast.dump(tree, include_attributes=True)

    CFGBuilder.build_all(tree)

    after = ast.dump(tree, include_attributes=True)
    assert after == before


def test_generator_source_is_never_executed():
    tree = ast.parse("""
def gen():
    raise AssertionError("source must not execute")
    yield 1
""")

    cfgs = CFGBuilder.build_all(tree)

    assert cfgs["gen@2"].cyclomatic_status == "COMPLETE"

def test_conditional_expression_yields_mark_cfg_partial():
    _, cfg = build_generator("""
def gen(flag):
    value = (yield "left") if flag else (yield "right")
""")

    assert cfg.cyclomatic_status == "PARTIAL"
    assert edge_types(cfg).count("yield_suspend") == 2
    assert edge_types(cfg).count("yield_resume") == 2
    assert "branch_true" in edge_types(cfg)
    assert "branch_false" in edge_types(cfg)
    assert any(
        "conditional-expression branches" in item
        for item in cfg.limitations
    )


def test_conditional_expression_with_one_yield_marks_cfg_partial():
    _, cfg = build_generator("""
def gen(flag):
    value = (yield "left") if flag else "right"
""")

    assert cfg.cyclomatic_status == "PARTIAL"
    assert any(
        "conditional-expression branches" in item
        for item in cfg.limitations
    )

def test_short_circuit_boolean_yields_mark_cfg_partial():
    _, cfg = build_generator("""
def gen():
    result = (yield "first") and (yield "second")
""")

    assert cfg.cyclomatic_status == "PARTIAL"
    assert "yield_suspend" not in edge_types(cfg)
    assert "yield_resume" not in edge_types(cfg)
    assert any(
        "short-circuit Boolean expressions" in item
        for item in cfg.limitations
    )


def test_short_circuit_boolean_yields_in_if_condition_mark_cfg_partial():
    _, cfg = build_generator("""
def gen():
    if (yield "first") and (yield "second"):
        process()
""")

    assert cfg.cyclomatic_status == "PARTIAL"
    assert "yield_suspend" not in edge_types(cfg)
    assert "yield_resume" not in edge_types(cfg)
    assert any(
        "short-circuit Boolean expressions" in item
        for item in cfg.limitations
    )


def test_yield_in_while_condition_marks_cfg_partial():
    _, cfg = build_generator("""
def gen():
    while (yield "continue?"):
        process()
""")

    assert cfg.cyclomatic_status == "PARTIAL"
    assert "yield_suspend" not in edge_types(cfg)
    assert "yield_resume" not in edge_types(cfg)
    assert any(
        "while conditions" in item
        and "repeated loop-test path" in item
        for item in cfg.limitations
    )
