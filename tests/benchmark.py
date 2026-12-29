#!/usr/bin/env python3
"""Deterministic multi-round interleaved benchmark & tracemalloc profiler (Order #22938 / Bid #83107).

Runs fixed-seed 2,000-2,500 node workloads (localized multi-branch leaf updates enforcing <20% total
work including index maintenance, scoped container toggle, sibling insertion, inherited early-stop,
and global root theme toggle verifying full propagation integrity) with 1 warm-up round + 5
interleaved timing rounds alternating starter vs solution (without tracemalloc distortion), plus a
dedicated tracemalloc peak-memory probe per workload. Exports raw per-round CSV rows to bench.csv
and evidence/bench.csv.

Note: Wall-clock timing comparisons are valid on the same machine only; deterministic workload
counts (rules_evaluated, selector_checks, index_maintenance_ops, nodes_restyled) are the primary
reproducible gates enforced in tests.
"""
from __future__ import annotations

import copy
import csv
import importlib.util
import statistics
import sys
import time
import tracemalloc
from pathlib import Path
from typing import Any, Dict, List

BENCH_ROOT = Path(__file__).resolve().parent.parent
if str(BENCH_ROOT) not in sys.path:
    sys.path.insert(0, str(BENCH_ROOT))

from tests.cases import _build_multi_branch_tree, _build_realistic_rules, _make_node  # noqa: E402
from tests.oracle import FullTreeOracle, diff_style_maps  # noqa: E402

CSV_COLUMNS = [
    "seed",
    "workload_id",
    "round",
    "execution_order",
    "engine",
    "node_count",
    "rule_count",
    "batches",
    "rules_evaluated",
    "selector_checks",
    "index_maintenance_ops",
    "total_work_ops",
    "nodes_restyled",
    "invalidated_nodes",
    "work_ratio_vs_full",
    "elapsed_ms",
    "peak_mem_kb",
    "oracle_exact_match",
]


def _build_benchmark_workloads(seed: int) -> List[Dict[str, Any]]:
    rules90 = _build_realistic_rules(90)
    dom_leaf = _build_multi_branch_tree(seed=seed, num_branches=40, nodes_per_branch=50)
    dom_scoped = _build_multi_branch_tree(seed=seed + 1, num_branches=40, nodes_per_branch=60, badge_per_branch=2)
    dom_inh = _build_multi_branch_tree(seed=seed + 2, num_branches=50, nodes_per_branch=50, override_color_branches=42)
    dom_theme = _build_multi_branch_tree(seed=seed + 3, num_branches=40, nodes_per_branch=60, override_color_branches=15, badge_per_branch=2)
    dom_sib = _build_multi_branch_tree(seed=seed + 4, num_branches=40, nodes_per_branch=50)
    rules_sib = _build_realistic_rules(75) + [
        {"selector": "li.item:first-child", "declarations": {"border-top": "2px solid navy"}},
        {"selector": "li.item:last-child", "declarations": {"border-bottom": "2px solid navy"}},
        {"selector": "li.item:nth-child(2n)", "declarations": {"background": "#fafafa"}},
    ]
    rules_inh = [
        {"selector": "#app", "declarations": {"color": "#111", "--theme": "day"}},
        {"selector": ".panel.color-isolated", "declarations": {"color": "#333", "--theme": "fixed"}},
        {"selector": ".item", "declarations": {"padding": "2px"}},
        {"selector": ".badge", "declarations": {"border": "1px solid gray"}},
    ] + [{"selector": f".unused-{k}", "declarations": {"margin": f"{k}px"}} for k in range(56)]

    return [
        {
            "id": "bench_01_multi_branch_localized_leaf_2000",
            "workload": {
                "dom": dom_leaf,
                "rules": rules90,
                "batches": [
                    [{"op": "add_class", "target": f"b{i * 8}_n5", "value": "active"}] if i % 2 == 0
                    else [{"op": "set_attr", "target": f"b{(i - 1) * 8}_n5", "name": "data-state", "value": "ready"}]
                    for i in range(4)
                ],
            },
        },
        {
            "id": "bench_02_scoped_ancestor_toggle_2400",
            "workload": {
                "dom": dom_scoped,
                "rules": rules90,
                "batches": [
                    [{"op": "add_class", "target": "b0", "value": "alert"}],
                    [{"op": "add_class", "target": "b10", "value": "compact"}],
                    [{"op": "remove_class", "target": "b0", "value": "alert"}],
                ],
            },
        },
        {
            "id": "bench_03_localized_sibling_insert_remove_2000",
            "workload": {
                "dom": dom_sib,
                "rules": rules_sib,
                "batches": [
                    [{"op": "insert_child", "parent": "b0_list", "index": 0, "node": _make_node("b_ins1", "li", classes=["item"])}],
                    [{"op": "insert_child", "parent": "b15_list", "node": _make_node("b_ins2", "li", classes=["item"])}],
                    [{"op": "remove_node", "target": "b_ins1"}],
                ],
            },
        },
        {
            "id": "bench_04_inherited_early_stop_2500",
            "workload": {
                "dom": dom_inh,
                "rules": rules_inh,
                "batches": [
                    [{"op": "set_inline_style", "target": "root", "property": "color", "value": "#003399"}],
                    [{"op": "set_inline_style", "target": "root", "property": "--theme", "value": "night"}],
                ],
            },
        },
        {
            "id": "bench_05_root_theme_toggle_global_2400",
            "workload": {
                "dom": dom_theme,
                "rules": rules90,
                "batches": [
                    [{"op": "add_class", "target": "root", "value": "theme-dark"}],
                    [{"op": "remove_class", "target": "root", "value": "theme-dark"}],
                ],
            },
        },
    ]


def _load_mod(path: Path, tag: str) -> Any:
    mod_name = f"_bench_style_{tag}_{abs(hash(str(path)))}"
    spec = importlib.util.spec_from_file_location(mod_name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


def _compute_oracle(wl: Dict[str, Any]) -> Dict[str, Any]:
    oracle = FullTreeOracle(wl["dom"], wl.get("rules", []))
    oracle.compute_full_tree()
    b_styles = []
    b_orders = []
    full_rules = 0
    for batch in wl.get("batches", []):
        for mut in batch:
            oracle.apply_mutation(mut)
        st, met, order = oracle.compute_full_tree()
        b_styles.append(st)
        b_orders.append(order)
        full_rules += met["rules_evaluated"]
    return {
        "batch_styles": b_styles,
        "batch_orders": b_orders,
        "full_rules": full_rules,
        "node_count": len(oracle.nodes),
        "rule_count": len(wl.get("rules", [])),
    }


def _measure_run(mod: Any, wl: Dict[str, Any], ref: Dict[str, Any], trace_mem: bool = False) -> Dict[str, Any]:
    dom_copy = copy.deepcopy(wl["dom"])
    rules_copy = copy.deepcopy(wl.get("rules", []))
    batches = copy.deepcopy(wl.get("batches", []))

    if trace_mem:
        tracemalloc.start()
    eng = mod.StyleEngine(dom_copy, rules_copy)
    eng.compute_initial()

    t_batches = time.perf_counter()
    tot_checks = 0
    tot_rules = 0
    tot_restyled = 0
    tot_inv = 0
    tot_maint = 0
    outputs: List[Dict[str, Dict[str, str]]] = []
    for batch in batches:
        res = eng.apply_mutations(batch)
        m = res["metrics"]
        tot_checks += m["selector_checks"]
        tot_rules += m["rules_evaluated"]
        tot_restyled += m["nodes_restyled"]
        tot_inv += m["invalidated_nodes"]
        tot_maint += m.get("index_maintenance_ops", 0)
        outputs.append(res["computed_styles"])
    elapsed_ms = (time.perf_counter() - t_batches) * 1000.0

    peak_kb = 0.0
    if trace_mem:
        _, peak_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        peak_kb = round(peak_bytes / 1024.0, 2)

    exact_ok = all(
        diff_style_maps(ref["batch_styles"][bi], outputs[bi], ref["batch_orders"][bi]) is None
        for bi in range(len(batches))
    )
    total_work = tot_rules + tot_maint
    work_ratio = (total_work / ref["full_rules"]) if ref["full_rules"] > 0 else 0.0
    return {
        "node_count": ref["node_count"],
        "rule_count": ref["rule_count"],
        "batches": len(batches),
        "rules_evaluated": tot_rules,
        "selector_checks": tot_checks,
        "index_maintenance_ops": tot_maint,
        "total_work_ops": total_work,
        "nodes_restyled": tot_restyled,
        "invalidated_nodes": tot_inv,
        "work_ratio_vs_full": round(work_ratio, 6),
        "elapsed_ms": round(elapsed_ms, 4),
        "peak_mem_kb": peak_kb,
        "oracle_exact_match": exact_ok,
    }


def run_benchmark(
    starter_path: Path,
    candidate_path: Path,
    rounds: int = 5,
    csv_paths: List[Path] | None = None,
) -> Dict[str, Any]:
    seed = int((BENCH_ROOT / "starter" / "SEED.txt").read_text(encoding="utf-8").strip())
    workloads = _build_benchmark_workloads(seed)
    starter_mod = _load_mod(starter_path, "starter")
    cand_mod = _load_mod(candidate_path, "candidate")

    rows: List[Dict[str, Any]] = []
    summary_by_workload: Dict[str, Any] = {}

    for item in workloads:
        wid = item["id"]
        wl = item["workload"]
        ref = _compute_oracle(wl)

        # Dedicated tracemalloc peak-memory probe (outside timing rounds to avoid distortion)
        s_mem = _measure_run(starter_mod, wl, ref, trace_mem=True)["peak_mem_kb"]
        c_mem = _measure_run(cand_mod, wl, ref, trace_mem=True)["peak_mem_kb"]

        # 1 clean warm-up round (discarded from CSV)
        _measure_run(starter_mod, wl, ref, trace_mem=False)
        _measure_run(cand_mod, wl, ref, trace_mem=False)

        starter_times: List[float] = []
        cand_times: List[float] = []
        last_s: Dict[str, Any] = {}
        last_c: Dict[str, Any] = {}

        for r in range(1, rounds + 1):
            if r % 2 == 1:
                order = "starter_then_solution"
                s_res = _measure_run(starter_mod, wl, ref, trace_mem=False)
                c_res = _measure_run(cand_mod, wl, ref, trace_mem=False)
            else:
                order = "solution_then_starter"
                c_res = _measure_run(cand_mod, wl, ref, trace_mem=False)
                s_res = _measure_run(starter_mod, wl, ref, trace_mem=False)

            s_res["peak_mem_kb"] = s_mem
            c_res["peak_mem_kb"] = c_mem
            starter_times.append(s_res["elapsed_ms"])
            cand_times.append(c_res["elapsed_ms"])
            last_s = s_res
            last_c = c_res

            for eng_name, res in (("starter", s_res), ("solution", c_res)):
                rows.append(
                    {
                        "seed": seed,
                        "workload_id": wid,
                        "round": r,
                        "execution_order": order,
                        "engine": eng_name,
                        "node_count": res["node_count"],
                        "rule_count": res["rule_count"],
                        "batches": res["batches"],
                        "rules_evaluated": res["rules_evaluated"],
                        "selector_checks": res["selector_checks"],
                        "index_maintenance_ops": res["index_maintenance_ops"],
                        "total_work_ops": res["total_work_ops"],
                        "nodes_restyled": res["nodes_restyled"],
                        "invalidated_nodes": res["invalidated_nodes"],
                        "work_ratio_vs_full": res["work_ratio_vs_full"],
                        "elapsed_ms": res["elapsed_ms"],
                        "peak_mem_kb": res["peak_mem_kb"],
                        "oracle_exact_match": res["oracle_exact_match"],
                    }
                )

        med_s = statistics.median(starter_times)
        med_c = statistics.median(cand_times)
        speedup = round(med_s / max(med_c, 0.0001), 2)
        summary_by_workload[wid] = {
            "node_count": last_c["node_count"],
            "rule_count": last_c["rule_count"],
            "batches": last_c["batches"],
            "starter_median_ms": round(med_s, 4),
            "solution_median_ms": round(med_c, 4),
            "same_machine_speedup_x": speedup,
            "starter_total_work_ops": last_s["total_work_ops"],
            "solution_rules_evaluated": last_c["rules_evaluated"],
            "solution_selector_checks": last_c["selector_checks"],
            "solution_index_maintenance_ops": last_c["index_maintenance_ops"],
            "solution_total_work_ops": last_c["total_work_ops"],
            "work_ratio_vs_full": last_c["work_ratio_vs_full"],
            "work_reduction_pct": round((1.0 - last_c["work_ratio_vs_full"]) * 100.0, 4),
            "starter_nodes_restyled": last_s["nodes_restyled"],
            "solution_nodes_restyled": last_c["nodes_restyled"],
            "restyle_reduction_pct": round((1.0 - last_c["nodes_restyled"] / max(1, last_s["nodes_restyled"])) * 100.0, 4),
            "starter_peak_mem_kb": s_mem,
            "solution_peak_mem_kb": c_mem,
            "oracle_exact_match": last_c["oracle_exact_match"] and last_s["oracle_exact_match"],
            "under_20pct_work_gate": last_c["work_ratio_vs_full"] < 0.20,
        }

    if csv_paths:
        for cp in csv_paths:
            cp.parent.mkdir(parents=True, exist_ok=True)
            with cp.open("w", encoding="utf-8", newline="") as fh:
                writer = csv.DictWriter(fh, fieldnames=CSV_COLUMNS)
                writer.writeheader()
                writer.writerows(rows)

    return {
        "seed": seed,
        "warmup_rounds": 1,
        "measured_rounds": rounds,
        "interleaved": True,
        "memory_profiler": "tracemalloc (dedicated un-timed probe per workload)",
        "timing_note": "Wall-clock elapsed_ms comparisons are same-machine only; deterministic work counts are primary test gates.",
        "workloads": summary_by_workload,
        "csv_row_count": len(rows),
    }


if __name__ == "__main__":
    import json

    out = run_benchmark(
        BENCH_ROOT / "starter" / "engine.py",
        BENCH_ROOT / "solution" / "engine.py",
        rounds=5,
        csv_paths=[BENCH_ROOT / "bench.csv", BENCH_ROOT / "evidence" / "bench.csv"],
    )
    print(json.dumps(out, indent=2, ensure_ascii=False))
