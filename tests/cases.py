"""44 hidden test cases for Order #22938 (Bid #83107): incremental style invalidation.

Categories:
- core (15): core CSS selector, cascade, combinator, structural, inheritance, reparenting, undo semantics
- edge (15): tricky combinator chains, :not/pseudo in ancestors, cross-synced id/class attrs, no-op batches
- perf (10): deterministic seeded 1,800-2,500 node trees enforcing <20% work ratio (incl. index maintenance)
- legacy (4): boundary & baseline compatibility cases
"""
from __future__ import annotations

import random
from typing import Any, Dict, List


def _make_node(
    nid: str,
    tag: str = "div",
    *,
    html_id: str | None = None,
    classes: List[str] | None = None,
    attrs: Dict[str, str] | None = None,
    inline_style: Dict[str, str] | None = None,
    children: List[Dict[str, Any]] | None = None,
) -> Dict[str, Any]:
    nd: Dict[str, Any] = {"node_id": nid, "tag": tag}
    if html_id is not None:
        nd["id"] = html_id
    if classes:
        nd["classes"] = list(classes)
    if attrs:
        nd["attrs"] = dict(attrs)
    if inline_style:
        nd["inline_style"] = dict(inline_style)
    if children:
        nd["children"] = list(children)
    return nd


def _build_multi_branch_tree(
    seed: int,
    num_branches: int,
    nodes_per_branch: int,
    override_color_branches: int = 0,
    badge_per_branch: int = 2,
) -> Dict[str, Any]:
    """Build deterministic multi-branch dashboard DOM tree."""
    rng = random.Random(seed)
    branches: List[Dict[str, Any]] = []
    for b in range(num_branches):
        b_classes = ["panel", f"branch-{b % 10}"]
        if b < override_color_branches:
            b_classes.append("color-isolated")
        b_children: List[Dict[str, Any]] = []
        hdr = _make_node(
            f"b{b}_hdr",
            "header",
            classes=["hdr"],
            children=[
                _make_node(f"b{b}_title", "h3", classes=["title"]),
                _make_node(f"b{b}_meta", "span", classes=["meta"]),
            ],
        )
        b_children.append(hdr)
        remaining = max(0, nodes_per_branch - 4)
        ul_items: List[Dict[str, Any]] = []
        for j in range(remaining):
            cls = ["item", f"k{rng.randrange(20)}"]
            if j < badge_per_branch:
                cls.append("badge")
            if j % 7 == 0:
                cls.append("lead")
            attrs = {"data-idx": str(j), "data-group": f"g{j % 5}"}
            ul_items.append(_make_node(f"b{b}_n{j}", "li", classes=cls, attrs=attrs))
        b_children.append(_make_node(f"b{b}_list", "ul", classes=["list"], children=ul_items))
        branches.append(
            _make_node(
                f"b{b}",
                "section",
                classes=b_classes,
                attrs={"data-branch": str(b)},
                children=b_children,
            )
        )
    return _make_node("root", "div", html_id="app", classes=["theme-light", "shell"], children=branches)


def _build_realistic_rules(count: int = 90) -> List[Dict[str, Any]]:
    """Build a realistic stylesheet with keyed class/id/attr/tag/combinator rules."""
    rules: List[Dict[str, Any]] = [
        {"selector": "#app", "declarations": {"color": "#1a1a1a", "font-size": "14px", "--theme": "light", "--accent": "#0055ff"}},
        {"selector": "#app.theme-dark", "declarations": {"color": "#f0f0f0", "--theme": "dark", "--accent": "#33ccff"}},
        {"selector": ".theme-dark .badge", "declarations": {"background": "#223344", "border": "1px solid #33ccff"}},
        {"selector": ".theme-dark .panel > .hdr", "declarations": {"background": "#181818"}},
        {"selector": ".panel", "declarations": {"padding": "8px", "margin": "4px"}},
        {"selector": ".panel.color-isolated", "declarations": {"color": "#333333", "--theme": "isolated"}},
        {"selector": ".panel.alert .badge", "declarations": {"background": "#ffdddd", "border": "2px solid red"}},
        {"selector": ".panel.compact > .hdr", "declarations": {"padding": "2px", "height": "24px"}},
        {"selector": ".panel > .hdr", "declarations": {"padding": "6px"}},
        {"selector": ".hdr > .title", "declarations": {"font-weight": "700"}},
        {"selector": ".item", "declarations": {"padding": "3px"}},
        {"selector": ".item.active", "declarations": {"background": "#eef6ff", "outline": "1px solid blue"}},
        {"selector": ".item.selected + .item", "declarations": {"border-top": "2px solid orange"}},
        {"selector": ".item.pin ~ .item.badge", "declarations": {"opacity": "0.85"}},
        {"selector": ".item[data-state='ready']", "declarations": {"border-left": "3px solid green"}},
        {"selector": ".item:not(.disabled)", "declarations": {"cursor": "pointer"}},
    ]
    idx = 0
    while len(rules) < count:
        k = idx % 20
        variant = idx % 5
        if variant == 0:
            rules.append({"selector": f".k{k}.hot-{idx}", "declarations": {"padding-left": f"{(idx % 12) + 1}px"}})
        elif variant == 1:
            rules.append({"selector": f".branch-{idx % 10} .k{k}.flag-{idx}", "declarations": {"margin-right": f"{idx % 8}px"}})
        elif variant == 2:
            rules.append({"selector": f"li[data-tag='t{idx}']", "declarations": {"z-index": str(idx)}})
        elif variant == 3:
            rules.append({"selector": f"#spot-{idx}", "declarations": {"letter-spacing": "1px"}})
        else:
            rules.append({"selector": f".k{k} > span.sub-{idx}", "declarations": {"display": "inline-block"}})
        idx += 1
    return rules[:count]


def _build_core_cases() -> List[Dict[str, Any]]:
    cases: List[Dict[str, Any]] = []

    # 1. Ancestor class toggle (切换祖先类)
    cases.append(
        {
            "id": "core_01_ancestor_class_toggle_descendant",
            "category": "core",
            "blocker_hints": ["ancestor"],
            "workload": {
                "dom": _make_node(
                    "root",
                    "div",
                    classes=["app"],
                    children=[
                        _make_node(
                            "left",
                            "section",
                            classes=["pane"],
                            children=[
                                _make_node("l_card", "div", classes=["card"], children=[_make_node("l_badge", "span", classes=["badge"])]),
                                _make_node("l_plain", "p"),
                            ],
                        ),
                        _make_node(
                            "right",
                            "section",
                            classes=["pane"],
                            children=[_make_node("r_badge", "span", classes=["badge"])],
                        ),
                    ],
                ),
                "rules": [
                    {"selector": ".badge", "declarations": {"background": "gray", "padding": "2px"}},
                    {"selector": ".pane.dark .badge", "declarations": {"background": "black", "color": "white"}},
                    {"selector": ".app.compact .card .badge", "declarations": {"padding": "0px"}},
                ],
                "batches": [
                    [{"op": "add_class", "target": "left", "value": "dark"}],
                    [{"op": "add_class", "target": "root", "value": "compact"}],
                    [{"op": "remove_class", "target": "left", "value": "dark"}],
                ],
            },
        }
    )

    # 2. Direct child combinator toggle
    cases.append(
        {
            "id": "core_02_direct_child_combinator_toggle",
            "category": "core",
            "blocker_hints": ["child"],
            "workload": {
                "dom": _make_node(
                    "p",
                    "div",
                    classes=["panel"],
                    children=[
                        _make_node("c1", "div", classes=["body"], children=[_make_node("gc1", "div", classes=["body"])]),
                        _make_node("c2", "span", classes=["note"]),
                    ],
                ),
                "rules": [
                    {"selector": ".panel.open > .body", "declarations": {"display": "block", "border": "1px solid green"}},
                    {"selector": ".panel > .note", "declarations": {"opacity": "0.7"}},
                ],
                "batches": [
                    [{"op": "add_class", "target": "p", "value": "open"}],
                    [{"op": "remove_class", "target": "p", "value": "open"}],
                ],
            },
        }
    )

    # 3. Adjacent sibling (+) & chained (+)
    cases.append(
        {
            "id": "core_03_adjacent_sibling_plus_toggle",
            "category": "core",
            "blocker_hints": ["sibling"],
            "workload": {
                "dom": _make_node(
                    "nav",
                    "div",
                    children=[
                        _make_node("t1", "a", classes=["tab"]),
                        _make_node("t2", "a", classes=["tab"]),
                        _make_node("t3", "a", classes=["tab"]),
                        _make_node("t4", "a", classes=["tab"]),
                    ],
                ),
                "rules": [
                    {"selector": ".tab.active + .tab", "declarations": {"margin-left": "8px"}},
                    {"selector": ".tab.active + .tab + .tab", "declarations": {"opacity": "0.6"}},
                ],
                "batches": [
                    [{"op": "add_class", "target": "t1", "value": "active"}],
                    [{"op": "remove_class", "target": "t1", "value": "active"}, {"op": "add_class", "target": "t2", "value": "active"}],
                ],
            },
        }
    )

    # 4. General sibling (~)
    cases.append(
        {
            "id": "core_04_general_sibling_tilde_toggle",
            "category": "core",
            "blocker_hints": ["sibling"],
            "workload": {
                "dom": _make_node(
                    "box",
                    "div",
                    children=[
                        _make_node("r0", "div", classes=["row"]),
                        _make_node("d1", "hr", classes=["divider"]),
                        _make_node("r1", "div", classes=["row"]),
                        _make_node("r2", "div", classes=["row", "pinned"]),
                        _make_node("r3", "div", classes=["row"]),
                    ],
                ),
                "rules": [
                    {"selector": ".divider.warn ~ .row", "declarations": {"border-left": "3px solid red"}},
                    {"selector": ".divider.warn ~ .row.pinned", "declarations": {"background": "pink"}},
                ],
                "batches": [
                    [{"op": "add_class", "target": "d1", "value": "warn"}],
                    [{"op": "remove_class", "target": "d1", "value": "warn"}],
                ],
            },
        }
    )

    # 5. Sibling insertion (兄弟插入)
    cases.append(
        {
            "id": "core_05_sibling_insertion_structural_and_combinators",
            "category": "core",
            "blocker_hints": ["sibling", "structural"],
            "workload": {
                "dom": _make_node(
                    "ul",
                    "ul",
                    children=[
                        _make_node("li1", "li", classes=["item", "hot"]),
                        _make_node("li2", "li", classes=["item"]),
                        _make_node("li3", "li", classes=["item"]),
                    ],
                ),
                "rules": [
                    {"selector": "li:first-child", "declarations": {"border-top": "2px solid black"}},
                    {"selector": "li:last-child", "declarations": {"border-bottom": "2px solid black"}},
                    {"selector": "li:nth-child(2n+1)", "declarations": {"background": "white"}},
                    {"selector": "li:nth-child(2n)", "declarations": {"background": "gray"}},
                    {"selector": ".hot + li", "declarations": {"margin-top": "6px"}},
                    {"selector": ".mark ~ li", "declarations": {"padding-left": "10px"}},
                ],
                "batches": [
                    [{"op": "insert_child", "parent": "ul", "index": 0, "node": _make_node("li0", "li", classes=["item", "mark"])}],
                    [{"op": "insert_child", "parent": "ul", "index": 2, "node": _make_node("li_mid", "li", classes=["item"])}],
                    [{"op": "insert_child", "parent": "ul", "node": _make_node("li_end", "li", classes=["item"])}],
                ],
            },
        }
    )

    # 6. Sibling removal
    cases.append(
        {
            "id": "core_06_sibling_removal_structural_and_combinators",
            "category": "core",
            "blocker_hints": ["sibling", "structural"],
            "workload": {
                "dom": _make_node(
                    "ul",
                    "ul",
                    children=[
                        _make_node("a", "li", classes=["lead"], children=[_make_node("a_sub", "span")]),
                        _make_node("b", "li", classes=["item"]),
                        _make_node("c", "li", classes=["item"]),
                        _make_node("d", "li", classes=["item"]),
                    ],
                ),
                "rules": [
                    {"selector": "li:first-child", "declarations": {"font-weight": "bold"}},
                    {"selector": "li:last-child", "declarations": {"margin-bottom": "0"}},
                    {"selector": "li:nth-child(2n)", "declarations": {"background": "silver"}},
                    {"selector": ".lead + li", "declarations": {"border-left": "4px solid blue"}},
                    {"selector": ".lead ~ li", "declarations": {"opacity": "0.9"}},
                ],
                "batches": [
                    [{"op": "remove_node", "target": "a"}],
                    [{"op": "remove_node", "target": "d"}],
                ],
            },
        }
    )

    # 7. Subtree reparenting (子树重挂)
    cases.append(
        {
            "id": "core_07_subtree_reparenting_cross_parent",
            "category": "core",
            "blocker_hints": ["ancestor", "inheritance", "sibling"],
            "workload": {
                "dom": _make_node(
                    "root",
                    "div",
                    children=[
                        _make_node(
                            "z1",
                            "section",
                            classes=["zone-a"],
                            children=[
                                _make_node(
                                    "sub",
                                    "div",
                                    classes=["widget"],
                                    children=[
                                        _make_node("sub_t", "h4", classes=["label"]),
                                        _make_node("sub_p", "p", children=[_make_node("sub_s", "span", classes=["leaf"])]),
                                    ],
                                ),
                                _make_node("z1_after", "div", classes=["sib"]),
                            ],
                        ),
                        _make_node(
                            "z2",
                            "section",
                            classes=["zone-b"],
                            children=[_make_node("z2_first", "div", classes=["sib"])],
                        ),
                    ],
                ),
                "rules": [
                    {"selector": ".zone-a", "declarations": {"color": "navy", "--accent": "blue"}},
                    {"selector": ".zone-b", "declarations": {"color": "darkgreen", "--accent": "emerald", "direction": "rtl"}},
                    {"selector": ".zone-a .leaf", "declarations": {"background": "lightblue"}},
                    {"selector": ".zone-b .leaf", "declarations": {"background": "lightgreen"}},
                    {"selector": ".widget + .sib", "declarations": {"margin-top": "12px"}},
                    {"selector": ".sib:first-child", "declarations": {"border-top": "1px solid black"}},
                ],
                "batches": [
                    [{"op": "move_node", "target": "sub", "new_parent": "z2", "index": 0}],
                    [{"op": "move_node", "target": "sub", "new_parent": "z1", "index": 1}],
                ],
            },
        }
    )

    # 8. Inherited override (继承覆盖)
    cases.append(
        {
            "id": "core_08_inherited_override_and_early_stop",
            "category": "core",
            "blocker_hints": ["inheritance"],
            "workload": {
                "dom": _make_node(
                    "root",
                    "div",
                    classes=["base"],
                    children=[
                        _make_node(
                            "open_branch",
                            "div",
                            children=[_make_node("open_leaf", "span")],
                        ),
                        _make_node(
                            "ov_branch",
                            "div",
                            classes=["override"],
                            children=[_make_node("ov_leaf", "span")],
                        ),
                    ],
                ),
                "rules": [
                    {"selector": ".base", "declarations": {"color": "navy", "font-size": "14px", "visibility": "visible", "--tok": "v1"}},
                    {"selector": ".base.alt", "declarations": {"color": "crimson", "font-size": "18px", "visibility": "hidden", "--tok": "v2"}},
                    {"selector": ".override", "declarations": {"color": "teal", "--tok": "locked"}},
                ],
                "batches": [
                    [{"op": "add_class", "target": "root", "value": "alt"}],
                    [{"op": "remove_class", "target": "ov_branch", "value": "override"}],
                    [{"op": "remove_class", "target": "root", "value": "alt"}],
                ],
            },
        }
    )

    # 9. Same-specificity rule source order (同优先级规则顺序)
    cases.append(
        {
            "id": "core_09_same_specificity_source_order",
            "category": "core",
            "blocker_hints": ["cascade"],
            "workload": {
                "dom": _make_node(
                    "root",
                    "div",
                    children=[
                        _make_node("n1", "div", classes=["alpha", "beta"], attrs={"data-k": "1"}),
                        _make_node("n2", "div", classes=["beta", "alpha"], attrs={"data-k": "1"}),
                    ],
                ),
                "rules": [
                    {"selector": ".alpha", "declarations": {"background": "red", "padding": "1px"}},
                    {"selector": "[data-k='1']", "declarations": {"background": "green"}},
                    {"selector": ".beta", "declarations": {"background": "blue", "padding": "2px"}},
                    {"selector": ":first-child", "declarations": {"background": "gold"}},
                ],
                "batches": [
                    [{"op": "remove_class", "target": "n2", "value": "beta"}],
                    [{"op": "add_class", "target": "n2", "value": "beta"}],
                    [{"op": "remove_attr", "target": "n2", "name": "data-k"}],
                    [{"op": "remove_class", "target": "n2", "value": "beta"}],
                ],
            },
        }
    )

    # 10. Consecutive undo (连续撤销)
    cases.append(
        {
            "id": "core_10_consecutive_undo_multi_step",
            "category": "core",
            "blocker_hints": ["ancestor", "sibling", "inheritance"],
            "workload": {
                "dom": _make_node(
                    "root",
                    "div",
                    classes=["app"],
                    children=[
                        _make_node(
                            "c1",
                            "section",
                            classes=["box"],
                            children=[
                                _make_node("x1", "li", classes=["item"], attrs={"data-v": "a"}),
                                _make_node("x2", "li", classes=["item"]),
                            ],
                        ),
                        _make_node("c2", "section", classes=["box", "alt"], children=[]),
                    ],
                ),
                "rules": [
                    {"selector": ".app.night", "declarations": {"color": "white", "--bg": "dark"}},
                    {"selector": ".app.night .item", "declarations": {"background": "#222"}},
                    {"selector": ".alt .item", "declarations": {"border": "2px solid lime"}},
                    {"selector": "#special", "declarations": {"font-size": "22px"}},
                    {"selector": "li[data-v='b']", "declarations": {"margin": "9px"}},
                    {"selector": "li:first-child", "declarations": {"font-weight": "700"}},
                ],
                "batches": [
                    [{"op": "add_class", "target": "root", "value": "night"}],
                    [{"op": "insert_child", "parent": "c1", "index": 0, "node": _make_node("x0", "li", classes=["item"])}],
                    [{"op": "set_attr", "target": "x1", "name": "data-v", "value": "b"}],
                    [{"op": "set_id", "target": "x2", "value": "special"}],
                    [{"op": "set_inline_style", "target": "x1", "property": "color", "value": "orange"}],
                    [{"op": "move_node", "target": "x1", "new_parent": "c2", "index": 0}],
                    # Consecutive reverse undo steps
                    [{"op": "move_node", "target": "x1", "new_parent": "c1", "index": 1}],
                    [{"op": "set_inline_style", "target": "x1", "property": "color", "value": None}],
                    [{"op": "set_id", "target": "x2", "value": None}],
                    [{"op": "set_attr", "target": "x1", "name": "data-v", "value": "a"}],
                    [{"op": "remove_node", "target": "x0"}],
                    [{"op": "remove_class", "target": "root", "value": "night"}],
                ],
            },
        }
    )

    # 11. Full cascade specificity & !important precedence
    cases.append(
        {
            "id": "core_11_specificity_cascade_and_important",
            "category": "core",
            "blocker_hints": ["cascade"],
            "workload": {
                "dom": _make_node(
                    "root",
                    "div",
                    html_id="hero",
                    classes=["a", "b"],
                    inline_style={"color": "gray", "padding": "10px", "margin": "10px !important"},
                ),
                "rules": [
                    {"selector": "div", "declarations": {"color": "brown !important", "padding": "1px", "margin": "1px !important"}},
                    {"selector": ".a", "declarations": {"color": "blue !important", "padding": "2px"}},
                    {"selector": ".a.b", "declarations": {"color": "purple !important", "border": "1px"}},
                    {"selector": "#hero", "declarations": {"color": "green", "padding": "4px !important", "margin": "4px !important"}},
                ],
                "batches": [
                    [{"op": "remove_class", "target": "root", "value": "b"}],
                    [{"op": "set_inline_style", "target": "root", "property": "color", "value": "cyan !important"}],
                    [{"op": "set_inline_style", "target": "root", "property": "color", "value": None}],
                ],
            },
        }
    )

    # 12. All 4 attribute selector operators
    cases.append(
        {
            "id": "core_12_attribute_selectors_all_operators",
            "category": "core",
            "blocker_hints": ["attr"],
            "workload": {
                "dom": _make_node(
                    "root",
                    "div",
                    children=[
                        _make_node("a1", "a", attrs={"data-x": "1", "rel": "foo bar", "href": "https://a.test"}),
                        _make_node("a2", "a", attrs={"href": "/home"}),
                    ],
                ),
                "rules": [
                    {"selector": "a[data-x]", "declarations": {"padding": "2px"}},
                    {"selector": "a[data-x='2']", "declarations": {"background": "yellow"}},
                    {"selector": "a[rel~='bar']", "declarations": {"border": "1px"}},
                    {"selector": "a[href^='https://']", "declarations": {"color": "blue"}},
                ],
                "batches": [
                    [{"op": "set_attr", "target": "a1", "name": "data-x", "value": "2"}],
                    [{"op": "set_attr", "target": "a2", "name": "rel", "value": "baz bar"}, {"op": "set_attr", "target": "a2", "name": "href", "value": "https://b.test"}],
                    [{"op": "remove_attr", "target": "a1", "name": "data-x"}, {"op": "remove_attr", "target": "a1", "name": "rel"}],
                ],
            },
        }
    )

    # 13. set_id mutations on subject, ancestor, and sibling
    cases.append(
        {
            "id": "core_13_set_id_and_id_selectors",
            "category": "core",
            "blocker_hints": ["ancestor", "sibling"],
            "workload": {
                "dom": _make_node(
                    "root",
                    "div",
                    children=[
                        _make_node("h", "header", html_id="old-hdr", children=[_make_node("ht", "h1", classes=["t"])]),
                        _make_node("body", "main", classes=["m"]),
                    ],
                ),
                "rules": [
                    {"selector": "#old-hdr", "declarations": {"padding": "4px"}},
                    {"selector": "#new-hdr", "declarations": {"padding": "8px"}},
                    {"selector": "#new-hdr .t", "declarations": {"color": "purple"}},
                    {"selector": "#new-hdr + .m", "declarations": {"margin-top": "20px"}},
                    {"selector": "[id^='new-']", "declarations": {"border": "1px solid black"}},
                ],
                "batches": [
                    [{"op": "set_id", "target": "h", "value": "new-hdr"}],
                    [{"op": "set_id", "target": "h", "value": None}],
                ],
            },
        }
    )

    # 14. :not(simple) across multiple simple selector types
    cases.append(
        {
            "id": "core_14_not_pseudo_simple_selectors",
            "category": "core",
            "blocker_hints": ["not"],
            "workload": {
                "dom": _make_node(
                    "ul",
                    "ul",
                    children=[
                        _make_node("i1", "li", classes=["opt"]),
                        _make_node("i2", "li", html_id="skip", classes=["opt", "disabled"]),
                        _make_node("i3", "span", classes=["opt"], attrs={"hidden": "1"}),
                    ],
                ),
                "rules": [
                    {"selector": ".opt:not(.disabled)", "declarations": {"opacity": "1"}},
                    {"selector": ".opt:not(#skip)", "declarations": {"padding": "4px"}},
                    {"selector": ".opt:not([hidden])", "declarations": {"display": "block"}},
                    {"selector": ".opt:not(span)", "declarations": {"margin": "2px"}},
                    {"selector": ".opt:not(:first-child)", "declarations": {"border-top": "1px solid gray"}},
                ],
                "batches": [
                    [{"op": "remove_class", "target": "i2", "value": "disabled"}, {"op": "set_id", "target": "i2", "value": None}],
                    [{"op": "remove_attr", "target": "i3", "name": "hidden"}],
                ],
            },
        }
    )

    # 15. Selector lists with different specificities & mixed batch
    cases.append(
        {
            "id": "core_15_selector_list_comma_and_mixed_batch",
            "category": "core",
            "blocker_hints": ["cascade"],
            "workload": {
                "dom": _make_node(
                    "root",
                    "div",
                    children=[
                        _make_node("b1", "button", html_id="go", classes=["btn"]),
                        _make_node("b2", "button", classes=["btn"]),
                    ],
                ),
                "rules": [
                    {"selector": "button, #go", "declarations": {"background": "blue"}},
                    {"selector": ".btn", "declarations": {"background": "gray"}},
                ],
                "batches": [
                    [{"op": "set_id", "target": "b1", "value": None}, {"op": "set_id", "target": "b2", "value": "go"}],
                ],
            },
        }
    )
    return cases


def _build_edge_cases() -> List[Dict[str, Any]]:
    cases: List[Dict[str, Any]] = []

    # 1. Sibling followed by descendant/child (.a + .b .c, .a ~ .b > .c)
    cases.append(
        {
            "id": "edge_01_sibling_followed_by_descendant",
            "category": "edge",
            "blocker_hints": ["sibling"],
            "workload": {
                "dom": _make_node(
                    "root",
                    "div",
                    children=[
                        _make_node("f", "div", classes=["flag"]),
                        _make_node("g1", "div", classes=["grp"], children=[_make_node("l1", "span", classes=["lbl"])]),
                        _make_node("g2", "div", classes=["grp"], children=[_make_node("w2", "div", children=[_make_node("l2", "span", classes=["lbl"])])]),
                    ],
                ),
                "rules": [
                    {"selector": ".flag.on + .grp .lbl", "declarations": {"color": "red"}},
                    {"selector": ".flag.on ~ .grp > .lbl", "declarations": {"font-weight": "bold"}},
                    {"selector": ".flag.on ~ .grp .lbl", "declarations": {"padding": "3px"}},
                ],
                "batches": [
                    [{"op": "add_class", "target": "f", "value": "on"}],
                    [{"op": "insert_child", "parent": "root", "index": 1, "node": _make_node("sep", "hr")}],
                    [{"op": "remove_node", "target": "sep"}],
                    [{"op": "remove_class", "target": "f", "value": "on"}],
                ],
            },
        }
    )

    # 2. Direct child followed by sibling (.p > .a + .b, .p > .a ~ .c)
    cases.append(
        {
            "id": "edge_02_child_followed_by_sibling",
            "category": "edge",
            "blocker_hints": ["sibling", "child"],
            "workload": {
                "dom": _make_node(
                    "p",
                    "div",
                    classes=["parent"],
                    children=[
                        _make_node("a", "span", classes=["lead"]),
                        _make_node("b", "span", classes=["item"]),
                        _make_node("c", "span", classes=["item"]),
                    ],
                ),
                "rules": [
                    {"selector": ".parent.hot > .lead + .item", "declarations": {"border": "1px solid red"}},
                    {"selector": ".parent.hot > .lead ~ .item", "declarations": {"padding": "5px"}},
                ],
                "batches": [
                    [{"op": "add_class", "target": "p", "value": "hot"}],
                    [{"op": "remove_class", "target": "a", "value": "lead"}],
                    [{"op": "add_class", "target": "a", "value": "lead"}],
                ],
            },
        }
    )

    # 3. Negation inside ancestor & sibling compounds
    cases.append(
        {
            "id": "edge_03_negation_in_ancestor_and_sibling_compounds",
            "category": "edge",
            "blocker_hints": ["ancestor", "sibling"],
            "workload": {
                "dom": _make_node(
                    "wrap",
                    "div",
                    children=[
                        _make_node("s1", "li", classes=["sep"]),
                        _make_node("s2", "li", classes=["item"]),
                        _make_node("s3", "li", classes=["item"]),
                    ],
                ),
                "rules": [
                    {"selector": "div:not(.collapsed) .item", "declarations": {"display": "block"}},
                    {"selector": "li:not(.sep) + li.item", "declarations": {"margin-top": "4px"}},
                    {"selector": ":not(.sep) ~ .item", "declarations": {"padding-left": "6px"}},
                ],
                "batches": [
                    [{"op": "add_class", "target": "wrap", "value": "collapsed"}],
                    [{"op": "remove_class", "target": "wrap", "value": "collapsed"}],
                    [{"op": "remove_class", "target": "s1", "value": "sep"}],
                    [{"op": "insert_child", "parent": "wrap", "index": 0, "node": _make_node("s0", "div")}],
                ],
            },
        }
    )

    # 4. Structural pseudo inside ancestor & sibling compounds
    cases.append(
        {
            "id": "edge_04_structural_pseudo_in_ancestor_and_sibling",
            "category": "edge",
            "blocker_hints": ["structural", "sibling"],
            "workload": {
                "dom": _make_node(
                    "ul",
                    "ul",
                    children=[
                        _make_node("n1", "li", children=[_make_node("b1", "span", classes=["badge"])]),
                        _make_node("n2", "li", children=[_make_node("b2", "span", classes=["badge"])]),
                        _make_node("n3", "li", children=[_make_node("b3", "span", classes=["badge"])]),
                    ],
                ),
                "rules": [
                    {"selector": "li:first-child .badge", "declarations": {"background": "gold"}},
                    {"selector": "li:last-child .badge", "declarations": {"background": "silver"}},
                    {"selector": "li:nth-child(2n) > .badge", "declarations": {"border": "1px solid blue"}},
                    {"selector": "li:first-child + li", "declarations": {"margin-top": "10px"}},
                ],
                "batches": [
                    [{"op": "insert_child", "parent": "ul", "index": 0, "node": _make_node("n0", "li", children=[_make_node("b0", "span", classes=["badge"])])}],
                    [{"op": "remove_node", "target": "n3"}],
                    [{"op": "remove_node", "target": "n0"}],
                ],
            },
        }
    )

    # 5. :nth-child formulas edge cases
    cases.append(
        {
            "id": "edge_05_nth_child_formulas_edge",
            "category": "edge",
            "blocker_hints": ["structural"],
            "workload": {
                "dom": _make_node("ul", "ul", children=[_make_node(f"c{i}", "li") for i in range(1, 7)]),
                "rules": [
                    {"selector": "li:nth-child(odd)", "declarations": {"p-odd": "1"}},
                    {"selector": "li:nth-child(even)", "declarations": {"p-even": "1"}},
                    {"selector": "li:nth-child(-n + 3)", "declarations": {"p-top3": "1"}},
                    {"selector": "li:nth-child(3n - 1)", "declarations": {"p-3nm1": "1"}},
                    {"selector": "li:nth-child(0n+2)", "declarations": {"p-two": "1"}},
                    {"selector": "li:nth-child(n+4)", "declarations": {"p-ge4": "1"}},
                ],
                "batches": [
                    [{"op": "remove_node", "target": "c2"}],
                    [{"op": "insert_child", "parent": "ul", "index": 1, "node": _make_node("c_new", "li")}],
                ],
            },
        }
    )

    # 6. Cross-syncing id/class attrs with set_attr / remove_attr / add_class / set_id
    cases.append(
        {
            "id": "edge_06_id_attr_and_class_attr_cross_sync",
            "category": "edge",
            "blocker_hints": ["attr"],
            "workload": {
                "dom": _make_node("root", "div", children=[_make_node("el", "div", classes=["alpha"])]),
                "rules": [
                    {"selector": ".beta", "declarations": {"padding": "4px"}},
                    {"selector": "[class~='gamma']", "declarations": {"margin": "6px"}},
                    {"selector": "[class^='alpha']", "declarations": {"border": "1px"}},
                    {"selector": "#hero", "declarations": {"color": "indigo"}},
                    {"selector": "[id='hero']", "declarations": {"outline": "2px"}},
                ],
                "batches": [
                    [{"op": "set_attr", "target": "el", "name": "class", "value": "alpha beta gamma"}],
                    [{"op": "set_attr", "target": "el", "name": "id", "value": "hero"}],
                    [{"op": "remove_class", "target": "el", "value": "alpha"}],
                    [{"op": "remove_attr", "target": "el", "name": "id"}],
                    [{"op": "remove_attr", "target": "el", "name": "class"}],
                ],
            },
        }
    )

    # 7. Custom --* CSS variable removal & case-sensitivity
    cases.append(
        {
            "id": "edge_07_custom_var_removal_and_case_sensitivity",
            "category": "edge",
            "blocker_hints": ["inheritance"],
            "workload": {
                "dom": _make_node(
                    "root",
                    "div",
                    classes=["vars"],
                    children=[
                        _make_node("mid", "div", children=[_make_node("leaf", "span")]),
                        _make_node("lock", "div", classes=["keep"], children=[_make_node("lock_leaf", "span")]),
                    ],
                ),
                "rules": [
                    {"selector": ".vars", "declarations": {"--Theme": "Dark", "--theme": "light"}},
                    {"selector": ".keep", "declarations": {"--Theme": "Fixed"}},
                ],
                "batches": [
                    [{"op": "remove_class", "target": "root", "value": "vars"}],
                    [{"op": "add_class", "target": "root", "value": "vars"}],
                ],
            },
        }
    )

    # 8. Explicit inherit keyword cascade & !important inherit
    cases.append(
        {
            "id": "edge_08_explicit_inherit_keyword_cascade",
            "category": "edge",
            "blocker_hints": ["inheritance"],
            "workload": {
                "dom": _make_node(
                    "root",
                    "div",
                    classes=["p"],
                    children=[
                        _make_node("c", "div", classes=["child"], children=[_make_node("gc", "span")]),
                    ],
                ),
                "rules": [
                    {"selector": ".p", "declarations": {"color": "navy"}},
                    {"selector": ".p.hot", "declarations": {"color": "crimson"}},
                    {"selector": ".child", "declarations": {"color": "green"}},
                    {"selector": ".child.force-inh", "declarations": {"color": "inherit !important"}},
                ],
                "batches": [
                    [{"op": "add_class", "target": "c", "value": "force-inh"}],
                    [{"op": "add_class", "target": "root", "value": "hot"}],
                    [{"op": "remove_class", "target": "c", "value": "force-inh"}],
                ],
            },
        }
    )

    # 9. Same-parent move_node reordering + no-op same index
    cases.append(
        {
            "id": "edge_09_same_parent_move_node_reorder",
            "category": "edge",
            "blocker_hints": ["sibling", "structural"],
            "workload": {
                "dom": _make_node(
                    "ul",
                    "ul",
                    children=[
                        _make_node("a", "li", classes=["a"], children=[_make_node("a_lbl", "span", classes=["lbl"])]),
                        _make_node("b", "li", classes=["b"], children=[_make_node("b_lbl", "span", classes=["lbl"])]),
                        _make_node("c", "li", classes=["c"], children=[_make_node("c_lbl", "span", classes=["lbl"])]),
                    ],
                ),
                "rules": [
                    {"selector": "li:first-child .lbl", "declarations": {"color": "gold"}},
                    {"selector": "li:last-child", "declarations": {"margin-bottom": "0"}},
                    {"selector": ".a + li", "declarations": {"border-top": "2px solid red"}},
                    {"selector": ".c ~ li", "declarations": {"opacity": "0.5"}},
                ],
                "batches": [
                    [{"op": "move_node", "target": "a", "new_parent": "ul", "index": 0}],
                    [{"op": "move_node", "target": "c", "new_parent": "ul", "index": 0}],
                    [{"op": "move_node", "target": "a", "new_parent": "ul", "index": 2}],
                ],
            },
        }
    )

    # 10. Interleaved & cancelling mutations within a single batch
    cases.append(
        {
            "id": "edge_10_batch_cancelling_and_interleaved_mutations",
            "category": "edge",
            "blocker_hints": ["ancestor", "sibling"],
            "workload": {
                "dom": _make_node(
                    "root",
                    "div",
                    children=[
                        _make_node("p1", "div", classes=["z1"], children=[_make_node("k1", "span", classes=["s"])]),
                        _make_node("p2", "div", classes=["z2"], children=[_make_node("k2", "span", classes=["s"])]),
                    ],
                ),
                "rules": [
                    {"selector": ".dark .s", "declarations": {"color": "white"}},
                    {"selector": ".z2 .s", "declarations": {"background": "lime"}},
                    {"selector": ".fresh", "declarations": {"padding": "7px"}},
                ],
                "batches": [
                    [
                        {"op": "add_class", "target": "root", "value": "dark"},
                        {"op": "remove_class", "target": "root", "value": "dark"},
                        {"op": "insert_child", "parent": "p2", "node": _make_node("k3", "span", classes=["s"])},
                        {"op": "add_class", "target": "k3", "value": "fresh"},
                        {"op": "add_class", "target": "k1", "value": "fresh"},
                        {"op": "move_node", "target": "k1", "new_parent": "p2", "index": 0},
                        {"op": "remove_node", "target": "k2"},
                    ],
                ],
            },
        }
    )

    # 11. Empty/whitespace attr operators & quoted special chars
    cases.append(
        {
            "id": "edge_11_attr_empty_and_whitespace_edge",
            "category": "edge",
            "blocker_hints": ["attr"],
            "workload": {
                "dom": _make_node(
                    "root",
                    "div",
                    attrs={"data-tags": "alpha beta", "data-pre": "abc", "data-expr": "a, b > c"},
                ),
                "rules": [
                    {"selector": "[data-tags~='']", "declarations": {"bad1": "1"}},
                    {"selector": "[data-tags~='alpha beta']", "declarations": {"bad2": "1"}},
                    {"selector": "[data-pre^='']", "declarations": {"bad3": "1"}},
                    {"selector": "[data-expr='a, b > c']", "declarations": {"good1": "yes"}},
                    {"selector": "[data-tags~='beta']", "declarations": {"good2": "yes"}},
                ],
                "batches": [
                    [{"op": "set_attr", "target": "root", "name": "data-expr", "value": "other"}],
                    [{"op": "set_attr", "target": "root", "name": "data-expr", "value": "a, b > c"}],
                ],
            },
        }
    )

    # 12. Inline style normal / !important / clear fallback to cached author rule
    cases.append(
        {
            "id": "edge_12_inline_style_clear_and_important_toggle",
            "category": "edge",
            "blocker_hints": ["cascade", "inheritance"],
            "workload": {
                "dom": _make_node("root", "div", classes=["box"], children=[_make_node("kid", "span")]),
                "rules": [
                    {"selector": ".box", "declarations": {"color": "blue !important", "padding": "4px"}},
                ],
                "batches": [
                    [{"op": "set_inline_style", "target": "root", "property": "color", "value": "red"}],
                    [{"op": "set_inline_style", "target": "root", "property": "color", "value": "red !important"}],
                    [{"op": "set_inline_style", "target": "root", "property": "color", "value": "green"}],
                    [{"op": "set_inline_style", "target": "root", "property": "color", "value": None}],
                ],
            },
        }
    )

    # 13. Universal selector, root structural pseudos, deep subtree insert
    cases.append(
        {
            "id": "edge_13_universal_and_root_structural_pseudos",
            "category": "edge",
            "blocker_hints": ["structural"],
            "workload": {
                "dom": _make_node("root", "div", classes=["r"]),
                "rules": [
                    {"selector": "*:first-child", "declarations": {"is-first": "1"}},
                    {"selector": "*:last-child", "declarations": {"is-last": "1"}},
                    {"selector": "*:nth-child(1)", "declarations": {"is-one": "1"}},
                    {"selector": ".r *", "declarations": {"in-r": "1"}},
                ],
                "batches": [
                    [
                        {
                            "op": "insert_child",
                            "parent": "root",
                            "node": _make_node(
                                "lvl1",
                                "div",
                                children=[_make_node("lvl2", "div", children=[_make_node("lvl3", "span")])],
                            ),
                        }
                    ],
                ],
            },
        }
    )

    # 14. No-op and unreferenced mutations produce zero work
    cases.append(
        {
            "id": "edge_14_noop_and_unreferenced_mutations_zero_work",
            "category": "edge",
            "blocker_hints": ["perf"],
            "workload": {
                "dom": _make_node("root", "div", classes=["used"], attrs={"data-k": "1"}),
                "rules": [
                    {"selector": ".used", "declarations": {"color": "navy"}},
                    {"selector": "[data-k='1']", "declarations": {"padding": "2px"}},
                ],
                "batches": [
                    [{"op": "add_class", "target": "root", "value": "used"}],
                    [{"op": "remove_class", "target": "root", "value": "nonexistent"}],
                    [{"op": "set_attr", "target": "root", "name": "data-k", "value": "1"}],
                    [{"op": "add_class", "target": "root", "value": "js-only-unreferenced"}],
                ],
            },
        }
    )

    # 15. Multi-class rarest bucket & impossible double-id selector
    cases.append(
        {
            "id": "edge_15_multiple_classes_rarest_bucket_and_double_id",
            "category": "edge",
            "blocker_hints": ["cascade"],
            "workload": {
                "dom": _make_node("root", "div", html_id="x", classes=["common", "mid", "rare"]),
                "rules": [
                    {"selector": ".common", "declarations": {"p1": "1"}},
                    {"selector": ".common.mid", "declarations": {"p2": "1"}},
                    {"selector": ".common.mid.rare", "declarations": {"p3": "1"}},
                    {"selector": "#x#y", "declarations": {"impossible": "1"}},
                    {"selector": "#x#x", "declarations": {"double": "1"}},
                ],
                "batches": [
                    [{"op": "remove_class", "target": "root", "value": "mid"}],
                    [{"op": "add_class", "target": "root", "value": "mid"}],
                    [{"op": "remove_class", "target": "root", "value": "rare"}],
                    [{"op": "set_class", "target": "root", "value": ["common", "mid", "rare"]}],
                ],
            },
        }
    )
    return cases


def _build_perf_cases() -> List[Dict[str, Any]]:
    cases: List[Dict[str, Any]] = []

    # 1. Multi-branch localized leaf updates (2,000 nodes, 100 rules)
    dom1 = _build_multi_branch_tree(seed=22938, num_branches=40, nodes_per_branch=50)
    rules1 = _build_realistic_rules(100)
    batches1 = [
        [{"op": "add_class", "target": f"b{i * 4}_n5", "value": "active"}] if i % 2 == 0
        else [{"op": "set_attr", "target": f"b{(i - 1) * 4}_n5", "name": "data-state", "value": "ready"}]
        for i in range(10)
    ]
    cases.append(
        {
            "id": "perf_01_multi_branch_localized_leaf_2000",
            "category": "perf",
            "blocker_hints": ["perf"],
            "workload": {"dom": dom1, "rules": rules1, "batches": batches1},
            "perf_budget": {
                "max_work_ratio": 0.05,
                "max_restyle_ratio": 0.02,
                "max_wall_ms": 400.0,
            },
        }
    )

    # 2. Scoped descendant & direct-child invalidation (2,400 nodes, 90 rules) — kills M10 whole-subtree dirtying!
    dom2 = _build_multi_branch_tree(seed=22939, num_branches=40, nodes_per_branch=60, badge_per_branch=2)
    rules2 = _build_realistic_rules(90)
    batches2 = [
        [{"op": "add_class", "target": f"b{i * 5}", "value": "alert"}] if i % 2 == 0
        else [{"op": "add_class", "target": f"b{i * 5}", "value": "compact"}]
        for i in range(8)
    ]
    cases.append(
        {
            "id": "perf_02_descendant_invalidation_scoped_2400",
            "category": "perf",
            "blocker_hints": ["perf", "ancestor"],
            "workload": {"dom": dom2, "rules": rules2, "batches": batches2},
            "perf_budget": {
                "max_work_ratio": 0.05,
                "max_restyle_ratio": 0.03,
                "max_nodes_restyled": 120,
                "max_wall_ms": 400.0,
            },
        }
    )

    # 3. Sibling invalidation on localized lists (2,000 nodes, 90 rules)
    dom3 = _build_multi_branch_tree(seed=22940, num_branches=40, nodes_per_branch=50, badge_per_branch=2)
    rules3 = _build_realistic_rules(90)
    batches3 = [
        [{"op": "add_class", "target": f"b{i * 5}_n3", "value": "selected"}] if i % 2 == 0
        else [{"op": "add_class", "target": f"b{i * 5}_n0", "value": "pin"}]
        for i in range(8)
    ]
    cases.append(
        {
            "id": "perf_03_sibling_invalidation_lists_2000",
            "category": "perf",
            "blocker_hints": ["perf", "sibling"],
            "workload": {"dom": dom3, "rules": rules3, "batches": batches3},
            "perf_budget": {
                "max_work_ratio": 0.05,
                "max_restyle_ratio": 0.03,
                "max_wall_ms": 400.0,
            },
        }
    )

    # 4. Inherited early-stop (2,500 nodes: 42/50 branches override color & --theme) — kills M09!
    dom4 = _build_multi_branch_tree(seed=22941, num_branches=50, nodes_per_branch=50, override_color_branches=42)
    rules4 = [
        {"selector": "#app", "declarations": {"color": "#111", "--theme": "day"}},
        {"selector": ".panel.color-isolated", "declarations": {"color": "#333", "--theme": "fixed"}},
        {"selector": ".item", "declarations": {"padding": "2px"}},
        {"selector": ".badge", "declarations": {"border": "1px solid gray"}},
    ] + [{"selector": f".unused-{k}", "declarations": {"margin": f"{k}px"}} for k in range(56)]
    batches4 = [
        [{"op": "set_inline_style", "target": "root", "property": "color", "value": "#003399"}],
        [{"op": "set_inline_style", "target": "root", "property": "--theme", "value": "night"}],
        [{"op": "set_inline_style", "target": "root", "property": "color", "value": "#660033"}],
    ]
    cases.append(
        {
            "id": "perf_04_inherited_early_stop_2500",
            "category": "perf",
            "blocker_hints": ["perf", "inheritance"],
            "workload": {"dom": dom4, "rules": rules4, "batches": batches4},
            "perf_budget": {
                "max_work_ratio": 0.02,
                "max_restyle_ratio": 0.25,
                "max_selector_checks": 20,
                "max_wall_ms": 400.0,
            },
        }
    )

    # 5. Inline style hotspot (2,000 nodes, 100 rules, 12 batches)
    dom5 = _build_multi_branch_tree(seed=22942, num_branches=40, nodes_per_branch=50)
    rules5 = _build_realistic_rules(100)
    batches5 = [
        [{"op": "set_inline_style", "target": f"b{i * 3}_n{i + 2}", "property": "opacity", "value": f"0.{i % 9 + 1}"}]
        for i in range(12)
    ]
    cases.append(
        {
            "id": "perf_05_inline_style_hotspot_2000",
            "category": "perf",
            "blocker_hints": ["perf"],
            "workload": {"dom": dom5, "rules": rules5, "batches": batches5},
            "perf_budget": {
                "max_work_ratio": 0.01,
                "max_restyle_ratio": 0.01,
                "max_selector_checks": 0,
                "max_wall_ms": 400.0,
            },
        }
    )

    # 6. Structural list insert/remove isolated to 1 of 44 lists (2,200 nodes)
    dom6 = _build_multi_branch_tree(seed=22943, num_branches=44, nodes_per_branch=50)
    rules6 = _build_realistic_rules(75) + [
        {"selector": "li.item:first-child", "declarations": {"border-top": "2px solid navy"}},
        {"selector": "li.item:last-child", "declarations": {"border-bottom": "2px solid navy"}},
        {"selector": "li.item:nth-child(2n)", "declarations": {"background": "#fafafa"}},
    ]
    batches6 = [
        [{"op": "insert_child", "parent": "b0_list", "index": 0, "node": _make_node("ins_a", "li", classes=["item"])}],
        [{"op": "insert_child", "parent": "b10_list", "node": _make_node("ins_b", "li", classes=["item"])}],
        [{"op": "remove_node", "target": "ins_a"}],
        [{"op": "remove_node", "target": "b20_n40"}],
        [{"op": "insert_child", "parent": "b30_list", "index": 20, "node": _make_node("ins_c", "li", classes=["item"])}],
        [{"op": "remove_node", "target": "ins_c"}],
    ]
    cases.append(
        {
            "id": "perf_06_structural_list_insert_remove_2200",
            "category": "perf",
            "blocker_hints": ["perf", "structural", "sibling"],
            "workload": {"dom": dom6, "rules": rules6, "batches": batches6},
            "perf_budget": {
                "max_work_ratio": 0.08,
                "max_restyle_ratio": 0.06,
                "max_wall_ms": 400.0,
            },
        }
    )

    # 7. Unreferenced & no-op mutations (2,000 nodes, 100 rules -> 0 restyles, 0 checks)
    dom7 = _build_multi_branch_tree(seed=22944, num_branches=40, nodes_per_branch=50)
    rules7 = _build_realistic_rules(100)
    batches7 = [
        [{"op": "add_class", "target": f"b{i * 4}_n3", "value": f"js-track-{i}"}] if i % 2 == 0
        else [{"op": "set_attr", "target": f"b{i * 4}_n3", "name": "data-analytics", "value": f"ev-{i}"}]
        for i in range(10)
    ]
    cases.append(
        {
            "id": "perf_07_unreferenced_and_noop_2000",
            "category": "perf",
            "blocker_hints": ["perf"],
            "workload": {"dom": dom7, "rules": rules7, "batches": batches7},
            "perf_budget": {
                "max_work_ratio": 0.01,
                "max_selector_checks": 0,
                "max_nodes_restyled": 0,
                "max_wall_ms": 400.0,
            },
        }
    )

    # 8. Global Root Theme Toggle (Bid #83107 required global propagation integrity + perf)
    dom8 = _build_multi_branch_tree(seed=22945, num_branches=40, nodes_per_branch=60, override_color_branches=15, badge_per_branch=2)
    rules8 = _build_realistic_rules(90)
    batches8 = [
        [{"op": "add_class", "target": "root", "value": "theme-dark"}],
        [{"op": "remove_class", "target": "root", "value": "theme-dark"}],
    ]
    cases.append(
        {
            "id": "perf_08_root_theme_toggle_global_2400",
            "category": "perf",
            "blocker_hints": ["perf", "ancestor", "inheritance"],
            "workload": {"dom": dom8, "rules": rules8, "batches": batches8},
            "perf_budget": {
                "max_work_ratio": 0.15,
                "max_wall_ms": 500.0,
            },
        }
    )

    # 9. Rule Index selectivity stress (1,800 nodes, 160 distinct rules, 40 dirty nodes) — kills M07!
    dom9 = _build_multi_branch_tree(seed=22946, num_branches=36, nodes_per_branch=50)
    rules9 = _build_realistic_rules(160)
    batches9 = [
        [
            {"op": "add_class", "target": f"b{i * 3}_n{j + 1}", "value": "active"}
            for j in range(4)
        ]
        for i in range(10)
    ]
    cases.append(
        {
            "id": "perf_09_rule_index_selectivity_1800",
            "category": "perf",
            "blocker_hints": ["perf"],
            "workload": {"dom": dom9, "rules": rules9, "batches": batches9},
            "perf_budget": {
                "max_work_ratio": 0.02,
                "max_rules_evaluated": 1200,
                "max_restyle_ratio": 0.02,
                "max_wall_ms": 400.0,
            },
        }
    )

    # 10. Realistic SPA session (2,500 nodes, 120 rules, mixed ops + reparent + undo)
    dom10 = _build_multi_branch_tree(seed=22947, num_branches=50, nodes_per_branch=50, override_color_branches=20, badge_per_branch=2)
    rules10 = _build_realistic_rules(120)
    batches10 = [
        [{"op": "add_class", "target": "b0", "value": "alert"}],
        [{"op": "add_class", "target": "b1_n4", "value": "active"}],
        [{"op": "set_attr", "target": "b2_n5", "name": "data-state", "value": "ready"}],
        [{"op": "set_id", "target": "b3_n6", "value": "spot-3"}],
        [{"op": "set_inline_style", "target": "b4_n7", "property": "opacity", "value": "0.5"}],
        [{"op": "insert_child", "parent": "b5_list", "index": 0, "node": _make_node("spa_new", "li", classes=["item", "badge"])}],
        [{"op": "move_node", "target": "spa_new", "new_parent": "b6_list", "index": 2}],
        [{"op": "remove_node", "target": "spa_new"}],
        [{"op": "remove_class", "target": "b0", "value": "alert"}],
        [{"op": "remove_class", "target": "b1_n4", "value": "active"}],
    ]
    cases.append(
        {
            "id": "perf_10_realistic_spa_session_2500",
            "category": "perf",
            "blocker_hints": ["perf", "ancestor", "sibling", "inheritance"],
            "workload": {"dom": dom10, "rules": rules10, "batches": batches10},
            "perf_budget": {
                "max_work_ratio": 0.05,
                "max_restyle_ratio": 0.05,
                "max_wall_ms": 500.0,
            },
        }
    )
    return cases


def _build_legacy_cases() -> List[Dict[str, Any]]:
    deep = _make_node("d29", "span", classes=["bottom"])
    for lvl in range(28, -1, -1):
        deep = _make_node(f"d{lvl}", "div", classes=[f"l{lvl}"], children=[deep])
    return [
        {
            "id": "legacy_01_empty_stylesheet",
            "category": "legacy",
            "blocker_hints": [],
            "workload": {
                "dom": _make_node("root", "div", children=[_make_node("a", "span"), _make_node("b", "p")]),
                "rules": [],
                "batches": [
                    [{"op": "add_class", "target": "a", "value": "x"}],
                    [{"op": "set_inline_style", "target": "root", "property": "color", "value": "purple"}],
                ],
            },
        },
        {
            "id": "legacy_02_single_root_node_only",
            "category": "legacy",
            "blocker_hints": [],
            "workload": {
                "dom": _make_node("only", "div", classes=["one"]),
                "rules": [
                    {"selector": ".one", "declarations": {"padding": "2px"}},
                    {"selector": "#solo", "declarations": {"color": "teal"}},
                ],
                "batches": [
                    [{"op": "set_id", "target": "only", "value": "solo"}],
                    [{"op": "remove_class", "target": "only", "value": "one"}],
                ],
            },
        },
        {
            "id": "legacy_03_empty_batches_initial_only",
            "category": "legacy",
            "blocker_hints": [],
            "workload": {
                "dom": _make_node("r", "div", classes=["k"], children=[_make_node("c", "span")]),
                "rules": [{"selector": ".k", "declarations": {"color": "navy"}}],
                "batches": [[]],
            },
        },
        {
            "id": "legacy_04_deep_chain_tree_30_levels",
            "category": "legacy",
            "blocker_hints": ["ancestor", "inheritance"],
            "workload": {
                "dom": deep,
                "rules": [
                    {"selector": ".l0.hot", "declarations": {"color": "crimson", "--depth": "30"}},
                    {"selector": ".l0.hot .bottom", "declarations": {"border": "2px solid crimson"}},
                ],
                "batches": [
                    [{"op": "add_class", "target": "d0", "value": "hot"}],
                    [{"op": "remove_class", "target": "d0", "value": "hot"}],
                ],
            },
        },
    ]


CASES: List[Dict[str, Any]] = (
    _build_core_cases()
    + _build_edge_cases()
    + _build_perf_cases()
    + _build_legacy_cases()
)
