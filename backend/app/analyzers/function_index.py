import ast
import sys
from collections import deque
from typing import Dict, Any, Iterator, List, Optional, Set, Tuple

# ``except*`` (ast.TryStar) only exists on Python 3.11+.
_TRY_NODES: Tuple[type, ...] = (ast.Try,) + ((ast.TryStar,) if hasattr(ast, "TryStar") else ())


def iter_compound_suites(stmt: ast.stmt) -> Iterator[List[ast.stmt]]:
    """Yields the statement suites of a compound statement that stay in the same scope.

    Definitions inside ``if``/``elif``/``else``, ``for``/``async for``/``while``
    (including their ``else``), ``with``/``async with``, ``try``/``except``/
    ``except*``/``else``/``finally`` and ``match``/``case`` bind names in the
    enclosing function, class or module, so their callables belong to that
    scope. Function and class bodies are not yielded: they open a new scope.

    FunctionIndex and ScopeDiscovery both use this, so the two inventories
    cannot drift apart.
    """
    if isinstance(stmt, (ast.If, ast.For, ast.AsyncFor, ast.While)):
        yield stmt.body
        yield stmt.orelse
    elif isinstance(stmt, (ast.With, ast.AsyncWith)):
        yield stmt.body
    elif isinstance(stmt, _TRY_NODES):
        yield stmt.body
        for handler in stmt.handlers:
            yield handler.body
        yield stmt.orelse
        yield stmt.finalbody
    elif isinstance(stmt, ast.Match):
        for case in stmt.cases:
            yield case.body


def iter_scope_nodes(statements: List[ast.stmt]) -> Iterator[ast.AST]:
    """Walks ``statements`` like ``ast.walk`` but does not enter nested scopes.

    Nested ``def``/``async def``/``class``/``lambda`` nodes are yielded
    themselves, but their bodies are skipped because they belong to a
    different scope.
    """
    stack: List[ast.AST] = list(reversed(statements))
    while stack:
        node = stack.pop()
        yield node
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        stack.extend(reversed(list(ast.iter_child_nodes(node))))


# Built-ins / list methods that call a ``key=`` callback while they run.
IMMEDIATE_KEY_CALLBACK_FUNCTIONS = frozenset({"sorted", "min", "max"})
IMMEDIATE_KEY_CALLBACK_METHODS = frozenset({"sort"})


def has_future_annotations(tree: ast.AST) -> bool:
    """True if ``tree`` is a module with ``from __future__ import annotations``."""
    if not isinstance(tree, ast.Module):
        return False
    for stmt in tree.body:
        if isinstance(stmt, ast.ImportFrom) and stmt.module == "__future__":
            if any(alias.name == "annotations" for alias in stmt.names):
                return True
    return False


def annotations_evaluated_eagerly(tree: ast.AST, python_version: Tuple[int, int] = None) -> bool:
    """Whether annotations in ``tree`` run when their definition executes.

    Python 3.11-3.13 evaluate function parameter/return annotations and
    module/class variable annotations eagerly, unless the module uses
    ``from __future__ import annotations`` (PEP 563). From Python 3.14
    annotations are evaluated lazily (PEP 649). The analyzer models the
    interpreter it runs on unless ``python_version`` is given.
    """
    if has_future_annotations(tree):
        return False
    version = tuple(python_version or sys.version_info[:2])
    return version < (3, 14)


def _function_annotations(node) -> List[ast.AST]:
    args = node.args
    params = list(getattr(args, "posonlyargs", [])) + list(args.args) + list(args.kwonlyargs)
    params += [a for a in (args.vararg, args.kwarg) if a is not None]
    annotations = [a.annotation for a in params if a.annotation is not None]
    if node.returns is not None:
        annotations.append(node.returns)
    return annotations


def _immediately_invoked_lambdas(call: ast.Call) -> List[ast.Lambda]:
    """Lambdas whose body runs while ``call`` executes.

    Recognised: ``(lambda: ...)()`` and a ``key=`` lambda passed to
    ``sorted``/``min``/``max`` or ``.sort()``. Any other lambda is deferred.
    """
    found = []
    if isinstance(call.func, ast.Lambda):
        found.append(call.func)
    func = call.func
    takes_key = (
        (isinstance(func, ast.Name) and func.id in IMMEDIATE_KEY_CALLBACK_FUNCTIONS)
        or (isinstance(func, ast.Attribute) and func.attr in IMMEDIATE_KEY_CALLBACK_METHODS)
    )
    if takes_key:
        found.extend(kw.value for kw in call.keywords if kw.arg == "key" and isinstance(kw.value, ast.Lambda))
    return found


def iter_execution_nodes(
    nodes,
    *,
    scope: str = "function",
    eager_annotations: bool = True,
    deferred_lambdas: Optional[List[ast.Lambda]] = None,
) -> Iterator[ast.AST]:
    """Breadth-first walk (like ``ast.walk``) over code that runs in this scope.

    ``scope`` is the kind of scope ``nodes`` belong to (``"module"``,
    ``"function"`` or ``"class"``); it decides whether variable annotations run.

    - Nested ``def``/``async def`` bodies are deferred until the function is
      called (and analysed as their own scope), so they are skipped. Their
      definition-time expressions run here: decorators, default values and,
      when ``eager_annotations`` is true, parameter and return annotations.
    - Class bodies run when the ``class`` statement executes, so their
      statements are walked (in class scope), together with decorators, bases
      and keywords. Methods inside them are deferred like any ``def``.
    - Lambda bodies are deferred: only default values run at creation. The
      body is walked only when the lambda is recognisably invoked right away
      (see ``_immediately_invoked_lambdas``). Other lambdas are appended to
      ``deferred_lambdas`` if a list is given.
    - Variable annotations (``x: T = v``) run only at module and class scope,
      and only when ``eager_annotations`` is true; local ones never run.
    """
    queue = deque((node, scope) for node in nodes)
    immediate: Set[int] = set()
    while queue:
        node, kind = queue.popleft()
        yield node
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            children = list(node.decorator_list) + list(node.args.defaults)
            children += [d for d in node.args.kw_defaults if d is not None]
            if eager_annotations:
                children += _function_annotations(node)
            queue.extend((child, kind) for child in children)
        elif isinstance(node, ast.ClassDef):
            header = list(node.decorator_list) + list(node.bases) + [kw.value for kw in node.keywords]
            queue.extend((child, kind) for child in header)
            queue.extend((stmt, "class") for stmt in node.body)
        elif isinstance(node, ast.Lambda):
            children = list(node.args.defaults) + [d for d in node.args.kw_defaults if d is not None]
            if id(node) in immediate:
                children.append(node.body)
            elif deferred_lambdas is not None:
                deferred_lambdas.append(node)
            queue.extend((child, kind) for child in children)
        elif isinstance(node, ast.AnnAssign):
            keep_annotation = eager_annotations and kind in ("module", "class")
            queue.extend(
                (child, kind) for child in ast.iter_child_nodes(node)
                if keep_annotation or child is not node.annotation
            )
        else:
            if isinstance(node, ast.Call):
                immediate.update(id(lam) for lam in _immediately_invoked_lambdas(node))
            queue.extend((child, kind) for child in ast.iter_child_nodes(node))


class FunctionInfo:
    """Represents a statically indexed Python function, method, or module entrypoint."""

    def __init__(
        self,
        func_id: str,
        name: str,
        qualified_name: str,
        func_type: str,  # "module", "function", "generator", "async_function", "async_generator", "method", "static_method", "class_method"
        node: ast.AST,
        lineno: int = 1,
        end_lineno: int = 1,
        col_offset: int = 0,
        parent_scope_id: Optional[str] = None,
        scope_type: str = "module",  # "module", "class", "function"
        parameters: Optional[List[str]] = None,
        param_annotations: Optional[Dict[str, str]] = None,
        decorators: Optional[List[str]] = None,
        is_generator: bool = False,
        is_async: bool = False,
        is_async_generator: bool = False,
        has_unknown_decorator: bool = False,
        is_conditional: bool = False,
    ):
        self.func_id = func_id
        self.name = name
        self.qualified_name = qualified_name
        self.func_type = func_type
        self.node = node
        self.lineno = lineno
        self.end_lineno = end_lineno
        self.col_offset = col_offset
        self.parent_scope_id = parent_scope_id
        self.scope_type = scope_type
        self.parameters = parameters or []
        self.param_annotations = param_annotations or {}
        self.decorators = decorators or []
        self.is_generator = is_generator
        self.is_async = is_async
        self.is_async_generator = is_async_generator
        self.has_unknown_decorator = has_unknown_decorator
        # True when the definition sits inside an if/loop/with/try/match suite,
        # so whether (and which) binding exists depends on control flow.
        self.is_conditional = is_conditional
        self.local_variables: Set[str] = set()
        self.shadowed_names: Set[str] = set()
        self.is_recursive: bool = False
        self.call_sites: List[Any] = []

    def to_dict(self) -> Dict[str, Any]:
        return {
            "func_id": self.func_id,
            "name": self.name,
            "qualified_name": self.qualified_name,
            "func_type": self.func_type,
            "lineno": self.lineno,
            "end_lineno": self.end_lineno,
            "parent_scope_id": self.parent_scope_id,
            "parameters": self.parameters,
            "decorators": self.decorators,
            "is_generator": self.is_generator,
            "is_async": self.is_async,
            "is_async_generator": self.is_async_generator,
            "has_unknown_decorator": self.has_unknown_decorator,
            "is_conditional": self.is_conditional,
            "is_recursive": self.is_recursive,
        }


class FunctionIndex:
    """Indexes functions, classes, and scopes from a Python AST and resolves call targets."""

    def __init__(self):
        self.functions: Dict[str, FunctionInfo] = {}
        self.name_to_funcs: Dict[str, List[FunctionInfo]] = {}
        self.module_statements: List[ast.stmt] = []
        self.has_executable_module_code: bool = False
        self.module_func: Optional[FunctionInfo] = None
        # Whether annotations run at definition time (see annotations_evaluated_eagerly).
        self.eager_annotations: bool = True

    @classmethod
    def from_ast(cls, tree: ast.AST) -> "FunctionIndex":
        indexer = cls()
        indexer._build(tree)
        return indexer

    def _build(self, tree: ast.AST):
        if not isinstance(tree, ast.Module):
            return

        self.eager_annotations = annotations_evaluated_eagerly(tree)

        # 1. Create top-level module pseudo-function
        module_id = "<module>"
        self.module_func = FunctionInfo(
            func_id=module_id,
            name="<module>",
            qualified_name="<module>",
            func_type="module",
            node=tree,
            lineno=1,
            end_lineno=getattr(tree, "end_lineno", 1),
            parent_scope_id=None,
            scope_type="module",
        )
        self.functions[module_id] = self.module_func

        # 2. Extract module-level executable statements (excluding defs)
        executable_stmts: List[ast.stmt] = []
        for stmt in tree.body:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                # Default argument expressions and decorator call expressions execute at module definition time
                for d in stmt.args.defaults + [kd for kd in stmt.args.kw_defaults if kd]:
                    if any(isinstance(n, ast.Call) for n in ast.walk(d)):
                        self.has_executable_module_code = True
                        executable_stmts.append(ast.Expr(value=d))
                for dec in stmt.decorator_list:
                    if isinstance(dec, ast.Call):
                        dec_func = dec.func
                        dec_name = dec_func.id if isinstance(dec_func, ast.Name) else (dec_func.attr if isinstance(dec_func, ast.Attribute) else "")
                        if dec_name not in ("staticmethod", "classmethod", "property", "cache", "lru_cache"):
                            self.has_executable_module_code = True
                            executable_stmts.append(ast.Expr(value=dec))
                # Parameter and return annotations also run when the def
                # executes, unless annotations are postponed (PEP 563/649).
                if self.eager_annotations:
                    for ann in _function_annotations(stmt):
                        if any(isinstance(n, ast.Call) for n in ast.walk(ann)):
                            self.has_executable_module_code = True
                            executable_stmts.append(ast.Expr(value=ann))
                continue
            if isinstance(stmt, ast.ClassDef):
                continue
            executable_stmts.append(stmt)
            # Check if this statement is meaningful execution (loops, calls, expressions)
            if self._is_meaningful_execution(stmt):
                self.has_executable_module_code = True

        self.module_statements = executable_stmts

        # 3. Recursively index all function and class definitions
        self._index_scope(
            body=tree.body,
            parent_id=module_id,
            parent_qualname="",
            parent_scope_type="module"
        )

        # 4. Map short names to function infos for scope lookups
        for func_info in self.functions.values():
            if func_info.func_id == "<module>":
                continue
            self.name_to_funcs.setdefault(func_info.name, []).append(func_info)

        # 5. Detect local variables and shadowed function names
        self._detect_locals_and_shadowing()

    def _is_meaningful_execution(self, stmt: ast.stmt) -> bool:
        """Determines whether a module-level statement represents actual execution vs trivial docstrings/imports."""
        # Docstrings
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str):
            return False
        # Imports only without execution are not execution targets
        if isinstance(stmt, (ast.Import, ast.ImportFrom)):
            return False
        # Loops, calls, expressions, conditionals with calls/loops are meaningful
        if isinstance(stmt, (ast.For, ast.While, ast.Try, ast.With)):
            return True
        if isinstance(stmt, ast.Expr):
            # Function calls like helper(arr), print(...), etc.
            if isinstance(stmt.value, ast.Call):
                return True
        if isinstance(stmt, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            # Assignments with function calls or comprehension
            val = getattr(stmt, "value", None)
            if isinstance(val, (ast.Call, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
                return True
        if isinstance(stmt, ast.If):
            # Check for if __name__ == '__main__': or executable body
            return True
        return False

    @staticmethod
    def _has_yield_in_scope(node: ast.AST) -> bool:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if isinstance(child, (ast.Yield, ast.YieldFrom)):
                return True
            if FunctionIndex._has_yield_in_scope(child):
                return True
        return False

    def _index_scope(
        self,
        body: List[ast.stmt],
        parent_id: str,
        parent_qualname: str,
        parent_scope_type: str,
        conditional: bool = False,
    ):
        SAFE_DECORATORS = {"staticmethod", "classmethod", "property", "cache", "lru_cache"}

        for stmt in body:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                func_name = stmt.name
                qualname = f"{parent_qualname}.{func_name}" if parent_qualname else func_name
                func_id = f"{qualname}@{stmt.lineno}"

                # Detect deferred generators, async functions, and async generators
                has_yield = self._has_yield_in_scope(stmt)
                is_generator = False
                is_async = False
                is_async_generator = False

                if isinstance(stmt, ast.AsyncFunctionDef):
                    if has_yield:
                        func_type = "async_generator"
                        is_async_generator = True
                    else:
                        func_type = "async_function"
                        is_async = True
                else:
                    if has_yield:
                        func_type = "generator"
                        is_generator = True
                    else:
                        func_type = "function"

                decorators: List[str] = []
                for dec in stmt.decorator_list:
                    if isinstance(dec, ast.Name):
                        decorators.append(dec.id)
                    elif isinstance(dec, ast.Attribute):
                        decorators.append(dec.attr)
                    elif isinstance(dec, ast.Call):
                        if isinstance(dec.func, ast.Name):
                            decorators.append(dec.func.id)
                        elif isinstance(dec.func, ast.Attribute):
                            decorators.append(dec.func.attr)

                has_unknown_dec = bool(any(d not in SAFE_DECORATORS for d in decorators))

                if parent_scope_type == "class":
                    if "staticmethod" in decorators:
                        func_type = "static_method"
                    elif "classmethod" in decorators:
                        func_type = "class_method"
                    elif "property" in decorators:
                        func_type = "property"
                    elif not (is_generator or is_async or is_async_generator):
                        func_type = "method"

                params = [arg.arg for arg in stmt.args.args]
                param_annotations: Dict[str, str] = {}
                for arg in stmt.args.args:
                    if arg.annotation and hasattr(ast, "unparse"):
                        param_annotations[arg.arg] = ast.unparse(arg.annotation)

                func_info = FunctionInfo(
                    func_id=func_id,
                    name=func_name,
                    qualified_name=qualname,
                    func_type=func_type,
                    node=stmt,
                    lineno=stmt.lineno,
                    end_lineno=getattr(stmt, "end_lineno", stmt.lineno),
                    col_offset=stmt.col_offset,
                    parent_scope_id=parent_id,
                    scope_type="function",
                    parameters=params,
                    param_annotations=param_annotations,
                    decorators=decorators,
                    is_generator=is_generator,
                    is_async=is_async,
                    is_async_generator=is_async_generator,
                    has_unknown_decorator=has_unknown_dec,
                    is_conditional=conditional,
                )
                self.functions[func_id] = func_info

                # Recurse for nested functions inside this function
                self._index_scope(
                    body=stmt.body,
                    parent_id=func_id,
                    parent_qualname=qualname,
                    parent_scope_type="function"
                )

            elif isinstance(stmt, ast.ClassDef):
                class_name = stmt.name
                class_qualname = f"{parent_qualname}.{class_name}" if parent_qualname else class_name
                class_id = f"class:{class_qualname}@{stmt.lineno}"
                # Recurse for methods inside class
                self._index_scope(
                    body=stmt.body,
                    parent_id=class_id,
                    parent_qualname=class_qualname,
                    parent_scope_type="class"
                )

            else:
                # Compound statements do not open a new scope: callables defined
                # in their suites belong to the current parent, but are bound
                # only on some control-flow paths.
                for suite in iter_compound_suites(stmt):
                    self._index_scope(
                        body=suite,
                        parent_id=parent_id,
                        parent_qualname=parent_qualname,
                        parent_scope_type=parent_scope_type,
                        conditional=True,
                    )

    def _detect_locals_and_shadowing(self):
        """Walks each function body to discover local variable assignments and detect name shadowing."""
        known_function_names = set(self.name_to_funcs.keys())

        for func_info in self.functions.values():
            if func_info.func_id == "<module>":
                # For module level, assignments create module-level variables
                for stmt in self.module_statements:
                    for target in self._extract_assignment_targets(stmt):
                        func_info.local_variables.add(target)
                        if target in known_function_names:
                            func_info.shadowed_names.add(target)
                continue

            node = func_info.node
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue

            # Parameters are local variables
            for p in func_info.parameters:
                func_info.local_variables.add(p)
                if p in known_function_names:
                    func_info.shadowed_names.add(p)

            # Discover assigned variables within function body (not in nested
            # defs, classes or lambdas, including those inside compound suites)
            for child in iter_scope_nodes(node.body):
                if isinstance(child, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.For)):
                    for target in self._extract_assignment_targets(child):
                        func_info.local_variables.add(target)
                        if target in known_function_names:
                            func_info.shadowed_names.add(target)

    def _extract_assignment_targets(self, node: ast.AST) -> List[str]:
        targets: List[str] = []
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    targets.append(t.id)
        elif isinstance(node, ast.AnnAssign):
            if isinstance(node.target, ast.Name):
                targets.append(node.target.id)
        elif isinstance(node, ast.AugAssign):
            if isinstance(node.target, ast.Name):
                targets.append(node.target.id)
        elif isinstance(node, ast.For):
            if isinstance(node.target, ast.Name):
                targets.append(node.target.id)
        return targets

    def resolve_call(
        self, caller_id: str, call_node: ast.Call
    ) -> Tuple[Optional[FunctionInfo], Optional[str]]:
        """Resolves an ast.Call node from the caller's context to a target FunctionInfo or returns an unresolved reason."""
        caller = self.functions.get(caller_id)
        if caller is None:
            return None, "unknown_caller"

        # Case 1: Direct name call: func(...)
        if isinstance(call_node.func, ast.Name):
            callee_name = call_node.func.id

            # Check if name is shadowed by a local variable or parameter
            if callee_name in caller.shadowed_names:
                return None, f"shadowed_name:{callee_name}"

            # Check for direct self recursion
            if caller.name == callee_name and caller.func_id != "<module>":
                return caller, None

            # Check for nested functions defined directly inside caller
            # (including inside its if/loop/with/try/match suites)
            children = [
                f for f in self.functions.values()
                if f.parent_scope_id == caller_id and f.name == callee_name
            ]
            if len(children) > 1 and any(c.is_conditional for c in children):
                # e.g. different definitions in the if and else branches: which
                # one is bound depends on runtime control flow.
                return None, f"ambiguous_candidates:{callee_name}"
            if children:
                return children[0], None

            # Look up in module level functions
            candidates = self.name_to_funcs.get(callee_name, [])
            if len(candidates) == 1:
                return candidates[0], None
            elif len(candidates) > 1:
                # Disambiguate if one is a sibling in same scope
                same_scope = [c for c in candidates if c.parent_scope_id == caller.parent_scope_id]
                if len(same_scope) == 1:
                    return same_scope[0], None
                return None, f"ambiguous_candidates:{callee_name}"

            # Known Python built-ins
            if callee_name in BUILTIN_OPERATIONS:
                return None, f"builtin:{callee_name}"

            return None, f"unresolved_external:{callee_name}"

        # Case 2: Method call: self.method(...) or cls.method(...)
        elif isinstance(call_node.func, ast.Attribute):
            attr_name = call_node.func.attr
            if isinstance(call_node.func.value, ast.Name) and call_node.func.value.id in ("self", "cls"):
                # Method call within class
                if caller.parent_scope_id and caller.parent_scope_id.startswith("class:"):
                    for candidate in self.functions.values():
                        if candidate.parent_scope_id == caller.parent_scope_id and candidate.name == attr_name:
                            return candidate, None
                return None, f"unresolved_method:{attr_name}"

            return None, f"dynamic_dispatch:{attr_name}"

        return None, "dynamic_call_expression"


BUILTIN_OPERATIONS: Set[str] = {
    "len", "range", "enumerate", "zip", "min", "max", "sum", "sorted",
    "reversed", "map", "filter", "any", "all", "abs", "round", "int",
    "float", "str", "bool", "list", "dict", "set", "tuple", "print",
    "next", "iter", "hash", "ord", "chr", "id", "repr"
}
