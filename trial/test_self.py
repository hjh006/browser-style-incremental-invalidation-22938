"""Comprehensive correctness, adversarial fuzz, and large-tree performance test suite
for /tmp/blind_trial_22938/starter/engine.py (Order #22938).
"""
from __future__ import annotations

import copy
import json
import random
import sys
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

STARTER_DIR = Path(__file__).resolve().parent / "starter"
if str(STARTER_DIR) not in sys.path:
    sys.path.insert(0, str(STARTER_DIR))

import engine


class NaiveReferenceEngine:
    """Independent O(N * R) full-tree recomputation oracle for bit-for-bit verification."""

    def __init__(self, dom: Dict[str, Any], rules: List[Dict[str, Any]]) -> None:
        self.dom = copy.deepcopy(dom)
        self.rules = copy.deepcopy(rules)
        self.clauses: List[engine.StyleClause] = []
        cc = 0
        for r_idx, rule in enumerate(rules):
            normal, important = engine._parse_declarations(rule.get("declarations", {}))
            for sel in engine.parse_selector_list(rule["selector"]):
                self.clauses.append(
                    engine.StyleClause(
                        rule_index=r_idx,
                        clause_index=cc,
                        selector=sel,
                        normal_decls=normal,
                        important_decls=important,
                    )
                )
                cc += 1
        self.nodes: Dict[str, engine.DOMNode] = {}
        self.root = self._build(self.dom, None, 0)

    def _build(self, spec: Dict[str, Any], parent: Optional[engine.DOMNode], sib_idx: int) -> engine.DOMNode:
        nid = str(spec["node_id"])
        tag = str(spec.get("tag", "div")).strip().lower()
        attrs = {str(k).strip().lower(): str(v) for k, v in spec.get("attrs", {}).items() if v is not None}
        html_id = spec.get("id")
        if html_id is not None and str(html_id) != "":
            html_id = str(html_id)
            attrs["id"] = html_id
        elif "id" in attrs and attrs["id"] != "":
            html_id = attrs["id"]
        else:
            html_id = None
            attrs.pop("id", None)
        raw_classes = spec.get("classes")
        if raw_classes is None and "class" in attrs:
            classes = engine._normalize_classes(attrs["class"])
        else:
            classes = engine._normalize_classes(raw_classes)
        if classes:
            attrs["class"] = " ".join(classes)
        else:
            attrs.pop("class", None)
        in_norm: Dict[str, str] = {}
        in_imp: Dict[str, str] = {}
        for rk, rv in spec.get("inline_style", {}).items():
            if rv is None:
                continue
            p = engine._normalize_prop_name(str(rk))
            v, is_imp = engine._parse_decl_value(str(rv))
            if is_imp:
                in_imp[p] = v
            else:
                in_norm[p] = v
        node = engine.DOMNode(
            node_id=nid,
            tag=tag,
            html_id=html_id,
            classes=classes,
            class_set=set(classes),
            attrs=attrs,
            inline_normal=in_norm,
            inline_important=in_imp,
            parent=parent,
            sibling_index=sib_idx,
        )
        self.nodes[nid] = node
        for i, ch in enumerate(spec.get("children", [])):
            node.children.append(self._build(ch, node, i))
        return node

    def _unregister(self, node: engine.DOMNode) -> None:
        self.nodes.pop(node.node_id, None)
        for ch in node.children:
            self._unregister(ch)

    def _reindex(self, parent: engine.DOMNode, start: int = 0) -> None:
        for i in range(start, len(parent.children)):
            parent.children[i].sibling_index = i

    def _sync_classes(self, node: engine.DOMNode, classes: List[str]) -> None:
        node.classes = classes
        node.class_set = set(classes)
        if classes:
            node.attrs["class"] = " ".join(classes)
        else:
            node.attrs.pop("class", None)

    def _sync_id(self, node: engine.DOMNode, new_id: Optional[str]) -> None:
        if new_id is not None and str(new_id) != "":
            node.html_id = str(new_id)
            node.attrs["id"] = node.html_id
        else:
            node.html_id = None
            node.attrs.pop("id", None)

    def apply_mutation(self, mut: Dict[str, Any]) -> None:
        op = mut["op"]
        if op == "set_class":
            self._sync_classes(self.nodes[mut["target"]], engine._normalize_classes(mut.get("value")))
        elif op == "add_class":
            node = self.nodes[mut["target"]]
            cls = str(mut["value"]).strip()
            if cls and cls not in node.class_set:
                node.classes.append(cls)
                node.class_set.add(cls)
                node.attrs["class"] = " ".join(node.classes)
        elif op == "remove_class":
            node = self.nodes[mut["target"]]
            cls = str(mut["value"]).strip()
            if cls in node.class_set:
                node.class_set.remove(cls)
                node.classes = [c for c in node.classes if c != cls]
                if node.classes:
                    node.attrs["class"] = " ".join(node.classes)
                else:
                    node.attrs.pop("class", None)
        elif op == "set_attr":
            node = self.nodes[mut["target"]]
            name = str(mut["name"]).strip().lower()
            val = str(mut["value"])
            if name == "id":
                self._sync_id(node, val)
            elif name == "class":
                self._sync_classes(node, engine._normalize_classes(val))
            else:
                node.attrs[name] = val
        elif op == "remove_attr":
            node = self.nodes[mut["target"]]
            name = str(mut["name"]).strip().lower()
            if name == "id":
                self._sync_id(node, None)
            elif name == "class":
                self._sync_classes(node, [])
            else:
                node.attrs.pop(name, None)
        elif op == "set_id":
            self._sync_id(self.nodes[mut["target"]], mut.get("value"))
        elif op == "set_inline_style":
            node = self.nodes[mut["target"]]
            prop = engine._normalize_prop_name(str(mut["property"]))
            raw_val = mut.get("value")
            if raw_val is None or str(raw_val).strip() == "":
                node.inline_normal.pop(prop, None)
                node.inline_important.pop(prop, None)
            else:
                val, is_imp = engine._parse_decl_value(str(raw_val))
                if is_imp:
                    node.inline_important[prop] = val
                    node.inline_normal.pop(prop, None)
                else:
                    node.inline_normal[prop] = val
                    node.inline_important.pop(prop, None)
        elif op == "insert_child":
            parent = self.nodes[mut["parent"]]
            raw_idx = mut.get("index")
            idx = len(parent.children) if raw_idx is None else max(0, min(int(raw_idx), len(parent.children)))
            child = self._build(mut["node"], parent, idx)
            parent.children.insert(idx, child)
            self._reindex(parent, idx)
        elif op == "remove_node":
            node = self.nodes[mut["target"]]
            parent = node.parent
            assert parent is not None
            old_idx = node.sibling_index
            parent.children.pop(old_idx)
            self._reindex(parent, old_idx)
            node.parent = None
            self._unregister(node)
        elif op == "move_node":
            node = self.nodes[mut["target"]]
            old_parent = node.parent
            assert old_parent is not None
            old_idx = node.sibling_index
            old_parent.children.pop(old_idx)
            self._reindex(old_parent, old_idx)
            new_parent = self.nodes[mut["new_parent"]]
            raw_idx = mut.get("index")
            new_idx = len(new_parent.children) if raw_idx is None else max(0, min(int(raw_idx), len(new_parent.children)))
            node.parent = new_parent
            new_parent.children.insert(new_idx, node)
            self._reindex(new_parent, new_idx)

    def _match_complex(self, node: engine.DOMNode, sel: engine.ComplexSelector, counters: List[int]) -> bool:
        compounds = sel.compounds
        combinators = sel.combinators

        def match_at(curr: engine.DOMNode, idx: int) -> bool:
            counters[0] += 1
            if not engine._matches_compound(curr, compounds[idx]):
                return False
            if idx == 0:
                return True
            comb = combinators[idx - 1]
            if comb == ">":
                return curr.parent is not None and match_at(curr.parent, idx - 1)
            if comb == " ":
                anc = curr.parent
                while anc is not None:
                    if match_at(anc, idx - 1):
                        return True
                    anc = anc.parent
                return False
            if comb == "+":
                prev = curr.prev_sibling()
                return prev is not None and match_at(prev, idx - 1)
            if comb == "~":
                sib = curr.prev_sibling()
                while sib is not None:
                    if match_at(sib, idx - 1):
                        return True
                    sib = sib.prev_sibling()
                return False
            return False

        return match_at(node, len(compounds) - 1)

    def compute_full(self) -> Tuple[Dict[str, Dict[str, str]], Dict[str, int]]:
        counters = [0, 0]
        restyled = 0

        def dfs(node: engine.DOMNode, parent_style: Optional[Dict[str, str]]) -> None:
            nonlocal restyled
            matched = []
            for clause in self.clauses:
                counters[1] += 1
                if self._match_complex(node, clause.selector, counters):
                    matched.append(clause)
            matched.sort(key=lambda c: (c.selector.specificity, c.rule_index, c.clause_index))
            normal_map: Dict[str, str] = {}
            important_map: Dict[str, str] = {}
            for clause in matched:
                for p, v in clause.normal_decls:
                    normal_map[p] = v
                for p, v in clause.important_decls:
                    important_map[p] = v
            for p, v in node.inline_normal.items():
                normal_map[p] = v
            for p, v in node.inline_important.items():
                important_map[p] = v
            specified = dict(normal_map)
            specified.update(important_map)

            style: Dict[str, str] = {}
            if parent_style is None:
                style.update(engine.INHERITED_DEFAULTS)
            else:
                for k in engine.INHERITED_PROPERTIES:
                    style[k] = parent_style[k]
                for k, v in parent_style.items():
                    if k.startswith("--"):
                        style[k] = v
            for prop, val in specified.items():
                if val == "inherit" and (prop in engine.INHERITED_PROPERTIES or prop.startswith("--")):
                    if parent_style is not None and prop in parent_style:
                        style[prop] = parent_style[prop]
                    elif prop in engine.INHERITED_DEFAULTS:
                        style[prop] = engine.INHERITED_DEFAULTS[prop]
                    else:
                        style.pop(prop, None)
                else:
                    style[prop] = val
            node.computed_style = dict(sorted(style.items()))
            restyled += 1
            for ch in node.children:
                dfs(ch, node.computed_style)

        dfs(self.root, None)
        return {nid: n.computed_style for nid, n in self.nodes.items()}, {
            "selector_checks": counters[0],
            "rules_evaluated": counters[1],
            "nodes_restyled": restyled,
        }

    def apply_batch(self, muts: List[Dict[str, Any]]) -> Tuple[Dict[str, Dict[str, str]], Dict[str, int]]:
        for m in muts:
            self.apply_mutation(m)
        return self.compute_full()


def _assert_equivalent_and_honest(
    tc: unittest.TestCase,
    inc: engine.StyleEngine,
    ref: NaiveReferenceEngine,
    batches: List[List[Dict[str, Any]]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, int]]]:
    inc_init = inc.compute_initial()
    ref_styles, ref_init_m = ref.compute_full()
    tc.assertEqual(inc_init["computed_styles"], ref_styles)
    tc.assertEqual(
        json.dumps(inc_init["computed_styles"], sort_keys=False),
        json.dumps(ref_styles, sort_keys=False),
    )
    tc.assertEqual(inc_init["metrics"]["nodes_restyled"], len(ref_styles))
    tc.assertGreaterEqual(inc_init["metrics"]["invalidated_nodes"], len(ref_styles))
    tc.assertGreaterEqual(inc_init["metrics"]["selector_checks"], inc_init["metrics"]["rules_evaluated"])

    prev_styles = ref_styles
    inc_metrics: List[Dict[str, Any]] = []
    ref_metrics: List[Dict[str, int]] = []
    for idx, batch in enumerate(batches):
        inc_res = inc.apply_mutations(copy.deepcopy(batch))
        cur_ref_styles, cur_ref_m = ref.apply_batch(copy.deepcopy(batch))
        tc.assertEqual(
            inc_res["computed_styles"],
            cur_ref_styles,
            f"Mismatch at batch {idx}: {batch}",
        )
        # Verify exact sorted property key order on every node
        for nid, st in inc_res["computed_styles"].items():
            tc.assertEqual(list(st.keys()), list(cur_ref_styles[nid].keys()), f"Key order mismatch on {nid}")

        m = inc_res["metrics"]
        changed_nodes = sum(
            1
            for nid, st in cur_ref_styles.items()
            if nid not in prev_styles or prev_styles[nid] != st
        )
        tc.assertGreaterEqual(m["selector_checks"], m["rules_evaluated"], f"Batch {idx}: checks < rules")
        tc.assertGreaterEqual(m["nodes_restyled"], changed_nodes, f"Batch {idx}: restyled < changed")
        tc.assertGreaterEqual(m["index_maintenance_ops"], 0)
        tc.assertGreaterEqual(m["elapsed_ms"], 0.0)
        if changed_nodes > 0:
            tc.assertGreaterEqual(m["invalidated_nodes"], 1, f"Batch {idx}: changed > 0 but invalidated == 0")
        inc_metrics.append(m)
        ref_metrics.append(cur_ref_m)
        prev_styles = cur_ref_styles
    return inc_metrics, ref_metrics


def _build_large_multi_branch_dom(num_branches: int = 20, cards_per_branch: int = 18) -> Dict[str, Any]:
    """Builds a multi-branch DOM tree (~2,200 nodes for 20 branches x 18 cards x 6 nodes + branch chrome)."""
    branches: List[Dict[str, Any]] = []
    for b in range(num_branches):
        branch_classes = ["branch", f"branch-{b}"]
        if b < num_branches - 2:
            # 18 of 20 branches explicitly override color (tests inherited early-stop)
            branch_classes.append("color-isolated")
        cards: List[Dict[str, Any]] = []
        for c in range(cards_per_branch):
            card_classes = ["card"]
            if c == 0:
                card_classes.append("featured")
            if c % 5 == 0:
                card_classes.append("flagged")
            cards.append(
                {
                    "node_id": f"b{b}_c{c}",
                    "tag": "article",
                    "classes": card_classes,
                    "attrs": {"data-branch": str(b), "data-kind": "promo" if c % 4 == 0 else "std"},
                    "children": [
                        {"node_id": f"b{b}_c{c}_h", "tag": "h3", "classes": ["card-title"]},
                        {"node_id": f"b{b}_c{c}_p", "tag": "p", "classes": ["card-body"]},
                        {
                            "node_id": f"b{b}_c{c}_meta",
                            "tag": "div",
                            "classes": ["card-meta"],
                            "children": [
                                {
                                    "node_id": f"b{b}_c{c}_tag",
                                    "tag": "span",
                                    "classes": ["pill"] + (["badge"] if c == 0 else []),
                                    "attrs": {"data-role": "status" if c == 0 else "tag"},
                                },
                                {"node_id": f"b{b}_c{c}_btn", "tag": "button", "classes": ["btn"]},
                            ],
                        },
                    ],
                }
            )
        branches.append(
            {
                "node_id": f"branch_{b}",
                "tag": "section",
                "classes": branch_classes,
                "attrs": {"data-section": f"sec-{b}"},
                "children": [
                    {"node_id": f"b{b}_hdr", "tag": "header", "classes": ["branch-hdr"]},
                    {
                        "node_id": f"b{b}_list",
                        "tag": "div",
                        "classes": ["card-list"],
                        "children": cards,
                    },
                ],
            }
        )
    return {
        "node_id": "root",
        "tag": "div",
        "id": "app",
        "classes": ["shell", "theme-light"],
        "attrs": {"data-env": "prod"},
        "children": branches,
    }


def _build_large_rules(num_branches: int = 20) -> List[Dict[str, Any]]:
    rules: List[Dict[str, Any]] = [
        {"selector": "#app", "declarations": {"color": "#111", "font-size": "14px", "--accent": "blue", "--surface": "white"}},
        {"selector": "#app.theme-dark", "declarations": {"color": "#f0f0f0", "--accent": "cyan", "--surface": "#111"}},
        {"selector": ".theme-dark .badge", "declarations": {"background": "#222", "border": "1px solid cyan"}},
        {"selector": ".color-isolated", "declarations": {"color": "#333"}},
        {"selector": ".branch.open > .branch-hdr", "declarations": {"border-bottom": "2px solid green"}},
        {"selector": ".branch.open .card-title", "declarations": {"font-weight": "bold"}},
        {"selector": ".card", "declarations": {"padding": "8px", "margin": "4px"}},
        {"selector": ".card.active", "declarations": {"outline": "2px solid orange"}},
        {"selector": ".card.active > .card-title", "declarations": {"color": "orange"}},
        {"selector": ".card.active + .card", "declarations": {"margin-top": "12px"}},
        {"selector": ".card.active + .card .card-body", "declarations": {"opacity": "0.85"}},
        {"selector": ".card.flagged ~ .card > .card-meta", "declarations": {"padding-left": "6px"}},
        {"selector": ".card:first-child", "declarations": {"border-top": "none"}},
        {"selector": ".card:last-child", "declarations": {"border-bottom": "none"}},
        {"selector": ".card:nth-child(2n)", "declarations": {"background": "#fafafa"}},
        {"selector": ".card:nth-child(2n+1)", "declarations": {"background": "#ffffff"}},
        {"selector": ".card:not(.disabled) .btn", "declarations": {"cursor": "pointer"}},
        {"selector": ".card.disabled .btn", "declarations": {"opacity": "0.4"}},
        {"selector": "article[data-kind='promo']", "declarations": {"border": "1px solid gold"}},
        {"selector": "span[data-role='status']", "declarations": {"text-transform": "uppercase"}},
        {"selector": ".pill, .btn", "declarations": {"display": "inline-block"}},
        {"selector": "button.btn:not(.muted)", "declarations": {"padding": "4px 8px"}},
        {"selector": ".card-meta > span.pill", "declarations": {"font-size": "12px"}},
        {"selector": ".branch .card.featured .pill", "declarations": {"letter-spacing": "1px"}},
    ]
    # Add realistic per-branch / per-component stylesheet rules (total ~85 rules)
    for b in range(num_branches):
        rules.append({"selector": f".branch-{b} .card-title", "declarations": {"--branch-id": f"b{b}"}})
        rules.append({"selector": f"section[data-section='sec-{b}'] > .branch-hdr", "declarations": {"padding": f"{b}px"}})
        rules.append({"selector": f".branch-{b}.highlighted .btn", "declarations": {"background": "yellow"}})
    return rules


class TestIncrementalCorrectnessAndPerformance(unittest.TestCase):
    def test_01_chained_sibling_descendant_and_structural_non_rightmost(self) -> None:
        dom = {
            "node_id": "root",
            "tag": "div",
            "classes": ["wrap"],
            "children": [
                {
                    "node_id": "g0",
                    "tag": "div",
                    "classes": ["group", "flag"],
                    "children": [
                        {"node_id": "l0", "tag": "span", "classes": ["label"]},
                        {"node_id": "d0", "tag": "i", "classes": ["sep"]},
                    ],
                },
                {
                    "node_id": "g1",
                    "tag": "div",
                    "classes": ["group"],
                    "children": [
                        {"node_id": "l1", "tag": "span", "classes": ["label"]},
                        {"node_id": "d1", "tag": "i", "classes": ["sep"]},
                    ],
                },
                {
                    "node_id": "g2",
                    "tag": "div",
                    "classes": ["group"],
                    "children": [
                        {"node_id": "l2", "tag": "span", "classes": ["label"]},
                        {"node_id": "d2", "tag": "i", "classes": ["sep"]},
                    ],
                },
                {
                    "node_id": "g3",
                    "tag": "div",
                    "classes": ["group"],
                    "children": [
                        {"node_id": "l3", "tag": "span", "classes": ["label"]},
                        {"node_id": "d3", "tag": "i", "classes": ["sep"]},
                    ],
                },
            ],
        }
        rules = [
            {"selector": ".flag + .group .label", "declarations": {"color": "red"}},
            {"selector": ".flag + .group + .group .label", "declarations": {"font-weight": "bold"}},
            {"selector": ".flag ~ .group > .sep", "declarations": {"display": "block"}},
            {"selector": ".group:first-child .label", "declarations": {"text-decoration": "underline"}},
            {"selector": ".group:last-child > .sep", "declarations": {"border": "none"}},
            {"selector": ".group:not(:first-child) .sep", "declarations": {"margin-left": "4px"}},
            {"selector": ".group:not(:last-child) .label", "declarations": {"padding-right": "2px"}},
            {"selector": ".group:nth-child(2n) .label", "declarations": {"background": "beige"}},
            {"selector": ".group:nth-child(-n+2) .sep", "declarations": {"opacity": "0.9"}},
            {"selector": ".group:nth-child(3) > .label", "declarations": {"letter-spacing": "2px"}},
            {"selector": ".group:nth-child(n+3) .sep", "declarations": {"visibility": "hidden"}},
            {"selector": ".group:first-child + .group", "declarations": {"margin-top": "10px"}},
            {"selector": ".flag + .group ~ .group", "declarations": {"outline": "1px dashed gray"}},
            {"selector": ".wrap > .flag ~ .group + .group", "declarations": {"box-shadow": "1px 1px"}},
        ]
        batches = [
            [{"op": "remove_class", "target": "g0", "value": "flag"}],
            [{"op": "add_class", "target": "g0", "value": "flag"}],
            [{"op": "insert_child", "parent": "root", "index": 1, "node": {"node_id": "gx", "tag": "div", "classes": ["spacer"], "children": [{"node_id": "lx", "tag": "span", "classes": ["label"]}]}}],
            [{"op": "remove_node", "target": "gx"}],
            [{"op": "move_node", "target": "g0", "new_parent": "root", "index": 2}],
            [{"op": "move_node", "target": "g0", "new_parent": "root", "index": 0}],
            [{"op": "remove_node", "target": "g3"}],
            [{"op": "insert_child", "parent": "root", "index": None, "node": {"node_id": "g4", "tag": "div", "classes": ["group"], "children": [{"node_id": "l4", "tag": "span", "classes": ["label"]}, {"node_id": "d4", "tag": "i", "classes": ["sep"]}]}}],
            # Same-parent no-op move
            [{"op": "move_node", "target": "g4", "new_parent": "root", "index": None}],
        ]
        inc = engine.StyleEngine(dom, rules)
        ref = NaiveReferenceEngine(dom, rules)
        _assert_equivalent_and_honest(self, inc, ref, batches)

    def test_02_attr_id_class_sync_and_not_pseudo(self) -> None:
        dom = {
            "node_id": "root",
            "tag": "div",
            "id": "r0",
            "classes": ["a", "b"],
            "children": [
                {"node_id": "c1", "tag": "a", "attrs": {"href": "https://a.com", "rel": "tag ext", "data-x": ""}},
                {"node_id": "c2", "tag": "a", "classes": ["x", "y"], "attrs": {"href": "http://b.com"}},
            ],
        }
        rules = [
            {"selector": "#r0", "declarations": {"color": "navy"}},
            {"selector": "#r1", "declarations": {"color": "crimson"}},
            {"selector": "[id='r1'] > a", "declarations": {"padding": "3px"}},
            {"selector": "[id^='r'] a[data-x]", "declarations": {"margin": "1px"}},
            {"selector": "[class='a b'] a", "declarations": {"border": "1px solid black"}},
            {"selector": "[class='b a'] a", "declarations": {"border": "2px solid green"}},
            {"selector": "[class~='b'] > a", "declarations": {"opacity": "0.8"}},
            {"selector": "div:not([data-off]) a:not(.disabled)", "declarations": {"cursor": "pointer"}},
            {"selector": "a[href^='https://']", "declarations": {"text-decoration": "underline"}},
            {"selector": "a[rel~='ext']", "declarations": {"font-weight": "bold"}},
            {"selector": "a[rel~='']", "declarations": {"display": "none"}},
            {"selector": "a[rel~='tag ext']", "declarations": {"display": "none"}},
            {"selector": "a[href^='']", "declarations": {"display": "none"}},
        ]
        batches = [
            # Reordering classes changes [class="a b"] -> [class="b a"]!
            [{"op": "set_class", "target": "root", "value": ["b", "a"]}],
            [{"op": "set_attr", "target": "root", "name": "id", "value": "r1"}],
            [{"op": "set_attr", "target": "root", "name": "data-off", "value": "1"}],
            [{"op": "remove_attr", "target": "root", "name": "data-off"}],
            [{"op": "remove_attr", "target": "root", "name": "id"}],
            [{"op": "set_id", "target": "root", "value": "r0"}],
            [{"op": "remove_attr", "target": "root", "name": "class"}],
            [{"op": "set_attr", "target": "root", "name": "class", "value": "a b"}],
            [{"op": "set_attr", "target": "c2", "name": "data-x", "value": ""}],
            [{"op": "remove_attr", "target": "c1", "name": "data-x"}],
            [{"op": "add_class", "target": "c1", "value": "disabled"}],
            [{"op": "remove_class", "target": "c1", "value": "disabled"}],
        ]
        inc = engine.StyleEngine(dom, rules)
        ref = NaiveReferenceEngine(dom, rules)
        _assert_equivalent_and_honest(self, inc, ref, batches)

    def test_03_inline_fast_path_important_and_inherit_keyword(self) -> None:
        dom = {
            "node_id": "root",
            "tag": "div",
            "classes": ["r"],
            "children": [
                {
                    "node_id": "mid",
                    "tag": "div",
                    "classes": ["m"],
                    "children": [
                        {"node_id": "leaf1", "tag": "span", "classes": ["l1"]},
                        {"node_id": "leaf2", "tag": "span", "classes": ["l2"]},
                    ],
                },
                {
                    "node_id": "blocked",
                    "tag": "div",
                    "classes": ["blk"],
                    "children": [
                        {"node_id": "blk_child", "tag": "span"},
                    ],
                },
            ],
        }
        rules = [
            {"selector": ".r", "declarations": {"color": "blue", "--Gap": "8px", "--gap": "4px"}},
            {"selector": ".m", "declarations": {"color": "green !important", "border": "inherit"}},
            {"selector": ".l1", "declarations": {"color": "inherit", "--Gap": "inherit"}},
            {"selector": ".blk", "declarations": {"color": "purple", "--Gap": "20px"}},
            {"selector": ".r.no-var", "declarations": {"--Gap": "inherit"}},
        ]
        batches = [
            # Inline normal on leaf1: 0 selector matching!
            [{"op": "set_inline_style", "target": "leaf1", "property": "padding", "value": "5px"}],
            # Inline normal beaten by author !important on mid
            [{"op": "set_inline_style", "target": "mid", "property": "color", "value": "yellow"}],
            # Inline !important beats author !important on mid, propagates to leaf1 & leaf2!
            [{"op": "set_inline_style", "target": "mid", "property": "color", "value": "red !important"}],
            # Delete inline !important -> reverts to green !important
            [{"op": "set_inline_style", "target": "mid", "property": "color", "value": None}],
            # Root --Gap changes via inline style -> blocked subtree MUST early-stop!
            [{"op": "set_inline_style", "target": "root", "property": "--Gap", "value": "16px"}],
            # Root removes --Gap via class setting --Gap: inherit (absent at root -> removed from descendants except blocked!)
            [{"op": "set_inline_style", "target": "root", "property": "--Gap", "value": ""}],
            [{"op": "add_class", "target": "root", "value": "no-var"}],
            # Undo
            [{"op": "remove_class", "target": "root", "value": "no-var"}],
        ]
        inc = engine.StyleEngine(dom, rules)
        ref = NaiveReferenceEngine(dom, rules)
        inc_m, _ = _assert_equivalent_and_honest(self, inc, ref, batches)
        # Verify inline fast-path: batches 0..5 are pure set_inline_style -> 0 rules evaluated & 0 selector checks!
        for b_idx in range(6):
            self.assertEqual(inc_m[b_idx]["rules_evaluated"], 0, f"Inline batch {b_idx} evaluated selectors!")
            self.assertEqual(inc_m[b_idx]["selector_checks"], 0, f"Inline batch {b_idx} checked selectors!")
        # Verify batch 4 (root --Gap change) early-stopped at blocked: only root, mid, leaf1, leaf2 restyled (4 of 6)
        self.assertEqual(inc_m[4]["nodes_restyled"], 4)

    def test_04_multi_mutation_adversarial_batches(self) -> None:
        dom = {
            "node_id": "root",
            "tag": "div",
            "children": [
                {
                    "node_id": "p1",
                    "tag": "div",
                    "classes": ["zone-a"],
                    "children": [
                        {"node_id": "a1", "tag": "li", "classes": ["item"]},
                        {"node_id": "a2", "tag": "li", "classes": ["item"]},
                    ],
                },
                {
                    "node_id": "p2",
                    "tag": "div",
                    "classes": ["zone-b"],
                    "children": [
                        {"node_id": "b1", "tag": "li", "classes": ["item"]},
                    ],
                },
            ],
        }
        rules = [
            {"selector": ".dark .special", "declarations": {"color": "gold"}},
            {"selector": ".zone-a .item", "declarations": {"padding": "2px"}},
            {"selector": ".zone-b .item", "declarations": {"padding": "8px"}},
            {"selector": "li:first-child", "declarations": {"border-top": "1px"}},
            {"selector": "li:last-child", "declarations": {"border-bottom": "1px"}},
            {"selector": ".flag + li", "declarations": {"margin-left": "6px"}},
            {"selector": ".flag ~ li", "declarations": {"opacity": "0.7"}},
        ]
        batches = [
            # Add ancestor class AND descendant class in same batch
            [
                {"op": "add_class", "target": "root", "value": "dark"},
                {"op": "add_class", "target": "a2", "value": "special"},
            ],
            # Insert subtree, mutate its child, then move child out of it in same batch
            [
                {
                    "op": "insert_child",
                    "parent": "p1",
                    "index": 0,
                    "node": {
                        "node_id": "sub",
                        "tag": "div",
                        "classes": ["flag"],
                        "children": [{"node_id": "sub_kid", "tag": "li", "classes": ["item"]}],
                    },
                },
                {"op": "add_class", "target": "sub_kid", "value": "special"},
                {"op": "move_node", "target": "sub_kid", "new_parent": "p2", "index": 0},
            ],
            # Mutate then remove in same batch
            [
                {"op": "add_class", "target": "a1", "value": "flag"},
                {"op": "remove_node", "target": "sub"},
            ],
            # Remove ancestor class + remove child class
            [
                {"op": "remove_class", "target": "a2", "value": "special"},
                {"op": "remove_class", "target": "root", "value": "dark"},
            ],
        ]
        inc = engine.StyleEngine(dom, rules)
        ref = NaiveReferenceEngine(dom, rules)
        _assert_equivalent_and_honest(self, inc, ref, batches)

    def test_05_randomized_differential_fuzz_300_batches(self) -> None:
        rng = random.Random(22938)
        tags = ["div", "section", "ul", "li", "span", "a", "p"]
        cls_pool = ["a", "b", "c", "flag", "dark", "item", "disabled", "special", "card", "badge"]
        attr_pool = ["data-state", "data-role", "rel", "href", "id", "class"]
        val_pool = ["on", "off", "https://x", "foo bar", "", "id1", "id2"]

        next_id = 0

        def make_node(depth: int) -> Dict[str, Any]:
            nonlocal next_id
            nid = f"n{next_id}"
            next_id += 1
            n_cls = rng.randint(0, 3)
            classes = rng.sample(cls_pool, n_cls)
            attrs: Dict[str, str] = {}
            if rng.random() < 0.3:
                attrs["data-state"] = rng.choice(["on", "off", ""])
            if rng.random() < 0.3:
                attrs["rel"] = rng.choice(["ext nav", "nav", "ext", ""])
            if rng.random() < 0.25:
                attrs["href"] = rng.choice(["https://site", "/local", ""])
            node: Dict[str, Any] = {
                "node_id": nid,
                "tag": rng.choice(tags),
                "classes": classes,
                "attrs": attrs,
                "children": [],
            }
            if rng.random() < 0.15:
                node["id"] = rng.choice(["id1", "id2", "id3"])
            if depth < 3:
                n_ch = rng.randint(1, 4) if depth < 2 else rng.randint(0, 3)
                for _ in range(n_ch):
                    node["children"].append(make_node(depth + 1))
            return node

        dom = make_node(0)
        rules = [
            {"selector": "*", "declarations": {"box-sizing": "border-box"}},
            {"selector": "#id1", "declarations": {"color": "#123", "--v1": "alpha"}},
            {"selector": "#id2.dark", "declarations": {"color": "#456 !important", "--v1": "beta"}},
            {"selector": ".dark .badge", "declarations": {"background": "black"}},
            {"selector": ".dark > .card", "declarations": {"border": "1px solid red"}},
            {"selector": ".flag + .item", "declarations": {"margin-left": "4px"}},
            {"selector": ".flag + .item + .item", "declarations": {"margin-left": "8px"}},
            {"selector": ".flag ~ .special", "declarations": {"opacity": "0.5"}},
            {"selector": ".flag + .card .badge", "declarations": {"padding": "2px"}},
            {"selector": ".flag ~ .card > .badge", "declarations": {"padding": "4px"}},
            {"selector": ".a > .b + .c", "declarations": {"z-index": "2"}},
            {"selector": ".a ~ .b + .c", "declarations": {"z-index": "3"}},
            {"selector": ".a + .b ~ .c", "declarations": {"z-index": "4"}},
            {"selector": "li:first-child", "declarations": {"border-top": "none"}},
            {"selector": "li:last-child", "declarations": {"border-bottom": "none"}},
            {"selector": ":first-child", "declarations": {"font-weight": "600"}},
            {"selector": ":last-child", "declarations": {"margin-bottom": "0"}},
            {"selector": ".item:nth-child(2n)", "declarations": {"background": "#eee"}},
            {"selector": ".item:nth-child(3n+1)", "declarations": {"background": "#ddd"}},
            {"selector": ".item:nth-child(-n+2)", "declarations": {"outline": "1px"}},
            {"selector": ".item:nth-child(2)", "declarations": {"outline": "2px"}},
            {"selector": ".card:first-child .badge", "declarations": {"color": "teal"}},
            {"selector": ".card:last-child > .badge", "declarations": {"color": "coral"}},
            {"selector": ".card:nth-child(2n) .special", "declarations": {"font-size": "18px"}},
            {"selector": ".card:nth-child(2n) + .card", "declarations": {"padding-top": "5px"}},
            {"selector": ".card:not(.disabled) .badge", "declarations": {"cursor": "pointer"}},
            {"selector": "li:not(:first-child)", "declarations": {"margin-top": "1px"}},
            {"selector": "a[href^='https://']", "declarations": {"color": "blue"}},
            {"selector": "[rel~='ext']", "declarations": {"text-decoration": "underline"}},
            {"selector": "[data-state='on']", "declarations": {"visibility": "visible"}},
            {"selector": "[data-state='on'] > span", "declarations": {"color": "green"}},
            {"selector": "[class~='special']", "declarations": {"--v2": "yes"}},
            {"selector": "[class='a b']", "declarations": {"border-radius": "4px"}},
            {"selector": "[id='id1'] ~ [data-state]", "declarations": {"margin-right": "3px"}},
            {"selector": ".a, .b, #id3", "declarations": {"--v1": "inherit"}},
            {"selector": "span:not([data-state='off'])", "declarations": {"direction": "rtl"}},
        ]

        inc = engine.StyleEngine(dom, rules)
        ref = NaiveReferenceEngine(dom, rules)
        inc_init = inc.compute_initial()
        ref_styles, _ = ref.compute_full()
        self.assertEqual(inc_init["computed_styles"], ref_styles)

        def is_descendant(candidate: engine.DOMNode, anc: engine.DOMNode) -> bool:
            c = candidate
            while c is not None:
                if c is anc:
                    return True
                c = c.parent
            return False

        for b_idx in range(300):
            batch: List[Dict[str, Any]] = []
            # Generate 1 to 4 sequential mutations using current live tree via ref
            n_muts = rng.choices([1, 2, 3, 4], weights=[5, 3, 1, 1])[0]
            # Simulate mutations against ref directly? Better: track batch, apply one by one to ref inside loop
            prev_ref_styles = ref_styles
            for _ in range(n_muts):
                live_ids = list(ref.nodes.keys())
                non_root_ids = [nid for nid in live_ids if nid != ref.root.node_id]
                op = rng.choice(
                    [
                        "add_class",
                        "remove_class",
                        "set_class",
                        "set_attr",
                        "remove_attr",
                        "set_id",
                        "set_inline_style",
                        "insert_child",
                        "remove_node",
                        "move_node",
                    ]
                )
                target = rng.choice(live_ids)
                mut: Dict[str, Any]
                if op in ("add_class", "remove_class"):
                    mut = {"op": op, "target": target, "value": rng.choice(cls_pool)}
                elif op == "set_class":
                    mut = {"op": op, "target": target, "value": rng.sample(cls_pool, rng.randint(0, 3))}
                elif op == "set_attr":
                    aname = rng.choice(attr_pool)
                    mut = {"op": op, "target": target, "name": aname, "value": rng.choice(val_pool)}
                elif op == "remove_attr":
                    mut = {"op": op, "target": target, "name": rng.choice(attr_pool)}
                elif op == "set_id":
                    mut = {"op": op, "target": target, "value": rng.choice(["id1", "id2", "id3", "", None])}
                elif op == "set_inline_style":
                    prop = rng.choice(["color", "font-size", "padding", "--v1", "--v2", "direction"])
                    val = rng.choice(["red", "red !important", "inherit", "12px", "", None])
                    mut = {"op": op, "target": target, "property": prop, "value": val}
                elif op == "insert_child":
                    if len(live_ids) > 120:
                        continue
                    parent_node = ref.nodes[target]
                    idx_choice = rng.choice([None, 0, len(parent_node.children), rng.randint(0, max(0, len(parent_node.children)))])
                    new_sub = make_node(2)
                    mut = {"op": "insert_child", "parent": target, "index": idx_choice, "node": new_sub}
                elif op == "remove_node":
                    if len(non_root_ids) <= 4:
                        continue
                    rem_id = rng.choice(non_root_ids)
                    mut = {"op": "remove_node", "target": rem_id}
                else:  # move_node
                    if not non_root_ids:
                        continue
                    mv_id = rng.choice(non_root_ids)
                    mv_node = ref.nodes[mv_id]
                    valid_parents = [nid for nid in live_ids if not is_descendant(ref.nodes[nid], mv_node)]
                    if not valid_parents:
                        continue
                    new_p = rng.choice(valid_parents)
                    p_len = len(ref.nodes[new_p].children)
                    idx_choice = rng.choice([None, 0, p_len, rng.randint(0, max(0, p_len))])
                    mut = {"op": "move_node", "target": mv_id, "new_parent": new_p, "index": idx_choice}

                batch.append(mut)
                ref.apply_mutation(mut)

            ref_styles, _ = ref.compute_full()
            inc_res = inc.apply_mutations(copy.deepcopy(batch))
            self.assertEqual(inc_res["computed_styles"], ref_styles, f"Fuzz mismatch at batch {b_idx}: {batch}")
            m = inc_res["metrics"]
            changed_nodes = sum(
                1 for nid, st in ref_styles.items() if nid not in prev_ref_styles or prev_ref_styles[nid] != st
            )
            self.assertGreaterEqual(m["selector_checks"], m["rules_evaluated"])
            self.assertGreaterEqual(m["nodes_restyled"], changed_nodes)
            if changed_nodes > 0:
                self.assertGreaterEqual(m["invalidated_nodes"], 1)

    def test_06_large_tree_2200_nodes_work_reduction_and_early_stop(self) -> None:
        dom = _build_large_multi_branch_dom(num_branches=20, cards_per_branch=18)
        rules = _build_large_rules(num_branches=20)

        inc = engine.StyleEngine(dom, rules)
        ref = NaiveReferenceEngine(dom, rules)
        self.assertGreaterEqual(len(inc.nodes), 2000)

        batches = [
            # 0: Localized leaf button class toggle
            [{"op": "add_class", "target": "b5_c7_btn", "value": "muted"}],
            # 1: Undo leaf toggle
            [{"op": "remove_class", "target": "b5_c7_btn", "value": "muted"}],
            # 2: Localized card active toggle (+ sibling & child & sibling-descendant)
            [{"op": "add_class", "target": "b3_c4", "value": "active"}],
            # 3: Localized branch toggle (.branch.open > .branch-hdr & .card-title)
            [{"op": "add_class", "target": "branch_11", "value": "open"}],
            # 4: Localized sibling insert at end of one branch list
            [
                {
                    "op": "insert_child",
                    "parent": "b7_list",
                    "index": None,
                    "node": {
                        "node_id": "b7_c_new",
                        "tag": "article",
                        "classes": ["card"],
                        "children": [
                            {"node_id": "b7_c_new_h", "tag": "h3", "classes": ["card-title"]},
                            {"node_id": "b7_c_new_btn", "tag": "button", "classes": ["btn"]},
                        ],
                    },
                }
            ],
            # 5: Localized sibling insert at front of one branch list
            [
                {
                    "op": "insert_child",
                    "parent": "b8_list",
                    "index": 0,
                    "node": {
                        "node_id": "b8_c_front",
                        "tag": "article",
                        "classes": ["card"],
                        "children": [{"node_id": "b8_c_front_h", "tag": "h3", "classes": ["card-title"]}],
                    },
                }
            ],
            # 6: Localized remove
            [{"op": "remove_node", "target": "b7_c_new"}],
            # 7: Localized move between two branches
            [{"op": "move_node", "target": "b8_c_front", "new_parent": "b9_list", "index": 0}],
            # 8: Localized inline style on leaf (0 selector checks!)
            [{"op": "set_inline_style", "target": "b14_c2_p", "property": "margin", "value": "10px"}],
            # 9: Root inherited color change ONLY (18 of 20 branches override color -> early-stop!)
            [{"op": "set_inline_style", "target": "root", "property": "color", "value": "#224466"}],
            # 10: Undo root inline color
            [{"op": "set_inline_style", "target": "root", "property": "color", "value": None}],
            # 11: Global root theme toggle (.theme-dark .badge + root color & --accent)
            [{"op": "add_class", "target": "root", "value": "theme-dark"}],
            # 12: Undo global root theme toggle
            [{"op": "remove_class", "target": "root", "value": "theme-dark"}],
        ]

        inc_m, ref_m = _assert_equivalent_and_honest(self, inc, ref, batches)

        # Verify localized batches 0..8 achieve << 5% of full-tree recompute!
        for idx in range(9):
            tot_rules_work = inc_m[idx]["rules_evaluated"] + inc_m[idx]["index_maintenance_ops"]
            tot_checks_work = inc_m[idx]["selector_checks"] + inc_m[idx]["index_maintenance_ops"]
            ratio_rules = tot_rules_work / ref_m[idx]["rules_evaluated"]
            ratio_checks = tot_checks_work / ref_m[idx]["selector_checks"]
            self.assertLess(
                ratio_rules,
                0.05,
                f"Localized batch {idx} rules+maint ratio too high: {ratio_rules:.4f} ({tot_rules_work} vs {ref_m[idx]['rules_evaluated']})",
            )
            self.assertLess(
                ratio_checks,
                0.05,
                f"Localized batch {idx} checks+maint ratio too high: {ratio_checks:.4f} ({tot_checks_work} vs {ref_m[idx]['selector_checks']})",
            )

        # Verify inline batch 8 did 0 rule evaluations
        self.assertEqual(inc_m[8]["rules_evaluated"], 0)
        self.assertEqual(inc_m[8]["nodes_restyled"], 1)

        # Verify inherited early-stop on batch 9 (root color changed; 18 of 20 branches override color!)
        self.assertEqual(inc_m[9]["rules_evaluated"], 0)
        self.assertLess(inc_m[9]["nodes_restyled"], len(inc.nodes) * 0.15)

        # Verify total across ALL 13 batches (including root theme toggle + undo!) is strictly < 5% (well under 20% target)
        sum_inc_rules = sum(m["rules_evaluated"] + m["index_maintenance_ops"] for m in inc_m)
        sum_ref_rules = sum(m["rules_evaluated"] for m in ref_m)
        sum_inc_checks = sum(m["selector_checks"] + m["index_maintenance_ops"] for m in inc_m)
        sum_ref_checks = sum(m["selector_checks"] for m in ref_m)
        self.assertLess(sum_inc_rules / sum_ref_rules, 0.05)
        self.assertLess(sum_inc_checks / sum_ref_checks, 0.05)

    def test_07_sublinear_scaling_250_vs_2500_nodes(self) -> None:
        # 250-node tree (2 branches x 20 cards) vs 2,500-node tree (20 branches x 20 cards)
        dom_small = _build_large_multi_branch_dom(num_branches=2, cards_per_branch=20)
        dom_large = _build_large_multi_branch_dom(num_branches=20, cards_per_branch=20)
        rules_small = _build_large_rules(num_branches=2)
        rules_large = _build_large_rules(num_branches=20)

        eng_s = engine.StyleEngine(dom_small, rules_small)
        eng_l = engine.StyleEngine(dom_large, rules_large)
        self.assertGreaterEqual(len(eng_s.nodes), 240)
        self.assertGreaterEqual(len(eng_l.nodes), 2400)
        eng_s.compute_initial()
        eng_l.compute_initial()

        localized_batches = [
            [{"op": "add_class", "target": "b0_c5", "value": "active"}],
            [{"op": "add_class", "target": "b0_c5_btn", "value": "muted"}],
            [{"op": "set_inline_style", "target": "b0_c5_p", "property": "padding", "value": "2px"}],
            [{"op": "remove_class", "target": "b0_c5", "value": "active"}],
        ]

        work_small = 0
        work_large = 0
        for batch in localized_batches:
            ms = eng_s.apply_mutations(copy.deepcopy(batch))["metrics"]
            ml = eng_l.apply_mutations(copy.deepcopy(batch))["metrics"]
            work_small += ms["selector_checks"] + ms["index_maintenance_ops"]
            work_large += ml["selector_checks"] + ml["index_maintenance_ops"]

        # 10x larger DOM + ~3x more rules -> localized work should stay strictly sublinear (< 2x)!
        self.assertLess(work_large / max(1, work_small), 2.0, f"Scaling not sublinear: small={work_small}, large={work_large}")

        # Fixed-stylesheet scaling (250 nodes vs 2,500 nodes with identical rules -> near O(1), <= 1.2x!)
        eng_s_same = engine.StyleEngine(dom_small, rules_large)
        eng_l_same = engine.StyleEngine(dom_large, rules_large)
        eng_s_same.compute_initial()
        eng_l_same.compute_initial()
        same_small = 0
        same_large = 0
        for batch in localized_batches:
            ms = eng_s_same.apply_mutations(copy.deepcopy(batch))["metrics"]
            ml = eng_l_same.apply_mutations(copy.deepcopy(batch))["metrics"]
            same_small += ms["selector_checks"] + ms["index_maintenance_ops"]
            same_large += ml["selector_checks"] + ml["index_maintenance_ops"]
        self.assertLessEqual(same_large / max(1, same_small), 1.2, f"Fixed-rules scaling: small={same_small}, large={same_large}")

    def test_08_run_payload_contract_and_determinism(self) -> None:
        payload = {
            "dom": _build_large_multi_branch_dom(num_branches=4, cards_per_branch=5),
            "rules": _build_large_rules(num_branches=4),
            "batches": [
                [{"op": "add_class", "target": "b1_c2", "value": "active"}],
                [{"op": "add_class", "target": "root", "value": "theme-dark"}],
                [{"op": "remove_class", "target": "root", "value": "theme-dark"}],
            ],
            "include_batch_styles": False,
        }
        out1 = engine.run(copy.deepcopy(payload))
        out2 = engine.run(copy.deepcopy(payload))

        def strip_timing(d: Dict[str, Any]) -> Dict[str, Any]:
            c = copy.deepcopy(d)
            c["initial"]["metrics"].pop("elapsed_ms", None)
            for b in c["batches"]:
                b["metrics"].pop("elapsed_ms", None)
            c["summary"].pop("total_batch_elapsed_ms", None)
            return c

        self.assertEqual(strip_timing(out1), strip_timing(out2))
        self.assertEqual(out1["status"], "ok")
        self.assertEqual(out1["rule_count"], len(payload["rules"]))
        self.assertNotIn("computed_styles", out1["batches"][0])
        # Summary equals sum of batch metrics (excluding initial)
        self.assertEqual(
            out1["summary"]["total_rules_evaluated"],
            sum(b["metrics"]["rules_evaluated"] for b in out1["batches"]),
        )
        self.assertEqual(
            out1["summary"]["total_index_maintenance_ops"],
            sum(b["metrics"]["index_maintenance_ops"] for b in out1["batches"]),
        )

    def test_09_wildcards_duplicate_ids_root_pseudos_and_unusual_nth(self) -> None:
        dom = {
            "node_id": "root",
            "tag": "div",
            "id": "dup",
            "classes": ["r"],
            "children": [
                {
                    "node_id": "c1",
                    "tag": "div",
                    "id": "dup",
                    "classes": ["box"],
                    "children": [{"node_id": "g1", "tag": "span"}],
                },
                {
                    "node_id": "c2",
                    "tag": "div",
                    "classes": ["box"],
                    "children": [{"node_id": "g2", "tag": "span", "classes": ["skip"]}],
                },
                {
                    "node_id": "c3",
                    "tag": "div",
                    "classes": ["box"],
                    "children": [{"node_id": "g3", "tag": "span"}],
                },
                {"node_id": "c4", "tag": "div", "classes": ["box"]},
                {"node_id": "c5", "tag": "div", "classes": ["box"]},
            ],
        }
        rules = [
            {"selector": ":first-child:last-child", "declarations": {"--sole": "yes"}},
            {"selector": ".dark *", "declarations": {"--dark-all": "1"}},
            {"selector": ".dark :first-child", "declarations": {"--dark-first": "1"}},
            {"selector": ".dark :last-child", "declarations": {"--dark-last": "1"}},
            {"selector": ".dark :not(.skip)", "declarations": {"--not-skip": "1"}},
            {"selector": ".flag + *", "declarations": {"border-left": "2px"}},
            {"selector": ".flag ~ *", "declarations": {"border-right": "2px"}},
            {"selector": ".flag + .box *", "declarations": {"outline": "1px"}},
            {"selector": "#dup", "declarations": {"color": "teal"}},
            {"selector": ".r #dup", "declarations": {"font-weight": "bold"}},
            {"selector": "#a#b", "declarations": {"display": "none"}},
            {"selector": ".box:nth-child(3n-1)", "declarations": {"padding": "3px"}},
            {"selector": ".box:nth-child(3n+5)", "declarations": {"padding": "5px"}},
            {"selector": ".box:nth-child(-2n+5)", "declarations": {"margin": "2px"}},
            {"selector": ".box:nth-child(-n)", "declarations": {"display": "none"}},
            {"selector": ".box:nth-child(n+4)", "declarations": {"opacity": "0.6"}},
            {"selector": ".box:nth-child(n)", "declarations": {"position": "relative"}},
        ]
        batches = [
            [],  # empty batch no-op
            [{"op": "add_class", "target": "root", "value": "dark"}],
            [{"op": "add_class", "target": "c1", "value": "flag"}],
            [{"op": "set_id", "target": "c1", "value": None}],  # root still has #dup!
            [{"op": "set_id", "target": "c3", "value": "dup"}],
            [{"op": "remove_node", "target": "c2"}],
            [{"op": "insert_child", "parent": "root", "index": 0, "node": {"node_id": "c0", "tag": "div", "classes": ["box"]}}],
            [{"op": "remove_class", "target": "root", "value": "dark"}],
            [{"op": "remove_node", "target": "c0"}, {"op": "remove_node", "target": "c1"}, {"op": "remove_node", "target": "c3"}, {"op": "remove_node", "target": "c4"}],
        ]
        inc = engine.StyleEngine(dom, rules)
        ref = NaiveReferenceEngine(dom, rules)
        inc_m, _ = _assert_equivalent_and_honest(self, inc, ref, batches)
        # Empty batch did zero work
        self.assertEqual(inc_m[0]["nodes_restyled"], 0)
        self.assertEqual(inc_m[0]["rules_evaluated"], 0)
        # Root error guards preserved
        with self.assertRaises(ValueError):
            inc.apply_mutations([{"op": "remove_node", "target": "root"}])
        with self.assertRaises(ValueError):
            inc.apply_mutations([{"op": "move_node", "target": "root", "new_parent": "c5"}])

    def test_10_apply_mutations_before_compute_initial_and_cross_hashseed_determinism(self) -> None:
        import os
        import subprocess

        dom = {"node_id": "root", "tag": "div", "children": [{"node_id": "a", "tag": "span", "classes": ["x"]}]}
        rules = [{"selector": ".x", "declarations": {"color": "red"}}, {"selector": ".y .x", "declarations": {"padding": "4px"}}]
        eng = engine.StyleEngine(dom, rules)
        res = eng.apply_mutations([{"op": "add_class", "target": "root", "value": "y"}])
        self.assertEqual(res["computed_styles"]["a"]["padding"], "4px")
        self.assertEqual(res["computed_styles"]["a"]["color"], "red")

        # Cross-process determinism across different PYTHONHASHSEED values
        sample_path = str(STARTER_DIR / "sample.json")
        outputs = []
        for seed in ("1", "987654321"):
            env = dict(os.environ)
            env["PYTHONHASHSEED"] = seed
            proc = subprocess.run(
                [sys.executable, str(STARTER_DIR / "engine.py"), sample_path],
                capture_output=True,
                text=True,
                check=True,
                env=env,
            )
            data = json.loads(proc.stdout)
            data["initial"]["metrics"].pop("elapsed_ms", None)
            for b in data["batches"]:
                b["metrics"].pop("elapsed_ms", None)
            data["summary"].pop("total_batch_elapsed_ms", None)
            outputs.append(data)
        self.assertEqual(outputs[0], outputs[1])


if __name__ == "__main__":
    unittest.main()
