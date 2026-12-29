# Isolated Blind Model Trial — Order #22938 / Bid #83107

- **Model / Runner**: Antigravity Isolated Blind Subagent (Gemini series, `TypeName=self`, `Model=inherit`)
- **Subagent Session ID**: `8a0ff6129a1ebf866cc5d84a1fa42526`
- **Isolation Boundary**: Executed exclusively inside `/tmp/blind_trial_22938` containing ONLY `instruction.md`, `task.md`, and `starter/*` (zero access to `solution/`, `answer/`, `tests/`, `verify/`, `RUBRIC.md`, or `verify.py`).
- **Scoring Integrity**: Unedited candidate `trial/engine.py` evaluated verbatim via offline `--network=none` Docker image `b6-22938:latest` and host verifier.

---

# Engineering Notes — Order #22938 Incremental Style Engine

## Architecture Summary (`starter/engine.py`)

Replaced the baseline `O(N * R)` full-tree recomputation on every `apply_mutations()` call with a Blink/Servo-inspired incremental style invalidation engine using Python 3.12 standard library only:

1. **Rightmost-Compound `SelectorMap` + Precomputed Cascade Rank**:
   - Each `StyleClause` is assigned a unique deterministic `cascade_rank` matching `(specificity, rule_index, clause_index)` and placed into **exactly one** rightmost-compound bucket in selectivity order: `#id` → rarest `.class` (by DOM + rule frequency, lexicographic tie-break) → exact `[attr=val]` → rarest `[attr]` → `tag` → `:first-child` / `:last-child` → `universal`.
   - Single-bucket assignment guarantees zero duplicate candidate evaluations per node without per-node deduplication sets.
   - **Exact Deterministic Ancestor Feature Bitset**: Positive features (`tag`, `#id`, `.class`, `[attr]`) of pure-ancestor compounds (all trailing combinators in `{" ", ">"}`) are encoded into a collision-free Python `int` bitmask (`clause.ancestor_mask`). During DFS, each ancestor ORs its bits into `ancestor_bits`; after checking the rightmost compound (`selector_checks += 1`), `_match_complex` fast-rejects unmatched ancestor chains in `O(1)` without walking parent pointers.

2. **Combinator-Driven `_InvalidationSet` & Tracked Descendant Index**:
   - Every mutable feature (`id`, `class`, `attr`) and structural pseudo (`:first-child`, `:last-child`, `:nth-child(a, b)`) across all compounds — including features inside `:not(...)` — compiles into an `_InvalidationSet` partitioning all combinator tails into: self, direct children, proper descendants, exact `+m` adjacent siblings, general `~` following siblings, and chained sibling-child / sibling-descendant scopes (`+ .b > .c`, `+ .b .c`, `~ .b > .c`, `~ .b .c`).
   - Non-self scopes carry a rightmost-compound `_TargetFilter` (`#id`, rarest `.class`, `[attr]`, `tag`, or wildcard), provably sound across arbitrary multi-mutation batches.
   - Descendant invalidations dynamically choose between a tracked live-node reverse index (`_nodes_by_id/class/attr/tag`, using `O(1)` membership when anchored at `root`) and a pruned subtree DFS based on `anchor.subtree_size`.

3. **Scoped Structural Mutation Invalidation (`insert_child`, `remove_node`, `move_node`)**:
   - Inserted/moved subtrees use a single `subtree_dirty` flag (avoiding redundant per-descendant ancestor walks).
   - Sibling invalidations precisely target only affected positions: index `0`/`1` for `:first-child`, tail index for `:last-child`, tight analytic bounds for `:nth-child(a, b)` (O(1) for `a=0` and `a=1`, bounded for `a<0`), exact `+1..+m` distance maps (`_adj_position_inval`) for chained `+` combinators, and compound-gated `_general_sib_triggers` for `~` (evaluated pre-detach on remove/move and post-attach on insert/move).
   - Bidirectional `id`/`class` ↔ `attrs["id"]`/`attrs["class"]` syncing triggers both token and attribute invalidation (including class-order changes for `[class="b a"]`).

4. **Scoped `O(depth)` Dirty Traversal, Cached Author Declarations & Inherited Early-Stop**:
   - Marking a node dirty updates `has_dirty_descendant` and `dirty_children` up to the first already-dirty ancestor (`O(depth)`), enabling DFS to skip clean subtrees and clean siblings even on wide parents.
   - Each `DOMNode` caches `cached_author_normal`, `cached_author_important`, `cached_specified_inherited`, and `cached_custom_vars`.
   - `set_inline_style` sets only `style_dirty` (`rules_evaluated == 0`, `selector_checks == 0`), recomputing the cascade directly from cached author declarations.
   - Inherited deltas (`color`, `font-size`, `direction`, `visibility`, `--*`, and `"inherit"`) propagate only changed keys; clean children whose `cached_specified_inherited` explicitly overrides all changed keys (or whose value is unchanged) early-stop without restyling or descending into clean subtrees. `computed_style` dicts are never mutated in place so historical batch snapshots remain intact.

5. **Honest Metric Accounting & Determinism**:
   - `selector_checks` counts every compound match attempted (`>= rules_evaluated`); `rules_evaluated` counts every `(node, clause)` evaluation attempted; `nodes_restyled` counts every live node whose style was recomputed; `invalidated_nodes` counts distinct live dirty nodes; `index_maintenance_ops` honestly counts invalidation queries, traversal/filtering visits, ancestor dirty-bit updates, sibling reindexing, and tracked-index/subtree-size updates.
   - All maps/sets that affect traversal order use deterministic sorted tuples or insertion-ordered `dict`s (`PYTHONHASHSEED`-independent).

## Verification & Benchmark Highlights

- `starter/test_base.py`: **8/8 passing**.
- `test_self.py`: **10/10 passing**, including:
  - 300-batch randomized differential fuzz suite (1–4 mixed ops/batch across all 10 ops, all combinators, `:not(...)`, structural pseudos, attrs, inline styles, and custom vars) matching an independent full-tree oracle 100% bit-for-bit.
  - Cross-`PYTHONHASHSEED` subprocess determinism verification.
- **2,221-node multi-branch tree (20 branches × 18 cards, 84 rules / 85 clauses)** vs full-tree recompute (`188,785` rules_evaluated, `263,645` selector_checks per batch):
  - Localized leaf class toggle: `rules+maint = 0.02%`, `checks+maint = 0.01%` (`0.10 ms`)
  - Localized card `.active` toggle (`+`, `>`, `+ ...`): `rules+maint = 0.03%`, `checks+maint = 0.03%` (`0.19 ms`)
  - Localized branch `.open` toggle: `rules+maint = 0.32%`, `checks+maint = 0.28%` (`0.66 ms`)
  - Localized sibling insert (end / front): `rules+maint = 0.03% / 0.15%`, `checks+maint = 0.02% / 0.12%`
  - Leaf `set_inline_style`: `rules_evaluated = 0`, `selector_checks = 0`, `nodes_restyled = 1` (`0.07 ms`)
  - Root `color` change with 18/20 branches overriding `color`: `nodes_restyled = 223` (10% of tree via early-stop), `rules_evaluated = 0` (`0.52 ms`)
  - Global root `.theme-dark` toggle: `rules+maint = 0.12%`, `checks+maint = 0.16%` (`3.58 ms`)
  - Sublinear scaling (`250` → `2,500` nodes): near `O(1)` (`<= 1.2x` on fixed stylesheet, `< 2.0x` even when scaling rules 3x alongside DOM 10x).
