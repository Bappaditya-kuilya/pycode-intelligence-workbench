import ast
from functools import partial
from typing import Callable, Iterator, List, Dict, Any, Tuple, Set, Optional

from app.analyzers.function_index import (
    IMMEDIATE_KEY_CALLBACK_FUNCTIONS,
    IMMEDIATE_KEY_CALLBACK_METHODS,
    annotations_evaluated_eagerly,
    iter_execution_nodes,
)

Walker = Callable[..., Iterator[ast.AST]]


def _merge_type_environments(envs: List[Dict[str, str]]) -> Dict[str, str]:
    """Merge inferred local types, making disagreements conservative."""
    if not envs:
        return {}

    keys = set().union(*(env.keys() for env in envs))
    merged: Dict[str, str] = {}
    for key in keys:
        types = [env.get(key, "unknown") for env in envs]
        merged[key] = types[0] if all(t == types[0] for t in types) else "unknown"
    return merged


def _constant_iter_size(node: ast.AST, shadowed_names: Set[str]) -> Optional[int]:
    """Return a proven literal iteration count, or None when unknown."""
    if isinstance(node, ast.List):
        if any(isinstance(element, ast.Starred) for element in node.elts):
            return None
        return len(node.elts)
    if isinstance(node, ast.Tuple):
        if any(isinstance(element, ast.Starred) for element in node.elts):
            return None
        return len(node.elts)
    if isinstance(node, ast.Set):
        if any(isinstance(element, ast.Starred) for element in node.elts):
            return None
        # Repeated literal values can make the runtime set size smaller than
        # len(node.elts), so only an empty set literal is provably exact here.
        if not node.elts:
            return 0
        return None
    if isinstance(node, ast.Dict):
        # None keys represent dictionary unpacking (**mapping).  Those entries
        # may contribute zero or many runtime keys, so the count is unknown.
        if any(key is None for key in node.keys):
            return None
        return len(node.keys)
    if isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)):
        return len(node.value)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "range":
        if node.func.id in shadowed_names:
            return None
        args = [_constant_int_value(arg) for arg in node.args]
        if len(node.keywords) != 0 or any(arg is None for arg in args):
            return None
        if len(args) == 1:
            return max(0, len(range(args[0])))
        if len(args) == 2:
            return max(0, len(range(args[0], args[1])))
        if len(args) == 3:
            step = args[2]
            if step == 0:
                return None
            return max(0, len(range(args[0], args[1], step)))
    return None


def _constant_bool_value(node: Optional[ast.AST]) -> Optional[bool]:
    """Return a proven boolean condition value, or None when unknown."""
    if node is None:
        return None
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool):
            return node.value
        if node.value is None:
            return False
        if isinstance(node.value, (int, float, str, bytes)):
            return bool(node.value)
    return None


class OperationReport:
    def __init__(self):
        self.operations: List[Dict[str, Any]] = []
        self.max_operation_cost: str = "O(1)"
        self.has_sorting: bool = False
        self.has_linear_search_in_loop: bool = False
        self.has_quadratic_insert: bool = False
        self.has_repeated_sort_in_loop: bool = False
        self.has_string_concat_in_loop: bool = False
        self.has_list_copy: bool = False
        self.has_slice_in_loop: bool = False
        self.has_copy_in_loop: bool = False
        self.detected_allocations: List[Dict[str, Any]] = []
        self.space_complexity_from_allocations: str = "O(1)"
        self.space_reasoning: List[str] = []
        self.optimization_hints: List[str] = []
        # Lambdas created in this scope whose body has cost-relevant work but
        # is not invoked in a recognised way; their cost is not charged here.
        self.deferred_callbacks: List[Dict[str, Any]] = []
        # key= lambdas of sorted/min/max/.sort: their body runs once per
        # element, which the operation scan alone does not multiply.
        self.repeated_callbacks: List[Dict[str, Any]] = []


class LocalTypeInference:
    """Conservative, scope-aware local type inference for operation diagnostics."""

    @staticmethod
    def infer_expr_type(node: Optional[ast.AST], env: Dict[str, str]) -> str:
        if node is None:
            return "unknown"
        if isinstance(node, ast.Constant):
            # Check bool before int because bool subclasses int in Python
            if isinstance(node.value, bool):
                return "bool"
            if isinstance(node.value, int):
                return "int"
            if isinstance(node.value, float):
                return "float"
            if isinstance(node.value, str):
                return "str"
            return "unknown"
        if isinstance(node, ast.JoinedStr):
            return "str"
        if isinstance(node, (ast.List, ast.ListComp)):
            return "list"
        if isinstance(node, (ast.Dict, ast.DictComp)):
            return "dict"
        if isinstance(node, (ast.Set, ast.SetComp)):
            return "set"
        if isinstance(node, ast.Tuple):
            return "tuple"
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                fname = node.func.id
                if fname in ("str", "repr", "chr", "format"):
                    return "str"
                if fname in ("int", "len", "ord"):
                    return "int"
                if fname in ("float",):
                    return "float"
                if fname in ("bool",):
                    return "bool"
                if fname in ("list",):
                    return "list"
                if fname in ("dict",):
                    return "dict"
                if fname in ("set",):
                    return "set"
            return "unknown"
        if isinstance(node, ast.Name):
            return env.get(node.id, "unknown")
        if isinstance(node, ast.BinOp):
            left_t = LocalTypeInference.infer_expr_type(node.left, env)
            right_t = LocalTypeInference.infer_expr_type(node.right, env)
            if isinstance(node.op, ast.Add):
                if left_t == "str" or right_t == "str":
                    return "str"
                if left_t == "int" and right_t == "int":
                    return "int"
                if left_t in ("int", "float") and right_t in ("int", "float"):
                    return "float"
            return "unknown"
        if isinstance(node, ast.UnaryOp):
            sub_t = LocalTypeInference.infer_expr_type(node.operand, env)
            if isinstance(node.op, (ast.UAdd, ast.USub)):
                return sub_t if sub_t in ("int", "float") else "unknown"
            if isinstance(node.op, ast.Not):
                return "bool"
        return "unknown"

    @staticmethod
    def infer_annotation_type(ann: Optional[ast.AST]) -> str:
        if ann is None:
            return "unknown"
        if isinstance(ann, ast.Name):
            if ann.id in ("str", "int", "float", "bool", "list", "dict", "set", "tuple"):
                return ann.id
        elif isinstance(ann, ast.Subscript):
            if isinstance(ann.value, ast.Name):
                if ann.value.id in ("List", "list"):
                    return "list"
                if ann.value.id in ("Dict", "dict"):
                    return "dict"
                if ann.value.id in ("Set", "set"):
                    return "set"
                if ann.value.id in ("Tuple", "tuple"):
                    return "tuple"
        return "unknown"


def _scope_body(node: ast.AST) -> Tuple[List[ast.AST], str]:
    """The statements that run when ``node``'s scope executes, and the scope kind."""
    if isinstance(node, ast.Module):
        return list(node.body), "module"
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return list(node.body), "function"
    if isinstance(node, ast.Lambda):
        return [node.body], "function"
    return [node], "function"


def _is_collection_literal_or_comp(node: ast.AST) -> bool:
    """Return True when ``node`` is a collection literal or a comprehension.

    Literals are List/Tuple/Set/Dict displays; comprehensions are
    ListComp/SetComp/DictComp. A Name, Attribute or Call is not a collection
    even when it happens to evaluate to one at runtime.
    """
    return isinstance(
        node,
        (ast.List, ast.Tuple, ast.Set, ast.Dict, ast.ListComp, ast.SetComp, ast.DictComp),
    )


def _is_constant_int(node: ast.AST) -> bool:
    """Return True when ``node`` is an integer literal (not a bool).

    Any integer literal is a compile-time constant, so a collection scaled
    by one allocates a fixed number of elements, independent of the input.
    """
    return isinstance(node, ast.Constant) and isinstance(node.value, int) and not isinstance(node.value, bool)


def _may_yield_items(node: ast.AST) -> bool:
    """Return False only when iterating ``node`` provably yields nothing.

    Literals are inspected, including starred unpacking inside them
    (``[*[]]`` and ``[*(), *""]`` are empty). Any other iterable, such as
    a name or a call, may yield items.
    """
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return any(
            _may_yield_items(elt.value) if isinstance(elt, ast.Starred) else True
            for elt in node.elts
        )
    if isinstance(node, ast.Dict):
        # A None key is ``**mapping`` unpacking; iterating a dict yields its keys.
        return any(key is not None or _may_yield_items(value) for key, value in zip(node.keys, node.values))
    if isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)):
        return len(node.value) > 0
    return True


def _is_nonempty_list_literal(node: ast.AST) -> bool:
    """Return True when ``node`` is a list literal that is not provably empty.

    ``[0]`` and ``[*items]`` count; ``[]`` and ``[*[]]`` do not.
    """
    return isinstance(node, ast.List) and _may_yield_items(node)


def _is_nonempty_collection_operand(node: ast.AST) -> bool:
    """Return True when ``node`` is a non-empty collection usable as a
    multiplication operand.

    A literal is non-empty when it holds at least one element; a string or
    bytes literal is non-empty when its value is not empty. A comprehension
    is a collection whose size is only known at runtime, so it counts as a
    collection operand here. An empty literal (``[]``) does not count:
    ``[[]] * n`` only aliases one shared inner list, so it is O(n).
    """
    if isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)):
        return len(node.value) > 0
    if not _is_collection_literal_or_comp(node):
        return False
    if isinstance(node, ast.Dict):
        return len(node.keys) > 0
    if isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp)):
        return True
    return len(node.elts) > 0


def _is_constant_sized_iter(node: ast.AST) -> bool:
    """Return True when iterating ``node`` runs a provably constant number
    of times.

    ``range`` with only integer-literal arguments, a collection literal
    (fixed element count) and a string/bytes literal (fixed length) are
    constant-sized. Anything else (a Name, a Call, an Attribute, a
    Subscript, ...) may depend on the input, so it is not provably constant.
    """
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "range":
        return all(_is_constant_int(arg) for arg in node.args)
    if isinstance(node, (ast.List, ast.Tuple, ast.Set, ast.Dict)):
        return True
    if isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)):
        return True
    return False


def _constant_int_value(node: Optional[ast.AST]) -> Optional[int]:
    """Return the integer value when ``node`` is an integer literal.

    A leading unary minus or plus is unwrapped (``-3`` is a UnaryOp in
    the AST, not a Constant). Booleans are not integers here, matching
    :func:`_is_constant_int`.
    """
    if node is None:
        return None
    if isinstance(node, ast.Constant) and isinstance(node.value, int) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        value = _constant_int_value(node.operand)
        if value is None:
            return None
        return -value if isinstance(node.op, ast.USub) else value
    return None


def _is_constant_bounded_slice(slice_node: ast.Slice) -> bool:
    """Return True when a slice copies at most a constant number of elements.

    The size of ``seq[lower:upper:step]`` is bounded by a constant
    independent of the sequence length when a constant bound pins the
    slice's extent: ``row[:10]`` and ``row[2:5]`` end at a fixed index,
    ``row[-3:]`` and ``row[-10:-3]`` start (and end) at fixed offsets
    from the end. In contrast ``row[:n]``, ``row[:]``, ``row[::2]`` and
    ``row[:-3]`` all grow with the row. A non-constant step makes the
    direction unknown, so the slice is not provably bounded. A negative
    step mirrors the rule: the slice runs downward, so a fixed offset
    from the end (``row[:-3:-1]``) or a fixed starting index
    (``row[10::-1]``) bounds it instead.
    """
    lower = _constant_int_value(slice_node.lower)
    upper = _constant_int_value(slice_node.upper)
    step = _constant_int_value(slice_node.step)
    if slice_node.step is not None and step is None:
        # A variable step may reverse the slice, so the direction — and
        # therefore the size — cannot be bounded from the bounds alone.
        return False
    if step is not None and step < 0:
        # Downward slice: bounded when it stops at a fixed offset from
        # the end, or starts at a fixed index.
        return (upper is not None and upper < 0) or (lower is not None and lower >= 0)
    # Upward slice (or no step): bounded when it ends at a fixed index,
    # or starts at a fixed offset from the end.
    return (upper is not None and upper >= 0) or (lower is not None and lower < 0)


def _has_dynamic_inner_allocation(elt: ast.AST) -> bool:
    """Return True when evaluating ``elt`` once per outer iteration allocates
    non-constant, input-sized space.

    This is the per-iteration matrix test for a comprehension element: it
    is True only when each outer iteration allocates a collection whose
    size grows with the input. Whether that makes the whole comprehension
    a matrix also depends on the outer iteration bound, which the caller
    (:meth:`OperationAnalyzer._inspect_allocations`) checks separately: a
    fixed number of iterations caps the total at O(n), so the whole
    comprehension allocates O(n²) only when the element is dynamic and
    the outer comprehension itself iterates an input-sized number of
    times. Scalar values, constant-sized collections and calls with an
    unknown return type are not dynamic here (a call is conservatively
    O(n) for the outer comprehension, never a matrix). A slice is
    dynamic only when its size can grow with the input; a constant-bounded
    slice such as ``row[:10]`` is not. No ``ast.walk`` is used and the
    check never descends into Call arguments, Attribute or Name nodes.
    """
    # Walrus: the allocated value is the wrapped expression.
    if isinstance(elt, ast.NamedExpr):
        return _has_dynamic_inner_allocation(elt.value)
    # Conditional: dynamic when either branch is dynamic.
    if isinstance(elt, ast.IfExp):
        return _has_dynamic_inner_allocation(elt.body) or _has_dynamic_inner_allocation(elt.orelse)
    # A nested comprehension is dynamic unless every generator iterates a
    # provably constant-sized collection (e.g. range(<int_const>)).
    if isinstance(elt, (ast.ListComp, ast.SetComp, ast.DictComp)):
        if not all(_is_constant_sized_iter(gen.iter) for gen in elt.generators):
            return True
        if isinstance(elt, ast.DictComp):
            return _has_dynamic_inner_allocation(elt.key) or _has_dynamic_inner_allocation(elt.value)
        return _has_dynamic_inner_allocation(elt.elt)
    # A collection literal is dynamic only when one of its elements is.
    if isinstance(elt, (ast.List, ast.Tuple, ast.Set)):
        return any(_has_dynamic_inner_allocation(element) for element in elt.elts)
    if isinstance(elt, ast.Dict):
        return any(
            _has_dynamic_inner_allocation(key) for key in elt.keys if key is not None
        ) or any(_has_dynamic_inner_allocation(value) for value in elt.values)
    # Scalar multiplication is a matrix only when a non-empty collection (or
    # string) is scaled by a non-constant factor: [0] * n is O(n²) per
    # iteration, [0] * 3 is a fixed size, and value * 2 is a scalar.
    if isinstance(elt, ast.BinOp) and isinstance(elt.op, ast.Mult):
        for collection, other in ((elt.left, elt.right), (elt.right, elt.left)):
            if _is_nonempty_collection_operand(collection) and not _is_constant_int(other):
                return True
        return False
    # A slice copies the sliced value, so it is dynamic when the slice
    # itself is input-dependent or when the value being sliced allocates
    # dynamically (e.g. row[:n][2:4] still copies the whole row first).
    # A constant-bounded slice (row[:10], row[2:5], row[-3:]) copies at
    # most a fixed number of elements per iteration.
    if isinstance(elt, ast.Subscript) and isinstance(elt.slice, ast.Slice):
        return not _is_constant_bounded_slice(elt.slice) or _has_dynamic_inner_allocation(elt.value)
    # Calls, names, attributes, constants, scalar BinOps and generator
    # expressions allocate at most O(1) per iteration (a generator is a lazy
    # frame), so they are not a matrix.
    return False


def _collect_shadowed_names(scope_node: Optional[ast.AST], statements: List[ast.stmt]) -> Set[str]:
    """Names that may shadow the built-in range in this lexical scope."""
    shadowed: Set[str] = set()

    if isinstance(scope_node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
        args = scope_node.args
        for arg in list(args.posonlyargs) + list(args.args) + list(args.kwonlyargs):
            shadowed.add(arg.arg)
        if args.vararg:
            shadowed.add(args.vararg.arg)
        if args.kwarg:
            shadowed.add(args.kwarg.arg)

    def collect_target(target: ast.AST):
        for node in ast.walk(target):
            if isinstance(node, ast.Name):
                shadowed.add(node.id)

    def visit(sequence: List[ast.stmt]):
        for statement in sequence:
            if isinstance(statement, ast.Assign):
                for target in statement.targets:
                    collect_target(target)
            elif isinstance(statement, ast.AnnAssign):
                collect_target(statement.target)
            elif isinstance(statement, ast.AugAssign):
                collect_target(statement.target)
            elif isinstance(statement, ast.NamedExpr):
                collect_target(statement.target)
            elif isinstance(statement, ast.For):
                collect_target(statement.target)
                visit(statement.body)
                visit(statement.orelse)
            elif isinstance(statement, ast.AsyncFor):
                collect_target(statement.target)
                visit(statement.body)
                visit(statement.orelse)
            elif isinstance(statement, ast.With):
                for item in statement.items:
                    if item.optional_vars:
                        collect_target(item.optional_vars)
                visit(statement.body)
            elif isinstance(statement, ast.AsyncWith):
                for item in statement.items:
                    if item.optional_vars:
                        collect_target(item.optional_vars)
                visit(statement.body)
            elif isinstance(statement, ast.If):
                visit(statement.body)
                visit(statement.orelse)
            elif isinstance(statement, ast.While):
                visit(statement.body)
                visit(statement.orelse)
            elif isinstance(statement, ast.Try):
                visit(statement.body)
                for handler in statement.handlers:
                    if handler.name:
                        shadowed.add(handler.name)
                    visit(handler.body)
                visit(statement.orelse)
                visit(statement.finalbody)
            elif isinstance(statement, ast.Import):
                for alias in statement.names:
                    shadowed.add(alias.asname or alias.name.split('.')[0])
            elif isinstance(statement, ast.ImportFrom):
                for alias in statement.names:
                    shadowed.add(alias.asname or alias.name)
            elif isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                shadowed.add(statement.name)

    visit(statements)
    return shadowed


class OperationAnalyzer:
    """Analyzes built-in operations, container allocations, performance pitfalls, and Python cost model."""

    def __init__(self):
        self._module_shadow_cache: Dict[int, Set[str]] = {}
        self._scope_shadow_cache: Dict[int, Set[str]] = {}

    def analyze(self, tree: ast.AST, eager_annotations: Optional[bool] = None, module_tree: Optional[ast.Module] = None) -> OperationReport:
        """Report for one lexical execution scope.

        ``tree`` is a module (its top-level code) or a function (its own
        body). Execution follows ``iter_execution_nodes``: nested function
        bodies are deferred (charged to callers through the call graph),
        definition-time expressions, eagerly evaluated annotations and class
        bodies run here, and lambda bodies run here only when invoked in a
        recognised way. ``eager_annotations`` defaults to the semantics of
        ``tree`` when it is a module, otherwise to eager evaluation; callers
        analysing a function pass the value for its module.
        """
        if eager_annotations is None:
            eager_annotations = annotations_evaluated_eagerly(tree)
        report = OperationReport()
        body, kind = _scope_body(tree)
        walk = partial(iter_execution_nodes, scope=kind, eager_annotations=eager_annotations)
        self._inspect_allocations(body, report, walk)
        self._inspect_calls_and_operations(body, report, walk, tree, module_tree)
        self._record_deferred_callbacks(body, report, kind, eager_annotations)
        return report

    def _callback_work(self, lam: ast.Lambda, eager_annotations: bool) -> Tuple[List[str], List[str]]:
        """Cost-relevant work in a lambda body: (operations, called names)."""
        inner = self.analyze(lam, eager_annotations=eager_annotations)
        operations = sorted({op["name"] for op in inner.operations})
        operations += [a["type"] for a in inner.detected_allocations]
        if any(isinstance(n, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp))
               for n in iter_execution_nodes([lam.body])):
            operations.append("comprehension")
        operations += [f"deferred lambda ({c['line']})" for c in inner.deferred_callbacks]
        calls = []
        for n in iter_execution_nodes([lam.body]):
            if isinstance(n, ast.Call):
                if isinstance(n.func, ast.Name):
                    calls.append(n.func.id)
                elif isinstance(n.func, ast.Attribute):
                    calls.append(n.func.attr)
                else:
                    calls.append("<dynamic>")
        return list(dict.fromkeys(operations)), list(dict.fromkeys(calls))

    def _record_deferred_callbacks(self, body, report: OperationReport, kind: str, eager_annotations: bool):
        """Reports deferred lambdas and repeatedly invoked key= callbacks."""
        deferred: List[ast.Lambda] = []
        repeated: List[Tuple[ast.Lambda, str]] = []
        for node in iter_execution_nodes(body, scope=kind, eager_annotations=eager_annotations,
                                         deferred_lambdas=deferred):
            if isinstance(node, ast.Call):
                func = node.func
                invoked_by = None
                if isinstance(func, ast.Name) and func.id in IMMEDIATE_KEY_CALLBACK_FUNCTIONS:
                    invoked_by = func.id
                elif isinstance(func, ast.Attribute) and func.attr in IMMEDIATE_KEY_CALLBACK_METHODS:
                    invoked_by = func.attr
                if invoked_by:
                    repeated.extend((kw.value, invoked_by) for kw in node.keywords
                                    if kw.arg == "key" and isinstance(kw.value, ast.Lambda))
        for lam in deferred:
            operations, calls = self._callback_work(lam, eager_annotations)
            if operations or calls:
                report.deferred_callbacks.append({
                    "line": getattr(lam, "lineno", 0),
                    "operations": operations,
                    "calls": calls,
                })
        for lam, invoked_by in repeated:
            operations, calls = self._callback_work(lam, eager_annotations)
            if operations or calls:
                report.repeated_callbacks.append({
                    "line": getattr(lam, "lineno", 0),
                    "invoked_by": invoked_by,
                    "operations": operations,
                    "calls": calls,
                })

    def analyze_all_scopes(self, tree: ast.AST) -> OperationReport:
        """File-wide diagnostics: every scope analysed separately, then merged.

        Used for whole-file optimization suggestions. Each scope (the module
        and every function or method, at any nesting depth) is reported once,
        in module-then-``ast.walk`` order.
        """
        scopes: List[ast.AST] = [tree] if isinstance(tree, ast.Module) else []
        scopes.extend(n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)))
        merged = OperationReport()
        rank = {"O(1)": 0, "O(n)": 1, "O(n²)": 2}
        eager = annotations_evaluated_eagerly(tree) if isinstance(tree, ast.Module) else None
        module_tree = tree if isinstance(tree, ast.Module) else None
        for scope in scopes:
            part = self.analyze(scope, eager_annotations=eager, module_tree=module_tree)
            merged.operations.extend(part.operations)
            merged.deferred_callbacks.extend(part.deferred_callbacks)
            merged.repeated_callbacks.extend(part.repeated_callbacks)
            merged.detected_allocations.extend(part.detected_allocations)
            merged.space_reasoning.extend(part.space_reasoning)
            merged.optimization_hints.extend(part.optimization_hints)
            for flag in ("has_sorting", "has_linear_search_in_loop", "has_quadratic_insert",
                         "has_repeated_sort_in_loop", "has_string_concat_in_loop", "has_list_copy",
                         "has_slice_in_loop", "has_copy_in_loop"):
                if getattr(part, flag):
                    setattr(merged, flag, True)
            if rank.get(part.space_complexity_from_allocations, 0) > rank.get(merged.space_complexity_from_allocations, 0):
                merged.space_complexity_from_allocations = part.space_complexity_from_allocations
        return merged

    def _inspect_allocations(self, body: List[ast.AST], report: OperationReport, walk: Walker = iter_execution_nodes):
        """Detects data structure creations like [0]*n, [[0]*n for _ in range(n)] and set/dict comprehensions."""
        for node in walk(body):
            if isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp)):
                # For a dict comprehension the value decides the per-entry
                # size; for list/set comprehensions it is the element.
                elt = node.value if isinstance(node, ast.DictComp) else node.elt
                is_matrix = _has_dynamic_inner_allocation(elt)
                # The element test alone is not enough: a comprehension
                # that runs a fixed number of times allocates at most a
                # constant multiple of the per-iteration size, so
                # [[0] * n for _ in range(10)] is O(n) space, while
                # [[0] * n for _ in range(n)] stays O(n²). Every
                # generator must iterate a provably constant-sized
                # collection for the cap to apply; a single
                # input-dependent generator keeps the matrix.
                if is_matrix and all(_is_constant_sized_iter(gen.iter) for gen in node.generators):
                    is_matrix = False

                if is_matrix:
                    report.detected_allocations.append({
                        "type": "2D Matrix / Grid",
                        "complexity": "O(n²)",
                        "line": getattr(node, "lineno", 0),
                        "snippet": "Nested list comprehension / matrix allocation"
                    })
                    report.space_complexity_from_allocations = "O(n²)"
                    report.space_reasoning.append(
                        "Allocates a 2D matrix / nested list proportional to n × n, requiring O(n²) auxiliary space."
                    )
                else:
                    if report.space_complexity_from_allocations != "O(n²)":
                        if isinstance(node, ast.SetComp):
                            comp_kind = "Set"
                        elif isinstance(node, ast.DictComp):
                            comp_kind = "Dict"
                        else:
                            comp_kind = "List"
                        report.detected_allocations.append({
                            "type": f"1D {comp_kind} Comprehension",
                            "complexity": "O(n)",
                            "line": getattr(node, "lineno", 0),
                            "snippet": f"{comp_kind} comprehension allocation"
                        })
                        report.space_complexity_from_allocations = "O(n)"
                        report.space_reasoning.append(
                            f"{comp_kind} comprehension creates a new collection sized proportionally to input, requiring O(n) auxiliary space."
                        )

            elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mult):
                is_list_mult = False
                var_operand = "n"

                # Only a non-empty literal grows with the multiplier: [] * n is
                # always [], while [[]] * n holds n references to one shared list.
                if _is_nonempty_list_literal(node.left) and isinstance(node.right, (ast.Name, ast.Call)):
                    is_list_mult = True
                    var_operand = ast.unparse(node.right) if hasattr(ast, "unparse") else "n"
                elif _is_nonempty_list_literal(node.right) and isinstance(node.left, (ast.Name, ast.Call)):
                    is_list_mult = True
                    var_operand = ast.unparse(node.left) if hasattr(ast, "unparse") else "n"

                if is_list_mult and report.space_complexity_from_allocations != "O(n²)":
                    report.detected_allocations.append({
                        "type": "Linear Array Allocation",
                        "complexity": "O(n)",
                        "line": getattr(node, "lineno", 0),
                        "snippet": f"[...] * {var_operand}"
                    })
                    report.space_complexity_from_allocations = "O(n)"
                    report.space_reasoning.append(
                        f"List multiplication '[...] * {var_operand}' allocates an array proportional to {var_operand}, requiring O(n) auxiliary space."
                    )

    def _inspect_calls_and_operations(self, body: List[ast.AST], report: OperationReport, walk: Walker = iter_execution_nodes, scope_node: Optional[ast.AST] = None, module_tree: Optional[ast.Module] = None):
        # 1. Identify all nodes located inside loops of this scope
        loop_nodes: Set[int] = set()
        for node in walk(body):
            if isinstance(node, (ast.For, ast.AsyncFor, ast.While)):
                for stmt in node.body:
                    for descendant in walk([stmt]):
                        loop_nodes.add(id(descendant))
                if isinstance(node, ast.While):
                    for descendant in walk([node.test]):
                        loop_nodes.add(id(descendant))

        # 2. Local type inference over this scope's own statements only
        self._analyze_scope_operations(body, loop_nodes, report, walk, scope_node, module_tree)

    def _analyze_scope_operations(
        self,
        statements: List[ast.stmt],
        loop_nodes: Set[int],
        report: OperationReport,
        walk: Walker = iter_execution_nodes,
        tree: Optional[ast.AST] = None,
        module_tree: Optional[ast.Module] = None
    ):
        env: Dict[str, str] = {}
        scope_key = id(tree) if tree is not None else id(statements)
        if scope_key in self._scope_shadow_cache:
            shadowed_names = set(self._scope_shadow_cache[scope_key])
        else:
            shadowed_names = _collect_shadowed_names(tree, statements)
            self._scope_shadow_cache[scope_key] = set(shadowed_names)

        if module_tree is not None:
            module_key = id(module_tree)
            if module_key not in self._module_shadow_cache:
                self._module_shadow_cache[module_key] = _collect_shadowed_names(module_tree, module_tree.body)
            shadowed_names.update(self._module_shadow_cache[module_key])

        def inspect_node_operations(node: ast.AST, env_map: Dict[str, str]):
            # Nested def/class bodies are deferred: only their definition-time
            # expressions (decorators, defaults, bases) run in this scope.
            for child in walk([node]):
                in_loop = id(child) in loop_nodes
                lineno = getattr(child, "lineno", 0)

                # Slicing detection: lst[1:], s[:k]
                if isinstance(child, ast.Subscript) and isinstance(child.slice, ast.Slice):
                    report.operations.append({
                        "name": "slice",
                        "cost": "O(k)",
                        "line": lineno,
                        "in_loop": in_loop
                    })
                    if in_loop:
                        report.has_slice_in_loop = True

                # List copying & sorting & inserts
                elif isinstance(child, ast.Call):
                    func_name = ""
                    if isinstance(child.func, ast.Name):
                        func_name = child.func.id
                    elif isinstance(child.func, ast.Attribute):
                        func_name = child.func.attr

                    if func_name in ("list", "copy"):
                        report.has_list_copy = True
                        if in_loop:
                            report.has_copy_in_loop = True
                        report.operations.append({
                            "name": "list_copy",
                            "cost": "O(n)",
                            "line": lineno,
                            "in_loop": in_loop
                        })

                    elif func_name in ("sorted", "sort"):
                        report.has_sorting = True
                        report.operations.append({
                            "name": func_name,
                            "cost": "O(n log n)",
                            "line": lineno,
                            "in_loop": in_loop
                        })
                        if in_loop:
                            report.has_repeated_sort_in_loop = True
                            report.optimization_hints.append(
                                f"Repeated sorting '{func_name}' detected inside a loop on line {lineno}. "
                                "Sorting repeatedly inside an iteration can degrade performance to O(n² log n); "
                                "consider sorting once before the loop."
                            )

                    elif func_name == "insert" and isinstance(child.func, ast.Attribute):
                        if child.args and isinstance(child.args[0], ast.Constant) and child.args[0].value == 0:
                            report.has_quadratic_insert = True
                            if in_loop:
                                report.optimization_hints.append(
                                    f"List insert at index 0 ('insert(0, ...)') detected inside a loop on line {lineno}. "
                                    "Inserting at the beginning shifts all elements (O(n) per call); "
                                    "consider using 'collections.deque' for O(1) appends to the left."
                                )

                    elif func_name == "copy" and isinstance(child.func, ast.Attribute):
                        report.has_list_copy = True
                        if in_loop:
                            report.has_copy_in_loop = True

                    elif func_name in ("min", "max", "sum"):
                        report.operations.append({
                            "name": func_name,
                            "cost": "O(n)",
                            "line": lineno,
                            "in_loop": in_loop
                        })

                # Membership test: 'x in lst'
                elif isinstance(child, ast.Compare):
                    for idx, op in enumerate(child.ops):
                        if isinstance(op, (ast.In, ast.NotIn)):
                            comparator = child.comparators[idx] if idx < len(child.comparators) else None
                            comp_type = LocalTypeInference.infer_expr_type(comparator, env_map)
                            is_list_or_unknown = comp_type not in ("set", "dict")
                            if isinstance(comparator, ast.Name):
                                cname = comparator.id.lower()
                                if "set" in cname or "dict" in cname or "map" in cname:
                                    is_list_or_unknown = False

                            report.operations.append({
                                "name": "membership",
                                "cost": "O(1)" if not is_list_or_unknown else "O(n)",
                                "line": lineno,
                                "in_loop": in_loop
                            })
                            if in_loop and is_list_or_unknown:
                                report.has_linear_search_in_loop = True
                                report.optimization_hints.append(
                                    f"Membership check ('in' operator) detected inside a loop on line {lineno}. "
                                    "If the container is a list, each check takes O(n), creating an O(n²) bottleneck. "
                                    "Consider converting the container to a 'set' or 'dict' for average O(1) lookups."
                                )

        def process_statement(stmt: ast.stmt, current_env: Dict[str, str]):
            """Process one statement and return (fallthrough outcomes, exit envs).

            Exit environments are used for control-flow-sensitive loop merges.
            The normal outcome is represented as a mutation of ``current_env``.
            """
            # Track variable types from assignments
            if isinstance(stmt, ast.AnnAssign):
                ann_type = LocalTypeInference.infer_annotation_type(stmt.annotation)
                val_type = LocalTypeInference.infer_expr_type(stmt.value, current_env)
                chosen = ann_type if ann_type != "unknown" else val_type
                if isinstance(stmt.target, ast.Name):
                    current_env[stmt.target.id] = chosen
                inspect_node_operations(stmt, current_env)
                return {"normal"}, {}

            if isinstance(stmt, ast.Assign):
                val_type = LocalTypeInference.infer_expr_type(stmt.value, current_env)
                for t in stmt.targets:
                    if isinstance(t, ast.Name):
                        current_env[t.id] = val_type
                inspect_node_operations(stmt, current_env)
                return {"normal"}, {}

            if isinstance(stmt, ast.AugAssign):
                in_loop = id(stmt) in loop_nodes
                lineno = getattr(stmt, "lineno", 0)

                if in_loop and isinstance(stmt.op, ast.Add):
                    target_name = stmt.target.id if isinstance(stmt.target, ast.Name) else None
                    target_type = current_env.get(target_name, "unknown") if target_name else "unknown"
                    val_type = LocalTypeInference.infer_expr_type(stmt.value, current_env)

                    # Only flag string concatenation if variable or value is confirmed str
                    if target_type == "str" or val_type == "str":
                        report.has_string_concat_in_loop = True
                        report.optimization_hints.append(
                            f"Potential repeated string concatenation ('+=') inside a loop on line {lineno}. "
                            "In Python, repeatedly appending to an immutable string can lead to repeated memory reallocation "
                            "and copying (O(n²)); consider accumulating parts in a list and using ''.join(...) for linear O(n) performance."
                        )
                inspect_node_operations(stmt, current_env)
                return {"normal"}, {}

            if isinstance(stmt, ast.If):
                inspect_node_operations(stmt.test, current_env)

                then_env = current_env.copy()
                then_outcomes, then_exits = process_statements(stmt.body, then_env)

                else_env = current_env.copy()
                else_outcomes, else_exits = process_statements(stmt.orelse, else_env)

                outcomes = set()
                exits: Dict[str, Dict[str, str]] = {}

                if "normal" in then_outcomes:
                    outcomes.add("normal")
                if "normal" in else_outcomes:
                    outcomes.add("normal")

                normal_envs = []
                if "normal" in then_outcomes:
                    normal_envs.append(then_env)
                if "normal" in else_outcomes:
                    normal_envs.append(else_env)
                if normal_envs:
                    merged_normal = _merge_type_environments(normal_envs)
                    current_env.clear()
                    current_env.update(merged_normal)

                for kind in ("break", "continue", "return"):
                    kind_envs = []
                    if kind in then_exits:
                        kind_envs.append(then_exits[kind])
                    if kind in else_exits:
                        kind_envs.append(else_exits[kind])
                    if kind_envs:
                        exits[kind] = _merge_type_environments(kind_envs)
                        outcomes.add(kind)
                return outcomes, exits

            if isinstance(stmt, (ast.Break, ast.Continue, ast.Return)):
                inspect_node_operations(stmt, current_env)
                if isinstance(stmt, ast.Break):
                    return set(), {"break": current_env.copy()}
                if isinstance(stmt, ast.Continue):
                    return set(), {"continue": current_env.copy()}
                return set(), {"return": current_env.copy()}

            if isinstance(stmt, (ast.For, ast.AsyncFor, ast.While)):
                pre_env = current_env.copy()

                if isinstance(stmt, (ast.For, ast.AsyncFor)):
                    inspect_node_operations(stmt.iter, current_env)
                    iter_count = _constant_iter_size(stmt.iter, shadowed_names)
                    body_entry = pre_env.copy()
                    # Assigning the loop target overwrites the previous local type.
                    if isinstance(stmt.target, ast.Name):
                        body_entry[stmt.target.id] = "unknown"
                    elif isinstance(stmt.target, (ast.Tuple, ast.List)):
                        for target in ast.walk(stmt.target):
                            if isinstance(target, ast.Name):
                                body_entry[target.id] = "unknown"
                else:
                    inspect_node_operations(stmt.test, current_env)
                    iter_count = None
                    body_entry = pre_env.copy()
                    while_constant = _constant_bool_value(stmt.test)

                body_env = body_entry.copy()
                body_outcomes, body_exits = process_statements(stmt.body, body_env)

                break_envs = []
                if "break" in body_exits:
                    break_envs.append(body_exits["break"])

                continue_envs = []
                if "continue" in body_exits:
                    continue_envs.append(body_exits["continue"])

                normal_loop_envs = []
                if "normal" in body_outcomes:
                    normal_loop_envs.append(body_env)
                normal_loop_envs.extend(continue_envs)

                post_loop_envs = []
                if isinstance(stmt, (ast.For, ast.AsyncFor)):
                    if iter_count != 0:
                        # Unknown iteration counts retain the pre-loop path; literals
                        # with a proven positive count do not.
                        if iter_count is None:
                            post_loop_envs.append(pre_env)
                        post_loop_envs.extend(normal_loop_envs)
                        post_loop_envs.extend(break_envs)
                    else:
                        post_loop_envs.append(pre_env)

                    no_break_envs = []
                    if iter_count == 0:
                        no_break_envs.append(pre_env)
                    elif iter_count is not None:
                        no_break_envs.extend(normal_loop_envs)
                    else:
                        no_break_envs.append(pre_env)
                        no_break_envs.extend(normal_loop_envs)

                    else_env = _merge_type_environments(no_break_envs) if no_break_envs else pre_env.copy()
                    else_outcomes, else_exits = process_statements(stmt.orelse, else_env)
                    if "normal" in else_outcomes:
                        post_loop_envs.append(else_env)

                else:
                    if while_constant is False:
                        post_loop_envs.append(pre_env)
                        else_env = pre_env.copy()
                        else_outcomes, else_exits = process_statements(stmt.orelse, else_env)
                        if "normal" in else_outcomes:
                            post_loop_envs.append(else_env)
                    elif while_constant is True:
                        post_loop_envs.extend(normal_loop_envs)
                        post_loop_envs.extend(break_envs)
                        else_env = pre_env.copy()
                        else_outcomes, else_exits = {"normal"}, {}
                        # A literal-True while never reaches orelse unless it breaks;
                        # that path is represented by break_envs above.
                        if break_envs:
                            else_outcomes = set()
                    else:
                        post_loop_envs.append(pre_env)
                        post_loop_envs.extend(normal_loop_envs)
                        post_loop_envs.extend(break_envs)
                        no_break_envs = [pre_env]
                        no_break_envs.extend(normal_loop_envs)
                        else_env = _merge_type_environments(no_break_envs)
                        else_outcomes, else_exits = process_statements(stmt.orelse, else_env)
                        if "normal" in else_outcomes:
                            post_loop_envs.append(else_env)

                if post_loop_envs:
                    merged_post = _merge_type_environments(post_loop_envs)
                else:
                    merged_post = pre_env
                current_env.clear()
                current_env.update(merged_post)

                exits = {}
                if isinstance(stmt, (ast.For, ast.AsyncFor)):
                    if "return" in body_exits:
                        exits["return"] = body_exits["return"]
                    if stmt.orelse and "return" in else_exits:
                        exits["return"] = else_exits["return"]
                else:
                    if "return" in body_exits:
                        exits["return"] = body_exits["return"]
                    if 'else_outcomes' in locals() and stmt.orelse and "return" in else_exits:
                        exits["return"] = else_exits["return"]

                return {"normal"}, exits

            inspect_node_operations(stmt, current_env)
            return {"normal"}, {}

        def process_statements(statements: List[ast.stmt], current_env: Dict[str, str]):
            """Process a statement list and collect normal/control-flow exit states."""
            outcomes = {"normal"}
            exits: Dict[str, Dict[str, str]] = {}

            for sub in statements:
                if "normal" not in outcomes:
                    break
                sub_outcomes, sub_exits = process_statement(sub, current_env)

                outcomes = set(sub_outcomes)
                for kind, env in sub_exits.items():
                    if kind in exits:
                        exits[kind] = _merge_type_environments([exits[kind], env])
                    else:
                        exits[kind] = env.copy()
                    outcomes.add(kind)

            if "normal" not in outcomes:
                # There is no fallthrough path after a terminating statement.
                return outcomes, exits
            return {"normal"}, exits

        for stmt in statements:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                # Deferred scopes: only definition-time expressions run here.
                inspect_node_operations(stmt, env)
                continue
            process_statement(stmt, env)
