# Scoring Rubric (`rubric.md`) — `browser-style-incremental-invalidation-22938` (Order #22938 / Bid #83107)

100% executable via `tests/runner.py` and `verify.py`, synced with `RUBRIC.md`, `tests/weights.json`, and 9 hard blocking criteria (`BLOCKING.md`).

| Dimension | Weight (100 pts) | Executable Check | Pass Threshold |
| :--- | ---: | :--- | :--- |
| **1. Correctness** | **35 pts** | Field-by-field verification after every mutation batch against independent clean-room full-tree oracle (`tests/oracle.py`) across **34 correctness cases** (`core` 15 [50%], `edge` 15 [40%], `legacy` 4 [10%]) explicitly covering ancestor class toggle (`切换祖先类`), sibling insertion (`兄弟插入`), subtree reparenting (`子树重挂`), inherited override (`继承覆盖`), same-specificity source order (`同优先级规则顺序`), and consecutive undo (`连续撤销`), with minimal mutation prefix & first differing node diagnostics on any failure | 34/34 PASS, 0 correctness blockers |
| **2. Performance** | **25 pts** | **10 deterministic seeded large-tree benchmarks** (`1,800–2,500` nodes, `60–160` rules) + 250-vs-2,500 sublinear scaling check (`tests/runner.py`) + 5-round interleaved benchmark with warm-up & `tracemalloc` (`tests/benchmark.py` → `bench.csv`). Enforces total rule-matching attempts **including `index_maintenance_ops` `< 20%` of full recompute** on localized multi-branch updates, inherited-value early-stop, scoped invalidation sets, and global root theme toggle propagation integrity. *(Wall-clock timing comparisons are same-machine only; deterministic work counts are primary reproducible gates.)* | 10/10 perf cases + scaling gate PASS, 0 perf blockers |
| **3. Code Quality & Complexity** | **15 pts** | AST audit (`evaluate_code_quality`): stdlib-only imports, zero bare `except:`, zero hidden-test cheat literals, zero dynamic `eval`/`exec`/`__import__`, modular decomposition (`>= 10` functions/methods), bounded max cyclomatic complexity (`<= 30`), zero stray debug prints | `>= 0.85` (reference: `1.00`) |
| **4. Test Quality** | **15 pts** | 8/8 baseline smoke tests (`starter/test_base.py`) pass on candidate + determinism/reproducibility across repeated runs (`B7`) + anti-cheat counter integrity (`B5`) + global root theme toggle integrity + consecutive undo integrity; benchmark-level verification additionally enforces 20/20 `solution/test.py` self-tests and **10/10 (100%)** semantic/counter-tampering/performance mutation kill rate (`tests/mutation.json`) | `1.00` (all 5 checks + 10/10 mutants killed in `verify.py --all`) |
| **5. Modification Scope** | **5 pts** | Unified diff & workspace scope check (`evaluate_modification_scope`): single target `engine.py`, zero test/harness/counter tampering, non-empty diff vs `starter/engine.py`, bounded line count (`<= 1800`), preserved `StyleEngine` (`compute_initial`, `apply_mutations`) and `run(payload)` | `1.00` required |
| **6. Code Style** | **5 pts** | AST + lexical PEP 8 audit (`evaluate_code_style`): zero tabs, zero trailing whitespace, max line length `<= 140`, module docstring, zero unused imports, `from __future__ import annotations` | `>= 0.80` (reference: `1.00`) |

## Execution Commands

```bash
python3 verify.py --all --report-out evidence/report.json
bash tests/test.sh solution
```
