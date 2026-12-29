# Reference Optimization Notes — Order #22938 / Bid #83107 (`browser-style-incremental-invalidation-22938`)

## Architecture Implemented in `solution/engine.py`

1. **Rightmost-Compound Rule Index (`RuleIndex` / SelectorMap)**:
   - Indexes every compiled CSS selector clause into exactly one primary lookup bucket by its rightmost (subject) compound's most selective positive key: `#id` → rarest `.class` (by stylesheet frequency) → `[attr]` → `tag` → `universal`.
   - Guarantees zero duplicate candidate evaluations per dirty node while preserving exact CSS specificity `(a, b, c)` + stylesheet source order tie-breaking (`(specificity, rule_index, clause_index)`).

2. **Combinator-Driven Blink/Servo-Style Invalidation Sets (`FeatureInvalidation` & `TargetFilter`)**:
   - Compiles each non-rightmost selector compound (`C_0 .. C_{k-1}`) into directional invalidation filters keyed by every feature (including features inside `:not(...)`):
     - `child_filter`: direct `>` (even followed by `+`/`~`) scans only direct children, never grandchildren.
     - `descendant_filter`: descendant ` ` (or nested `>`) scans only the mutated node's subtree and marks only nodes matching the rightmost subject filter (e.g., `.badge`).
     - `sibling_filter` / `sib_desc_filter`: adjacent `+` bounds scans to exact `max_adj` following siblings; general `~` scans only following siblings matching the subject filter (and sibling-descendant chains like `.a + .b .c` or `.a ~ .b > .c`).
   - Handles structural pseudo-class invalidation (`:first-child`, `:last-child`, `:nth-child(an+b)`) and `+`/`~` updates on `insert_child`, `remove_node`, and `move_node` (including cross-parent subtree reparenting and same-parent sibling reordering).
   - Cross-syncs `id`/`class` mutations with `[id...]`/`[class...]` attribute invalidations and short-circuits no-op or unreferenced mutations with zero selector work.

3. **Scoped `O(depth)` Ancestor Dirty-Bit Traversal (`has_dirty_descendant`)**:
   - Marking a node dirty propagates `has_dirty_descendant = True` only along its ancestor chain (`O(depth)`), stopping at the first already-marked ancestor.
   - Top-down style recalculation skips every clean subtree in `O(1)`, completely eliminating full-tree `O(N)` traversal.

4. **Cached Author Declarations & Inherited-Value Early-Stop**:
   - Caches matched `author_normal` and `author_important` declaration maps per node so `set_inline_style` recomputes styles in `O(1)` with **zero** selector checks.
   - Tracks exact changed inherited keys (`color`, `font-size`, `direction`, `visibility`, and custom `--*` variables including removal); propagation down a subtree performs zero selector checks and **early-stops immediately** at any child that explicitly overrides the changed inherited properties (unless declared `inherit`).
