import pytest
from app.analyzers.ast_parser import SafeASTParser
from app.analyzers.complexity_analyzer import ComplexityAnalyzer


@pytest.fixture
def analyzer():
    return ComplexityAnalyzer()


@pytest.fixture
def parser():
    return SafeASTParser()


# ========================================================
# KNOWN REGRESSION FAILURE CASES
# ========================================================

def test_power_set_regression(analyzer, parser):
    """Case 1: Power Set must be recognized as exponential, with n*2^n materialization/output."""
    code = """
def generate_power_set(arr, index=0, current=None, result=None):
    if result is None:
        result = []
    if current is None:
        current = []

    if index == len(arr):
        result.append(list(current))
        return result

    current.append(arr[index])
    generate_power_set(arr, index + 1, current, result)

    current.pop()
    generate_power_set(arr, index + 1, current, result)

    return result
"""
    tree, err = parser.parse_code(code)
    assert err is None
    res = analyzer.analyze(tree)
    # Both 2^n and n * 2^n reflect the exponential recurrence
    assert "2^n" in res.time_complexity
    assert res.recurrence.present is True
    assert res.recurrence.branching_factor == 2
    assert res.confidence == "HIGH"
    # Space breakdown separates auxiliary stack from stored output
    assert res.space_breakdown.recursion_stack in ("O(n)", "O(arr)")
    assert "2^n" in res.space_breakdown.output


def test_knapsack_regression(analyzer, parser):
    """Case 2: Naive Knapsack worst-case recursive computation is exponential in item dimension."""
    code = """
def knapsack(capacity, weights, values, n):
    if n == 0 or capacity == 0:
        return 0

    if weights[n - 1] <= capacity:
        include_item = values[n - 1] + knapsack(
            capacity - weights[n - 1],
            weights,
            values,
            n - 1
        )

        exclude_item = knapsack(
            capacity,
            weights,
            values,
            n - 1
        )

        return max(include_item, exclude_item)

    else:
        return knapsack(
            capacity,
            weights,
            values,
            n - 1
        )
"""
    tree, err = parser.parse_code(code)
    assert err is None
    res = analyzer.analyze(tree)
    assert res.time_complexity == "O(2^n)"
    assert res.recurrence.present is True
    assert res.recurrence.branching_factor == 2
    assert res.confidence == "HIGH"


def test_3way_combinations_regression(analyzer, parser):
    """Case 3: 3-Way combinations generator branches into 3 subproblems per invocation -> O(3^n)."""
    code = """
def generate_combinations(n, current_string=""):
    if len(current_string) == n:
        print(current_string)
        return

    generate_combinations(n, current_string + "A")
    generate_combinations(n, current_string + "B")
    generate_combinations(n, current_string + "C")
"""
    tree, err = parser.parse_code(code)
    assert err is None
    res = analyzer.analyze(tree)
    assert res.time_complexity == "O(3^n)"
    assert res.recurrence.present is True
    assert res.recurrence.branching_factor == 3
    assert res.confidence == "HIGH"


# ========================================================
# RECURSIVE PATTERNS & MASTER THEOREM
# ========================================================

def test_single_recursion_step_3(analyzer, parser):
    """T(n) = T(n-3) + O(1) -> O(n)"""
    code = """
def countdown_by_3(n):
    if n <= 0:
        return 0
    return 1 + countdown_by_3(n - 3)
"""
    tree, err = parser.parse_code(code)
    assert err is None
    res = analyzer.analyze(tree)
    assert res.time_complexity == "O(n)"
    assert res.recurrence.branching_factor == 1


def test_half_size_logarithmic(analyzer, parser):
    """T(n) = T(n/2) + O(1) -> O(log n)"""
    code = """
def recursive_halve(n):
    if n <= 1:
        return 1
    return 1 + recursive_halve(n // 2)
"""
    tree, err = parser.parse_code(code)
    assert err is None
    res = analyzer.analyze(tree)
    assert res.time_complexity == "O(log n)"
    assert res.space_breakdown.recursion_stack == "O(log n)"


def test_binary_divide_conquer_linear(analyzer, parser):
    """T(n) = 2T(n/2) + O(1) -> O(n)"""
    code = """
def divide_and_conquer_count(arr):
    if len(arr) <= 1:
        return 1
    mid = len(arr) // 2
    return divide_and_conquer_count(arr[:mid]) + divide_and_conquer_count(arr[mid:])
"""
    tree, err = parser.parse_code(code)
    assert err is None
    res = analyzer.analyze(tree)
    assert res.time_complexity == "O(n)"


def test_merge_sort_recurrence(analyzer, parser):
    """T(n) = 2T(n/2) + O(n) -> O(n log n)"""
    code = """
def merge_sort(arr):
    if len(arr) <= 1:
        return arr
    mid = len(arr) // 2
    left = merge_sort(arr[:mid])
    right = merge_sort(arr[mid:])
    
    # Linear merge work
    merged = []
    i = 0
    while i < len(left):
        merged.append(left[i])
        i += 1
    return merged
"""
    tree, err = parser.parse_code(code)
    assert err is None
    res = analyzer.analyze(tree)
    assert res.time_complexity == "O(n log n)"


def test_divide_conquer_4_parts_quadratic(analyzer, parser):
    """T(n) = 4T(n/2) + O(1) -> O(n^2)"""
    code = """
def quad_tree(n):
    if n <= 1:
        return 1
    return quad_tree(n // 2) + quad_tree(n // 2) + quad_tree(n // 2) + quad_tree(n // 2)
"""
    tree, err = parser.parse_code(code)
    assert err is None
    res = analyzer.analyze(tree)
    assert res.time_complexity == "O(n²)"


def test_multi_term_fibonacci(analyzer, parser):
    """T(n) = T(n-1) + T(n-2) + O(1) -> O(2^n)"""
    code = """
def fib(n):
    if n <= 1:
        return n
    return fib(n - 1) + fib(n - 2)
"""
    tree, err = parser.parse_code(code)
    assert err is None
    res = analyzer.analyze(tree)
    assert res.time_complexity == "O(2^n)"


def test_recursion_inside_loop_factorial(analyzer, parser):
    """for i in range(n): f(n-1) -> O(n!)"""
    code = """
def generate_permutations(n):
    if n <= 1:
        return 1
    total = 0
    for i in range(n):
        total += generate_permutations(n - 1)
    return total
"""
    tree, err = parser.parse_code(code)
    assert err is None
    res = analyzer.analyze(tree)
    assert res.time_complexity == "O(n!)"
    assert res.recurrence.is_solved
    assert res.recurrence.expression.startswith("T(n) = n * T(n - 1) +")


@pytest.mark.parametrize(
    "loop, multiplier, complexity",
    [
        ("range(1)", 1, "n"),
        ("range(2)", 2, "2^n"),
        ("range(3)", 3, "3^n"),
        ("range(5, 0, -2)", 3, "3^n"),
        ("range(0)", 0, "1"),
    ],
)
def test_recursion_inside_fixed_range(analyzer, parser, loop, multiplier, complexity):
    tree, err = parser.parse_code(f"""
def repeat(n):
    if n <= 0:
        return 0
    for _ in {loop}:
        repeat(n - 1)
    return 0
""")
    assert err is None
    res = analyzer.analyze(tree)
    assert res.time_complexity == f"O({complexity})"
    assert res.tight_bound == f"Θ({complexity})"
    assert res.recurrence.is_solved
    assert res.recurrence.branching_factor == multiplier
    if multiplier:
        term = "T(n - 1)" if multiplier == 1 else f"{multiplier}T(n - 1)"
        assert res.recurrence.expression == f"T(n) = {term} + Θ(1)"
    else:
        assert res.recurrence.expression == "T(n) = Θ(1)"
        assert res.space_breakdown.recursion_stack == "O(1)"


@pytest.mark.parametrize("loop", ["range(m)", "range(n - m)", "range(0, n, 2)", "items"])
def test_recursion_inside_unresolved_loop_is_partial(analyzer, parser, loop):
    tree, err = parser.parse_code(f"""
def repeat(n, m, items):
    if n <= 0:
        return 0
    for _ in {loop}:
        repeat(n - 1, m, items)
    return 0
""")
    assert err is None
    res = analyzer.analyze(tree)
    assert res.analysis_status == "PARTIAL"
    assert res.time_complexity.startswith("Unknown")
    assert res.tight_bound == "Unknown"
    assert not res.recurrence.is_solved
    assert "n!" not in res.recurrence.expression


def test_recursive_range_counts_multiple_calls_per_iteration(analyzer, parser):
    tree, err = parser.parse_code("""
def repeat(k):
    if k <= 0:
        return 0
    for _ in range(2):
        repeat(k - 1)
        repeat(k - 1)
""")
    assert err is None
    res = analyzer.analyze(tree)
    assert res.recurrence.branching_factor == 4
    assert res.recurrence.expression == "T(k) = 4T(k - 1) + Θ(1)"
    assert res.time_complexity == "O(4^k)"


@pytest.mark.parametrize("body", ["return repeat(n - 1)", "repeat(n // 2)"])
def test_recursive_range_with_unproven_call_paths_is_partial(analyzer, parser, body):
    tree, err = parser.parse_code(f"""
def repeat(n):
    if n <= 0:
        return 0
    for _ in range(3):
        {body}
""")
    assert err is None
    res = analyzer.analyze(tree)
    assert res.analysis_status == "PARTIAL"
    assert not res.recurrence.is_solved


# ========================================================
# LOOP & DEPENDENT BOUND PATTERNS
# ========================================================

def test_dependent_triangular_loop(analyzer, parser):
    """for i in range(n): for j in range(i): -> O(n^2)"""
    code = """
def triangular(n):
    count = 0
    for i in range(n):
        for j in range(i):
            count += 1
    return count
"""
    tree, err = parser.parse_code(code)
    assert err is None
    res = analyzer.analyze(tree)
    assert res.time_complexity == "O(n²)"


def test_dependent_quadratic_loop(analyzer, parser):
    """for i in range(n): for j in range(i * i): -> O(n^3)"""
    code = """
def quadratic_inner(n):
    count = 0
    for i in range(n):
        for j in range(i * i):
            count += 1
    return count
"""
    tree, err = parser.parse_code(code)
    assert err is None
    res = analyzer.analyze(tree)
    assert res.time_complexity == "O(n³)"


def test_quartic_loop_nesting(analyzer, parser):
    """4 nested loops -> O(n^4)"""
    code = """
def four_loops(n):
    count = 0
    for a in range(n):
        for b in range(n):
            for c in range(n):
                for d in range(n):
                    count += 1
    return count
"""
    tree, err = parser.parse_code(code)
    assert err is None
    res = analyzer.analyze(tree)
    assert res.time_complexity == "O(n^4)"


def test_multi_variable_sum_range(analyzer, parser):
    """range(n + m) -> O(n+m)"""
    code = """
def sum_bounds(n, m):
    count = 0
    for i in range(n + m):
        count += 1
    return count
"""
    tree, err = parser.parse_code(code)
    assert err is None
    res = analyzer.analyze(tree)
    assert "n+m" in res.time_complexity


# ========================================================
# MEMOIZATION & DYNAMIC PROGRAMMING
# ========================================================

def test_memoized_fibonacci(analyzer, parser):
    """Fibonacci with explicit memo dictionary -> O(n)"""
    code = """
memo = {}
def fib_memo(n):
    if n in memo:
        return memo[n]
    if n <= 1:
        return n
    memo[n] = fib_memo(n - 1) + fib_memo(n - 2)
    return memo[n]
"""
    tree, err = parser.parse_code(code)
    assert err is None
    res = analyzer.analyze(tree)
    assert res.time_complexity == "O(n)"
    assert res.recurrence.is_solved is True


# ========================================================
# PROPERTY & METAMORPHIC TESTS
# ========================================================

def test_keyword_only_halving_and_decrement(analyzer, parser):
    """Keyword-only recursive arguments must be mapped to their parameters."""
    halve_code = """
def halve(*, n):
    if n <= 1:
        return 1
    return halve(n=n // 2)
"""
    decrement_code = """
def decrement(*, n):
    if n <= 0:
        return 0
    return decrement(n=n - 1)
"""

    for code, expected_time, expected_stack in (
        (halve_code, "O(log n)", "O(log n)"),
        (decrement_code, "O(n)", "O(n)"),
    ):
        tree, err = parser.parse_code(code)
        assert err is None
        res = analyzer.analyze(tree)
        assert res.time_complexity == expected_time
        assert res.space_breakdown.recursion_stack == expected_stack


def test_literal_dictionary_unpacking_keyword_only(analyzer, parser):
    """Literal ** dictionaries map statically known keys to keyword-only parameters."""
    halve_code = """
def halve(*, n):
    if n <= 1:
        return 1
    return halve(**{"n": n // 2})
"""
    decrement_code = """
def decrement(*, n):
    if n <= 0:
        return 0
    return decrement(**{"n": n - 1})
"""

    halve_tree, err = parser.parse_code(halve_code)
    assert err is None
    halve_result = analyzer.analyze(halve_tree)
    assert halve_result.time_complexity == "O(log n)"
    assert halve_result.space_breakdown.recursion_stack == "O(log n)"

    decrement_tree, err = parser.parse_code(decrement_code)
    assert err is None
    decrement_result = analyzer.analyze(decrement_tree)
    assert decrement_result.time_complexity == "O(n)"
    assert decrement_result.space_breakdown.recursion_stack == "O(n)"


def test_literal_dictionary_unpacking_positional_or_keyword(analyzer, parser):
    """Literal ** dictionaries map named keys to positional-or-keyword parameters."""
    code = """
def halve(n, step=1):
    if n <= 1:
        return 1
    return halve(**{"n": n // 2, "step": 1})
"""
    tree, err = parser.parse_code(code)
    assert err is None
    result = analyzer.analyze(tree)
    assert result.time_complexity == "O(log n)"
    assert result.space_breakdown.recursion_stack == "O(log n)"


def test_literal_dictionary_unpacking_with_kwargs(analyzer, parser):
    """Literal ** dictionaries map named keys and preserve **kwargs fallback."""
    code = """
def halve(*, n, **kwargs):
    if n <= 1:
        return 1
    return halve(**{"n": n // 2, "unused": 1})
"""
    tree, err = parser.parse_code(code)
    assert err is None
    result = analyzer.analyze(tree)
    assert result.time_complexity == "O(log n)"
    assert result.space_breakdown.recursion_stack == "O(log n)"


def test_dynamic_dictionary_unpacking_is_conservative(analyzer, parser):
    """Unresolvable ** expressions do not infer a transformation from unknown keys."""
    code = """
def halve(*, n, **kwargs):
    payload = {"n": n // 2}
    if n <= 1:
        return 1
    return halve(**payload)
"""
    tree, err = parser.parse_code(code)
    assert err is None
    result = analyzer.analyze(tree)
    assert result.time_complexity == "O(n)"
    assert result.space_breakdown.recursion_stack == "O(n)"


def test_duplicate_dictionary_key_uses_last_value(analyzer, parser):
    """Duplicate ** dictionary keys use Python's last-write-wins semantics."""
    code = """
def halve(*, n):
    if n <= 1:
        return 1
    return halve(**{"n": n // 2, "n": n})
"""
    tree, err = parser.parse_code(code)
    assert err is None
    result = analyzer.analyze(tree)
    assert result.time_complexity == "O(n)"
    assert result.space_breakdown.recursion_stack == "O(n)"


def test_unknown_unpacking_after_known_key_is_conservative(analyzer, parser):
    """An unresolved expansion after a known n key may overwrite n."""
    code = """
def halve(*, n):
    payload = {"n": n}
    if n <= 1:
        return 1
    return halve(**{"n": n // 2, **payload})
"""
    tree, err = parser.parse_code(code)
    assert err is None
    result = analyzer.analyze(tree)
    assert result.time_complexity == "O(n)"
    assert result.space_breakdown.recursion_stack == "O(n)"


def test_unknown_unpacking_before_known_key_remains_resolvable(analyzer, parser):
    """A later known key wins after an earlier unresolved expansion."""
    code = """
def halve(*, n):
    payload = {"m": 1}
    if n <= 1:
        return 1
    return halve(**{**payload, "n": n // 2})
"""
    tree, err = parser.parse_code(code)
    assert err is None
    result = analyzer.analyze(tree)
    assert result.time_complexity == "O(log n)"
    assert result.space_breakdown.recursion_stack == "O(log n)"


def test_positional_only_variadic_and_kwargs_arguments(analyzer, parser):
    """All Python parameter kinds participate in recursive argument mapping."""
    posonly_code = """
def poshalve(n, /):
    if n <= 1:
        return 1
    return poshalve(n // 2)
"""
    varargs_code = """
def argshalve(*args):
    if args[0] <= 1:
        return 1
    return argshalve(*(args[0] // 2,))
"""
    kwargs_code = """
def kwargshalve(**kwargs):
    if kwargs["n"] <= 1:
        return 1
    return kwargshalve(n=kwargs["n"] // 2)
"""

    for code in (posonly_code, varargs_code, kwargs_code):
        tree, err = parser.parse_code(code)
        assert err is None
        res = analyzer.analyze(tree)
        assert res.time_complexity == "O(log n)"
        assert res.space_breakdown.recursion_stack == "O(log n)"


def test_mixed_keyword_and_default_argument_mapping(analyzer, parser):
    """Defaults and mixed positional/keyword calls keep parameter dimensions separate."""
    code = """
def mixed(n, m=1, *, limit=1):
    if n <= limit:
        return 1
    return mixed(n=n // 2, m=m - 1)
"""
    tree, err = parser.parse_code(code)
    assert err is None
    res = analyzer.analyze(tree)
    assert res.time_complexity == "O(log n)"


def test_metamorphic_variable_renaming(analyzer, parser):
    """Renaming variables must not change derived complexity."""
    code1 = """
def f(n):
    for i in range(n):
        for j in range(n):
            x = i + j
"""
    code2 = """
def f(total_size):
    for outer_idx in range(total_size):
        for inner_idx in range(total_size):
            accumulator = outer_idx + inner_idx
"""
    res1 = analyzer.analyze(parser.parse_code(code1)[0])
    res2 = analyzer.analyze(parser.parse_code(code2)[0])
    assert res1.time_complexity == res2.time_complexity == "O(n²)"


def test_metamorphic_whitespace_and_comments(analyzer, parser):
    """Adding comments and whitespace must not change derived complexity."""
    code1 = """def f(n):\n    return n * 2"""
    code2 = """
# This is a comment
def f(n):

    # Another comment inside
    return n * 2

"""
    res1 = analyzer.analyze(parser.parse_code(code1)[0])
    res2 = analyzer.analyze(parser.parse_code(code2)[0])
    assert res1.time_complexity == res2.time_complexity == "O(1)"


def test_metamorphic_second_recursive_call_exponential(analyzer, parser):
    """Adding a second recursive call must transform O(n) linear recursion into O(2^n)."""
    single_call = """
def f(n):
    if n <= 1:
        return 1
    return f(n - 1)
"""
    two_calls = """
def f(n):
    if n <= 1:
        return 1
    return f(n - 1) + f(n - 1)
"""
    res1 = analyzer.analyze(parser.parse_code(single_call)[0])
    res2 = analyzer.analyze(parser.parse_code(two_calls)[0])
    assert res1.time_complexity == "O(n)"
    assert res2.time_complexity == "O(2^n)"


def test_metamorphic_n_minus_1_to_n_div_2(analyzer, parser):
    """Changing parameter transformation from n-1 to n//2 transforms O(n) into O(log n)."""
    linear_call = """
def f(n):
    if n <= 1:
        return 1
    return 1 + f(n - 1)
"""
    halving_call = """
def f(n):
    if n <= 1:
        return 1
    return 1 + f(n // 2)
"""
    res1 = analyzer.analyze(parser.parse_code(linear_call)[0])
    res2 = analyzer.analyze(parser.parse_code(halving_call)[0])
    assert res1.time_complexity == "O(n)"
    assert res2.time_complexity == "O(log n)"


def test_memoization_decorator_provenance_verified(analyzer, parser):
    """Only functools.cache / functools.lru_cache with proven origin enable memoized
    recurrence solving; local or unimported cache-named decorators must not (issue #117).
    """
    local_cache_code = """
def cache(function):
    return function

@cache
def fib(n):
    if n <= 1:
        return n
    return fib(n - 1) + fib(n - 2)
"""
    custom_cache_code = """
def cache_control(ttl=60):
    return lambda fn: fn

@cache_control(ttl=60)
def fib(n):
    if n <= 1:
        return n
    return fib(n - 1) + fib(n - 2)
"""
    stdlib_cache_code = """
from functools import cache

@cache
def fib(n):
    if n <= 1:
        return n
    return fib(n - 1) + fib(n - 2)
"""
    stdlib_lru_code = """
import functools

@functools.lru_cache(maxsize=None)
def fib(n):
    if n <= 1:
        return n
    return fib(n - 1) + fib(n - 2)
"""
    from app.analyzers.recursion_analyzer import RecursionAnalyzer

    rec = RecursionAnalyzer()
    assert analyzer.analyze(parser.parse_code(local_cache_code)[0]).time_complexity == "O(2^n)"
    local_rel = rec.analyze(parser.parse_code(local_cache_code)[0])[0]
    custom_rel = rec.analyze(parser.parse_code(custom_cache_code)[0])[0]
    stdlib_rel = rec.analyze(parser.parse_code(stdlib_cache_code)[0])[0]
    lru_rel = rec.analyze(parser.parse_code(stdlib_lru_code)[0])[0]

    assert local_rel.has_memoization is False
    assert custom_rel.has_memoization is False
    assert stdlib_rel.has_memoization is True
    assert lru_rel.has_memoization is True
    assert analyzer.analyze(parser.parse_code(stdlib_cache_code)[0]).time_complexity == "O(n)"
    assert analyzer.analyze(parser.parse_code(stdlib_lru_code)[0]).time_complexity == "O(n)"

    # Aliased imports of functools.cache and functools.lru_cache
    aliased_cache_code = """
from functools import cache as memo

@memo
def fib(n):
    if n <= 1:
        return n
    return fib(n - 1) + fib(n - 2)
"""
    aliased_lru_code = """
from functools import lru_cache as lru_memo

@lru_memo(maxsize=None)
def fib(n):
    if n <= 1:
        return n
    return fib(n - 1) + fib(n - 2)
"""
    assert rec.analyze(parser.parse_code(aliased_cache_code)[0])[0].has_memoization is True
    assert rec.analyze(parser.parse_code(aliased_lru_code)[0])[0].has_memoization is True
    assert analyzer.analyze(parser.parse_code(aliased_cache_code)[0]).time_complexity == "O(n)"
    assert analyzer.analyze(parser.parse_code(aliased_lru_code)[0]).time_complexity == "O(n)"

    # Rebound imported decorator name must not activate memoization
    rebound_cache_code = """
from functools import cache
cache = lambda fn: fn

@cache
def fib(n):
    if n <= 1:
        return n
    return fib(n - 1) + fib(n - 2)
"""
    assert rec.analyze(parser.parse_code(rebound_cache_code)[0])[0].has_memoization is False

    # Unresolved external cache-like decorator must mark analysis PARTIAL
    external_cache_code = """
from custom_cache import cache_control

@cache_control
def fib(n):
    if n <= 1:
        return n
    return fib(n - 1) + fib(n - 2)
"""
    assert rec.analyze(parser.parse_code(external_cache_code)[0])[0].has_memoization is False
    ext_res = analyzer.analyze(parser.parse_code(external_cache_code)[0])
    fib_analysis = next(f for f in ext_res.function_analyses if f["name"] == "fib")
    assert fib_analysis["analysis_status"] == "PARTIAL"
    assert fib_analysis["analysis_complete"] is False

def test_multiple_positional_values_are_preserved_in_varargs(analyzer, parser):
    """Multiple positional arguments must not overwrite each other in *args."""
    import ast

    tree, err = parser.parse_code("""
def f(*args):
    return f(10, 20, 30)
""")
    assert err is None

    func = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef))
    call = next(n for n in ast.walk(func) if isinstance(n, ast.Call))
    mapped = list(analyzer.recursion_analyzer._iter_mapped_call_arguments(func, call))

    assert [name for name, _ in mapped] == ["args", "args", "args"]
    assert [ast.unparse(arg) for _, arg in mapped] == ["10", "20", "30"]


def test_multiple_keyword_values_are_preserved_in_kwargs(analyzer, parser):
    """Distinct keyword entries must not overwrite each other in **kwargs."""
    import ast

    tree, err = parser.parse_code("""
def f(**kwargs):
    return f(**{"first": 10, "second": 20, "third": 30})
""")
    assert err is None

    func = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef))
    call = next(n for n in ast.walk(func) if isinstance(n, ast.Call))
    mapped = list(analyzer.recursion_analyzer._iter_mapped_call_arguments(func, call))

    assert [name for name, _ in mapped] == ["kwargs", "kwargs", "kwargs"]
    assert [ast.unparse(arg) for _, arg in mapped] == ["10", "20", "30"]


def test_dynamic_starred_arguments_make_later_positional_mapping_ambiguous(
    analyzer, parser
):
    """An unresolved *args expansion must not shift later arguments incorrectly."""
    import ast

    tree, err = parser.parse_code("""
def f(first, second, *rest):
    return f(first, *items, second // 2)
""")
    assert err is None

    func = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef))
    call = next(n for n in ast.walk(func) if isinstance(n, ast.Call))
    mapped = list(analyzer.recursion_analyzer._iter_mapped_call_arguments(func, call))

    assert [name for name, _ in mapped] == ["first"]


