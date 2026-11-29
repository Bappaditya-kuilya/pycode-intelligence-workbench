# Phase 1B Metrics: Contracts and Integration Status

**Specification family:** Stage 0.7 metric contract and Stage 1.0.2 architecture contract.  
**Canonical repository baseline:** `main`, `e298ebba14b69a5c494e4b07308d3bd40aae1cd5` (post-Phase 1C PR #27 integration).
**Phase 1B.2 merged integration baseline:** `main`, `c26fdd36837bc0782c9e840b370f478e306857a2` (Unit 6, `64adf3d256f04ff43796b933875887b2f34d3179` via PR #26).

## 1. Phase 1B.2 completion and integration status

All six implementation units of Phase 1B.2 are completed, verified, and merged into the public `main` branch:
1. Unit 1: Pydantic Schemas & Data Contracts (`b703dec`)
2. Unit 2: Canonical Scope Discovery Adapter (`4d86c3b`)
3. Unit 3: Structural AST Metrics Engine (`c24c223`)
4. Unit 4: AST-Normalized Halstead Complexity Engine (`4bc88f6`)
5. Unit 5: Correlation Engine & Project Metrics Aggregation (`84ae157`)
6. Unit 6: Unified Metrics Pipeline Integration & API Service Wiring (`64adf3d`)

The unified metrics pipeline (`backend/app/analyzers/metrics_pipeline.py`) coordinates canonical scope discovery, structural metrics, Halstead analysis, procedural CFGs, and statistical correlation, and is integrated directly into `ComplexityAnalyzer.analyze()`. The API response dynamically populates `AnalyzeResponse.scope_metrics` and `AnalyzeResponse.project_metrics`.

## 2. Component inventory

| Component | Source module | Status |
|---|---|---|
| Metrics Pydantic schemas | `backend/app/schemas/metrics.py` | Implemented & merged |
| Canonical scope discovery | `backend/app/analyzers/scope_discovery.py` | Implemented & merged |
| Structural AST metrics | `backend/app/analyzers/structural_analyzer.py` | Implemented & merged |
| AST-normalized Halstead analysis | `backend/app/analyzers/halstead_analyzer.py` | Implemented & merged |
| Control Flow Graph / cyclomatic | `backend/app/analyzers/cfg_builder.py` | Implemented & merged |
| Correlation engine | `backend/app/analyzers/correlation_engine.py` | Implemented & merged |
| Project metrics aggregation | `backend/app/analyzers/project_summary.py` | Implemented & merged |
| Unified metrics orchestration | `backend/app/analyzers/metrics_pipeline.py` | Implemented & merged |
| Phase 1B.2 API response population | `backend/app/analyzers/complexity_analyzer.py` | Integrated & merged |
| Phase 1C frontend visualization | `frontend/components/metrics/`, `frontend/types/` | Implemented & merged (Phase 1C Units 1–4 via PR #27; see [Phase 1C Guide](phase-1c-frontend-integration.md)) |

## 3. Canonical scope contract

The canonical scope categories are:

- `module`
- `function`
- `method`
- `class_body`

Scope discovery is deterministic and emits lexical preorder: parent scopes before nested children, with siblings in source order. The module identifier is `<module>`. Callable identifiers are derived from `FunctionIndex`; class-body identifiers use the `class_body:<qualified-name>@<line>` convention. Async functions use the same public function/method categories rather than introducing another scope type.

Downstream analyzers must join by canonical `scope_id`; they must not independently invent a competing scope inventory or reorder the canonical output.

### Callables defined inside compound statements

Compound statements do not open a new scope, so a `def`, `async def` or `class` inside one of their suites belongs to the enclosing module, function or class. The supported suites are `if`/`elif`/`else`, `for`/`async for`/`while` (including their `else`), `with`/`async with`, `try`/`except`/`except*`/`else`/`finally` and `match` cases. `FunctionIndex` and scope discovery walk the same suites through the shared `iter_compound_suites()` helper, so both list the same scopes.

- **Identity and parent:** a callable in a suite gets the same qualified name it would have outside the suite, for example `outer.helper@<line>`. Its parent is the enclosing scope, and a `def` inside a suite of a class body is still a `method`. The line number keeps alternative definitions in different branches distinct.
- **Separate scope:** its body is analysed as its own scope. Names it assigns are its own locals and never shadow names in the enclosing scope.
- **`is_conditional`:** the call-graph function record sets `is_conditional: true` when the definition sits in such a suite, so it is bound only on some control-flow paths.
- **Binding rules:** when the enclosing scope defines only one callable with that name, a call resolves to it, even from outside the branch, because no other target is possible. When the scope defines several same-named callables and at least one of them is conditional (for example `def helper` in both the `if` and the `else` branch), the call is reported as unresolved with the reason `ambiguous_candidates:<name>`. The analyzer does not pick one silently.

## 4. Structural AST metrics

The structural analyzer measures source-AST properties per canonical scope, including statement counts, direct top-level statements, AST node count/depth, control-nesting depth and selected control/statement properties.

Important contract distinctions:

- Structural scope ownership is not interchangeable with Halstead token ownership.
- AST expression-context nodes (`Load`, `Store`, `Del`) and `TypeIgnore` are excluded from structural node counts/depth according to the accepted contract.
- Scope-root depth is one.
- Child callable/class bodies are pruned from the parent scope's owned subtree; the declaration itself remains part of the parent where specified.
- Control-nesting depth is not raw AST depth.
- A flat `elif` chain is distinguished from a nested `else: if` using source coordinates. If required coordinates are missing, the analyzer reports its fallback diagnostic rather than silently pretending the distinction was exact.

The authoritative implementation is `structural_analyzer.py`; schema fields and validators are in `schemas/metrics.py`. The Stage 0.7 acceptance fixtures define exact expected counts.

## 5. Halstead metrics

The analyzer produces normalized operator/operand inventories and computes the standard derived quantities where their dependencies are available:

- Vocabulary: `eta = eta1 + eta2`.
- Program length: `N = N1 + N2`.
- Volume: `V = N * log2(eta)` when vocabulary is defined.
- Difficulty: `D = (eta1 / 2) * (N2 / eta2)` when the operand denominator is defined.
- Effort: `E = D * V` when both dependencies are available.
- Estimated time: `T = E / 18` under the adopted Stroud-number convention.
- Estimated delivered bugs: `B = V / 3000` under the adopted heuristic.

`T` and `B` are model-derived estimates, not measured developer time or actual defect counts. Undefined formulas remain explicitly undefined; do not coerce them to zero.

The syntax coverage states are:

- `FULL`: no unclassified syntax records.
- `PARTIAL`: one or more unclassified syntax records while the scope structure remains supported.
- `UNCLASSIFIED_SYNTAX`: unsupported scope structure with at least one unclassified syntax record.

Coverage status and mathematical availability are separate concepts. Consult `halstead_analyzer.py`, `schemas/metrics.py` and `test_halstead_metrics.py` for token classification, ownership and exact edge cases.

## 6. CFG and cyclomatic metrics

The CFG builder constructs a static graph with basic blocks and typed control-flow edges, and tracks graph reachability. It does not execute a function or prove that a path is feasible for a given runtime input.

The accepted graph cyclomatic formula is:

`M_graph = E_reachable - N_reachable + 2P`

where `P` is the number of connected components in the reachable graph model. Decision cyclomatic complexity is defined by the accepted decision inventory:

`M_decision = 1 + sum(pi_i)`

A scope's output must retain the status/limitations accompanying the score:

- `COMPLETE`: complete under the supported CFG model; the accepted graph score and risk-rank rules apply.
- `PARTIAL`: model limitations remain; output is provisional and must not receive an unqualified risk rank.
- `UNSUPPORTED`: numeric score and risk rank remain unavailable.

Partial support must never be disguised as complete CFG semantics. Static reachability is not runtime test coverage.


### Match/case CFG convention

A `match` subject is represented once in a subject block. Each case has a source-ordered
pattern-test block: a successful pattern edge enters that case (or its guard), while a
failed pattern edge tries the next case. A guard has a true edge to its body and a false
edge to the next case. Case bodies that fall through converge at a shared match join;
`return`, `raise`, `break` and `continue` retain their existing abrupt-transfer edges.

The decision inventory uses an explicit convention: each refutable case contributes
one `match_case` decision, each guard contributes one `match_guard` decision, and an
OR pattern counts as one case predicate rather than one decision per alternative. An
irrefutable capture or wildcard has no pattern-failure edge and contributes no
`match_case` decision. The decision score remains `M_decision = 1 + sum(pi_i)`.

Pattern tests are opaque static predicates. The CFG does not evaluate subject
expressions, resolve dynamic value/class patterns, execute user-defined matching
behavior, or model capture side effects. Such scopes therefore retain a `PARTIAL`
status and a diagnostic limitation; the edges describe possible structural transfers,
not observed runtime paths. Unknown future pattern AST forms are explicitly reported
as opaque unsupported pattern forms.

## 7. Correlation contract

Exactly five dimensions are approved:

1. `cyclomatic_vs_statement_count`
2. `cyclomatic_vs_ast_depth`
3. `cyclomatic_vs_control_nesting_depth`
4. `cyclomatic_vs_halstead_volume`
5. `cyclomatic_vs_halstead_effort`

The eligible base population consists of procedural scopes (`function` and `method`) with `cyclomatic_status == COMPLETE`. Modules, class bodies and non-complete CFG scopes are excluded.

Structural dimensions require a finite structural value and finite cyclomatic value. They are not gated by Halstead coverage. Halstead volume/effort dimensions additionally require `syntax_coverage_status == FULL` and a corresponding finite metric value. Each dimension retains its own matched sample.

The engine calculates Pearson `r` and Spearman `rho`; tied Spearman values use average fractional ranks. Status rules:

- `n < 3`: `INSUFFICIENT_SAMPLE`.
- `n >= 3` with zero variance in either variable: `ZERO_VARIANCE`.
- `n >= 3` with non-zero variance: `DESCRIPTIVE_ONLY`.

The result is descriptive co-variation only. Do not claim statistical significance, causal relationships or prediction of runtime performance.

## 8. Project summary denominators

The project summary must retain distinct eligible populations and denominators:

| Summary values | Denominator / eligibility |
|---|---|
| Average statement count, AST depth and control-nesting depth | All procedural scopes (`function` and `method`) |
| Average cyclomatic complexity | COMPLETE procedural scopes with finite cyclomatic values (`cyclomatic_evaluated_scopes`) |
| Average Halstead volume | FULL-coverage procedural scopes with finite volume (`halstead_volume_evaluated_scopes`) |
| Average Halstead effort | FULL-coverage procedural scopes with finite effort (`halstead_effort_evaluated_scopes`) |
| Partial-coverage volume/effort diagnostics | Separate partial-coverage populations and denominators |
| Unclassified syntax | Separate `unclassified_syntax_scopes` population |

Finite zero is a valid value. NaN and positive/negative infinity are excluded from numerical means and denominators. Undefined values remain unavailable, not zero.

Do not add project-wide sums of Halstead vocabulary/length, weighted Halstead totals or invented aggregate scores unless a reviewed specification explicitly defines them.

## 9. Persistence and frontend boundaries

Under Stage 1.0.2, Phase 1B.2 `scope_metrics` and `project_metrics` are computed dynamically and are not persisted in the existing `analysis_results` table. Historical retrieval therefore does not provide those fields from stored records. Any persistence change requires an explicit architecture decision and migration plan.

Frontend integration is completed across Phase 1C Units 1–4 and merged into `main` via PR #27:
- Unit 1: `MetricsOverview` and `ScopeMetricsTable`
- Unit 2: `ScopeInspector`
- Unit 3: `ProjectCorrelationSection`
- Unit 4: End-to-end workspace UX refinement and responsive multi-viewport integration

For complete component specifications and architectural documentation, see [Phase 1C Frontend Metrics Integration Architecture](phase-1c-frontend-integration.md).

## 10. Evidence and tests

Primary source modules:

- `backend/app/schemas/metrics.py`
- `backend/app/analyzers/scope_discovery.py`
- `backend/app/analyzers/structural_analyzer.py`
- `backend/app/analyzers/halstead_analyzer.py`
- `backend/app/analyzers/cfg_builder.py`
- `backend/app/analyzers/correlation_engine.py`
- `backend/app/analyzers/project_summary.py`

Relevant test modules:

- `backend/tests/test_metrics_schemas.py`
- `backend/tests/test_scope_discovery.py`
- `backend/tests/test_structural_metrics.py`
- `backend/tests/test_halstead_metrics.py`
- `backend/tests/test_cfg_builder.py`
- `backend/tests/test_cfg_control_flow.py`
- `backend/tests/test_cfg_cyclomatic.py`
- `backend/tests/test_correlation_engine.py`
- `backend/tests/test_project_metrics_summary.py`

The Unit 6 integration test module `test_metrics_pipeline_integration.py` (37 tests) and `metrics_pipeline.py` were formally accepted at commit `64adf3d256f04ff43796b933875887b2f34d3179` and merged into `main` via PR #26.
