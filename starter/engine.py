"""Baseline full-tree browser style engine for Order #22938.

Functionally correct reference baseline for the supported CSS selector, cascade,
inheritance, and DOM mutation specification. On every mutation batch, this
starter implementation naively recomputes styles for every node in the DOM tree
against every rule in the stylesheet (O(N * R) work per batch).
"""
from __future__ import annotations

import json
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

INHERITED_DEFAULTS: Dict[str, str] = {
    "color": "black",
    "font-size": "16px",
    "direction": "ltr",
    "visibility": "visible",
}
INHERITED_PROPERTIES = frozenset(INHERITED_DEFAULTS.keys())


@dataclass(frozen=True)
class AttrSelector:
    name: str
    op: Optional[str] = None
    value: Optional[str] = None


@dataclass(frozen=True)
class PseudoSelector:
    kind: str  # "first-child" | "last-child" | "nth-child"
    a: int = 0
    b: int = 0


@dataclass(frozen=True)
class CompoundSelector:
    tag: Optional[str] = None
    ids: Tuple[str, ...] = ()
    classes: Tuple[str, ...] = ()
    attrs: Tuple[AttrSelector, ...] = ()
    pseudos: Tuple[PseudoSelector, ...] = ()
    negations: Tuple[CompoundSelector, ...] = ()
    specificity: Tuple[int, int, int] = (0, 0, 0)


@dataclass(frozen=True)
class ComplexSelector:
    compounds: Tuple[CompoundSelector, ...]
    combinators: Tuple[str, ...]  # len == len(compounds) - 1; each in {" ", ">", "+", "~"}
    specificity: Tuple[int, int, int]


@dataclass(frozen=True)
class StyleClause:
    rule_index: int
    clause_index: int
    selector: ComplexSelector
    normal_decls: Tuple[Tuple[str, str], ...]
    important_decls: Tuple[Tuple[str, str], ...]


@dataclass
class DOMNode:
    node_id: str
    tag: str
    html_id: Optional[str] = None
    classes: List[str] = field(default_factory=list)
    class_set: set[str] = field(default_factory=set)
    attrs: Dict[str, str] = field(default_factory=dict)
    inline_normal: Dict[str, str] = field(default_factory=dict)
    inline_important: Dict[str, str] = field(default_factory=dict)
    parent: Optional[DOMNode] = None
    children: List[DOMNode] = field(default_factory=list)
    sibling_index: int = 0
    computed_style: Dict[str, str] = field(default_factory=dict)

    def prev_sibling(self) -> Optional[DOMNode]:
        if self.parent is None or self.sibling_index <= 0:
            return None
        return self.parent.children[self.sibling_index - 1]


def _normalize_prop_name(raw_prop: str) -> str:
    prop = raw_prop.strip()
    if prop.startswith("--"):
        return prop
    return prop.lower()


def _parse_decl_value(raw_val: str) -> Tuple[str, bool]:
    val = str(raw_val).strip()
    if len(val) >= 10 and val[-10:].lower() == "!important":
        return val[:-10].strip(), True
    return val, False


def _parse_declarations(raw_decls: Dict[str, Any]) -> Tuple[Tuple[Tuple[str, str], ...], Tuple[Tuple[str, str], ...]]:
    normal: Dict[str, str] = {}
    important: Dict[str, str] = {}
    for raw_k, raw_v in raw_decls.items():
        if raw_v is None:
            continue
        prop = _normalize_prop_name(str(raw_k))
        val, is_imp = _parse_decl_value(str(raw_v))
        if is_imp:
            important[prop] = val
        else:
            normal[prop] = val
    return tuple(normal.items()), tuple(important.items())


def _parse_nth_expr(expr: str) -> Tuple[int, int]:
    compact = "".join(expr.strip().lower().split())
    if compact == "odd":
        return (2, 1)
    if compact == "even":
        return (2, 0)
    if "n" not in compact:
        return (0, int(compact))
    a_part, b_part = compact.split("n", 1)
    if a_part in ("", "+"):
        a = 1
    elif a_part == "-":
        a = -1
    else:
        a = int(a_part)
    b = 0 if b_part == "" else int(b_part)
    return (a, b)


def _split_selector_list(selector_text: str) -> List[str]:
    parts: List[str] = []
    buf: List[str] = []
    bracket_depth = 0
    paren_depth = 0
    quote: Optional[str] = None
    for ch in selector_text:
        if quote is not None:
            buf.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in ("'", '"'):
            quote = ch
            buf.append(ch)
        elif ch == "[":
            bracket_depth += 1
            buf.append(ch)
        elif ch == "]":
            bracket_depth = max(0, bracket_depth - 1)
            buf.append(ch)
        elif ch == "(":
            paren_depth += 1
            buf.append(ch)
        elif ch == ")":
            paren_depth = max(0, paren_depth - 1)
            buf.append(ch)
        elif ch == "," and bracket_depth == 0 and paren_depth == 0:
            part = "".join(buf).strip()
            if part:
                parts.append(part)
            buf = []
        else:
            buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


def _tokenize_complex(text: str) -> Tuple[List[str], List[str]]:
    compounds: List[str] = []
    combinators: List[str] = []
    s = text.strip()
    n = len(s)
    i = 0
    buf: List[str] = []
    bracket_depth = 0
    paren_depth = 0
    quote: Optional[str] = None

    while i < n:
        ch = s[i]
        if quote is not None:
            buf.append(ch)
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            buf.append(ch)
            i += 1
            continue
        if ch == "[":
            bracket_depth += 1
            buf.append(ch)
            i += 1
            continue
        if ch == "]":
            bracket_depth = max(0, bracket_depth - 1)
            buf.append(ch)
            i += 1
            continue
        if ch == "(":
            paren_depth += 1
            buf.append(ch)
            i += 1
            continue
        if ch == ")":
            paren_depth = max(0, paren_depth - 1)
            buf.append(ch)
            i += 1
            continue
        if bracket_depth == 0 and paren_depth == 0 and (ch.isspace() or ch in ">+~"):
            token = "".join(buf).strip()
            if token:
                compounds.append(token)
                buf = []
            comb = " "
            while i < n and (s[i].isspace() or s[i] in ">+~"):
                if s[i] in ">+~":
                    comb = s[i]
                i += 1
            if compounds and i < n:
                combinators.append(comb)
            continue
        buf.append(ch)
        i += 1

    last = "".join(buf).strip()
    if last:
        compounds.append(last)
    if len(combinators) != max(0, len(compounds) - 1):
        raise ValueError(f"Malformed selector combinators: {text!r}")
    return compounds, combinators


def _parse_attr_selector(content: str) -> AttrSelector:
    inner = content.strip()
    for op in ("~=", "^=", "="):
        pos = inner.find(op)
        if pos != -1:
            name = inner[:pos].strip().lower()
            val = inner[pos + len(op) :].strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                val = val[1:-1]
            return AttrSelector(name=name, op=op, value=val)
    return AttrSelector(name=inner.lower(), op=None, value=None)


def _read_ident(s: str, i: int) -> Tuple[str, int]:
    start = i
    n = len(s)
    while i < n and s[i] not in "#.[:* \t\r\n>+~()":
        i += 1
    return s[start:i], i


def _parse_compound(text: str) -> CompoundSelector:
    s = text.strip()
    n = len(s)
    i = 0
    tag: Optional[str] = None
    ids: List[str] = []
    classes: List[str] = []
    attrs: List[AttrSelector] = []
    pseudos: List[PseudoSelector] = []
    negations: List[CompoundSelector] = []
    spec_a = 0
    spec_b = 0
    spec_c = 0

    while i < n:
        ch = s[i]
        if ch == "*":
            i += 1
        elif ch == "#":
            ident, i = _read_ident(s, i + 1)
            ids.append(ident)
            spec_a += 1
        elif ch == ".":
            ident, i = _read_ident(s, i + 1)
            classes.append(ident)
            spec_b += 1
        elif ch == "[":
            end = i + 1
            q: Optional[str] = None
            while end < n:
                c = s[end]
                if q is not None:
                    if c == q:
                        q = None
                elif c in ("'", '"'):
                    q = c
                elif c == "]":
                    break
                end += 1
            if end >= n:
                raise ValueError(f"Unclosed attribute selector: {text!r}")
            attrs.append(_parse_attr_selector(s[i + 1 : end]))
            spec_b += 1
            i = end + 1
        elif ch == ":":
            name, i = _read_ident(s, i + 1)
            lname = name.lower()
            if lname == "first-child":
                pseudos.append(PseudoSelector(kind="first-child"))
                spec_b += 1
            elif lname == "last-child":
                pseudos.append(PseudoSelector(kind="last-child"))
                spec_b += 1
            elif lname in ("nth-child", "not"):
                if i >= n or s[i] != "(":
                    raise ValueError(f"Expected '(' after :{lname} in {text!r}")
                depth = 1
                j = i + 1
                q = None
                while j < n and depth > 0:
                    c = s[j]
                    if q is not None:
                        if c == q:
                            q = None
                    elif c in ("'", '"'):
                        q = c
                    elif c == "(":
                        depth += 1
                    elif c == ")":
                        depth -= 1
                    j += 1
                if depth != 0:
                    raise ValueError(f"Unclosed ':{lname}(' in {text!r}")
                arg = s[i + 1 : j - 1].strip()
                i = j
                if lname == "nth-child":
                    a_val, b_val = _parse_nth_expr(arg)
                    pseudos.append(PseudoSelector(kind="nth-child", a=a_val, b=b_val))
                    spec_b += 1
                else:
                    neg_comp = _parse_compound(arg)
                    negations.append(neg_comp)
                    spec_a += neg_comp.specificity[0]
                    spec_b += neg_comp.specificity[1]
                    spec_c += neg_comp.specificity[2]
            else:
                raise ValueError(f"Unsupported pseudo-class :{name} in {text!r}")
        else:
            ident, i = _read_ident(s, i)
            if not ident:
                raise ValueError(f"Unexpected character {ch!r} in selector {text!r}")
            tag = ident.lower()
            spec_c += 1

    return CompoundSelector(
        tag=tag,
        ids=tuple(ids),
        classes=tuple(classes),
        attrs=tuple(attrs),
        pseudos=tuple(pseudos),
        negations=tuple(negations),
        specificity=(spec_a, spec_b, spec_c),
    )


def parse_selector_list(selector_text: str) -> List[ComplexSelector]:
    result: List[ComplexSelector] = []
    for raw_complex in _split_selector_list(selector_text):
        comp_strs, combs = _tokenize_complex(raw_complex)
        compounds = tuple(_parse_compound(c) for c in comp_strs)
        sa = sum(c.specificity[0] for c in compounds)
        sb = sum(c.specificity[1] for c in compounds)
        sc = sum(c.specificity[2] for c in compounds)
        result.append(ComplexSelector(compounds=compounds, combinators=tuple(combs), specificity=(sa, sb, sc)))
    return result


def _matches_attr(node: DOMNode, sel: AttrSelector) -> bool:
    if sel.name not in node.attrs:
        return False
    if sel.op is None:
        return True
    actual = node.attrs[sel.name]
    val = sel.value or ""
    if sel.op == "=":
        return actual == val
    if sel.op == "~=":
        if not val or any(ch.isspace() for ch in val):
            return False
        return val in actual.split()
    if sel.op == "^=":
        if not val:
            return False
        return actual.startswith(val)
    return False


def _matches_pseudo(node: DOMNode, pseudo: PseudoSelector) -> bool:
    if node.parent is None:
        idx_1 = 1
        sib_count = 1
    else:
        idx_1 = node.sibling_index + 1
        sib_count = len(node.parent.children)
    if pseudo.kind == "first-child":
        return idx_1 == 1
    if pseudo.kind == "last-child":
        return idx_1 == sib_count
    if pseudo.kind == "nth-child":
        a = pseudo.a
        b = pseudo.b
        if a == 0:
            return idx_1 == b
        diff = idx_1 - b
        if a > 0:
            return diff >= 0 and diff % a == 0
        return diff <= 0 and diff % a == 0
    return False


def _matches_compound(node: DOMNode, comp: CompoundSelector) -> bool:
    if comp.tag is not None and node.tag != comp.tag:
        return False
    for req_id in comp.ids:
        if node.html_id != req_id:
            return False
    for cls in comp.classes:
        if cls not in node.class_set:
            return False
    for attr in comp.attrs:
        if not _matches_attr(node, attr):
            return False
    for pseudo in comp.pseudos:
        if not _matches_pseudo(node, pseudo):
            return False
    for neg in comp.negations:
        if _matches_compound(node, neg):
            return False
    return True


def _normalize_classes(raw: Any) -> List[str]:
    if raw is None:
        return []
    tokens = raw.split() if isinstance(raw, str) else [str(x).strip() for x in raw]
    seen: set[str] = set()
    out: List[str] = []
    for tok in tokens:
        if tok and tok not in seen:
            seen.add(tok)
            out.append(tok)
    return out


class StyleEngine:
    """Naive full-tree CSS style engine (baseline)."""

    def __init__(self, dom: Dict[str, Any], rules: List[Dict[str, Any]]) -> None:
        self.raw_rule_count = len(rules)
        self.clauses: List[StyleClause] = []
        clause_counter = 0
        for r_idx, rule in enumerate(rules):
            normal, important = _parse_declarations(rule.get("declarations", {}))
            for complex_sel in parse_selector_list(rule["selector"]):
                self.clauses.append(
                    StyleClause(
                        rule_index=r_idx,
                        clause_index=clause_counter,
                        selector=complex_sel,
                        normal_decls=normal,
                        important_decls=important,
                    )
                )
                clause_counter += 1

        self.nodes: Dict[str, DOMNode] = {}
        self.root: DOMNode = self._build_subtree(dom, parent=None, sibling_index=0)
        self._initialized = False

    def _build_subtree(self, spec: Dict[str, Any], parent: Optional[DOMNode], sibling_index: int) -> DOMNode:
        node_id = str(spec["node_id"])
        tag = str(spec.get("tag", "div")).strip().lower()
        attrs: Dict[str, str] = {str(k).strip().lower(): str(v) for k, v in spec.get("attrs", {}).items() if v is not None}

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
            classes = _normalize_classes(attrs["class"])
        else:
            classes = _normalize_classes(raw_classes)
        if classes:
            attrs["class"] = " ".join(classes)
        else:
            attrs.pop("class", None)

        inline_normal: Dict[str, str] = {}
        inline_important: Dict[str, str] = {}
        for rk, rv in spec.get("inline_style", {}).items():
            if rv is None:
                continue
            prop = _normalize_prop_name(str(rk))
            val, is_imp = _parse_decl_value(str(rv))
            if is_imp:
                inline_important[prop] = val
            else:
                inline_normal[prop] = val

        node = DOMNode(
            node_id=node_id,
            tag=tag,
            html_id=html_id,
            classes=classes,
            class_set=set(classes),
            attrs=attrs,
            inline_normal=inline_normal,
            inline_important=inline_important,
            parent=parent,
            sibling_index=sibling_index,
        )
        self.nodes[node_id] = node
        for idx, child_spec in enumerate(spec.get("children", [])):
            child = self._build_subtree(child_spec, parent=node, sibling_index=idx)
            node.children.append(child)
        return node

    def _unregister_subtree(self, node: DOMNode) -> None:
        self.nodes.pop(node.node_id, None)
        for ch in node.children:
            self._unregister_subtree(ch)

    def _sync_classes(self, node: DOMNode, classes: List[str]) -> None:
        node.classes = classes
        node.class_set = set(classes)
        if classes:
            node.attrs["class"] = " ".join(classes)
        else:
            node.attrs.pop("class", None)

    def _sync_id(self, node: DOMNode, new_id: Optional[str]) -> None:
        if new_id is not None and str(new_id) != "":
            node.html_id = str(new_id)
            node.attrs["id"] = node.html_id
        else:
            node.html_id = None
            node.attrs.pop("id", None)

    def _reindex_siblings(self, parent: DOMNode, start: int = 0) -> None:
        for idx in range(start, len(parent.children)):
            parent.children[idx].sibling_index = idx

    def _apply_single_mutation(self, mut: Dict[str, Any]) -> None:
        op = mut["op"]
        if op == "set_class":
            node = self.nodes[mut["target"]]
            self._sync_classes(node, _normalize_classes(mut.get("value")))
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
                self._sync_classes(node, _normalize_classes(val))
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
            node = self.nodes[mut["target"]]
            self._sync_id(node, mut.get("value"))
        elif op == "set_inline_style":
            node = self.nodes[mut["target"]]
            prop = _normalize_prop_name(str(mut["property"]))
            raw_val = mut.get("value")
            if raw_val is None or str(raw_val).strip() == "":
                node.inline_normal.pop(prop, None)
                node.inline_important.pop(prop, None)
            else:
                val, is_imp = _parse_decl_value(str(raw_val))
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
            new_node = self._build_subtree(mut["node"], parent=parent, sibling_index=idx)
            parent.children.insert(idx, new_node)
            self._reindex_siblings(parent, idx)
        elif op == "remove_node":
            node = self.nodes[mut["target"]]
            if node.parent is None:
                raise ValueError("Cannot remove root node")
            parent = node.parent
            old_idx = node.sibling_index
            parent.children.pop(old_idx)
            self._reindex_siblings(parent, old_idx)
            node.parent = None
            self._unregister_subtree(node)
        elif op == "move_node":
            node = self.nodes[mut["target"]]
            if node.parent is None:
                raise ValueError("Cannot move root node")
            old_parent = node.parent
            old_idx = node.sibling_index
            old_parent.children.pop(old_idx)
            self._reindex_siblings(old_parent, old_idx)

            new_parent = self.nodes[mut["new_parent"]]
            raw_idx = mut.get("index")
            new_idx = len(new_parent.children) if raw_idx is None else max(0, min(int(raw_idx), len(new_parent.children)))
            node.parent = new_parent
            new_parent.children.insert(new_idx, node)
            self._reindex_siblings(new_parent, new_idx)
        else:
            raise ValueError(f"Unsupported mutation op: {op!r}")

    def _match_complex(self, node: DOMNode, sel: ComplexSelector, counters: List[int]) -> bool:
        compounds = sel.compounds
        combinators = sel.combinators

        def match_at(curr: DOMNode, idx: int) -> bool:
            counters[0] += 1
            if not _matches_compound(curr, compounds[idx]):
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

    def _compute_node_style(self, node: DOMNode, parent_style: Optional[Dict[str, str]], counters: List[int]) -> Dict[str, str]:
        matched: List[StyleClause] = []
        for clause in self.clauses:
            counters[1] += 1
            if self._match_complex(node, clause.selector, counters):
                matched.append(clause)
        matched.sort(key=lambda c: (c.selector.specificity, c.rule_index, c.clause_index))

        normal_map: Dict[str, str] = {}
        important_map: Dict[str, str] = {}
        for clause in matched:
            for prop, val in clause.normal_decls:
                normal_map[prop] = val
            for prop, val in clause.important_decls:
                important_map[prop] = val

        for prop, val in node.inline_normal.items():
            normal_map[prop] = val
        for prop, val in node.inline_important.items():
            important_map[prop] = val

        specified: Dict[str, str] = dict(normal_map)
        specified.update(important_map)

        style: Dict[str, str] = {}
        if parent_style is None:
            style.update(INHERITED_DEFAULTS)
        else:
            for k in INHERITED_PROPERTIES:
                style[k] = parent_style[k]
            for k, v in parent_style.items():
                if k.startswith("--"):
                    style[k] = v

        for prop, val in specified.items():
            if val == "inherit" and (prop in INHERITED_PROPERTIES or prop.startswith("--")):
                if parent_style is not None and prop in parent_style:
                    style[prop] = parent_style[prop]
                elif prop in INHERITED_DEFAULTS:
                    style[prop] = INHERITED_DEFAULTS[prop]
                else:
                    style.pop(prop, None)
            else:
                style[prop] = val

        return dict(sorted(style.items()))

    def _recompute_full_tree(self) -> Dict[str, Any]:
        t0 = time.perf_counter()
        counters = [0, 0]  # [selector_checks, rules_evaluated]
        restyled = 0

        def dfs(node: DOMNode, parent_style: Optional[Dict[str, str]]) -> None:
            nonlocal restyled
            node.computed_style = self._compute_node_style(node, parent_style, counters)
            restyled += 1
            for child in node.children:
                dfs(child, node.computed_style)

        dfs(self.root, None)
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 4)
        return {
            "computed_styles": {nid: n.computed_style for nid, n in self.nodes.items()},
            "metrics": {
                "selector_checks": counters[0],
                "nodes_restyled": restyled,
                "rules_evaluated": counters[1],
                "invalidated_nodes": restyled,
                "index_maintenance_ops": 0,
                "elapsed_ms": elapsed_ms,
            },
        }

    def compute_initial(self) -> Dict[str, Any]:
        self._initialized = True
        return self._recompute_full_tree()

    def apply_mutations(self, mutations: List[Dict[str, Any]]) -> Dict[str, Any]:
        if not self._initialized:
            self.compute_initial()
        t0 = time.perf_counter()
        for mut in mutations:
            self._apply_single_mutation(mut)
        result = self._recompute_full_tree()
        result["metrics"]["elapsed_ms"] = round((time.perf_counter() - t0) * 1000.0, 4)
        return result


def run(payload: Dict[str, Any]) -> Dict[str, Any]:
    dom = payload["dom"]
    rules = payload.get("rules", [])
    batches = payload.get("batches", [])
    include_batch_styles = bool(payload.get("include_batch_styles", True))

    engine = StyleEngine(dom, rules)
    initial = engine.compute_initial()

    batch_outputs: List[Dict[str, Any]] = []
    tot_checks = 0
    tot_restyled = 0
    tot_rules = 0
    tot_invalidated = 0
    tot_maint = 0
    tot_elapsed = 0.0

    for idx, batch in enumerate(batches):
        res = engine.apply_mutations(batch)
        m = res["metrics"]
        tot_checks += m["selector_checks"]
        tot_restyled += m["nodes_restyled"]
        tot_rules += m["rules_evaluated"]
        tot_invalidated += m["invalidated_nodes"]
        tot_maint += m.get("index_maintenance_ops", 0)
        tot_elapsed += m["elapsed_ms"]
        entry: Dict[str, Any] = {"batch_index": idx, "metrics": m}
        if include_batch_styles:
            entry["computed_styles"] = res["computed_styles"]
        batch_outputs.append(entry)

    return {
        "status": "ok",
        "node_count": len(engine.nodes),
        "rule_count": len(rules),
        "initial": initial,
        "batches": batch_outputs,
        "final_styles": {nid: n.computed_style for nid, n in engine.nodes.items()},
        "summary": {
            "total_selector_checks": tot_checks,
            "total_nodes_restyled": tot_restyled,
            "total_rules_evaluated": tot_rules,
            "total_invalidated_nodes": tot_invalidated,
            "total_index_maintenance_ops": tot_maint,
            "total_batch_elapsed_ms": round(tot_elapsed, 4),
        },
    }


def main(argv: List[str]) -> int:
    if len(argv) < 2:
        print("Usage: python3 engine.py <payload.json>", file=sys.stderr)
        return 1
    payload = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
    out = run(payload)
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
