"""Incremental CSS style engine with rule indexing and Blink/Servo-style invalidation sets.

Implements rightmost-key rule indexing (SelectorMap), combinator-driven invalidation sets
(descendant, direct-child, adjacent-sibling, general-sibling, sibling-descendant, and
structural pseudo-class invalidation), O(depth) ancestor dirty-bit propagation, cached
author declarations for inline-style fast-paths, and inherited-value early-stop.
"""
from __future__ import annotations

import json
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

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
    combinators: Tuple[str, ...]
    specificity: Tuple[int, int, int]


@dataclass(frozen=True)
class StyleClause:
    rule_index: int
    clause_index: int
    selector: ComplexSelector
    normal_decls: Tuple[Tuple[str, str], ...]
    important_decls: Tuple[Tuple[str, str], ...]


@dataclass
class TargetFilter:
    """Selective rightmost-subject filter for invalidation sets."""

    ids: Set[str] = field(default_factory=set)
    classes: Set[str] = field(default_factory=set)
    attrs: Set[str] = field(default_factory=set)
    tags: Set[str] = field(default_factory=set)
    match_all: bool = False

    def is_empty(self) -> bool:
        return not (self.match_all or self.ids or self.classes or self.attrs or self.tags)

    def add_compound(self, comp: CompoundSelector, class_freq: Dict[str, int]) -> None:
        if self.match_all:
            return
        if comp.ids:
            self.ids.add(comp.ids[0])
        elif comp.classes:
            rarest = min(comp.classes, key=lambda c: (class_freq.get(c, 0), c))
            self.classes.add(rarest)
        elif comp.attrs:
            self.attrs.add(comp.attrs[0].name)
        elif comp.tag is not None:
            self.tags.add(comp.tag)
        else:
            self.match_all = True

    def matches_node(self, node: DOMNode) -> bool:
        if self.match_all:
            return True
        if self.ids and node.html_id in self.ids:
            return True
        if self.classes and not self.classes.isdisjoint(node.class_set):
            return True
        if self.attrs and any(a in node.attrs for a in self.attrs):
            return True
        if self.tags and node.tag in self.tags:
            return True
        return False


@dataclass
class FeatureInvalidation:
    """Blink/Servo-style invalidation sets keyed by a single selector feature."""

    self_filter: TargetFilter = field(default_factory=TargetFilter)
    child_filter: TargetFilter = field(default_factory=TargetFilter)
    descendant_filter: TargetFilter = field(default_factory=TargetFilter)
    sibling_filter: TargetFilter = field(default_factory=TargetFilter)
    sibling_max_adj: int = 0
    sibling_unlimited: bool = False
    sib_desc_filter: TargetFilter = field(default_factory=TargetFilter)
    sib_desc_max_adj: int = 0
    sib_desc_unlimited: bool = False


@dataclass
class DOMNode:
    node_id: str
    tag: str
    html_id: Optional[str] = None
    classes: List[str] = field(default_factory=list)
    class_set: Set[str] = field(default_factory=set)
    attrs: Dict[str, str] = field(default_factory=dict)
    inline_normal: Dict[str, str] = field(default_factory=dict)
    inline_important: Dict[str, str] = field(default_factory=dict)
    author_normal: Dict[str, str] = field(default_factory=dict)
    author_important: Dict[str, str] = field(default_factory=dict)
    parent: Optional[DOMNode] = None
    children: List[DOMNode] = field(default_factory=list)
    sibling_index: int = 0
    has_dirty_descendant: bool = False
    computed_style: Dict[str, str] = field(default_factory=dict)

    def prev_sibling(self) -> Optional[DOMNode]:
        if self.parent is None or self.sibling_index <= 0:
            return None
        return self.parent.children[self.sibling_index - 1]


def _normalize_prop_name(raw_prop: str) -> str:
    prop = raw_prop.strip()
    return prop if prop.startswith("--") else prop.lower()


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


def _advance_delimiters(ch: str, quote: Optional[str], brk: int, par: int) -> Tuple[Optional[str], int, int]:
    if quote is not None:
        return (None if ch == quote else quote), brk, par
    if ch in ("'", '"'):
        return ch, brk, par
    if ch == "[":
        return None, brk + 1, par
    if ch == "]":
        return None, max(0, brk - 1), par
    if ch == "(":
        return None, brk, par + 1
    if ch == ")":
        return None, brk, max(0, par - 1)
    return None, brk, par


def _split_selector_list(selector_text: str) -> List[str]:
    parts: List[str] = []
    buf: List[str] = []
    brk = 0
    par = 0
    quote: Optional[str] = None
    for ch in selector_text:
        if quote is None and brk == 0 and par == 0 and ch == ",":
            part = "".join(buf).strip()
            if part:
                parts.append(part)
            buf = []
            continue
        quote, brk, par = _advance_delimiters(ch, quote, brk, par)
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
    brk = 0
    par = 0
    quote: Optional[str] = None

    while i < n:
        ch = s[i]
        if quote is None and brk == 0 and par == 0 and (ch.isspace() or ch in ">+~"):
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
        quote, brk, par = _advance_delimiters(ch, quote, brk, par)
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


def _scan_balanced(s: str, start: int, open_ch: str, close_ch: str) -> int:
    depth = 1
    j = start
    n = len(s)
    quote: Optional[str] = None
    while j < n and depth > 0:
        c = s[j]
        if quote is not None:
            if c == quote:
                quote = None
        elif c in ("'", '"'):
            quote = c
        elif c == open_ch:
            depth += 1
        elif c == close_ch:
            depth -= 1
        j += 1
    if depth != 0:
        raise ValueError(f"Unclosed delimiter {open_ch!r} in {s!r}")
    return j


def _parse_pseudo_token(
    s: str,
    i: int,
    pseudos: List[PseudoSelector],
    negations: List[CompoundSelector],
    specs: List[int],
) -> int:
    name, i = _read_ident(s, i + 1)
    lname = name.lower()
    if lname in ("first-child", "last-child"):
        pseudos.append(PseudoSelector(kind=lname))
        specs[1] += 1
        return i
    if lname in ("nth-child", "not"):
        if i >= len(s) or s[i] != "(":
            raise ValueError(f"Expected '(' after :{lname} in {s!r}")
        j = _scan_balanced(s, i + 1, "(", ")")
        arg = s[i + 1 : j - 1].strip()
        if lname == "nth-child":
            a_val, b_val = _parse_nth_expr(arg)
            pseudos.append(PseudoSelector(kind="nth-child", a=a_val, b=b_val))
            specs[1] += 1
        else:
            neg_comp = _parse_compound(arg)
            negations.append(neg_comp)
            specs[0] += neg_comp.specificity[0]
            specs[1] += neg_comp.specificity[1]
            specs[2] += neg_comp.specificity[2]
        return j
    raise ValueError(f"Unsupported pseudo-class :{name} in {s!r}")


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
    specs = [0, 0, 0]

    while i < n:
        ch = s[i]
        if ch == "*":
            i += 1
        elif ch == "#":
            ident, i = _read_ident(s, i + 1)
            ids.append(ident)
            specs[0] += 1
        elif ch == ".":
            ident, i = _read_ident(s, i + 1)
            classes.append(ident)
            specs[1] += 1
        elif ch == "[":
            j = _scan_balanced(s, i + 1, "[", "]")
            attrs.append(_parse_attr_selector(s[i + 1 : j - 1]))
            specs[1] += 1
            i = j
        elif ch == ":":
            i = _parse_pseudo_token(s, i, pseudos, negations, specs)
        else:
            ident, i = _read_ident(s, i)
            if not ident:
                raise ValueError(f"Unexpected character {ch!r} in selector {text!r}")
            tag = ident.lower()
            specs[2] += 1

    return CompoundSelector(
        tag=tag,
        ids=tuple(ids),
        classes=tuple(classes),
        attrs=tuple(attrs),
        pseudos=tuple(pseudos),
        negations=tuple(negations),
        specificity=(specs[0], specs[1], specs[2]),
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
        return bool(val) and not any(ch.isspace() for ch in val) and (val in actual.split())
    if sel.op == "^=":
        return bool(val) and actual.startswith(val)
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
        return (diff >= 0 and diff % a == 0) if a > 0 else (diff <= 0 and diff % a == 0)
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
    seen: Set[str] = set()
    out: List[str] = []
    for tok in tokens:
        if tok and tok not in seen:
            seen.add(tok)
            out.append(tok)
    return out


def _extract_compound_features(comp: CompoundSelector) -> List[Tuple[str, str]]:
    feats: List[Tuple[str, str]] = []
    if comp.tag is not None:
        feats.append(("tag", comp.tag))
    for req_id in comp.ids:
        feats.append(("id", req_id))
    for cls in comp.classes:
        feats.append(("class", cls))
    for attr in comp.attrs:
        feats.append(("attr", attr.name))
    for pseudo in comp.pseudos:
        feats.append(("pseudo", pseudo.kind))
    for neg in comp.negations:
        feats.extend(_extract_compound_features(neg))
    return feats


def _has_positive_feature(comp: CompoundSelector) -> bool:
    return bool(comp.ids or comp.classes or comp.attrs or comp.tag is not None)


def _node_positive_features(node: DOMNode) -> List[Tuple[str, str]]:
    feats: List[Tuple[str, str]] = [("tag", node.tag)]
    if node.html_id is not None:
        feats.append(("id", node.html_id))
    for cls in node.classes:
        feats.append(("class", cls))
    for attr_name in node.attrs:
        feats.append(("attr", attr_name))
    return feats


def _explicit_specified_value(node: DOMNode, prop: str) -> Optional[str]:
    if prop in node.inline_important:
        return node.inline_important[prop]
    if prop in node.author_important:
        return node.author_important[prop]
    if prop in node.inline_normal:
        return node.inline_normal[prop]
    if prop in node.author_normal:
        return node.author_normal[prop]
    return None


class RuleIndex:
    """Rightmost-compound rule index and combinator-driven invalidation table."""

    def __init__(self, clauses: List[StyleClause]) -> None:
        self.all_clauses: List[StyleClause] = clauses
        self.by_id: Dict[str, List[StyleClause]] = {}
        self.by_class: Dict[str, List[StyleClause]] = {}
        self.by_attr: Dict[str, List[StyleClause]] = {}
        self.by_tag: Dict[str, List[StyleClause]] = {}
        self.universal: List[StyleClause] = []

        self.feature_inv: Dict[Tuple[str, str], FeatureInvalidation] = {}
        self.plus_max_chain: int = 0
        self.plus_direct_filter: TargetFilter = TargetFilter()
        self.plus_desc_filter: TargetFilter = TargetFilter()
        self.tilde_universal_direct: TargetFilter = TargetFilter()
        self.tilde_universal_desc: TargetFilter = TargetFilter()
        self.has_ancestor_sibling_or_structural: bool = False
        self.compile_ops: int = 0

        self._build(clauses)

    def _get_inv(self, feat: Tuple[str, str]) -> FeatureInvalidation:
        inv = self.feature_inv.get(feat)
        if inv is None:
            inv = FeatureInvalidation()
            self.feature_inv[feat] = inv
        return inv

    def _index_clause_bucket(self, clause: StyleClause, subject: CompoundSelector, class_freq: Dict[str, int]) -> None:
        if subject.ids:
            self.by_id.setdefault(subject.ids[0], []).append(clause)
        elif subject.classes:
            rarest = min(subject.classes, key=lambda c: (class_freq.get(c, 0), c))
            self.by_class.setdefault(rarest, []).append(clause)
        elif subject.attrs:
            self.by_attr.setdefault(subject.attrs[0].name, []).append(clause)
        elif subject.tag is not None:
            self.by_tag.setdefault(subject.tag, []).append(clause)
        else:
            self.universal.append(clause)
        self.compile_ops += 1

    def _register_combinator_invalidation(
        self,
        comp: CompoundSelector,
        suffix_combs: Tuple[str, ...],
        subject: CompoundSelector,
        class_freq: Dict[str, int],
    ) -> None:
        feats = _extract_compound_features(comp)
        first = suffix_combs[0]
        if first == ">":
            is_child_only = all(c in ("+", "~") for c in suffix_combs[1:])
            for feat in feats:
                inv = self._get_inv(feat)
                if is_child_only:
                    inv.child_filter.add_compound(subject, class_freq)
                else:
                    inv.descendant_filter.add_compound(subject, class_freq)
                self.compile_ops += 1
            return

        if first == " ":
            for feat in feats:
                self._get_inv(feat).descendant_filter.add_compound(subject, class_freq)
                self.compile_ops += 1
            return

        # Leading sibling combinator ("+" or "~")
        split_idx = 0
        while split_idx < len(suffix_combs) and suffix_combs[split_idx] in ("+", "~"):
            split_idx += 1
        sib_prefix = suffix_combs[:split_idx]
        has_desc = split_idx < len(suffix_combs)
        all_plus = all(c == "+" for c in sib_prefix)
        plus_len = len(sib_prefix)

        if all_plus:
            self.plus_max_chain = max(self.plus_max_chain, plus_len)
            if has_desc:
                self.plus_desc_filter.add_compound(subject, class_freq)
            else:
                self.plus_direct_filter.add_compound(subject, class_freq)
        elif not _has_positive_feature(comp):
            if has_desc:
                self.tilde_universal_desc.add_compound(subject, class_freq)
            else:
                self.tilde_universal_direct.add_compound(subject, class_freq)

        for feat in feats:
            inv = self._get_inv(feat)
            if has_desc:
                inv.sib_desc_filter.add_compound(subject, class_freq)
                if all_plus:
                    inv.sib_desc_max_adj = max(inv.sib_desc_max_adj, plus_len)
                else:
                    inv.sib_desc_unlimited = True
            else:
                inv.sibling_filter.add_compound(subject, class_freq)
                if all_plus:
                    inv.sibling_max_adj = max(inv.sibling_max_adj, plus_len)
                else:
                    inv.sibling_unlimited = True
            self.compile_ops += 1

    def _build(self, clauses: List[StyleClause]) -> None:
        class_freq: Dict[str, int] = {}
        for clause in clauses:
            for cls in clause.selector.compounds[-1].classes:
                class_freq[cls] = class_freq.get(cls, 0) + 1

        for clause in clauses:
            compounds = clause.selector.compounds
            combs = clause.selector.combinators
            subject = compounds[-1]
            self._index_clause_bucket(clause, subject, class_freq)

            for feat in _extract_compound_features(subject):
                inv = self._get_inv(feat)
                inv.self_filter.add_compound(subject, class_freq)
                self.compile_ops += 1

            for idx in range(len(compounds) - 1):
                comp = compounds[idx]
                suffix = combs[idx:]
                if any(c in (" ", ">") for c in suffix):
                    if comp.pseudos or any(neg.pseudos for neg in comp.negations):
                        self.has_ancestor_sibling_or_structural = True
                    if suffix[0] in ("+", "~") or (idx > 0 and combs[idx - 1] in ("+", "~")):
                        self.has_ancestor_sibling_or_structural = True
                self._register_combinator_invalidation(comp, suffix, subject, class_freq)

    def candidate_clauses(self, node: DOMNode) -> List[StyleClause]:
        out: List[StyleClause] = []
        if node.html_id is not None:
            bucket = self.by_id.get(node.html_id)
            if bucket:
                out.extend(bucket)
        for cls in node.classes:
            bucket = self.by_class.get(cls)
            if bucket:
                out.extend(bucket)
        for attr_name in node.attrs:
            bucket = self.by_attr.get(attr_name)
            if bucket:
                out.extend(bucket)
        bucket = self.by_tag.get(node.tag)
        if bucket:
            out.extend(bucket)
        if self.universal:
            out.extend(self.universal)
        return out


class StyleEngine:
    """Incremental CSS style engine eliminating full-tree selector matching."""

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

        self.rule_index = RuleIndex(self.clauses)
        self.nodes: Dict[str, DOMNode] = {}
        self.root: DOMNode = self._build_subtree(dom, parent=None, sibling_index=0)
        self._initialized = False

        self._dirty_style: Set[str] = set()
        self._dirty_inline: Set[str] = set()
        self._maint_ops: int = 0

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
        classes = _normalize_classes(attrs["class"]) if (raw_classes is None and "class" in attrs) else _normalize_classes(raw_classes)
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
        self._dirty_style.discard(node.node_id)
        self._dirty_inline.discard(node.node_id)
        for ch in node.children:
            self._unregister_subtree(ch)

    def _mark_ancestors_dirty(self, node: DOMNode) -> None:
        anc = node.parent
        while anc is not None and not anc.has_dirty_descendant:
            anc.has_dirty_descendant = True
            self._maint_ops += 1
            anc = anc.parent

    def _mark_style_dirty(self, node: DOMNode) -> None:
        if node.node_id not in self._dirty_style:
            self._dirty_style.add(node.node_id)
            self._mark_ancestors_dirty(node)

    def _mark_inline_dirty(self, node: DOMNode) -> None:
        if node.node_id not in self._dirty_inline and node.node_id not in self._dirty_style:
            self._dirty_inline.add(node.node_id)
            self._mark_ancestors_dirty(node)

    def _mark_subtree_style_dirty(self, node: DOMNode) -> None:
        stack = [node]
        while stack:
            curr = stack.pop()
            self._maint_ops += 1
            self._mark_style_dirty(curr)
            stack.extend(curr.children)

    def _invalidate_descendants(self, root_node: DOMNode, target_filter: TargetFilter) -> None:
        if target_filter.is_empty():
            return
        stack = list(root_node.children)
        while stack:
            curr = stack.pop()
            self._maint_ops += 1
            if target_filter.matches_node(curr):
                self._mark_style_dirty(curr)
            if curr.children:
                stack.extend(curr.children)

    def _invalidate_children(self, parent_node: DOMNode, target_filter: TargetFilter) -> None:
        if target_filter.is_empty():
            return
        for child in parent_node.children:
            self._maint_ops += 1
            if target_filter.matches_node(child):
                self._mark_style_dirty(child)

    def _invalidate_siblings_range(
        self,
        siblings: List[DOMNode],
        start_idx: int,
        max_count: Optional[int],
        direct_filter: TargetFilter,
        desc_filter: TargetFilter,
    ) -> None:
        end_idx = len(siblings) if max_count is None else min(len(siblings), start_idx + max_count)
        check_direct = not direct_filter.is_empty()
        check_desc = not desc_filter.is_empty()
        for idx in range(start_idx, end_idx):
            sib = siblings[idx]
            self._maint_ops += 1
            if check_direct and direct_filter.matches_node(sib):
                self._mark_style_dirty(sib)
            if check_desc:
                self._invalidate_descendants(sib, desc_filter)

    def _trigger_feature(self, node: DOMNode, feat: Tuple[str, str], check_self_filter: bool = False) -> None:
        self._maint_ops += 1
        inv = self.rule_index.feature_inv.get(feat)
        if inv is None:
            return
        if not inv.self_filter.is_empty():
            if not check_self_filter or inv.self_filter.matches_node(node):
                self._mark_style_dirty(node)
        if not inv.child_filter.is_empty():
            self._invalidate_children(node, inv.child_filter)
        if not inv.descendant_filter.is_empty():
            self._invalidate_descendants(node, inv.descendant_filter)
        if node.parent is not None:
            sibs = node.parent.children
            start = node.sibling_index + 1
            if not inv.sibling_filter.is_empty():
                limit = None if inv.sibling_unlimited else inv.sibling_max_adj
                self._invalidate_siblings_range(sibs, start, limit, inv.sibling_filter, TargetFilter())
            if not inv.sib_desc_filter.is_empty():
                limit = None if inv.sib_desc_unlimited else inv.sib_desc_max_adj
                self._invalidate_siblings_range(sibs, start, limit, TargetFilter(), inv.sib_desc_filter)

    def _trigger_tilde_from_features(self, feats: Iterable[Tuple[str, str]], siblings: List[DOMNode], start_idx: int) -> None:
        if start_idx >= len(siblings):
            return
        idx_tbl = self.rule_index
        for feat in feats:
            self._maint_ops += 1
            inv = idx_tbl.feature_inv.get(feat)
            if inv is None:
                continue
            if inv.sibling_unlimited and not inv.sibling_filter.is_empty():
                self._invalidate_siblings_range(siblings, start_idx, None, inv.sibling_filter, TargetFilter())
            if inv.sib_desc_unlimited and not inv.sib_desc_filter.is_empty():
                self._invalidate_siblings_range(siblings, start_idx, None, TargetFilter(), inv.sib_desc_filter)
        if not idx_tbl.tilde_universal_direct.is_empty() or not idx_tbl.tilde_universal_desc.is_empty():
            self._invalidate_siblings_range(
                siblings, start_idx, None, idx_tbl.tilde_universal_direct, idx_tbl.tilde_universal_desc
            )

    def _invalidate_structural_siblings(
        self,
        parent: DOMNode,
        pos: int,
        is_insert: bool,
        was_last: bool,
        node_feats: List[Tuple[str, str]],
    ) -> None:
        sibs = parent.children
        idx_tbl = self.rule_index
        if is_insert:
            if pos == 0 and len(sibs) > 1:
                self._trigger_feature(sibs[1], ("pseudo", "first-child"), check_self_filter=True)
            if pos == len(sibs) - 1 and len(sibs) > 1:
                self._trigger_feature(sibs[-2], ("pseudo", "last-child"), check_self_filter=True)
            after_start = pos + 1
        else:
            if pos == 0 and len(sibs) > 0:
                self._trigger_feature(sibs[0], ("pseudo", "first-child"), check_self_filter=True)
            if was_last and len(sibs) > 0:
                self._trigger_feature(sibs[-1], ("pseudo", "last-child"), check_self_filter=True)
            after_start = pos

        if ("pseudo", "nth-child") in idx_tbl.feature_inv:
            for j in range(after_start, len(sibs)):
                self._trigger_feature(sibs[j], ("pseudo", "nth-child"), check_self_filter=True)

        if idx_tbl.plus_max_chain > 0 and after_start < len(sibs):
            self._invalidate_siblings_range(
                sibs,
                after_start,
                idx_tbl.plus_max_chain,
                idx_tbl.plus_direct_filter,
                idx_tbl.plus_desc_filter,
            )

        self._trigger_tilde_from_features(node_feats, sibs, after_start)

    def _reindex_siblings(self, parent: DOMNode, start: int) -> None:
        for idx in range(start, len(parent.children)):
            parent.children[idx].sibling_index = idx
            self._maint_ops += 1

    def _update_classes(self, node: DOMNode, new_classes: List[str]) -> None:
        old_set = node.class_set
        new_set = set(new_classes)
        changed = old_set ^ new_set
        if not changed and new_classes == node.classes:
            return
        node.classes = new_classes
        node.class_set = new_set
        if new_classes:
            node.attrs["class"] = " ".join(new_classes)
        else:
            node.attrs.pop("class", None)
        for cls in sorted(changed):
            self._trigger_feature(node, ("class", cls))
        self._trigger_feature(node, ("attr", "class"))

    def _update_id(self, node: DOMNode, raw_id: Optional[str]) -> None:
        new_id = str(raw_id) if (raw_id is not None and str(raw_id) != "") else None
        old_id = node.html_id
        if new_id == old_id:
            return
        node.html_id = new_id
        if new_id is not None:
            node.attrs["id"] = new_id
        else:
            node.attrs.pop("id", None)
        if old_id is not None:
            self._trigger_feature(node, ("id", old_id))
        if new_id is not None:
            self._trigger_feature(node, ("id", new_id))
        self._trigger_feature(node, ("attr", "id"))

    def _mutate_attr(self, node: DOMNode, name: str, value: Optional[str]) -> None:
        if name == "id":
            self._update_id(node, value)
            return
        if name == "class":
            self._update_classes(node, _normalize_classes(value))
            return
        if value is None:
            if name not in node.attrs:
                return
            node.attrs.pop(name, None)
        else:
            if node.attrs.get(name) == value:
                return
            node.attrs[name] = value
        self._trigger_feature(node, ("attr", name))

    def _mutate_inline_style(self, node: DOMNode, prop: str, raw_val: Any) -> None:
        if raw_val is None or str(raw_val).strip() == "":
            removed_n = node.inline_normal.pop(prop, None)
            removed_i = node.inline_important.pop(prop, None)
            if removed_n is not None or removed_i is not None:
                self._mark_inline_dirty(node)
            return
        val, is_imp = _parse_decl_value(str(raw_val))
        if is_imp:
            if node.inline_important.get(prop) == val and prop not in node.inline_normal:
                return
            node.inline_important[prop] = val
            node.inline_normal.pop(prop, None)
        else:
            if node.inline_normal.get(prop) == val and prop not in node.inline_important:
                return
            node.inline_normal[prop] = val
            node.inline_important.pop(prop, None)
        self._mark_inline_dirty(node)

    def _mutate_insert_child(self, mut: Dict[str, Any]) -> None:
        parent = self.nodes[mut["parent"]]
        raw_idx = mut.get("index")
        idx = len(parent.children) if raw_idx is None else max(0, min(int(raw_idx), len(parent.children)))
        new_node = self._build_subtree(mut["node"], parent=parent, sibling_index=idx)
        parent.children.insert(idx, new_node)
        self._reindex_siblings(parent, idx)
        self._mark_subtree_style_dirty(new_node)
        self._invalidate_structural_siblings(parent, idx, True, False, _node_positive_features(new_node))

    def _mutate_remove_node(self, mut: Dict[str, Any]) -> None:
        node = self.nodes[mut["target"]]
        if node.parent is None:
            raise ValueError("Cannot remove root node")
        parent = node.parent
        old_idx = node.sibling_index
        was_last = old_idx == len(parent.children) - 1
        feats = _node_positive_features(node)
        parent.children.pop(old_idx)
        self._reindex_siblings(parent, old_idx)
        node.parent = None
        self._unregister_subtree(node)
        self._invalidate_structural_siblings(parent, old_idx, False, was_last, feats)

    def _mutate_move_node(self, mut: Dict[str, Any]) -> None:
        node = self.nodes[mut["target"]]
        if node.parent is None:
            raise ValueError("Cannot move root node")
        old_parent = node.parent
        old_idx = node.sibling_index
        new_parent = self.nodes[mut["new_parent"]]
        raw_idx = mut.get("index")
        post_detach_len = len(new_parent.children) - (1 if new_parent is old_parent else 0)
        target_idx = post_detach_len if raw_idx is None else max(0, min(int(raw_idx), post_detach_len))
        if old_parent is new_parent and target_idx == old_idx:
            return

        was_last = old_idx == len(old_parent.children) - 1
        feats = _node_positive_features(node)
        old_parent.children.pop(old_idx)
        self._reindex_siblings(old_parent, old_idx)
        self._invalidate_structural_siblings(old_parent, old_idx, False, was_last, feats)

        node.parent = new_parent
        new_parent.children.insert(target_idx, node)
        self._reindex_siblings(new_parent, target_idx)
        self._invalidate_structural_siblings(new_parent, target_idx, True, False, feats)

        if old_parent is not new_parent or self.rule_index.has_ancestor_sibling_or_structural:
            self._mark_subtree_style_dirty(node)
        else:
            self._mark_style_dirty(node)

    def _apply_single_mutation(self, mut: Dict[str, Any]) -> None:
        op = mut["op"]
        if op == "set_class":
            self._update_classes(self.nodes[mut["target"]], _normalize_classes(mut.get("value")))
        elif op == "add_class":
            node = self.nodes[mut["target"]]
            cls = str(mut["value"]).strip()
            if cls and cls not in node.class_set:
                self._update_classes(node, node.classes + [cls])
        elif op == "remove_class":
            node = self.nodes[mut["target"]]
            cls = str(mut["value"]).strip()
            if cls in node.class_set:
                self._update_classes(node, [c for c in node.classes if c != cls])
        elif op == "set_attr":
            self._mutate_attr(self.nodes[mut["target"]], str(mut["name"]).strip().lower(), str(mut["value"]))
        elif op == "remove_attr":
            self._mutate_attr(self.nodes[mut["target"]], str(mut["name"]).strip().lower(), None)
        elif op == "set_id":
            self._update_id(self.nodes[mut["target"]], mut.get("value"))
        elif op == "set_inline_style":
            self._mutate_inline_style(self.nodes[mut["target"]], _normalize_prop_name(str(mut["property"])), mut.get("value"))
        elif op == "insert_child":
            self._mutate_insert_child(mut)
        elif op == "remove_node":
            self._mutate_remove_node(mut)
        elif op == "move_node":
            self._mutate_move_node(mut)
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

    def _compose_style_from_cached(self, node: DOMNode, parent_style: Optional[Dict[str, str]]) -> Dict[str, str]:
        specified: Dict[str, str] = dict(node.author_normal)
        specified.update(node.inline_normal)
        specified.update(node.author_important)
        specified.update(node.inline_important)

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

    def _match_and_cache_author_rules(self, node: DOMNode, counters: List[int]) -> None:
        candidates = self.rule_index.candidate_clauses(node)
        matched: List[StyleClause] = []
        for clause in candidates:
            counters[1] += 1
            if self._match_complex(node, clause.selector, counters):
                matched.append(clause)
        matched.sort(key=lambda c: (c.selector.specificity, c.rule_index, c.clause_index))

        author_normal: Dict[str, str] = {}
        author_important: Dict[str, str] = {}
        for clause in matched:
            for prop, val in clause.normal_decls:
                author_normal[prop] = val
            for prop, val in clause.important_decls:
                author_important[prop] = val
        node.author_normal = author_normal
        node.author_important = author_important

    def _diff_inherited_keys(self, old_style: Dict[str, str], new_style: Dict[str, str]) -> Set[str]:
        changed: Set[str] = set()
        for k in INHERITED_PROPERTIES:
            if old_style.get(k) != new_style.get(k):
                changed.add(k)
        for k in old_style:
            if k.startswith("--") and old_style.get(k) != new_style.get(k):
                changed.add(k)
        for k in new_style:
            if k.startswith("--") and k not in old_style:
                changed.add(k)
        return changed

    def _apply_inherited_fast_path(
        self,
        node: DOMNode,
        parent_style: Dict[str, str],
        changed_inh: Set[str],
    ) -> Tuple[bool, Set[str]]:
        old_style = node.computed_style
        effective: Set[str] = set()
        for prop in changed_inh:
            spec_val = _explicit_specified_value(node, prop)
            if spec_val is not None and spec_val != "inherit":
                continue
            target_val = parent_style.get(prop)
            if target_val is None and prop in INHERITED_DEFAULTS:
                target_val = INHERITED_DEFAULTS[prop]
            if old_style.get(prop) != target_val:
                effective.add(prop)

        if not effective:
            return False, set()

        new_style = dict(old_style)
        for prop in effective:
            target_val = parent_style.get(prop)
            if target_val is None and prop in INHERITED_DEFAULTS:
                target_val = INHERITED_DEFAULTS[prop]
            if target_val is None:
                new_style.pop(prop, None)
            else:
                new_style[prop] = target_val
        node.computed_style = dict(sorted(new_style.items()))
        return True, effective

    def compute_initial(self) -> Dict[str, Any]:
        t0 = time.perf_counter()
        counters = [0, 0]  # [selector_checks, rules_evaluated]
        restyled = 0

        def dfs(node: DOMNode, parent_style: Optional[Dict[str, str]]) -> None:
            nonlocal restyled
            node.has_dirty_descendant = False
            self._match_and_cache_author_rules(node, counters)
            node.computed_style = self._compose_style_from_cached(node, parent_style)
            restyled += 1
            for child in node.children:
                dfs(child, node.computed_style)

        dfs(self.root, None)
        self._dirty_style.clear()
        self._dirty_inline.clear()
        self._initialized = True
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 4)
        return {
            "computed_styles": {nid: n.computed_style for nid, n in self.nodes.items()},
            "metrics": {
                "selector_checks": counters[0],
                "nodes_restyled": restyled,
                "rules_evaluated": counters[1],
                "invalidated_nodes": restyled,
                "index_maintenance_ops": self.rule_index.compile_ops,
                "elapsed_ms": elapsed_ms,
            },
        }

    def apply_mutations(self, mutations: List[Dict[str, Any]]) -> Dict[str, Any]:
        if not self._initialized:
            self.compute_initial()

        t0 = time.perf_counter()
        self._dirty_style.clear()
        self._dirty_inline.clear()
        self._maint_ops = 0

        for mut in mutations:
            self._apply_single_mutation(mut)

        dirty_style = self._dirty_style
        dirty_inline = self._dirty_inline
        invalidated_count = len(dirty_style | dirty_inline)

        counters = [0, 0]  # [selector_checks, rules_evaluated]
        restyled = 0

        def recalc(node: DOMNode, parent_style: Optional[Dict[str, str]], changed_inh: Set[str]) -> None:
            nonlocal restyled
            nid = node.node_id
            had_dirty_desc = node.has_dirty_descendant
            node.has_dirty_descendant = False
            next_changed_inh: Set[str] = set()

            if nid in dirty_style:
                old_style = node.computed_style
                self._match_and_cache_author_rules(node, counters)
                new_style = self._compose_style_from_cached(node, parent_style)
                node.computed_style = new_style
                restyled += 1
                next_changed_inh = self._diff_inherited_keys(old_style, new_style)
            elif nid in dirty_inline:
                old_style = node.computed_style
                new_style = self._compose_style_from_cached(node, parent_style)
                node.computed_style = new_style
                restyled += 1
                next_changed_inh = self._diff_inherited_keys(old_style, new_style)
            elif changed_inh and parent_style is not None:
                updated, eff = self._apply_inherited_fast_path(node, parent_style, changed_inh)
                if updated:
                    restyled += 1
                    next_changed_inh = eff

            if next_changed_inh:
                for child in node.children:
                    recalc(child, node.computed_style, next_changed_inh)
            elif had_dirty_desc:
                for child in node.children:
                    cid = child.node_id
                    if child.has_dirty_descendant or cid in dirty_style or cid in dirty_inline:
                        recalc(child, node.computed_style, set())

        root_id = self.root.node_id
        if self.root.has_dirty_descendant or root_id in dirty_style or root_id in dirty_inline:
            recalc(self.root, None, set())

        dirty_style.clear()
        dirty_inline.clear()
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 4)

        return {
            "computed_styles": {nid: n.computed_style for nid, n in self.nodes.items()},
            "metrics": {
                "selector_checks": counters[0],
                "nodes_restyled": restyled,
                "rules_evaluated": counters[1],
                "invalidated_nodes": invalidated_count,
                "index_maintenance_ops": self._maint_ops,
                "elapsed_ms": elapsed_ms,
            },
        }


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
