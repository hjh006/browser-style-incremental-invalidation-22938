"""Eight baseline correctness unit tests for starter/engine.py (Order #22938)."""
from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

import engine

HERE = Path(__file__).resolve().parent


class TestBaselineStyleEngine(unittest.TestCase):
    def test_01_cli_sample_invocation(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(HERE / "engine.py"), str(HERE / "sample.json")],
            capture_output=True,
            text=True,
            check=True,
        )
        out = json.loads(proc.stdout)
        self.assertEqual(out["status"], "ok")
        self.assertEqual(out["node_count"], 9)
        self.assertEqual(out["final_styles"]["badge"]["background"], "#222")
        self.assertEqual(out["final_styles"]["item_0"]["font-weight"], "bold")
        self.assertNotIn("font-weight", out["final_styles"]["item_1"])
        self.assertEqual(out["final_styles"]["item_1"]["background"], "#f5f5f5")

    def test_02_specificity_source_order_and_important(self) -> None:
        dom = {
            "node_id": "root",
            "tag": "div",
            "id": "main",
            "classes": ["box", "primary"],
            "inline_style": {"padding": "12px", "color": "gray"},
        }
        rules = [
            {"selector": "div", "declarations": {"padding": "2px", "margin": "1px"}},
            {"selector": ".box", "declarations": {"margin": "4px", "color": "blue !important"}},
            {"selector": ".primary", "declarations": {"margin": "8px"}},
            {"selector": "#main", "declarations": {"margin": "16px", "color": "green"}},
        ]
        eng = engine.StyleEngine(dom, rules)
        res = eng.compute_initial()
        st = res["computed_styles"]["root"]
        self.assertEqual(st["margin"], "16px")
        self.assertEqual(st["padding"], "12px")
        self.assertEqual(st["color"], "blue")

    def test_03_combinators_descendant_child_and_siblings(self) -> None:
        dom = {
            "node_id": "r",
            "tag": "div",
            "classes": ["wrap"],
            "children": [
                {"node_id": "a", "tag": "span", "classes": ["a"]},
                {"node_id": "b", "tag": "span", "classes": ["b"]},
                {"node_id": "c", "tag": "span", "classes": ["c"]},
                {
                    "node_id": "box",
                    "tag": "div",
                    "children": [{"node_id": "deep", "tag": "span", "classes": ["b"]}],
                },
            ],
        }
        rules = [
            {"selector": ".wrap > .b", "declarations": {"border": "1px"}},
            {"selector": ".wrap .b", "declarations": {"padding": "3px"}},
            {"selector": ".a + .b", "declarations": {"margin-left": "5px"}},
            {"selector": ".a ~ .c", "declarations": {"opacity": "0.5"}},
        ]
        eng = engine.StyleEngine(dom, rules)
        init = eng.compute_initial()["computed_styles"]
        self.assertEqual(init["b"]["border"], "1px")
        self.assertEqual(init["b"]["padding"], "3px")
        self.assertEqual(init["b"]["margin-left"], "5px")
        self.assertEqual(init["c"]["opacity"], "0.5")
        self.assertNotIn("border", init["deep"])
        self.assertEqual(init["deep"]["padding"], "3px")

    def test_04_attribute_selectors_and_not_pseudo(self) -> None:
        dom = {
            "node_id": "r",
            "tag": "div",
            "children": [
                {"node_id": "n1", "tag": "a", "attrs": {"href": "https://example.com", "rel": "noopener external"}},
                {"node_id": "n2", "tag": "a", "attrs": {"href": "/local", "data-disabled": "1"}},
            ],
        }
        rules = [
            {"selector": "a[href^='https://']", "declarations": {"color": "teal"}},
            {"selector": "a[rel~='external']", "declarations": {"text-decoration": "underline"}},
            {"selector": "a[data-disabled]", "declarations": {"opacity": "0.4"}},
            {"selector": "a:not([data-disabled])", "declarations": {"cursor": "pointer"}},
        ]
        eng = engine.StyleEngine(dom, rules)
        styles = eng.compute_initial()["computed_styles"]
        self.assertEqual(styles["n1"]["color"], "teal")
        self.assertEqual(styles["n1"]["text-decoration"], "underline")
        self.assertEqual(styles["n1"]["cursor"], "pointer")
        self.assertEqual(styles["n2"]["opacity"], "0.4")
        self.assertNotIn("cursor", styles["n2"])

    def test_05_structural_pseudos_and_sibling_insert_remove(self) -> None:
        dom = {
            "node_id": "ul",
            "tag": "ul",
            "children": [
                {"node_id": "li1", "tag": "li"},
                {"node_id": "li2", "tag": "li"},
                {"node_id": "li3", "tag": "li"},
            ],
        }
        rules = [
            {"selector": "li:first-child", "declarations": {"border-top": "none"}},
            {"selector": "li:last-child", "declarations": {"border-bottom": "none"}},
            {"selector": "li:nth-child(2n+1)", "declarations": {"background": "white"}},
            {"selector": "li:nth-child(2n)", "declarations": {"background": "silver"}},
        ]
        eng = engine.StyleEngine(dom, rules)
        eng.compute_initial()
        res = eng.apply_mutations([{"op": "remove_node", "target": "li1"}])
        st = res["computed_styles"]
        self.assertNotIn("li1", st)
        self.assertEqual(st["li2"]["border-top"], "none")
        self.assertEqual(st["li2"]["background"], "white")
        self.assertEqual(st["li3"]["border-bottom"], "none")
        self.assertEqual(st["li3"]["background"], "silver")

    def test_06_inherited_properties_and_custom_variables(self) -> None:
        dom = {
            "node_id": "root",
            "tag": "div",
            "classes": ["shell"],
            "children": [
                {
                    "node_id": "mid",
                    "tag": "section",
                    "children": [{"node_id": "leaf", "tag": "p"}],
                },
                {"node_id": "override", "tag": "section", "classes": ["custom"]},
            ],
        }
        rules = [
            {"selector": ".shell", "declarations": {"color": "navy", "direction": "rtl", "--gap": "12px"}},
            {"selector": ".custom", "declarations": {"color": "maroon"}},
        ]
        eng = engine.StyleEngine(dom, rules)
        st = eng.compute_initial()["computed_styles"]
        self.assertEqual(st["leaf"]["color"], "navy")
        self.assertEqual(st["leaf"]["direction"], "rtl")
        self.assertEqual(st["leaf"]["--gap"], "12px")
        self.assertEqual(st["override"]["color"], "maroon")
        self.assertEqual(st["override"]["direction"], "rtl")

    def test_07_ancestor_class_toggle_and_consecutive_undo(self) -> None:
        dom = {
            "node_id": "root",
            "tag": "div",
            "children": [{"node_id": "card", "tag": "div", "classes": ["card"]}],
        }
        rules = [
            {"selector": ".dark .card", "declarations": {"background": "black", "color": "white"}},
            {"selector": ".card", "declarations": {"background": "white"}},
        ]
        eng = engine.StyleEngine(dom, rules)
        init = eng.compute_initial()["computed_styles"]
        b1 = eng.apply_mutations([{"op": "add_class", "target": "root", "value": "dark"}])["computed_styles"]
        self.assertEqual(b1["card"]["background"], "black")
        self.assertEqual(b1["card"]["color"], "white")
        b2 = eng.apply_mutations([{"op": "remove_class", "target": "root", "value": "dark"}])["computed_styles"]
        self.assertEqual(b2, init)

    def test_08_move_node_and_inline_style_mutation(self) -> None:
        dom = {
            "node_id": "root",
            "tag": "div",
            "children": [
                {"node_id": "p1", "tag": "div", "classes": ["zone-a"], "children": [{"node_id": "kid", "tag": "span"}]},
                {"node_id": "p2", "tag": "div", "classes": ["zone-b"], "children": []},
            ],
        }
        rules = [
            {"selector": ".zone-a span", "declarations": {"color": "red"}},
            {"selector": ".zone-b span", "declarations": {"color": "green"}},
        ]
        eng = engine.StyleEngine(dom, rules)
        self.assertEqual(eng.compute_initial()["computed_styles"]["kid"]["color"], "red")
        r1 = eng.apply_mutations([{"op": "move_node", "target": "kid", "new_parent": "p2"}])
        self.assertEqual(r1["computed_styles"]["kid"]["color"], "green")
        r2 = eng.apply_mutations([{"op": "set_inline_style", "target": "kid", "property": "color", "value": "orange"}])
        self.assertEqual(r2["computed_styles"]["kid"]["color"], "orange")


if __name__ == "__main__":
    unittest.main()
