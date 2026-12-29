"""20 comprehensive self-tests for solution/engine.py (Order #22938 / Bid #83107)."""
from __future__ import annotations

import copy
import random
import unittest

import engine


def _node(nid, tag="div", html_id=None, classes=None, attrs=None, inline_style=None, children=None):
    d = {"node_id": nid, "tag": tag}
    if html_id is not None:
        d["id"] = html_id
    if classes:
        d["classes"] = list(classes)
    if attrs:
        d["attrs"] = dict(attrs)
    if inline_style:
        d["inline_style"] = dict(inline_style)
    if children:
        d["children"] = list(children)
    return d


class TestIncrementalStyleEngine(unittest.TestCase):
    def test_01_rule_index_skips_unrelated_rules(self) -> None:
        dom = _node("root", "div", children=[_node("leaf", "span", classes=["target"])])
        rules = [{"selector": f".other-{i}", "declarations": {"padding": f"{i}px"}} for i in range(100)]
        rules.append({"selector": ".target.active", "declarations": {"color": "green"}})
        eng = engine.StyleEngine(dom, rules)
        eng.compute_initial()
        res = eng.apply_mutations([{"op": "add_class", "target": "leaf", "value": "active"}])
        self.assertEqual(res["computed_styles"]["leaf"]["color"], "green")
        self.assertEqual(res["metrics"]["nodes_restyled"], 1)
        self.assertLessEqual(res["metrics"]["rules_evaluated"], 3)

    def test_02_descendant_invalidation_filter_scoped(self) -> None:
        children = [_node(f"c{i}", "span", classes=["plain"]) for i in range(50)]
        children.append(_node("b1", "span", classes=["badge"]))
        dom = _node("root", "div", classes=["panel"], children=children)
        rules = [{"selector": ".panel.alert .badge", "declarations": {"background": "red"}}]
        eng = engine.StyleEngine(dom, rules)
        eng.compute_initial()
        res = eng.apply_mutations([{"op": "add_class", "target": "root", "value": "alert"}])
        self.assertEqual(res["computed_styles"]["b1"]["background"], "red")
        self.assertEqual(res["metrics"]["nodes_restyled"], 1)

    def test_03_direct_child_does_not_invalidate_grandchildren(self) -> None:
        dom = _node(
            "p",
            "div",
            classes=["box"],
            children=[_node("c", "div", classes=["row"], children=[_node("gc", "div", classes=["row"])])],
        )
        rules = [{"selector": ".box.open > .row", "declarations": {"display": "flex"}}]
        eng = engine.StyleEngine(dom, rules)
        eng.compute_initial()
        res = eng.apply_mutations([{"op": "add_class", "target": "p", "value": "open"}])
        self.assertEqual(res["computed_styles"]["c"]["display"], "flex")
        self.assertNotIn("display", res["computed_styles"]["gc"])
        self.assertEqual(res["metrics"]["nodes_restyled"], 1)

    def test_04_adjacent_sibling_plus_bounds_scan(self) -> None:
        dom = _node("ul", "ul", children=[_node(f"n{i}", "li", classes=["item"]) for i in range(30)])
        rules = [{"selector": ".item.sel + .item", "declarations": {"margin-top": "8px"}}]
        eng = engine.StyleEngine(dom, rules)
        eng.compute_initial()
        res = eng.apply_mutations([{"op": "add_class", "target": "n5", "value": "sel"}])
        self.assertEqual(res["computed_styles"]["n6"]["margin-top"], "8px")
        self.assertNotIn("margin-top", res["computed_styles"]["n7"])
        self.assertLessEqual(res["metrics"]["nodes_restyled"], 2)

    def test_05_general_sibling_tilde_only_following(self) -> None:
        dom = _node("ul", "ul", children=[_node(f"n{i}", "li", classes=["item"]) for i in range(6)])
        rules = [{"selector": ".mark ~ .item", "declarations": {"opacity": "0.5"}}]
        eng = engine.StyleEngine(dom, rules)
        eng.compute_initial()
        res = eng.apply_mutations([{"op": "add_class", "target": "n3", "value": "mark"}])
        self.assertNotIn("opacity", res["computed_styles"]["n2"])
        self.assertEqual(res["computed_styles"]["n4"]["opacity"], "0.5")
        self.assertEqual(res["computed_styles"]["n5"]["opacity"], "0.5")
        self.assertEqual(res["metrics"]["nodes_restyled"], 2)

    def test_06_sibling_descendant_chained_combinator(self) -> None:
        dom = _node(
            "root",
            "div",
            children=[
                _node("f", "div", classes=["flag"]),
                _node("g", "div", classes=["grp"], children=[_node("lbl", "span", classes=["lbl"])]),
            ],
        )
        rules = [{"selector": ".flag.on + .grp .lbl", "declarations": {"color": "crimson"}}]
        eng = engine.StyleEngine(dom, rules)
        eng.compute_initial()
        r1 = eng.apply_mutations([{"op": "add_class", "target": "f", "value": "on"}])
        self.assertEqual(r1["computed_styles"]["lbl"]["color"], "crimson")
        r2 = eng.apply_mutations([{"op": "remove_class", "target": "f", "value": "on"}])
        self.assertEqual(r2["computed_styles"]["lbl"]["color"], "black")

    def test_07_inherited_early_stop_skips_overridden_subtrees(self) -> None:
        branches = [
            _node(f"b{i}", "section", classes=["lock"] if i < 18 else [], children=[_node(f"b{i}_l{j}", "span") for j in range(10)])
            for i in range(20)
        ]
        dom = _node("root", "div", children=branches)
        rules = [{"selector": ".lock", "declarations": {"color": "navy"}}]
        eng = engine.StyleEngine(dom, rules)
        eng.compute_initial()
        res = eng.apply_mutations([{"op": "set_inline_style", "target": "root", "property": "color", "value": "purple"}])
        self.assertEqual(res["computed_styles"]["b0_l0"]["color"], "navy")
        self.assertEqual(res["computed_styles"]["b19_l0"]["color"], "purple")
        self.assertEqual(res["metrics"]["selector_checks"], 0)
        self.assertEqual(res["metrics"]["nodes_restyled"], 1 + 2 * 11)

    def test_08_inline_style_fast_path_zero_selector_checks(self) -> None:
        dom = _node("root", "div", classes=["card"])
        rules = [{"selector": ".card", "declarations": {"padding": "4px", "color": "blue"}}]
        eng = engine.StyleEngine(dom, rules)
        eng.compute_initial()
        res = eng.apply_mutations([{"op": "set_inline_style", "target": "root", "property": "padding", "value": "12px"}])
        self.assertEqual(res["computed_styles"]["root"]["padding"], "12px")
        self.assertEqual(res["metrics"]["selector_checks"], 0)
        self.assertEqual(res["metrics"]["nodes_restyled"], 1)

    def test_09_unreferenced_class_zero_work(self) -> None:
        dom = _node("root", "div", children=[_node("a", "span")])
        rules = [{"selector": ".real", "declarations": {"padding": "2px"}}]
        eng = engine.StyleEngine(dom, rules)
        eng.compute_initial()
        res = eng.apply_mutations([{"op": "add_class", "target": "a", "value": "js-only"}])
        self.assertEqual(res["metrics"]["nodes_restyled"], 0)
        self.assertEqual(res["metrics"]["selector_checks"], 0)

    def test_10_noop_mutations_zero_work(self) -> None:
        dom = _node("root", "div", classes=["a"], attrs={"data-x": "1"})
        rules = [{"selector": ".a", "declarations": {"color": "red"}}, {"selector": "[data-x='1']", "declarations": {"padding": "2px"}}]
        eng = engine.StyleEngine(dom, rules)
        eng.compute_initial()
        res = eng.apply_mutations(
            [
                {"op": "add_class", "target": "root", "value": "a"},
                {"op": "remove_class", "target": "root", "value": "missing"},
                {"op": "set_attr", "target": "root", "name": "data-x", "value": "1"},
            ]
        )
        self.assertEqual(res["metrics"]["nodes_restyled"], 0)
        self.assertEqual(res["metrics"]["selector_checks"], 0)

    def test_11_same_specificity_source_order_across_buckets(self) -> None:
        dom = _node("n", "div", classes=["a", "b"], attrs={"data-k": "1"})
        rules = [
            {"selector": ".b", "declarations": {"background": "first"}},
            {"selector": "[data-k='1']", "declarations": {"background": "second"}},
            {"selector": ".a", "declarations": {"background": "third"}},
        ]
        eng = engine.StyleEngine(dom, rules)
        self.assertEqual(eng.compute_initial()["computed_styles"]["n"]["background"], "third")
        r = eng.apply_mutations([{"op": "remove_class", "target": "n", "value": "a"}])
        self.assertEqual(r["computed_styles"]["n"]["background"], "second")

    def test_12_consecutive_undo_restores_initial_state(self) -> None:
        dom = _node(
            "root",
            "div",
            children=[
                _node("p1", "ul", children=[_node("a", "li", classes=["i"]), _node("b", "li", classes=["i"])]),
                _node("p2", "ul", classes=["alt"]),
            ],
        )
        rules = [
            {"selector": ".dark .i", "declarations": {"color": "white"}},
            {"selector": ".alt .i", "declarations": {"background": "teal"}},
            {"selector": "li:first-child", "declarations": {"font-weight": "bold"}},
        ]
        eng = engine.StyleEngine(dom, rules)
        init = copy.deepcopy(eng.compute_initial()["computed_styles"])
        eng.apply_mutations([{"op": "add_class", "target": "root", "value": "dark"}])
        eng.apply_mutations([{"op": "move_node", "target": "a", "new_parent": "p2", "index": 0}])
        eng.apply_mutations([{"op": "move_node", "target": "a", "new_parent": "p1", "index": 0}])
        final = eng.apply_mutations([{"op": "remove_class", "target": "root", "value": "dark"}])["computed_styles"]
        self.assertEqual(final, init)

    def test_13_custom_property_removal_propagation(self) -> None:
        dom = _node("root", "div", classes=["has-var"], children=[_node("child", "span")])
        rules = [{"selector": ".has-var", "declarations": {"--accent": "gold"}}]
        eng = engine.StyleEngine(dom, rules)
        self.assertEqual(eng.compute_initial()["computed_styles"]["child"]["--accent"], "gold")
        r = eng.apply_mutations([{"op": "remove_class", "target": "root", "value": "has-var"}])
        self.assertNotIn("--accent", r["computed_styles"]["child"])

    def test_14_explicit_inherit_keyword_through_override(self) -> None:
        dom = _node("r", "div", classes=["p"], children=[_node("c", "div", classes=["c"], children=[_node("gc", "span")])])
        rules = [
            {"selector": ".p", "declarations": {"color": "blue"}},
            {"selector": ".p.red", "declarations": {"color": "red"}},
            {"selector": ".c", "declarations": {"color": "green"}},
            {"selector": ".c.inh", "declarations": {"color": "inherit !important"}},
        ]
        eng = engine.StyleEngine(dom, rules)
        eng.compute_initial()
        eng.apply_mutations([{"op": "add_class", "target": "c", "value": "inh"}])
        r = eng.apply_mutations([{"op": "add_class", "target": "r", "value": "red"}])
        self.assertEqual(r["computed_styles"]["gc"]["color"], "red")

    def test_15_structural_pseudo_in_ancestor_invalidates_descendants(self) -> None:
        dom = _node(
            "ul",
            "ul",
            children=[
                _node("li1", "li", children=[_node("b1", "span", classes=["b"])]),
                _node("li2", "li", children=[_node("b2", "span", classes=["b"])]),
            ],
        )
        rules = [{"selector": "li:first-child .b", "declarations": {"background": "gold"}}]
        eng = engine.StyleEngine(dom, rules)
        self.assertEqual(eng.compute_initial()["computed_styles"]["b1"]["background"], "gold")
        r = eng.apply_mutations(
            [{"op": "insert_child", "parent": "ul", "index": 0, "node": _node("li0", "li", children=[_node("b0", "span", classes=["b"])])}]
        )
        self.assertEqual(r["computed_styles"]["b0"]["background"], "gold")
        self.assertNotIn("background", r["computed_styles"]["b1"])

    def test_16_negation_in_ancestor_invalidates_descendants(self) -> None:
        dom = _node("p", "div", children=[_node("c", "span", classes=["item"])])
        rules = [{"selector": "div:not(.hidden) .item", "declarations": {"display": "inline"}}]
        eng = engine.StyleEngine(dom, rules)
        self.assertEqual(eng.compute_initial()["computed_styles"]["c"]["display"], "inline")
        r = eng.apply_mutations([{"op": "add_class", "target": "p", "value": "hidden"}])
        self.assertNotIn("display", r["computed_styles"]["c"])

    def test_17_set_id_and_attr_cross_sync(self) -> None:
        dom = _node("r", "div", children=[_node("x", "div")])
        rules = [
            {"selector": "#hero", "declarations": {"padding": "10px"}},
            {"selector": "[id^='he']", "declarations": {"border": "1px"}},
        ]
        eng = engine.StyleEngine(dom, rules)
        eng.compute_initial()
        r1 = eng.apply_mutations([{"op": "set_id", "target": "x", "value": "hero"}])
        self.assertEqual(r1["computed_styles"]["x"]["padding"], "10px")
        self.assertEqual(r1["computed_styles"]["x"]["border"], "1px")
        r2 = eng.apply_mutations([{"op": "remove_attr", "target": "x", "name": "id"}])
        self.assertNotIn("padding", r2["computed_styles"]["x"])
        self.assertNotIn("border", r2["computed_styles"]["x"])

    def test_18_same_parent_move_node_reordering(self) -> None:
        dom = _node("ul", "ul", children=[_node("a", "li", classes=["a"]), _node("b", "li", classes=["b"]), _node("c", "li", classes=["c"])])
        rules = [
            {"selector": "li:first-child", "declarations": {"font-weight": "bold"}},
            {"selector": ".c + li", "declarations": {"color": "orange"}},
        ]
        eng = engine.StyleEngine(dom, rules)
        eng.compute_initial()
        r = eng.apply_mutations([{"op": "move_node", "target": "c", "new_parent": "ul", "index": 0}])
        self.assertEqual(r["computed_styles"]["c"]["font-weight"], "bold")
        self.assertEqual(r["computed_styles"]["a"]["color"], "orange")

    def test_19_nth_child_negative_formula(self) -> None:
        dom = _node("ul", "ul", children=[_node(f"n{i}", "li") for i in range(5)])
        rules = [{"selector": "li:nth-child(-n+2)", "declarations": {"top": "1"}}]
        eng = engine.StyleEngine(dom, rules)
        st = eng.compute_initial()["computed_styles"]
        self.assertEqual(st["n0"]["top"], "1")
        self.assertEqual(st["n1"]["top"], "1")
        self.assertNotIn("top", st["n2"])

    def test_20_large_tree_under_20pct_work_including_maintenance(self) -> None:
        rng = random.Random(22938)
        branches = [
            _node(
                f"b{b}",
                "section",
                classes=["panel"],
                children=[_node(f"b{b}_i{j}", "li", classes=["item", f"k{rng.randrange(15)}"]) for j in range(39)],
            )
            for b in range(40)
        ]
        dom = _node("root", "div", children=branches)
        rules = [{"selector": f".k{i}.hot-{i}", "declarations": {"padding": f"{i}px"}} for i in range(80)]
        rules.append({"selector": ".item.active", "declarations": {"background": "yellow"}})
        eng = engine.StyleEngine(dom, rules)
        eng.compute_initial()
        res = eng.apply_mutations([{"op": "add_class", "target": "b12_i7", "value": "active"}])
        m = res["metrics"]
        full_rules = len(eng.nodes) * len(rules)
        work_ratio = (m["rules_evaluated"] + m["index_maintenance_ops"]) / full_rules
        self.assertLess(work_ratio, 0.01)
        self.assertEqual(m["nodes_restyled"], 1)


if __name__ == "__main__":
    unittest.main()
