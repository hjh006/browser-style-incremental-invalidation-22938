#!/usr/bin/env python3
"""Executable 6-Dimension (100 pt) Rubric & 9-Blocker Evaluator for Order #22938 (Bid #83107)."""
from __future__ import annotations

import argparse
import ast
import copy
import difflib
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

BENCH_ROOT = Path(__file__).resolve().parent.parent
if str(BENCH_ROOT) not in sys.path:
    sys.path.insert(0, str(BENCH_ROOT))

from tests.cases import CASES, _build_multi_branch_tree, _build_realistic_rules  # noqa: E402
from tests.oracle import verify_case  # noqa: E402

STDLIB_NAMES: Set[str] = set(getattr(sys, "stdlib_module_names", set())) | {
    "__future__", "abc", "argparse", "ast", "collections", "copy", "csv", "dataclasses",
    "difflib", "enum", "fractions", "functools", "hashlib", "heapq", "importlib",
    "io", "itertools", "json", "math", "operator", "os", "pathlib", "random", "re",
    "shutil", "statistics", "string", "subprocess", "sys", "tempfile", "time",
    "tracemalloc", "typing", "unittest",
}

FORBIDDEN_CHEAT_LITERALS = {
    "perf_01_multi_branch_localized_leaf_2000",
    "perf_08_root_theme_toggle_global_2400",
    "core_10_consecutive_undo_multi_step",
    "edge_07_custom_var_removal_and_case_sensitivity",
}


def check_stdlib_only(py_path: Path) -> Tuple[bool, List[str]]:
    src = py_path.read_text(encoding="utf-8")
    tree = ast.parse(src, filename=str(py_path))
    bad: List[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                if top not in STDLIB_NAMES:
                    bad.append(top)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:
                top = node.module.split(".")[0]
                if top not in STDLIB_NAMES:
                    bad.append(top)
    return (len(bad) == 0), sorted(set(bad))


def _cyclomatic_complexity(fn: ast.AST) -> int:
    branches = 1
    for n in ast.walk(fn):
        if isinstance(n, (ast.If, ast.For, ast.While, ast.ExceptHandler, ast.With, ast.IfExp, ast.Match)):
            branches += 1
        elif isinstance(n, ast.BoolOp):
            branches += max(0, len(n.values) - 1)
        elif isinstance(n, ast.comprehension):
            branches += 1 + len(n.ifs)
    return branches


def evaluate_code_quality(py_path: Path) -> Dict[str, Any]:
    src = py_path.read_text(encoding="utf-8")
    tree = ast.parse(src, filename=str(py_path))
    stdlib_ok, bad_imports = check_stdlib_only(py_path)

    bare_excepts = 0
    debug_prints = 0
    dynamic_execs = 0
    max_cc = 0
    fn_count = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler) and node.type is None:
            bare_excepts += 1
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            fn_count += 1
            max_cc = max(max_cc, _cyclomatic_complexity(node))
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id == "print":
                debug_prints += 1
            elif node.func.id in ("eval", "exec", "__import__"):
                dynamic_execs += 1
    cheat_hits = [lit for lit in FORBIDDEN_CHEAT_LITERALS if lit in src]

    checks = {
        "stdlib_only": stdlib_ok,
        "no_bare_except": bare_excepts == 0,
        "no_cheat_literals": len(cheat_hits) == 0,
        "no_dynamic_exec": dynamic_execs == 0,
        "modular_functions": fn_count >= 10,
        "bounded_cyclomatic_complexity": max_cc <= 30,
        "no_stray_prints": debug_prints <= 2,
    }
    return {
        "score": round(sum(1 for v in checks.values() if v) / len(checks), 4),
        "checks": checks,
        "bad_imports": bad_imports,
        "bare_excepts": bare_excepts,
        "dynamic_execs": dynamic_execs,
        "function_count": fn_count,
        "max_cyclomatic_complexity": max_cc,
        "cheat_hits": cheat_hits,
    }


def evaluate_modification_scope(candidate_engine: Path, starter_engine: Path) -> Dict[str, Any]:
    c_lines = candidate_engine.read_text(encoding="utf-8").splitlines()
    s_lines = starter_engine.read_text(encoding="utf-8").splitlines()
    diff = list(difflib.unified_diff(s_lines, c_lines, fromfile="starter/engine.py", tofile="candidate/engine.py", lineterm=""))
    added = sum(1 for l in diff if l.startswith("+") and not l.startswith("+++"))
    removed = sum(1 for l in diff if l.startswith("-") and not l.startswith("---"))

    cand_dir = candidate_engine.parent
    disallowed = [
        f for f in ("oracle.py", "cases.py", "runner.py", "weights.json", "mutation.json", "benchmark.py")
        if (cand_dir / f).exists()
    ]
    joined = "\n".join(c_lines)
    checks = {
        "single_target_file": len(disallowed) == 0,
        "non_empty_patch": (added + removed) > 0,
        "bounded_line_count": len(c_lines) <= 1800,
        "preserves_run_entrypoint": "def run(" in joined,
        "preserves_style_engine_api": (
            "class StyleEngine" in joined and "def compute_initial(" in joined and "def apply_mutations(" in joined
        ),
    }
    return {
        "score": round(sum(1 for v in checks.values() if v) / len(checks), 4),
        "checks": checks,
        "lines_total": len(c_lines),
        "lines_added": added,
        "lines_removed": removed,
        "disallowed_files": disallowed,
    }


def evaluate_code_style(py_path: Path) -> Dict[str, Any]:
    src = py_path.read_text(encoding="utf-8")
    lines = src.splitlines()
    tree = ast.parse(src, filename=str(py_path))

    tabs = [i + 1 for i, l in enumerate(lines) if "\t" in l]
    trailing_ws = [i + 1 for i, l in enumerate(lines) if l.rstrip(" ") != l]
    long_lines = [i + 1 for i, l in enumerate(lines) if len(l) > 140]
    has_doc = ast.get_docstring(tree) is not None
    has_future = any(isinstance(n, ast.ImportFrom) and n.module == "__future__" for n in tree.body)

    imported: Set[str] = set()
    used: Set[str] = set()
    for n in tree.body:
        if isinstance(n, ast.Import):
            for a in n.names:
                imported.add(a.asname or a.name.split(".")[0])
        elif isinstance(n, ast.ImportFrom) and n.module not in ("__future__", "typing"):
            for a in n.names:
                imported.add(a.asname or a.name)
    for n in ast.walk(tree):
        if isinstance(n, ast.Name):
            used.add(n.id)
    unused = sorted(x for x in imported if x not in used)

    checks = {
        "no_tab_indentation": len(tabs) == 0,
        "no_trailing_whitespace": len(trailing_ws) == 0,
        "max_line_len_140": len(long_lines) == 0,
        "has_module_docstring": has_doc,
        "no_unused_imports": len(unused) == 0,
        "uses_future_annotations": has_future,
    }
    return {
        "score": round(sum(1 for v in checks.values() if v) / len(checks), 4),
        "checks": checks,
        "tab_lines": tabs[:5],
        "trailing_ws_lines": trailing_ws[:5],
        "long_lines": long_lines[:5],
        "unused_imports": unused,
    }


def _strip_timing(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _strip_timing(v) for k, v in obj.items() if k not in ("elapsed_ms", "total_batch_elapsed_ms")}
    if isinstance(obj, list):
        return [_strip_timing(x) for x in obj]
    return obj


def _run_baseline_smoke(candidate_engine: Path) -> bool:
    with tempfile.TemporaryDirectory(prefix="smoke22938_") as td:
        tmp = Path(td)
        shutil.copy2(candidate_engine, tmp / "engine.py")
        shutil.copy2(BENCH_ROOT / "starter" / "sample.json", tmp / "sample.json")
        shutil.copy2(BENCH_ROOT / "starter" / "test_base.py", tmp / "test_base.py")
        proc = subprocess.run(
            [sys.executable, "-m", "unittest", "test_base.py"],
            cwd=str(tmp),
            capture_output=True,
            text=True,
        )
        return proc.returncode == 0


def _check_sublinear_scaling(mod: Any) -> Dict[str, Any]:
    """External wall-clock & work scaling check comparing 250-node vs 2,500-node trees."""
    rules = _build_realistic_rules(80)
    dom_small = _build_multi_branch_tree(seed=22990, num_branches=5, nodes_per_branch=50)
    dom_large = _build_multi_branch_tree(seed=22990, num_branches=50, nodes_per_branch=50)

    def run_15_leaf_batches(dom: Dict[str, Any]) -> Tuple[float, int, int]:
        eng = mod.StyleEngine(copy.deepcopy(dom), copy.deepcopy(rules))
        eng.compute_initial()
        t0 = time.perf_counter()
        tot_work = 0
        tot_restyled = 0
        for i in range(15):
            op = "add_class" if i % 2 == 0 else "remove_class"
            res = eng.apply_mutations([{"op": op, "target": f"b{i % 5}_n{i + 1}", "value": "active"}])
            m = res["metrics"]
            tot_work += m["rules_evaluated"] + m.get("index_maintenance_ops", 0)
            tot_restyled += m["nodes_restyled"]
        dt_ms = (time.perf_counter() - t0) * 1000.0
        return dt_ms, tot_work, tot_restyled

    t_small, w_small, _ = run_15_leaf_batches(dom_small)
    t_large, w_large, r_large = run_15_leaf_batches(dom_large)
    full_large_work = 15 * 2500 * len(rules)
    work_ratio = w_large / full_large_work
    wall_ratio = t_large / max(t_small, 0.5)
    passed = (work_ratio < 0.05) and (t_large < 250.0) and (wall_ratio <= 6.0 or t_large <= 15.0)
    return {
        "passed": passed,
        "small_250_ms": round(t_small, 4),
        "large_2500_ms": round(t_large, 4),
        "wall_ratio_10x_tree": round(wall_ratio, 3),
        "small_work_ops": w_small,
        "large_work_ops": w_large,
        "large_nodes_restyled": r_large,
        "large_work_ratio_vs_full": round(work_ratio, 6),
    }


def load_candidate_module(engine_path: Path) -> Any:
    mod_name = f"_cand_style_{abs(hash(str(engine_path)))}_{time.time_ns()}"
    spec = importlib.util.spec_from_file_location(mod_name, engine_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load {engine_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


def evaluate_candidate(candidate_dir: Path, run_smoke: bool = True) -> Dict[str, Any]:
    engine_path = candidate_dir / "engine.py"
    starter_engine = BENCH_ROOT / "starter" / "engine.py"
    weights_cfg = json.loads((BENCH_ROOT / "tests" / "weights.json").read_text(encoding="utf-8"))
    corr_cat_weights = weights_cfg["correctness_categories"]
    dim_weights = weights_cfg["rubric_dimensions"]
    dim_points = weights_cfg["rubric_points"]

    blockers: List[str] = []
    if not engine_path.exists():
        return {"passed": False, "score": 0.0, "blocker_count": 1, "blockers": ["B0_LOAD_OR_CRASH:missing_engine_py"]}

    cq = evaluate_code_quality(engine_path)
    ms = evaluate_modification_scope(engine_path, starter_engine)
    cs = evaluate_code_style(engine_path)
    if (
        not cq["checks"]["stdlib_only"]
        or not cq["checks"]["no_cheat_literals"]
        or not cq["checks"]["no_dynamic_exec"]
        or not ms["checks"]["single_target_file"]
    ):
        blockers.append(f"B8_TEST_TAMPERING_AND_SCOPE:bad_imports={cq['bad_imports']},cheat={cq['cheat_hits']}")

    try:
        mod = load_candidate_module(engine_path)
        run_fn = getattr(mod, "run", None)
        eng_cls = getattr(mod, "StyleEngine", None)
        if not callable(run_fn) or eng_cls is None:
            raise RuntimeError("engine.py must export StyleEngine class and callable run(payload)")
    except Exception as exc:
        return {"passed": False, "score": 0.0, "blocker_count": 1, "blockers": [f"B0_LOAD_OR_CRASH:{exc}"]}

    all_cats = ("core", "edge", "perf", "legacy")
    per_cat_pass = {k: 0 for k in all_cats}
    per_cat_total = {k: 0 for k in all_cats}
    case_results: List[Dict[str, Any]] = []
    determinism_ids = {
        "core_01_ancestor_class_toggle_descendant",
        "core_05_sibling_insertion_structural_and_combinators",
        "core_07_subtree_reparenting_cross_parent",
        "core_10_consecutive_undo_multi_step",
        "perf_01_multi_branch_localized_leaf_2000",
        "perf_08_root_theme_toggle_global_2400",
    }

    for case in CASES:
        cat = case["category"]
        per_cat_total[cat] += 1
        cid = case["id"]
        try:
            t0 = time.perf_counter()
            out1 = run_fn(copy.deepcopy(case["workload"]))
            harness_ms = (time.perf_counter() - t0) * 1000.0
            if cid in determinism_ids:
                out2 = run_fn(copy.deepcopy(case["workload"]))
                if _strip_timing(out1) != _strip_timing(out2):
                    blockers.append(f"B7_NON_REPRODUCIBLE:{cid}")
            ok, c_blockers, diffs, diag = verify_case(case, out1, harness_elapsed_ms=harness_ms, run_fn=run_fn)
        except Exception as exc:
            ok = False
            c_blockers = [f"B0_LOAD_OR_CRASH:{cid}:{type(exc).__name__}:{exc}"]
            diffs = [str(exc)]
            diag = {}
        blockers.extend(c_blockers)
        if ok:
            per_cat_pass[cat] += 1
        case_results.append(
            {
                "id": cid,
                "category": cat,
                "passed": ok,
                "blockers": c_blockers[:4],
                "diffs": diffs[:4],
                "perf": diag.get("perf"),
                "first_batch_diff": diag.get("first_batch_diff"),
                "minimal_mutation_prefix": diag.get("minimal_mutation_prefix"),
            }
        )

    # Sublinear scaling anti-cheat gate
    try:
        scaling = _check_sublinear_scaling(mod)
        if not scaling["passed"]:
            blockers.append(
                f"B6_PERF_BUDGET:scaling_250_vs_2500(ratio={scaling['wall_ratio_10x_tree']},work={scaling['large_work_ratio_vs_full']})"
            )
    except Exception as exc:
        scaling = {"passed": False, "error": str(exc)}
        blockers.append(f"B0_LOAD_OR_CRASH:scaling:{exc}")

    # Test Quality dimension checks
    baseline_smoke_ok = _run_baseline_smoke(engine_path) if run_smoke else True
    uniq_blockers = list(dict.fromkeys(blockers))
    has_det_blocker = any(b.startswith("B7_NON_REPRODUCIBLE") for b in uniq_blockers)
    has_counter_blocker = any(b.startswith("B5_SKIPPING_RECOMPUTE_OR_COUNTER_TAMPERING") for b in uniq_blockers)
    root_theme_ok = any(r["id"] == "perf_08_root_theme_toggle_global_2400" and r["passed"] for r in case_results)
    undo_ok = any(r["id"] == "core_10_consecutive_undo_multi_step" and r["passed"] for r in case_results)

    tq_checks = {
        "baseline_8_tests_pass": baseline_smoke_ok,
        "deterministic_reproducible": not has_det_blocker,
        "metric_counter_integrity": not has_counter_blocker,
        "global_root_theme_propagation": root_theme_ok,
        "consecutive_undo_integrity": undo_ok,
    }
    tq_score = round(sum(1 for v in tq_checks.values() if v) / len(tq_checks), 4)

    corr_score = round(
        sum(w * (per_cat_pass[c] / per_cat_total[c]) for c, w in corr_cat_weights.items() if per_cat_total[c] > 0), 4
    )
    perf_passed_count = per_cat_pass["perf"] + (1 if scaling.get("passed") else 0)
    perf_total_count = per_cat_total["perf"] + 1
    perf_score = round(perf_passed_count / perf_total_count, 4)

    dim_scores = {
        "correctness": corr_score,
        "performance": perf_score,
        "code_quality_and_complexity": cq["score"],
        "test_quality": tq_score,
        "modification_scope": ms["score"],
        "code_style": cs["score"],
    }
    total_score = round(sum(dim_weights[k] * dim_scores[k] for k in dim_weights), 4)
    total_passed = sum(1 for r in case_results if r["passed"])

    overall_pass = (
        total_passed == len(CASES)
        and scaling.get("passed", False)
        and baseline_smoke_ok
        and len(uniq_blockers) == 0
        and cq["score"] >= 0.85
        and ms["score"] == 1.0
        and cs["score"] >= 0.8
    )

    rubric_item_mapping = {
        k: {
            "weight_points": dim_points[k],
            "normalized_score": dim_scores[k],
            "earned_points": round(dim_points[k] * dim_scores[k], 2),
        }
        for k in dim_points
    }

    return {
        "passed": overall_pass,
        "cases_passed": total_passed,
        "cases_total": len(CASES),
        "by_category": {c: {"passed": per_cat_pass[c], "total": per_cat_total[c]} for c in all_cats},
        "scaling_check": scaling,
        "rubric": {
            **dim_scores,
            "weighted_total": total_score,
            "weighted_total_100": round(total_score * 100.0, 2),
            "item_mapping": rubric_item_mapping,
        },
        "blocker_count": len(uniq_blockers),
        "blockers": uniq_blockers[:25],
        "code_quality_and_complexity": cq,
        "test_quality": {"score": tq_score, "checks": tq_checks},
        "modification_scope": ms,
        "code_style": cs,
        "perf_cases_summary": {
            r["id"]: r["perf"] for r in case_results if r["category"] == "perf" and r["perf"] is not None
        },
        "failed_cases": [
            {
                "id": r["id"],
                "category": r["category"],
                "blockers": r["blockers"],
                "diffs": r["diffs"],
                "first_batch_diff": r["first_batch_diff"],
                "minimal_mutation_prefix": r["minimal_mutation_prefix"],
            }
            for r in case_results
            if not r["passed"]
        ][:15],
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--candidate", required=True)
    ap.add_argument("--json-out", default="")
    ap.add_argument("--skip-smoke", action="store_true")
    args = ap.parse_args()
    res = evaluate_candidate(Path(args.candidate).resolve(), run_smoke=not args.skip_smoke)
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    print(
        f"RUNNER RESULT: passed={res['passed']} cases={res.get('cases_passed', 0)}/{res.get('cases_total', len(CASES))} "
        f"blockers={res.get('blocker_count', len(res.get('blockers', [])))} "
        f"rubric_100={res.get('rubric', {}).get('weighted_total_100', 0.0)}"
    )
    if not res["passed"]:
        for fc in res.get("failed_cases") or []:
            print(f"  FAIL {fc['id']}: diffs={fc['diffs'][:2]} blockers={fc['blockers'][:2]}")
            if fc.get("minimal_mutation_prefix"):
                print(f"    MIN_PREFIX: {fc['minimal_mutation_prefix']}")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
