import ast
from typing import Dict, Any, List, Optional, Set, Tuple

from app.analyzers.complexity_classes import ComplexityClass
from app.analyzers.function_index import FunctionInfo, FunctionIndex, BUILTIN_OPERATIONS, iter_execution_nodes, iter_scope_nodes
from app.analyzers.call_graph import CallGraph, CallSite, RecursionComponent
from app.analyzers.loop_analyzer import LoopAnalyzer, LoopInfo
from app.analyzers.recursion_analyzer import RecursionAnalyzer
from app.analyzers.recurrence_solver import RecurrenceRelation, RecurrenceSolver
from app.analyzers.operation_analyzer import LocalTypeInference, OperationAnalyzer, OperationReport
from app.analyzers.operation_analyzer import (
    MATERIALIZING_COLLECTION_CONSTRUCTORS,
    OperationAnalyzer,
    OperationReport,
    _scope_body,
    is_constant_sized_materializing_call,
)
from app.schemas.analysis import SpaceBreakdown, RecurrenceInfo


BUILTIN_COST_MODEL: Dict[str, ComplexityClass] = {
    "len": ComplexityClass.constant(),
    "range": ComplexityClass.constant(),
    "print": ComplexityClass.constant(),
    "abs": ComplexityClass.constant(),
    "round": ComplexityClass.constant(),
    "int": ComplexityClass.constant(),
    "float": ComplexityClass.constant(),
    "bool": ComplexityClass.constant(),
    "enumerate": ComplexityClass.constant(),
    "zip": ComplexityClass.constant(),
    "reversed": ComplexityClass.constant(),
    "next": ComplexityClass.constant(),
    "iter": ComplexityClass.constant(),
    "anext": ComplexityClass.constant(),
    "aiter": ComplexityClass.constant(),
    "hash": ComplexityClass.constant(),
    "ord": ComplexityClass.constant(),
    "chr": ComplexityClass.constant(),
    "id": ComplexityClass.constant(),
    "repr": ComplexityClass.constant(),
    "min": ComplexityClass.linear(),
    "max": ComplexityClass.linear(),
    "sum": ComplexityClass.linear(),
    "all": ComplexityClass.linear(),
    "any": ComplexityClass.linear(),
    "sorted": ComplexityClass.linearithmic(),
    "list": ComplexityClass.linear(),
    "dict": ComplexityClass.linear(),
    "set": ComplexityClass.linear(),
    "tuple": ComplexityClass.linear(),
}

BUILTIN_METHOD_COST_MODEL: Dict[str, ComplexityClass] = {
    "append": ComplexityClass.constant(),
    "pop": ComplexityClass.constant(),
    "extend": ComplexityClass.linear(),
    "insert": ComplexityClass.linear(),
    "remove": ComplexityClass.linear(),
    "count": ComplexityClass.linear(),
    "index": ComplexityClass.linear(),
    "clear": ComplexityClass.linear(),
    "copy": ComplexityClass.linear(),
    "add": ComplexityClass.constant(),
    "discard": ComplexityClass.constant(),
    "update": ComplexityClass.linear(),
    "get": ComplexityClass.constant(),
    "keys": ComplexityClass.constant(),
    "values": ComplexityClass.constant(),
    "items": ComplexityClass.constant(),
}


# Methods that never add entries: a collection built from a fixed-size
# literal stays fixed-size however often these are called on it.
_NON_GROWING_METHODS = frozenset({
    "clear", "pop", "popitem", "remove", "discard", "get", "copy",
    "index", "count", "keys", "values", "items", "sort", "reverse",
})


def _is_fixed_size_literal(node: Optional[ast.AST]) -> bool:
    """Return True for a list, tuple, set or dict literal with a fixed number of entries."""
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return not any(isinstance(elt, ast.Starred) for elt in node.elts)
    if isinstance(node, ast.Dict):
        return all(key is not None for key in node.keys)
    return False


def _binds_name_without_name_node(node: ast.AST, name: str) -> bool:
    """Return True when ``node`` binds ``name`` through something other than an ``ast.Name``.

    Covers ``match`` captures (``case name``, ``case [*name]``,
    ``case {**name}``, ``case P() as name``), ``except ... as name``,
    imports, nested ``def``/``class`` names and parameters of nested
    functions or lambdas. Bindings through ``ast.Name`` (assignments,
    ``for`` and ``with`` targets, walrus, comprehension targets, ``del``)
    are visible as Name nodes and are checked separately.
    """
    if isinstance(node, (getattr(ast, "MatchAs", ()), getattr(ast, "MatchStar", ()))):
        return node.name == name
    if isinstance(node, getattr(ast, "MatchMapping", ())):
        return node.rest == name
    if isinstance(node, ast.ExceptHandler):
        return node.name == name
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        return any((alias.asname or alias.name.split(".")[0]) == name for alias in node.names)
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return node.name == name
    if isinstance(node, ast.arg):
        return node.arg == name
    return False


# Calls that always build a new built-in container (unless the name is rebound in the source)
_BUILTIN_CONTAINER_CALLS = frozenset({"list", "dict", "set", "sorted"})


def _name_is_rebound(scope: Optional[ast.AST], name: str) -> bool:
    """Return True when ``name`` is bound anywhere in ``scope`` (so a built-in of that name may be shadowed)."""
    if scope is None:
        return False
    for node in ast.walk(scope):
        if isinstance(node, ast.Name) and node.id == name and isinstance(node.ctx, (ast.Store, ast.Del)):
            return True
        if _binds_name_without_name_node(node, name):
            return True
    return False


def _is_builtin_container_expr(node: Optional[ast.AST], scope: Optional[ast.AST]) -> bool:
    """Return True when evaluating ``node`` provably yields a built-in list, dict or set."""
    if isinstance(node, (ast.List, ast.Dict, ast.Set, ast.ListComp, ast.DictComp, ast.SetComp)):
        return True
    if isinstance(node, ast.BinOp):
        # [0] * n and n * [0] are lists; a list display on the left of + makes a list (or raises)
        if isinstance(node.op, ast.Mult):
            return isinstance(node.left, (ast.List, ast.ListComp)) or isinstance(node.right, (ast.List, ast.ListComp))
        if isinstance(node.op, ast.Add):
            return isinstance(node.left, (ast.List, ast.ListComp))
        return False
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        func = node.func.id
        return func in _BUILTIN_CONTAINER_CALLS and not _name_is_rebound(scope, func)
    return False


def _is_builtin_container_local(scope: Optional[ast.AST], name: str) -> bool:
    """Return True when ``name`` is provably a built-in list, dict or set in ``scope``.

    The evidence is either a ``list``/``dict``/``set`` annotation (``List[int]``
    and similar included), or bindings that are all plain assignments of a
    built-in container expression (a display, a comprehension, ``[0] * n``, or
    a call to ``list``/``dict``/``set``/``sorted``), optionally followed by
    augmented assignments, which keep the type. A parameter without such an
    annotation, any other binding form, or a ``global``/``nonlocal``
    declaration leaves the type unproven.
    """
    if scope is None or not name:
        return False
    annotation = _receiver_annotation(scope, name)
    if annotation is not None:
        return LocalTypeInference.infer_annotation_type(annotation) in ("list", "dict", "set")
    if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):
        params = scope.args
        if any(
            arg is not None and arg.arg == name
            for arg in params.posonlyargs + params.args + params.kwonlyargs + [params.vararg, params.kwarg]
        ):
            return False

    accepted: Set[int] = set()
    bound = False
    for node in ast.walk(scope):
        if isinstance(node, (ast.Global, ast.Nonlocal)) and name in node.names:
            return False
        if _binds_name_without_name_node(node, name):
            return False
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            if len(node.targets) != 1 or not _is_builtin_container_expr(node.value, scope):
                return False
            accepted.add(id(node.targets[0]))
            bound = True
        elif isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Name) and node.target.id == name:
            accepted.add(id(node.target))

    if not bound:
        return False
    return all(
        id(node) in accepted
        for node in ast.walk(scope)
        if isinstance(node, ast.Name) and node.id == name and isinstance(node.ctx, (ast.Store, ast.Del))
    )


def _is_fixed_size_local(scope: Optional[ast.AST], name: str) -> bool:
    """Return True when ``name`` is provably a fixed-size collection in ``scope``.

    Every binding of ``name`` must be a plain assignment of a fixed-size
    literal, and every other use must be ``len(name)`` or a non-growing
    method call on it. Any other use (a parameter, an argument, a return
    value, an alias, a subscript store, an augmented assignment, a growing
    method, a global or nonlocal declaration, or a binding that is not a plain
    assignment, such as a ``match`` capture) leaves the size unproven.
    """
    if scope is None or not name:
        return False
    if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):
        params = scope.args
        param_names = {a.arg for a in params.posonlyargs + params.args + params.kwonlyargs}
        param_names.update(a.arg for a in (params.vararg, params.kwarg) if a is not None)
        if name in param_names:
            return False

    accepted: Set[int] = set()
    bound = False
    for node in ast.walk(scope):
        if isinstance(node, (ast.Global, ast.Nonlocal)) and name in node.names:
            return False
        if _binds_name_without_name_node(node, name):
            return False
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            if len(node.targets) != 1 or not _is_fixed_size_literal(node.value):
                return False
            accepted.add(id(node.targets[0]))
            bound = True
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == name:
            if node.value is not None:
                if not _is_fixed_size_literal(node.value):
                    return False
                bound = True
            accepted.add(id(node.target))
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == name
            and node.func.attr in _NON_GROWING_METHODS
        ):
            accepted.add(id(node.func.value))
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "len"
            and len(node.args) == 1
            and isinstance(node.args[0], ast.Name)
            and node.args[0].id == name
        ):
            accepted.add(id(node.args[0]))

    if not bound:
        return False
    return all(
        id(node) in accepted
        for node in ast.walk(scope)
        if isinstance(node, ast.Name) and node.id == name
    )


def _receiver_annotation(scope: Optional[ast.AST], name: str) -> Optional[ast.AST]:
    """The annotation declared for ``name`` in ``scope`` (parameter or annotated assignment), if any."""
    if scope is None or not name:
        return None
    if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):
        params = scope.args
        for arg in params.posonlyargs + params.args + params.kwonlyargs + [params.vararg, params.kwarg]:
            if arg is not None and arg.arg == name and arg.annotation is not None:
                return arg.annotation
        body = list(scope.body)
    elif isinstance(scope, ast.Module):
        body = list(scope.body)
    else:
        return None
    for node in iter_scope_nodes(body):
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == name:
            return node.annotation
    return None


class FunctionCost:
    """Detailed asymptotic cost breakdown for a single function or module scope."""

    def __init__(self, func_id: str, name: str):
        self.func_id = func_id
        self.name = name
        self.func_type: str = "function"
        self.time_complexity: ComplexityClass = ComplexityClass.constant()
        self.tight_bound: str = "Θ(1)"
        self.space_complexity: ComplexityClass = ComplexityClass.constant()
        self.space_breakdown: SpaceBreakdown = SpaceBreakdown()
        self.confidence: str = "HIGH"
        self.confidence_reasons: List[str] = []
        self.complexity_reasoning: str = ""
        self.detected_patterns: List[str] = []
        self.derivation_steps: List[str] = []
        self.loops: List[LoopInfo] = []
        self.recurrence_info: Optional[RecurrenceInfo] = None
        self.is_recursive: bool = False
        self.unresolved_calls: List[CallSite] = []
        self.limitations: List[str] = []
        self.reachable_callees: Set[str] = set()
        self.call_graph_complete: bool = True
        self.cost_model_complete: bool = True
        self.analysis_complete: bool = True
        self.analysis_status: str = "COMPLETE"
        self.known_time_complexity: Optional[str] = None
        self.known_space_complexity: Optional[str] = None
        self.unresolved_costs: List[Dict[str, Any]] = []

    def to_dict(self) -> Dict[str, Any]:
        return {
            "func_id": self.func_id,
            "name": self.name,
            "func_type": self.func_type,
            "time_complexity": self.time_complexity.big_o,
            "tight_bound": self.tight_bound,
            "known_time_complexity": self.known_time_complexity or self.time_complexity.big_o,
            "known_space_complexity": self.known_space_complexity or self.space_complexity.big_o,
            "space_complexity": self.space_complexity.big_o,
            "confidence": self.confidence,
            "is_recursive": self.is_recursive,
            "reasoning": self.complexity_reasoning,
            "patterns": self.detected_patterns,
            "unresolved_costs": self.unresolved_costs,
            "unresolved_calls": [c.to_dict() for c in self.unresolved_calls],
            "limitations": self.limitations,
            "loops_count": len(self.loops),
            "call_graph_complete": self.call_graph_complete,
            "cost_model_complete": self.cost_model_complete,
            "analysis_complete": self.analysis_complete,
            "analysis_status": self.analysis_status,
        }


class CostComposer:
    """Composes interprocedural computational costs across loops, helper calls, and recurrences."""

    def __init__(
        self,
        index: FunctionIndex,
        call_graph: CallGraph,
        loop_analyzer: LoopAnalyzer,
        recursion_analyzer: RecursionAnalyzer,
        operation_analyzer: OperationAnalyzer,
        loop_tree_evaluator: Optional[Any] = None,
    ):
        self.index = index
        self.call_graph = call_graph
        self.loop_analyzer = loop_analyzer
        self.recursion_analyzer = recursion_analyzer
        self.operation_analyzer = operation_analyzer
        self.loop_tree_evaluator = loop_tree_evaluator
        self.computed_costs: Dict[str, FunctionCost] = {}

    def compose_all(self):
        """Computes costs for all functions bottom-up through the call graph SCC DAG."""
        for scc in self.call_graph.sccs:
            if len(scc) == 1:
                func_id = scc[0]
                self._compute_single_function(func_id)
            else:
                self._compute_mutual_recursion_scc(scc)

        # Finally compute <module> level
        self._compute_single_function("<module>")

    def _callback_costly_work(self, callback: Dict[str, Any]) -> List[str]:
        """Operations and calls in a lambda body that may cost more than O(1)."""
        costly_calls = []
        for name in callback.get("calls", []):
            if name in BUILTIN_COST_MODEL and BUILTIN_COST_MODEL[name] == ComplexityClass.constant():
                continue
            candidates = self.index.name_to_funcs.get(name, [])
            if len(candidates) == 1:
                callee_cost = self.computed_costs.get(candidates[0].func_id)
                if (callee_cost is not None and callee_cost.cost_model_complete
                        and callee_cost.time_complexity == ComplexityClass.constant()):
                    continue
            costly_calls.append(name)
        return list(dict.fromkeys(list(callback["operations"]) + costly_calls))

    @staticmethod
    def _add_callback_unresolved_cost(cost: "FunctionCost", line: int, context: str, reason: str):
        cost.unresolved_costs.append({
            "operation": "lambda",
            "line": line,
            "context": context,
            "loop_depth": 0,
            "reason": reason,
        })
        cost.limitations.append(reason)
        cost.confidence = "LOW"
        cost.cost_model_complete = False
        cost.analysis_complete = False
        cost.analysis_status = "PARTIAL"

    def _compute_single_function(self, func_id: str):
        func_info = self.index.functions.get(func_id)
        if func_info is None:
            return

        cost = FunctionCost(func_id=func_id, name=func_info.name)
        cost.reachable_callees = self.call_graph.get_reachable_from(func_id) - {func_id}
        cost.func_type = (
            "async_generator"
            if func_info.is_async_generator
            else (
                "generator"
                if func_info.is_generator
                else ("async_function" if func_info.is_async else "function")
            )
        )

        # 1. Extract loops specific to this function/scope
        node_to_analyze = func_info.node
        module_tree = self.index.module_func.node if self.index.module_func is not None else None
        loops = self.loop_analyzer.analyze(
            node_to_analyze,
            skip_nested_functions=True,
            module_tree=module_tree,
        )
        cost.loops = loops

        # Analyze built-in operations, allocations, and loop-level patterns
        op_report = self.operation_analyzer.analyze(
            func_info.node,
            eager_annotations=self.index.eager_annotations,
            module_tree=module_tree,
        )

        # Lambdas whose body does real work but is not invoked in a recognised
        # way: their cost is unknown, so report it instead of assuming it.
        for callback in op_report.deferred_callbacks:
            work = self._callback_costly_work(callback)
            if not work:
                continue  # body only does O(1) work, e.g. lambda r: len(r)
            self._add_callback_unresolved_cost(
                cost, callback["line"], "deferred_callback",
                f"deferred_callback: lambda on line {callback['line']} ({', '.join(work)}) is not invoked "
                "in a recognised way; its body cost is not included",
            )

        # key= callbacks run once per element of the sorted/searched input.
        # With an O(1) body that is O(n), already dominated by the call itself;
        # with any other work the per-element cost has no established size
        # relationship, so keep the known cost and mark the result PARTIAL.
        for callback in op_report.repeated_callbacks:
            work = self._callback_costly_work(callback)
            if not work:
                continue
            self._add_callback_unresolved_cost(
                cost, callback["line"], "callback_repetition",
                f"callback_repetition: key callback on line {callback['line']} ({', '.join(work)}) runs once "
                f"per element in '{callback['invoked_by']}'; its repeated cost is not modelled, so the "
                "known complexity is a lower bound",
            )

        # Class statements executed in this scope may run class-creation code
        # (custom metaclass, class decorator, __init_subclass__) that is not
        # modelled: disclose it instead of treating class definition as free.
        for effect in self.call_graph.dynamic_class_definitions:
            if effect["caller_id"] != func_id:
                continue
            reason = f"dynamic_class_definition: {effect['reason']}; its cost is not included"
            cost.unresolved_costs.append({
                "operation": "class_definition",
                "line": effect["line"],
                "context": "dynamic_class_definition",
                "loop_depth": effect["loop_depth"],
                "reason": reason,
            })
            cost.limitations.append(reason)
            if cost.confidence == "HIGH":
                cost.confidence = "MEDIUM"
            cost.cost_model_complete = False
            cost.analysis_complete = False
            cost.analysis_status = "PARTIAL"

        # 2. Check if this function is recursive (self-recursion)
        recurrence_rel: Optional[RecurrenceRelation] = None
        module_node = self.index.module_func.node if self.index.module_func else None
        if func_id != "<module>" and isinstance(func_info.node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            rel = self.recursion_analyzer._analyze_function(func_info.node, func_info.name, module_node=module_node)
            if rel is not None:
                cost.is_recursive = True
                recurrence_rel = RecurrenceSolver.solve(rel)

        # 3. Evaluate loop costs with enclosing helper calls and built-in operations
        loop_class = ComplexityClass.constant()
        loop_reasons: List[str] = []
        if loops:
            loop_class, loop_reason_str = self._evaluate_loops_with_calls(func_id, loops, cost, op_report)
            if loop_reason_str:
                loop_reasons.append(loop_reason_str)
        else:
            # Check calls enclosed in comprehension loops even without ast.For/While
            for site in self.call_graph.call_sites:
                if site.caller_id == func_id and site.is_in_loop:
                    c_cost, is_complete, reason = self._resolve_call_site_cost(site)
                    if not is_complete:
                        cost.unresolved_calls.append(site)
                        cost.unresolved_costs.append({
                            "operation": site.callee_name,
                            "line": site.lineno,
                            "context": "loop",
                            "loop_depth": site.loop_depth,
                            "reason": reason,
                        })
                        cost.confidence = "LOW"
                        cost.cost_model_complete = False
                        cost.analysis_complete = False
                        cost.analysis_status = "PARTIAL"
                        cost.limitations.append(f"Enclosed loop call: {reason}")
                        if site.callee_name == "sum":
                            loop_class = ComplexityClass.dominant_of(loop_class, ComplexityClass.linear())
                    else:
                        if site.is_in_async_loop:
                            scaled_cost = ComplexityClass.unknown("Unknown async iteration cardinality")
                            loop_class = ComplexityClass.dominant_of(loop_class, scaled_cost)
                            if cost.confidence == "HIGH":
                                cost.confidence = "MEDIUM"
                            cost.cost_model_complete = False
                            cost.analysis_complete = False
                            cost.analysis_status = "PARTIAL"
                            cost.limitations.append("Asynchronous iteration over dynamic streams cannot be bounded statically.")
                            cost.detected_patterns.append(
                                f"Async comprehension on line {site.lineno} invokes helper '{site.callee_name}' ({c_cost.big_o})"
                            )
                            loop_reasons.append(
                                f"Enclosed helper call '{site.callee_name}' ({c_cost.big_o}) inside async comprehension "
                                f"executes with unknown asynchronous iteration cardinality."
                            )
                            cost.unresolved_costs.append({
                                "operation": site.callee_name,
                                "line": site.lineno,
                                "context": "async_comprehension",
                                "loop_depth": site.loop_depth,
                                "reason": f"Call to '{site.callee_name}' ({c_cost.big_o}) inside async comprehension with unknown stream cardinality",
                            })
                        elif c_cost > ComplexityClass.constant():
                            loop_depth = max(1, site.loop_depth)
                            multiplier = ComplexityClass.polynomial(float(loop_depth))
                            is_independent = any(ac.get("category") == "INDEPENDENT_INPUT_SIZE" for ac in site.arg_classifications)
                            if is_independent and c_cost.category == "linear":
                                scaled_cost = ComplexityClass.multi_variable("n*m")
                            else:
                                scaled_cost = ComplexityClass.multiply(multiplier, c_cost)
                            loop_class = ComplexityClass.dominant_of(loop_class, scaled_cost)
                            cost.detected_patterns.append(
                                f"Comprehension loop on line {site.lineno} invokes helper '{site.callee_name}' ({c_cost.big_o})"
                            )
                            loop_reasons.append(
                                f"Enclosed helper call '{site.callee_name}' ({c_cost.big_o}) inside comprehension of depth {loop_depth} "
                                f"scales total time to {scaled_cost.big_o}."
                            )

        # 4. Evaluate sequential (non-loop) call costs
        sequential_call_class = ComplexityClass.constant()
        for site in self.call_graph.call_sites:
            if site.caller_id == func_id and not site.is_in_loop:
                call_cost, is_complete, reason = self._resolve_call_site_cost(site)
                if not is_complete:
                    cost.unresolved_calls.append(site)
                    cost.unresolved_costs.append({
                        "operation": site.callee_name,
                        "line": site.lineno,
                        "context": "sequential",
                        "loop_depth": 0,
                        "reason": reason,
                    })
                    cost.confidence = "LOW"
                    cost.cost_model_complete = False
                    cost.analysis_complete = False
                    cost.analysis_status = "PARTIAL"
                    cost.limitations.append(reason)
                    if site.callee_name == "sum":
                        sequential_call_class = ComplexityClass.dominant_of(sequential_call_class, ComplexityClass.linear())
                else:
                    sequential_call_class = ComplexityClass.dominant_of(sequential_call_class, call_cost)
                    if call_cost > ComplexityClass.constant():
                        cost.detected_patterns.append(f"Sequential call to '{site.callee_name}' ({call_cost.big_o})")

        # 5. Evaluate built-in operations (comprehensions, sorting, allocations) in this function
        builtin_class = ComplexityClass.constant()
        if op_report.has_sorting:
            builtin_class = ComplexityClass.dominant_of(builtin_class, ComplexityClass.linearithmic())
            cost.detected_patterns.append("Sorting operation (O(n log n))")

        if op_report.has_linear_search_in_loop or op_report.has_slice_in_loop or op_report.has_copy_in_loop or op_report.has_quadratic_insert:
            builtin_class = ComplexityClass.dominant_of(builtin_class, ComplexityClass.linear())

        if op_report.space_complexity_from_allocations in ("O(n)", "O(n²)"):
            alloc_time = ComplexityClass.from_big_o(op_report.space_complexity_from_allocations)
            builtin_class = ComplexityClass.dominant_of(builtin_class, alloc_time)
            cost.detected_patterns.append(f"Array allocation ({alloc_time.big_o})")

        # Check comprehensions directly in this function body
        sync_comp_count = 0
        async_comp_count = 0
        for n in iter_execution_nodes(
            getattr(func_info.node, "body", []),
            scope="module" if func_id == "<module>" else "function",
            eager_annotations=self.index.eager_annotations,
        ):
            if isinstance(n, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
                if any(getattr(g, "is_async", 0) == 1 for g in n.generators):
                    async_comp_count += 1
                elif not isinstance(n, ast.GeneratorExp):
                    sync_comp_count += 1

        if sync_comp_count > 0:
            builtin_class = ComplexityClass.dominant_of(builtin_class, ComplexityClass.linear())
            cost.detected_patterns.append(f"{sync_comp_count} collection comprehension(s) (O(n))")
        if async_comp_count > 0:
            cost.detected_patterns.append(f"{async_comp_count} asynchronous comprehension(s) (Unknown cardinality)")

        has_async_loop = any(l.loop_type == "async_for" or l.bound_symbol == "unknown" for l in loops)
        has_async_iter = has_async_loop or (async_comp_count > 0) or any(s.caller_id == func_id and s.is_in_async_loop for s in self.call_graph.call_sites)

        if has_async_iter:
            if cost.confidence == "HIGH":
                cost.confidence = "MEDIUM"
            cost.cost_model_complete = False
            cost.analysis_complete = False
            cost.analysis_status = "PARTIAL"
            cost.limitations.append("Asynchronous iteration over dynamic streams cannot be bounded statically.")
            if not any(u.get("context") in ("async_loop", "async_comprehension") for u in cost.unresolved_costs):
                cost.unresolved_costs.append({
                    "operation": "async_for" if has_async_loop else "async_comprehension",
                    "line": loops[0].lineno if loops else getattr(func_info.node, "lineno", 1),
                    "context": "async_loop" if has_async_loop else "async_comprehension",
                    "loop_depth": loops[0].depth if loops else 1,
                    "reason": "Unknown asynchronous iteration cardinality: stream size cannot be bounded statically",
                })

        # 6. Synthesize combined Time Complexity
        known_time_class = ComplexityClass.dominant_of(loop_class, sequential_call_class, builtin_class)
        reasoning_parts: List[str] = list(loop_reasons)

        # If recurrence exists, compose with iterative costs
        if recurrence_rel is not None:
            cost.recurrence_info = RecurrenceInfo(
                present=True,
                expression=recurrence_rel.recurrence_str,
                is_solved=recurrence_rel.is_solved,
                branching_factor=recurrence_rel.branching_factor,
                total_call_sites=recurrence_rel.total_call_sites,
                derivation_steps=recurrence_rel.derivation_steps,
            )
            rec_class = recurrence_rel.solved_complexity
            known_time_class = ComplexityClass.dominant_of(known_time_class, rec_class)
            if recurrence_rel.reduction_type == "in_loop" and not recurrence_rel.is_solved:
                cost.unresolved_costs.append({
                    "operation": "recursive loop branching",
                    "line": getattr(func_info.node, "lineno", 1),
                    "context": "recurrence",
                    "loop_depth": 1,
                    "reason": recurrence_rel.confidence_reasons[0],
                })
            cost.detected_patterns.append(f"Recursive function '{func_info.name}'")
            reasoning_parts.append(
                f"Extracted recurrence relation: {recurrence_rel.recurrence_str}. "
                + " ".join(recurrence_rel.derivation_steps)
            )

        # Collect all non-unknown, non-unsupported classes to establish the known computational contribution
        known_classes = [c for c in (loop_class, sequential_call_class, builtin_class) if c.category not in ("unknown", "unsupported")]
        for site in self.call_graph.call_sites:
            if site.caller_id == func_id:
                c_cost, is_complete, _ = self._resolve_call_site_cost(site)
                if is_complete and c_cost.category not in ("unknown", "unsupported"):
                    known_classes.append(c_cost)
        if recurrence_rel is not None and recurrence_rel.is_solved:
            rec_class = recurrence_rel.solved_complexity
            if rec_class.category not in ("unknown", "unsupported"):
                known_classes.append(rec_class)

        known_lower_bound = ComplexityClass.dominant_of(*known_classes) if known_classes else ComplexityClass.constant()
        cost.known_time_complexity = known_lower_bound.big_o

        if has_async_iter or cost.unresolved_calls or cost.unresolved_costs:
            cost.time_complexity = ComplexityClass.unknown("Unknown async iteration cardinality" if has_async_iter else "contains unresolved operations")
            cost.tight_bound = "Unknown"
            cost.analysis_complete = False
            cost.cost_model_complete = False
            cost.analysis_status = "PARTIAL"
            if not has_async_iter and cost.confidence != "UNSUPPORTED":
                cost.confidence = "LOW"
            op_names = [c.callee_name for c in cost.unresolved_calls] + [u.get("operation", "") for u in cost.unresolved_costs]
            clean_op_names = list(dict.fromkeys(filter(None, op_names)))
            reasoning_prefix = (
                f"Known computational contribution established as {cost.known_time_complexity}. "
                f"Total time complexity is unproven due to unresolved operation(s): {', '.join(clean_op_names)}. "
            )
            cost.complexity_reasoning = reasoning_prefix + " ".join(reasoning_parts)
        else:
            cost.time_complexity = known_time_class
            cost.tight_bound = known_time_class.tight_bound
            if not reasoning_parts:
                if known_time_class.category == "constant":
                    reasoning_parts.append(f"Scalar constant execution with no dominant loops or recursions ({known_time_class.big_o}).")
                else:
                    reasoning_parts.append(f"Dominant computational cost derived as {known_time_class.big_o}.")
            cost.complexity_reasoning = " ".join(reasoning_parts)

        # Check unknown decorators
        if func_info.has_unknown_decorator:
            cost.confidence = "MEDIUM" if cost.confidence == "HIGH" else cost.confidence
            cost.cost_model_complete = False
            cost.analysis_complete = False
            if cost.analysis_status == "COMPLETE":
                cost.analysis_status = "PARTIAL"
            cost.limitations.append(
                f"Function '{func_info.name}' is wrapped with unknown decorator(s): {', '.join(func_info.decorators)}. "
                "Runtime execution wrapping cannot be statically determined without decorator source."
            )

        # 7. Space Complexity: Separation of auxiliary, retained output, and stack
        if recurrence_rel is not None:
            output_space = recurrence_rel.output_space_class.big_o
            aux_space = recurrence_rel.auxiliary_space_class.big_o
            stack_space = recurrence_rel.stack_depth_class.big_o
            total_retained = recurrence_rel.total_retained_space_class.big_o
            cost.space_complexity = ComplexityClass.from_big_o(aux_space) if aux_space != "O(1)" else ComplexityClass.from_big_o(total_retained)
            cost.known_space_complexity = cost.space_complexity.big_o
            cost.space_breakdown = SpaceBreakdown(
                auxiliary=aux_space,
                recursion_stack=stack_space,
                output=output_space,
                total_retained=total_retained,
                peak_live_heap=recurrence_rel.peak_live_heap_class.big_o,
                active_frames=recurrence_rel.active_frames_class.big_o,
                cache_retained=recurrence_rel.cache_retained_class.big_o,
            )
            cost.confidence = recurrence_rel.confidence
            cost.confidence_reasons.extend(recurrence_rel.confidence_reasons)
        else:
            # 1. Local allocation in caller frame
            local_alloc_class = ComplexityClass.constant()
            if op_report.space_complexity_from_allocations != "O(1)":
                local_alloc_class = ComplexityClass.from_big_o(op_report.space_complexity_from_allocations)
                cost.detected_patterns.append(f"Auxiliary memory allocation: {local_alloc_class.big_o}")

            # 2. Peak live heap: caller allocations simultaneously active with helper execution
            peak_live_heap_class = local_alloc_class
            for site in self.call_graph.call_sites:
                if site.caller_id == func_id and site.callee_id:
                    callee_cost = self.computed_costs.get(site.callee_id)
                    if callee_cost:
                        callee_heap = ComplexityClass.from_big_o(callee_cost.space_breakdown.peak_live_heap)
                        # While helper executes, caller frame remains suspended with its local allocations live
                        simul_heap = ComplexityClass.dominant_of(local_alloc_class, callee_heap)
                        peak_live_heap_class = ComplexityClass.dominant_of(peak_live_heap_class, simul_heap)

            # 3. Retained output space (with alias tracking)
            retained_output_class = ComplexityClass.constant()
            if self._detect_retained_loop_appends(func_info.node) and loops:
                has_unknown_loop = any(l.loop_type == "async_for" or l.bound_symbol == "unknown" for l in loops)
                if has_unknown_loop:
                    loop_multiplier = ComplexityClass.unknown("Unknown async iteration cardinality")
                else:
                    loop_multiplier = ComplexityClass.polynomial(float(len(loops)))
                for site in self.call_graph.call_sites:
                    if site.caller_id == func_id and site.is_in_loop and site.callee_id:
                        c_cost = self.computed_costs.get(site.callee_id)
                        if c_cost and c_cost.space_complexity > ComplexityClass.constant():
                            scaled_out = ComplexityClass.multiply(loop_multiplier, c_cost.space_complexity)
                            retained_output_class = ComplexityClass.dominant_of(retained_output_class, scaled_out)
                            cost.detected_patterns.append(f"Retained loop outputs: {retained_output_class.big_o}")

            # 4. Recursion stack from reachable callees
            rec_stack_class = ComplexityClass.constant()
            for callee_id in cost.reachable_callees:
                callee_cost = self.computed_costs.get(callee_id)
                if callee_cost and callee_cost.is_recursive:
                    rec_stack_class = ComplexityClass.dominant_of(rec_stack_class, ComplexityClass.linear())

            # Peak auxiliary space combines simultaneously live heap and active frame stack
            aux_class = ComplexityClass.dominant_of(peak_live_heap_class, rec_stack_class)
            total_space = ComplexityClass.dominant_of(aux_class, retained_output_class)
            cost.space_complexity = total_space
            cost.known_space_complexity = total_space.big_o
            cost.space_breakdown = SpaceBreakdown(
                auxiliary=aux_class.big_o,
                recursion_stack=rec_stack_class.big_o,
                output=retained_output_class.big_o,
                total_retained=total_space.big_o,
                peak_live_heap=peak_live_heap_class.big_o,
                active_frames=rec_stack_class.big_o,
                cache_retained="O(1)",
            )

        self.computed_costs[func_id] = cost

    def _detect_retained_loop_appends(self, node: ast.AST) -> bool:
        """Detects if results from helper calls inside loops are collected into a persistent data structure."""
        for child in ast.walk(node):
            if isinstance(child, (ast.For, ast.AsyncFor, ast.While)):
                # Track variables assigned from calls inside loop to detect aliased outputs
                call_assigned_vars: Set[str] = set()
                for sub in ast.walk(child):
                    if isinstance(sub, ast.Assign) and isinstance(sub.value, ast.Call):
                        for t in sub.targets:
                            if isinstance(t, ast.Name):
                                call_assigned_vars.add(t.id)

                for sub in ast.walk(child):
                    if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute):
                        if sub.func.attr in ("append", "extend", "add"):
                            for a in sub.args:
                                if isinstance(a, ast.Call):
                                    return True
                                if isinstance(a, ast.Name) and a.id in call_assigned_vars:
                                    return True
        return False

    def _compute_mutual_recursion_scc(self, scc: List[str]):
        """Evaluates an SCC containing multiple mutually recursive functions with argument and local work checking."""
        func_names = [self.index.functions[fid].name for fid in scc if fid in self.index.functions]

        # 1. Inspect cycle call sites and argument reductions
        total_cycle_calls = 0
        has_unknown_transformation = False
        step_total = 0.0

        for fid in scc:
            for site in self.call_graph.call_sites:
                if site.caller_id == fid and site.callee_id in scc:
                    total_cycle_calls += 1
                    if site.arg_classifications:
                        for ac in site.arg_classifications:
                            cat = ac.get("category")
                            if cat in ("DERIVED_SYMBOLIC_SIZE", "LOOP_VARIABLE_SIZE"):
                                step_total += 1.0
                            elif cat in ("SAME_INPUT_SIZE", "CONSTANT"):
                                pass
                            else:
                                has_unknown_transformation = True
                    else:
                        for desc in site.arg_descriptions:
                            if "reduced" in desc:
                                step_total += 1.0
                            elif "unknown" in desc:
                                has_unknown_transformation = True

        # 2. Check local work performed across functions in the cycle
        max_local_work = ComplexityClass.constant()
        module_tree = self.index.module_func.node if self.index.module_func is not None else None
        for fid in scc:
            finfo = self.index.functions.get(fid)
            if finfo and isinstance(finfo.node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                loops = self.loop_analyzer.analyze(finfo.node, skip_nested_functions=True, module_tree=module_tree)
                for loop in loops:
                    tree_c = loop.compute_tree_complexity()
                    max_local_work = ComplexityClass.dominant_of(max_local_work, tree_c)

        if has_unknown_transformation or (step_total == 0 and total_cycle_calls > 0):
            # Cannot verify convergence or recurrence closed-form safely
            cycle_time = ComplexityClass.unsupported("Non-standard mutual recurrence")
            cycle_tight = "Unknown"
            cycle_reason = f"Mutual recursion cycle across ({', '.join(func_names)}) has unverified argument reduction; closed-form recurrence cannot be proven statically."
            cycle_conf = "UNSUPPORTED"
            is_solvable = False
        else:
            is_linear_cycle = total_cycle_calls <= len(scc)
            is_solvable = True
            if is_linear_cycle:
                if max_local_work.category == "constant":
                    cycle_time = ComplexityClass.linear()
                    cycle_tight = "Θ(n)"
                    cycle_reason = f"Mutual recursion cycle across ({', '.join(func_names)}) with linear state decrements: O(n)."
                    cycle_conf = "MEDIUM"
                elif max_local_work.category in ("linear", "polynomial"):
                    new_deg = max_local_work.poly_degree + 1.0
                    cycle_time = ComplexityClass.polynomial(new_deg)
                    cycle_tight = cycle_time.tight_bound
                    cycle_reason = f"Mutual recursion cycle across ({', '.join(func_names)}) with {max_local_work.big_o} local frame work: {cycle_time.big_o}."
                    cycle_conf = "MEDIUM"
                else:
                    cycle_time = ComplexityClass.multiply(ComplexityClass.linear(), max_local_work)
                    cycle_tight = cycle_time.tight_bound
                    cycle_reason = f"Mutual recursion cycle across ({', '.join(func_names)}) with {max_local_work.big_o} frame work: {cycle_time.big_o}."
                    cycle_conf = "MEDIUM"
            else:
                cycle_time = ComplexityClass.exponential(2.0)
                cycle_tight = "O(2^n)"
                cycle_reason = f"Mutual recursion cycle across ({', '.join(func_names)}) with multiple branching paths: worst-case O(2^n)."
                cycle_conf = "LOW"

        for fid in scc:
            finfo = self.index.functions.get(fid)
            if not finfo:
                continue
            cost = FunctionCost(func_id=fid, name=finfo.name)
            cost.is_recursive = True
            cost.time_complexity = cycle_time
            cost.tight_bound = cycle_tight
            cost.space_complexity = ComplexityClass.linear()
            cost.space_breakdown = SpaceBreakdown(
                auxiliary="O(1)",
                recursion_stack="O(n)",
                output="O(1)",
                total_retained="O(n)",
            )
            cost.confidence = cycle_conf
            cost.complexity_reasoning = cycle_reason
            cost.detected_patterns.append(f"Mutual recursion in component ({', '.join(func_names)})")
            if not is_solvable:
                cost.cost_model_complete = False
                cost.analysis_complete = False
                cost.analysis_status = "UNSUPPORTED"
                cost.limitations.append("Mutual recursion recurrence could not be mapped to supported closed form.")
            self.computed_costs[fid] = cost

    def _evaluate_loops_with_calls(
        self,
        func_id: str,
        loops: List[LoopInfo],
        cost: FunctionCost,
        op_report: Optional[OperationReport] = None,
    ) -> Tuple[ComplexityClass, str]:
        """Evaluates loops within a function, multiplying loop bounds by enclosed helper call costs."""
        if self.loop_tree_evaluator is not None:
            base_class, base_reason, base_patterns, base_conf, base_evidence = self.loop_tree_evaluator(loops)
            cost.detected_patterns.extend(base_patterns)
            cost.confidence_reasons.extend(base_evidence)
            if base_conf != "HIGH" and cost.confidence == "HIGH":
                cost.confidence = base_conf

            max_combined = base_class

            has_sync_loop = any(l.loop_type in ("for", "while") for l in loops)

            # Operations inside loop (linear search, quadratic insert, slicing, copying)
            if op_report is not None:
                if op_report.has_linear_search_in_loop:
                    if has_sync_loop:
                        max_combined = ComplexityClass.dominant_of(max_combined, ComplexityClass.polynomial(2.0))
                    cost.detected_patterns.append("Linear search / membership check inside loop (O(n²))" if has_sync_loop else "Linear search / membership check inside loop")
                if op_report.has_slice_in_loop:
                    if has_sync_loop:
                        max_combined = ComplexityClass.dominant_of(max_combined, ComplexityClass.polynomial(2.0))
                    cost.detected_patterns.append("Container slicing inside loop (O(n²))" if has_sync_loop else "Container slicing inside loop")
                if op_report.has_copy_in_loop:
                    if has_sync_loop:
                        max_combined = ComplexityClass.dominant_of(max_combined, ComplexityClass.polynomial(2.0))
                    cost.detected_patterns.append("Container copy inside loop (O(n²))" if has_sync_loop else "Container copy inside loop")
                if op_report.has_quadratic_insert:
                    if has_sync_loop:
                        max_combined = ComplexityClass.dominant_of(max_combined, ComplexityClass.polynomial(2.0))
                    cost.detected_patterns.append("List insert(0, ...) inside loop (O(n²))" if has_sync_loop else "List insert(0, ...) inside loop")
            reasoning_additions: List[str] = []
            for site in self.call_graph.call_sites:
                if site.caller_id == func_id and site.is_in_loop:
                    c_cost, is_complete, reason = self._resolve_call_site_cost(site)
                    if not is_complete:
                        cost.unresolved_calls.append(site)
                        cost.unresolved_costs.append({
                            "operation": site.callee_name,
                            "line": site.lineno,
                            "context": "loop",
                            "loop_depth": site.loop_depth,
                            "reason": reason,
                        })
                        cost.confidence = "LOW"
                        cost.cost_model_complete = False
                        cost.analysis_complete = False
                        cost.analysis_status = "PARTIAL"
                        cost.limitations.append(f"Enclosed loop call: {reason}")
                        if site.callee_name == "sum":
                            loop_class = ComplexityClass.dominant_of(loop_class, ComplexityClass.linear())
                    else:
                        if site.is_in_async_loop:
                            scaled_cost = ComplexityClass.unknown("Unknown async iteration cardinality")
                            max_combined = ComplexityClass.dominant_of(max_combined, scaled_cost)
                            if cost.confidence == "HIGH":
                                cost.confidence = "MEDIUM"
                            cost.cost_model_complete = False
                            cost.analysis_complete = False
                            cost.analysis_status = "PARTIAL"
                            cost.limitations.append("Asynchronous iteration over dynamic streams cannot be bounded statically.")
                            cost.detected_patterns.append(
                                f"Async loop on line {site.lineno} invokes helper '{site.callee_name}' ({c_cost.big_o})"
                            )
                            reasoning_additions.append(
                                f"Enclosed helper call '{site.callee_name}' ({c_cost.big_o}) inside async loop of depth {site.loop_depth} "
                                f"executes with unknown asynchronous iteration cardinality."
                            )
                            cost.unresolved_costs.append({
                                "operation": site.callee_name,
                                "line": site.lineno,
                                "context": "async_loop",
                                "loop_depth": site.loop_depth,
                                "reason": f"Call to '{site.callee_name}' ({c_cost.big_o}) inside async loop with unknown stream cardinality",
                            })
                        elif c_cost > ComplexityClass.constant():
                            loop_depth = max(1, site.loop_depth)
                            multiplier = ComplexityClass.polynomial(float(loop_depth))
                            is_independent = any(ac.get("category") == "INDEPENDENT_INPUT_SIZE" for ac in site.arg_classifications)
                            if is_independent and c_cost.category == "linear":
                                scaled_cost = ComplexityClass.multi_variable("n*m")
                            else:
                                scaled_cost = ComplexityClass.multiply(multiplier, c_cost)
                            max_combined = ComplexityClass.dominant_of(max_combined, scaled_cost)
                            cost.detected_patterns.append(
                                f"Loop on line {site.lineno} invokes helper '{site.callee_name}' ({c_cost.big_o})"
                            )
                            reasoning_additions.append(
                                f"Enclosed helper call '{site.callee_name}' ({c_cost.big_o}) inside loop of depth {loop_depth} "
                                f"multiplies iteration cost, scaling total time to {scaled_cost.big_o}."
                            )

            if reasoning_additions:
                overall_reason = f"{base_reason} " + " ".join(reasoning_additions)
            else:
                overall_reason = base_reason

            return max_combined, overall_reason

        # Fallback if loop_tree_evaluator is None
        loop_calls: Dict[int, List[CallSite]] = {}
        for site in self.call_graph.call_sites:
            if site.caller_id == func_id and site.is_in_loop:
                loop_calls.setdefault(site.lineno, []).append(site)

        max_loop_class = ComplexityClass.constant()
        reasoning_items: List[str] = []

        for loop in loops:
            l_class, l_reason = self._evaluate_single_loop_tree(loop, loop_calls, cost)
            max_loop_class = ComplexityClass.dominant_of(max_loop_class, l_class)
            if l_reason:
                reasoning_items.append(l_reason)

        if len(loops) > 1:
            cost.detected_patterns.append(f"{len(loops)} independent sequential loop blocks")
            overall_reason = (
                f"Detected {len(loops)} sequential loop blocks. In asymptotic analysis, "
                f"sequential blocks add: O(f(n)) + O(g(n)) = O(max(f(n), g(n))). "
                f"The dominant block determines the overall time complexity of {max_loop_class.big_o}. "
                + " ".join(reasoning_items)
            )
        else:
            overall_reason = " ".join(reasoning_items)

        return max_loop_class, overall_reason

    def _evaluate_single_loop_tree(
        self,
        loop: LoopInfo,
        loop_calls: Dict[int, List[CallSite]],
        cost: FunctionCost
    ) -> Tuple[ComplexityClass, str]:
        base_bound = ComplexityClass.from_big_o(loop.complexity_class)
        reasoning = loop.reasoning or f"Loop with bound {base_bound.big_o}."
        cost.detected_patterns.append(f"Loop bounded by {loop.bound_symbol}")

        # Check calls enclosed inside this loop level
        enclosed_call_class = ComplexityClass.constant()
        for lineno, sites in loop_calls.items():
            for site in sites:
                # Check if call is within this loop line range
                c_cost, is_complete, reason = self._resolve_call_site_cost(site)
                if not is_complete:
                    cost.unresolved_calls.append(site)
                    cost.confidence = "LOW"
                    cost.limitations.append(f"Loop on line {loop.lineno} contains {reason}")
                else:
                    if c_cost > ComplexityClass.constant():
                        enclosed_call_class = ComplexityClass.dominant_of(enclosed_call_class, c_cost)
                        cost.detected_patterns.append(
                            f"Loop on line {loop.lineno} invokes helper '{site.callee_name}' ({c_cost.big_o})"
                        )
                        reasoning += (
                            f" Enclosed helper call '{site.callee_name}' adds {c_cost.big_o} per iteration, "
                            f"scaling total loop cost to {ComplexityClass.multiply(base_bound, c_cost).big_o}."
                        )

        # Child loops (nested loops)
        nested_class = ComplexityClass.constant()
        for child in loop.children:
            ch_class, ch_reason = self._evaluate_single_loop_tree(child, loop_calls, cost)
            nested_class = ComplexityClass.dominant_of(nested_class, ch_class)

        # Multiply loop bound by inner body work (either nested loop or enclosed call)
        inner_work = ComplexityClass.dominant_of(nested_class, enclosed_call_class)
        if inner_work > ComplexityClass.constant():
            total_loop_cost = ComplexityClass.multiply(base_bound, inner_work)
        else:
            total_loop_cost = base_bound

        return total_loop_cost, reasoning

    def _evaluate_nested_call_args(
        self, call_node: Optional[ast.Call]
    ) -> Tuple[ComplexityClass, bool, str]:
        """Evaluates computational cost of evaluating argument expressions at call site."""
        if not call_node or not call_node.args:
            return ComplexityClass.constant(), True, ""

        max_arg_cost = ComplexityClass.constant()
        for arg in call_node.args:
            for child in ast.walk(arg):
                if isinstance(child, ast.Call):
                    cname = ""
                    if isinstance(child.func, ast.Name):
                        cname = child.func.id
                    elif isinstance(child.func, ast.Attribute):
                        cname = child.func.attr

                    # Look up user function
                    found_cost = None
                    for fid, fcost in self.computed_costs.items():
                        if fcost.name == cname and fid != "<module>":
                            found_cost = fcost.time_complexity
                            break

                    if found_cost is not None:
                        max_arg_cost = ComplexityClass.dominant_of(max_arg_cost, found_cost)
                    elif cname in BUILTIN_COST_MODEL:
                        max_arg_cost = ComplexityClass.dominant_of(max_arg_cost, BUILTIN_COST_MODEL[cname])

        return max_arg_cost, True, f"Call arguments evaluated in {max_arg_cost.big_o}"

    @staticmethod
    def _extract_int_constant(node: ast.AST) -> Optional[int]:
        if isinstance(node, ast.Constant) and isinstance(node.value, int):
            return node.value
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            if isinstance(node.operand, ast.Constant) and isinstance(node.operand.value, int):
                return -node.operand.value
        return None

    def _resolve_container_method_cost(
        self, call_node: ast.Call, method_name: str, scope_node: Optional[ast.AST] = None
    ) -> Tuple[ComplexityClass, bool, str]:
        receiver_name = ""
        if isinstance(call_node.func, ast.Attribute) and isinstance(call_node.func.value, ast.Name):
            receiver_name = call_node.func.value.id

        if method_name == "clear":
            receiver = call_node.func.value if isinstance(call_node.func, ast.Attribute) else None
            annotation = _receiver_annotation(scope_node, receiver_name)
            if annotation is not None and LocalTypeInference.infer_annotation_type(annotation) not in ("list", "dict", "set"):
                declared = ast.unparse(annotation) if hasattr(ast, "unparse") else "custom type"
                return (
                    ComplexityClass.unknown(f"clear() on non-built-in type '{declared}'"),
                    False,
                    f"clear() on '{receiver_name}' declared as '{declared}', which is not an established built-in container",
                )
            if _is_fixed_size_literal(receiver) or _is_fixed_size_local(scope_node, receiver_name):
                return ComplexityClass.constant(), True, f"Container method 'clear' releases a fixed number of entries in O(1) time on fixed-size literal '{receiver_name or 'literal'}'"
            if _is_builtin_container_local(scope_node, receiver_name):
                return ComplexityClass.linear(), True, f"Container method 'clear' releases every retained entry in O(n) time on built-in container '{receiver_name}'"
            target = receiver_name or (ast.unparse(receiver) if receiver is not None and hasattr(ast, "unparse") else "receiver")
            return (
                ComplexityClass.unknown(f"clear() on '{target}' whose type is not established as a built-in container"),
                False,
                f"clear() on '{target}': no annotation or binding establishes it as a built-in list, dict or set",
            )

        if method_name == "pop":
            if call_node.args:
                val = self._extract_int_constant(call_node.args[0])
                if val is not None and val < 0:
                    return ComplexityClass.constant(), True, f"list.pop({val}) removes from near the end in O(1) bounded time on '{receiver_name}'"
                elif val == 0:
                    return ComplexityClass.linear(), True, f"list.pop(0) shifts elements requiring O(n) linear time on '{receiver_name}'"
                elif val is not None and val > 0:
                    return ComplexityClass.linear(), True, f"list.pop({val}) shifts elements requiring O(n) time on '{receiver_name}'"
                return ComplexityClass.linear(), True, f"list.pop(k) shifts following elements requiring O(n-k) time on '{receiver_name}'"
            return ComplexityClass.constant(), True, f"list.pop() removes last element in O(1) amortized time on '{receiver_name}'"

        if method_name == "insert":
            if call_node.args:
                idx = self._extract_int_constant(call_node.args[0])
                if idx is not None and idx < 0:
                    return ComplexityClass.constant(), True, f"list.insert({idx}, ...) shifts bounded elements near end in O(1) time on '{receiver_name}'"
                elif idx == 0:
                    return ComplexityClass.linear(), True, f"list.insert(0, ...) shifts elements requiring O(n) time on '{receiver_name}'"
                elif idx is not None and idx > 0:
                    return ComplexityClass.linear(), True, f"list.insert({idx}, ...) shifts elements in O(n) time on '{receiver_name}'"
            return ComplexityClass.linear(), True, f"list.insert() shifts subsequent elements requiring O(n) time on '{receiver_name}'"

        if method_name in ("extend", "copy", "remove", "count", "index", "update"):
            return ComplexityClass.linear(), True, f"Container method '{method_name}' traverses elements in O(n) time on '{receiver_name}' (assuming standard built-in type)"

        if method_name in ("append", "add", "discard", "get", "keys", "values", "items"):
            return ComplexityClass.constant(), True, f"Container method '{method_name}' executes in O(1) amortized/average time on '{receiver_name}' (assuming standard hash/array distribution)"

        return ComplexityClass.unknown(f"unknown method '{method_name}'"), False, f"Unknown method '{method_name}' on '{receiver_name}'"

    def _shadowed_names_for_caller(self, caller_id: str, call_node: Optional[ast.AST] = None) -> Set[str]:
        caller_info = self.index.functions.get(caller_id)
        if caller_info is None:
            return set()
        module_tree = self.index.module_func.node if self.index.module_func is not None else None
        body, _ = _scope_body(caller_info.node)
        return self.operation_analyzer.get_shadowed_names(
            body,
            tree=caller_info.node,
            module_tree=module_tree,
            target_node=call_node,
        )

    def _resolve_builtin_function_cost(
        self, site: CallSite
    ) -> Tuple[ComplexityClass, bool, str]:
        """Resolves built-in function calls under explicit, documented assumptions."""
        fname = site.callee_name
        call = site.call_node

        if fname == "print":
            has_custom_stream = False
            if call and call.keywords:
                for kw in call.keywords:
                    if kw.arg == "file" and not (isinstance(kw.value, ast.Constant) and kw.value.value is None):
                        if isinstance(kw.value, ast.Attribute) and kw.value.attr in ("stdout", "stderr"):
                            pass
                        else:
                            has_custom_stream = True

            if has_custom_stream:
                return ComplexityClass.unknown("custom stream writer on print()"), False, "print() to custom file/stream object has unresolved write() cost"

            has_container_arg = False
            has_unresolved_arg = False
            unresolved_arg_name = ""

            if call and call.args:
                for arg in call.args:
                    if isinstance(arg, (ast.List, ast.Dict, ast.Set, ast.Tuple, ast.ListComp)):
                        has_container_arg = True
                    elif isinstance(arg, ast.Name):
                        if any(kw in arg.id.lower() for kw in ("arr", "list", "items", "matrix", "grid", "data")):
                            has_container_arg = True
                        elif any(kw in arg.id.lower() for kw in ("obj", "entity", "model", "record", "custom")):
                            has_unresolved_arg = True
                            unresolved_arg_name = arg.id
                    elif isinstance(arg, ast.Call):
                        has_unresolved_arg = True
                        unresolved_arg_name = ast.unparse(arg) if hasattr(ast, "unparse") else "call"

            if has_unresolved_arg:
                return (
                    ComplexityClass.unknown(f"unresolved representation for '{unresolved_arg_name}'"),
                    False,
                    f"print() with custom object or call '{unresolved_arg_name}' has unresolved __str__/__repr__ cost",
                )

            if has_container_arg:
                return ComplexityClass.linear(), True, "print() formatting and stream write proportional to container size O(n) (assuming primitive element representation)"
            return ComplexityClass.constant(), True, "print() with scalar/constant arguments evaluates in O(1) (assuming bounded output stream write)"

        if fname == "len":
            return ComplexityClass.constant(), True, "len() on established built-in sized container is O(1) (assuming standard __len__)"

        if fname == "range":
            return ComplexityClass.constant(), True, "range() constructor returns iterator object in O(1) time and space"

        if fname == "sum" and call and len(call.args) >= 2:
            start_arg = call.args[1]
            if isinstance(start_arg, (ast.List, ast.Tuple)) or (
                isinstance(start_arg, ast.Call)
                and isinstance(start_arg.func, ast.Name)
                and start_arg.func.id in ("list", "tuple")
            ):
                first_arg = call.args[0]
                if isinstance(first_arg, ast.ListComp):
                    outer_var = "n"
                    loop_target_name = None
                    if first_arg.generators:
                        gen = first_arg.generators[0]
                        if isinstance(gen.target, ast.Name):
                            loop_target_name = gen.target.id
                        if isinstance(gen.iter, ast.Call) and gen.iter.args:
                            a0 = gen.iter.args[0]
                            if isinstance(a0, ast.Name):
                                outer_var = a0.id

                    # 1. Empty inner lists: sum([[] for _ in range(n)], []) -> Theta(k)
                    if (isinstance(first_arg.elt, (ast.List, ast.Tuple)) and len(first_arg.elt.elts) == 0) or (
                        isinstance(first_arg.elt, ast.Call)
                        and isinstance(first_arg.elt.func, ast.Name)
                        and first_arg.elt.func.id in ("list", "tuple")
                        and len(first_arg.elt.args) == 0
                    ):
                        return (
                            ComplexityClass.linear(outer_var),
                            True,
                            f"sum() with container start argument on {outer_var} empty inner lists evaluates in Theta({outer_var}) (zero elements copied, Theta({outer_var}) list allocation/dispatch operations: T(k) = Theta(k + sum sum 0) = Theta(k))",
                        )

                    # 2. Unequal / ragged inner lists depending on loop index (e.g. [0] * i or list(range(i)))
                    is_ragged = False
                    if loop_target_name:
                        for n in ast.walk(first_arg.elt):
                            if isinstance(n, ast.Name) and n.id == loop_target_name:
                                is_ragged = True
                                break
                    if is_ragged:
                        return (
                            ComplexityClass.polynomial(3.0, outer_var),
                            True,
                            f"sum() with container start argument on {outer_var} ragged inner lists (l_i = {loop_target_name}) repeatedly concatenates in T({outer_var}) = Theta({outer_var} + sum_{{i=1}}^{{{outer_var}}} sum_{{j=1}}^i j) = Theta({outer_var}^3)",
                        )

                    # 3. Parameterized equal-size inner lists: [[0] * m for _ in range(k)]
                    if isinstance(first_arg.elt, ast.BinOp) and isinstance(first_arg.elt.op, ast.Mult):
                        inner_var = None
                        if isinstance(first_arg.elt.left, ast.Name):
                            inner_var = first_arg.elt.left.id
                        elif isinstance(first_arg.elt.right, ast.Name):
                            inner_var = first_arg.elt.right.id

                        if inner_var and inner_var != outer_var:
                            return (
                                ComplexityClass.multi_variable(f"{inner_var}*{outer_var}^2"),
                                True,
                                f"sum() with container start argument on {outer_var} parameterized inner lists of length {inner_var} scales as Theta({outer_var} + {inner_var}*{outer_var}^2) = Theta({inner_var}*{outer_var}^2)",
                            )
                        return (
                            ComplexityClass.polynomial(3.0, outer_var),
                            True,
                            f"sum() with container start argument on {outer_var} parameterized inner lists of length {outer_var} scales as Theta({outer_var} + {outer_var}*{outer_var}^2) = Theta({outer_var}^3)",
                        )
                    elif isinstance(first_arg.elt, ast.ListComp):
                        return (
                            ComplexityClass.polynomial(3.0, outer_var),
                            True,
                            f"sum() with container start argument on 2D nested comprehension scales as Theta({outer_var}^3)",
                        )

                    # 4. Fixed positive bounded inner lists: [[1, 2] for _ in range(n)]
                    return (
                        ComplexityClass.polynomial(2.0, outer_var),
                        True,
                        f"sum() with container start argument on {outer_var} inner lists of fixed bounded length c=O(1) repeatedly concatenates in T({outer_var}) = Theta({outer_var} + sum_{{i=1}}^{{{outer_var}}} sum_{{j=1}}^i l_j) = Theta({outer_var}^2)",
                    )

                # 5. Literal constant nested list
                if isinstance(first_arg, (ast.List, ast.Tuple)):
                    return (
                        ComplexityClass.constant(),
                        True,
                        "sum() on literal constant nested list concatenates bounded constant elements in O(1)",
                    )

                # 6. Generic / unannotated parameter: def flatten(nested): return sum(nested, [])
                param_name = first_arg.id if isinstance(first_arg, ast.Name) else "nested"
                return (
                    ComplexityClass.unknown(f"unresolved inner list dimensions in sum({param_name}, [])"),
                    False,
                    (
                        f"sum() with container start argument on unannotated parameter '{param_name}' evaluates "
                        "repeated list concatenation under formal input model assumptions: "
                        "(1) finite outer iterable of length k, "
                        "(2) controlled/amortized outer iteration cost with iterator-generation overhead excluded, "
                        "(3) exact compatible built-in Python list semantics, "
                        "(4) no unmodeled overloaded list operations. "
                        "Under these semantics, CPython repeatedly re-allocates and copies accumulator contents, yielding "
                        "exact total work T(k) = Theta(k + sum_{i=1}^k sum_{j=1}^i l_j). "
                        "This establishes a proven lower bound of Omega(k) and a modeled outer work contribution of O(k) "
                        "for outer iterator dispatch. However, total time complexity is statically Unknown because "
                        "inner sublist lengths l_j are unconstrained."
                    ),
                )

        if fname in ("min", "max", "sum"):
            if call and call.args:
                arg = call.args[0]
                if isinstance(arg, (ast.GeneratorExp, ast.ListComp)):
                    elt_cost = ComplexityClass.constant()
                    for n in ast.walk(arg.elt):
                        if isinstance(n, ast.Call):
                            cname = n.func.id if isinstance(n.func, ast.Name) else (n.func.attr if isinstance(n.func, ast.Attribute) else "")
                            for fid, fcost in self.computed_costs.items():
                                if fcost.name == cname and fid != "<module>":
                                    elt_cost = ComplexityClass.dominant_of(elt_cost, fcost.time_complexity)
                    if elt_cost > ComplexityClass.constant():
                        total_cost = ComplexityClass.multiply(ComplexityClass.linear(), elt_cost)
                        return total_cost, True, f"{fname}() consuming generator yielding '{elt_cost.big_o}' elements in {total_cost.big_o}"
                    return ComplexityClass.linear(), True, f"{fname}() consuming comprehension/generator iterable in O(n)"
                if isinstance(arg, ast.Call):
                    nested_cname = arg.func.id if isinstance(arg.func, ast.Name) else "nested"
                    found_cost = None
                    for fid, fcost in self.computed_costs.items():
                        if fcost.name == nested_cname and fid != "<module>":
                            found_cost = fcost.time_complexity
                            break
                    if found_cost:
                        return ComplexityClass.dominant_of(ComplexityClass.linear(), found_cost), True, f"{fname}() over '{nested_cname}()' result"
            return ComplexityClass.linear(), True, f"Built-in '{fname}()' iterates over collection in O(n) time"

        if fname == "sorted":
            key_kw = None
            if call:
                for kw in call.keywords:
                    if kw.arg == "key":
                        key_kw = kw.value
            if key_kw is not None:
                key_name = ast.unparse(key_kw) if hasattr(ast, "unparse") else "key"
                if isinstance(key_kw, ast.Name):
                    found_cost = None
                    for fid, fcost in self.computed_costs.items():
                        if fcost.name == key_kw.id and fid != "<module>":
                            found_cost = fcost.time_complexity
                            break
                    if found_cost:
                        total = ComplexityClass.dominant_of(ComplexityClass.linearithmic(), ComplexityClass.multiply(ComplexityClass.linear(), found_cost))
                        return total, True, f"sorted() with key function '{key_name}' ({total.big_o})"
                    elif key_kw.id in BUILTIN_COST_MODEL:
                        return ComplexityClass.linearithmic(), True, f"sorted() with built-in key '{key_name}' in O(n log n)"
                    else:
                        return ComplexityClass.unknown(f"unresolved key function '{key_name}'"), False, f"sorted() with unresolved key function '{key_name}'"
            return (
                ComplexityClass.linearithmic(),
                True,
                "sorted() Timsort worst-case O(n log n) (assuming O(1) comparison cost for primitive elements; non-constant __lt__ scales total time as O(n log n * T_cmp))",
            )

        if (
            fname in MATERIALIZING_COLLECTION_CONSTRUCTORS
            and call is not None
            and is_constant_sized_materializing_call(call, self._shadowed_names_for_caller(site.caller_id, call))
        ):
            return (
                ComplexityClass.constant(),
                True,
                f"Built-in '{fname}()' on constant-sized iterable evaluates in O(1)",
            )

        if fname in BUILTIN_COST_MODEL:
            return BUILTIN_COST_MODEL[fname], True, f"Built-in function '{fname}'"

        return ComplexityClass.unknown(f"unknown built-in '{fname}'"), False, f"Unknown built-in '{fname}'"

    def _resolve_call_site_cost(
        self, site: CallSite
    ) -> Tuple[ComplexityClass, bool, str]:
        """Resolves the asymptotic cost of a single call site."""
        if site.is_resolved and site.callee_id:
            callee_info = self.index.functions.get(site.callee_id)

            # Check generator deferred execution: creating a generator without consuming it is O(1)
            # BUT its call arguments are evaluated eagerly at call site!
            if callee_info and callee_info.is_generator:
                arg_work, _, _ = self._evaluate_nested_call_args(site.call_node)
                if not site.is_consumed_generator:
                    if arg_work > ComplexityClass.constant():
                        return arg_work, True, f"Generator '{site.callee_name}' unconsumed (body deferred), but call arguments evaluated in {arg_work.big_o}"
                    return ComplexityClass.constant(), True, f"Generator '{site.callee_name}' instantiated in O(1) without consumption (body execution deferred)"

            # Check async-generator deferred execution: calling an async generator
            # function only creates an async-generator object; its body runs when the
            # object is advanced (async for, an eager async comprehension, anext()).
            # Call arguments are still evaluated eagerly at the call site.
            if callee_info and callee_info.is_async_generator:
                arg_work, _, _ = self._evaluate_nested_call_args(site.call_node)
                if not site.is_consumed_generator:
                    if arg_work > ComplexityClass.constant():
                        return arg_work, True, f"Async generator '{site.callee_name}' not advanced (body deferred), but call arguments evaluated in {arg_work.big_o}"
                    return ComplexityClass.constant(), True, f"Async generator '{site.callee_name}' object created in O(1) without advancement (body execution deferred)"

            # Check coroutine unawaited creation: creating a coroutine object without awaiting it is O(1)
            # BUT its call arguments are evaluated eagerly at call site!
            if callee_info and callee_info.is_async:
                arg_work, _, _ = self._evaluate_nested_call_args(site.call_node)
                if not site.is_awaited:
                    if arg_work > ComplexityClass.constant():
                        return arg_work, True, f"Coroutine '{site.callee_name}' unawaited (body deferred), but call arguments evaluated in {arg_work.big_o}"
                    return ComplexityClass.constant(), True, f"Coroutine '{site.callee_name}' created in O(1) without await (asynchronous execution deferred)"

            # Check if all arguments are static constants
            if site.arg_classifications and all(a.get("category") == "CONSTANT" for a in site.arg_classifications):
                return ComplexityClass.constant(), True, "Constant argument call evaluates in O(1)"

            callee_cost = self.computed_costs.get(site.callee_id)
            if callee_cost:
                return callee_cost.time_complexity, True, f"Resolved to user function '{site.callee_name}'"
            return ComplexityClass.constant(), True, f"Self or mutual recursive call to '{site.callee_name}'"

        # Check known built-in functions
        if site.callee_name in BUILTIN_OPERATIONS or site.callee_name in BUILTIN_COST_MODEL:
            return self._resolve_builtin_function_cost(site)

        # Check known standard container methods (append, pop, insert, etc.)
        if site.call_node and isinstance(site.call_node.func, ast.Attribute):
            method_name = site.call_node.func.attr
            caller_info = self.index.functions.get(site.caller_id)
            c_cost, is_valid, desc = self._resolve_container_method_cost(
                site.call_node, method_name, caller_info.node if caller_info else None
            )
            if is_valid:
                return c_cost, True, desc
            if method_name == "clear":
                # The receiver is not proven to be a built-in container: keep it
                # unresolved instead of applying the built-in method model by name.
                return c_cost, False, desc

        if site.callee_name in BUILTIN_METHOD_COST_MODEL:
            return BUILTIN_METHOD_COST_MODEL[site.callee_name], True, f"Standard container method '{site.callee_name}'"

        # Unresolved external call
        return ComplexityClass.unknown(f"unresolved external call '{site.callee_name}'"), False, f"unresolved external call '{site.callee_name}' on line {site.lineno}"
