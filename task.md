# 样式引擎增量失效，减少全树选择器匹配（Order #22938 / Bid #83107）

## Overview

You are given a functionally correct Python 3.12 browser CSS style engine (`starter/engine.py`) that passes all 8 baseline tests in `starter/test_base.py`. However, on every DOM mutation batch (`apply_mutations`), the baseline naively re-evaluates **every CSS rule against every node in the entire DOM tree** (`nodes_restyled == N`, `rules_evaluated == N * R`, `selector_checks == O(N * R)`).

Optimize **`engine.py`** (Python 3.12 standard library only) using genuine browser-engine incremental invalidation techniques (rightmost-key rule indexing, combinator-driven invalidation sets, scoped ancestor dirty-bit propagation, cached author declarations, and inherited-value early-stop) while preserving 100% bit-for-bit style equivalence with full-tree recomputation across all mutations.

## Public API & Payload Contract

`engine.py` MUST preserve both `StyleEngine` and `run(payload: dict) -> dict` as well as CLI execution (`python3 engine.py sample.json`):

- `StyleEngine(dom: dict, rules: list[dict])`:
  - `compute_initial() -> {"computed_styles": {node_id: {prop: val}}, "metrics": {...}}`
  - `apply_mutations(mutations: list[dict]) -> {"computed_styles": {node_id: {prop: val}}, "metrics": {...}}`
- `run(payload: dict) -> dict`:
  - Input: `{"dom": {...}, "rules": [{"selector": str, "declarations": {prop: val}}], "batches": [[...mutations...], ...], "include_batch_styles": true}`
  - Output:
    ```json
    {
      "status": "ok",
      "node_count": 9,
      "rule_count": 9,
      "initial": {"computed_styles": {}, "metrics": {}},
      "batches": [{"batch_index": 0, "metrics": {}, "computed_styles": {}}],
      "final_styles": {},
      "summary": {
        "total_selector_checks": 0,
        "total_nodes_restyled": 0,
        "total_rules_evaluated": 0,
        "total_invalidated_nodes": 0,
        "total_index_maintenance_ops": 0,
        "total_batch_elapsed_ms": 0.0
      }
    }
    ```
  - `summary` aggregates incremental batch metrics (excluding `initial`).
  - `node_count` is the final live DOM node count; `rule_count` is `len(rules)`.

### DOM Node Schema
Each node dict in `dom` (and `insert_child.node`) contains:
- `node_id` (`str`, required, unique immutable handle used for `computed_styles` and mutation targets)
- `tag` (`str`, lowercased, default `"div"`)
- `id` (`str | None`, optional HTML `#id`, synced bidirectionally with `attrs["id"]`)
- `classes` (`list[str] | str`, optional class tokens deduplicated preserving order, synced bidirectionally with `attrs["class"]`)
- `attrs` (`dict[str, str]`, optional HTML attributes with lowercased keys)
- `inline_style` (`dict[str, str]`, optional inline CSS declarations supporting `!important`)
- `children` (`list[dict]`, optional ordered child nodes)

## Supported CSS Subset

1. **Simple & Compound Selectors**:
   - Universal `*` (`(0, 0, 0)`), tag/type `div` (`(0, 0, 1)`), ID `#id` (`(1, 0, 0)`), class `.class` (`(0, 1, 0)`).
   - Attribute selectors (`(0, 1, 0)`): `[attr]`, `[attr=val]`, `[attr~=val]` (empty or whitespace-containing `val` never matches), `[attr^=val]` (empty `val` never matches); supports single/double-quoted or unquoted values.
   - Structural pseudo-classes (`(0, 1, 0)`): `:first-child`, `:last-child`, `:nth-child(an+b)` supporting `odd`, `even`, integer `k`, `n`, `-n+k`, `an`, `an+b`, `an-b`. Root node (`parent is None`) acts as sole child (`1` of `1`).
   - Negation `:not(simple)`: specificity equals the inner selector's specificity (CSS Selectors Level 3/4).
   - Compound selectors (e.g., `li.item[data-role="nav"]:not(.disabled):nth-child(2n+1)`).
2. **Combinators & Selector Lists**:
   - Descendant (` `), direct child (`>`), adjacent sibling (`+`), general sibling (`~`), with arbitrary chaining (e.g., `.flag + .group .label`, `.a ~ .b > .c`, `.p > .a + .b`).
   - Comma-separated selector lists (`.btn, #submit`), evaluated as individual clauses with their own specificity and shared source rule order.
3. **Cascade, Specificity, `!important`, Inline Styles & Inheritance**:
   - Precedence (lowest to highest):
     1. Inherited property from parent (or initial root default)
     2. Normal author rules ordered by `(specificity_a, specificity_b, specificity_c, rule_index, clause_index)`
     3. Normal inline styles
     4. `!important` author rules ordered by `(specificity_a, specificity_b, specificity_c, rule_index, clause_index)`
     5. `!important` inline styles
   - Standard property names are lowercased; custom `--*` variables are case-sensitive.
   - Inherited properties:
     - Built-in defaults at root: `color: "black"`, `font-size: "16px"`, `direction: "ltr"`, `visibility: "visible"`.
     - Custom variables (`--*`): inherit from parent whenever defined on an ancestor; removed from descendants when removed from ancestor unless explicitly overridden.
     - Keyword `"inherit"` on inherited properties (`color`, `font-size`, `direction`, `visibility`, `--*`) explicitly inherits from parent (or root default).
     - All other properties are non-inherited and appear in `computed_styles[node_id]` only when explicitly specified on that node.

## Supported DOM Mutations (10 Operations)

1. `set_class`: `{"op": "set_class", "target": node_id, "value": list[str] | str}`
2. `add_class`: `{"op": "add_class", "target": node_id, "value": str}`
3. `remove_class`: `{"op": "remove_class", "target": node_id, "value": str}`
4. `set_attr`: `{"op": "set_attr", "target": node_id, "name": str, "value": str}` (syncs `id`/`class`)
5. `remove_attr`: `{"op": "remove_attr", "target": node_id, "name": str}` (syncs `id`/`class`)
6. `set_id`: `{"op": "set_id", "target": node_id, "value": str | None}` (syncs `attrs["id"]`)
7. `set_inline_style`: `{"op": "set_inline_style", "target": node_id, "property": str, "value": str | None}` (`None`/empty deletes)
8. `insert_child`: `{"op": "insert_child", "parent": parent_id, "node": {...}, "index": int | None}` (index clamped to `[0, len(children)]`, default append)
9. `remove_node`: `{"op": "remove_node", "target": node_id}` (removes node and its entire subtree; root cannot be removed)
10. `move_node`: `{"op": "move_node", "target": node_id, "new_parent": parent_id, "index": int | None}` (detaches from old parent first, then clamps `index` to `[0, len(new_parent.children)]` and inserts)

All mutations in a batch apply sequentially to the DOM, followed by one batched style recalculation.

## Metrics & Anti-Cheat Accounting

Each `compute_initial()` and `apply_mutations()` returns `metrics`:
- `selector_checks` (`int`): compound-selector evaluations performed during selector matching (`>= rules_evaluated`).
- `rules_evaluated` (`int`): `(node, selector_clause)` evaluations attempted (`>= 0`).
- `nodes_restyled` (`int`): live DOM nodes whose computed style was recomputed (`== N` for `compute_initial()`; `>= actual_changed_nodes` per batch).
- `invalidated_nodes` (`int`): distinct live DOM nodes marked dirty by mutation invalidation (`>= N` for `compute_initial()`; `>= 1` whenever any style changes).
- `index_maintenance_ops` (`int`): work ops spent maintaining/querying invalidation sets, ancestor dirty bits, and sibling indices (`>= 0`).
- `elapsed_ms` (`float`): wall-clock duration measured via `time.perf_counter()`.

## Optimization & Correctness Requirements

- **100% Field-by-Field Correctness**: Every node's computed style after every mutation batch MUST match independent full-tree recomputation, including ancestor class toggles, sibling insertions/removals, subtree reparenting, inherited overrides, same-specificity source order, global root theme toggles, and consecutive undo sequences.
- **Work Reduction (< 20% Total Work Including Index Maintenance)**: On multi-branch trees (1,800–2,500 nodes) with localized updates, `(rules_evaluated + index_maintenance_ops)` and `(selector_checks + index_maintenance_ops)` MUST be strictly `< 20%` of full-tree recompute (targeting `< 1%–5%` on localized leaf/branch/sibling/inline updates), with inherited early-stop skipping overridden subtrees and sublinear scaling from 250 to 2,500 nodes.
- **Constraints**: Python 3.12 stdlib only, edit only `engine.py`, 100% deterministic across repeated invocations (excluding `elapsed_ms`).
