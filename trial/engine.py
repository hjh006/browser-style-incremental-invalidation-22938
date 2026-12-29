"""Incremental browser style engine for Order #22938.

Implements Blink/Servo-style incremental style invalidation:
1. Rightmost-compound SelectorMap rule indexing (#id, rarest .class, [attr], tag,
   first/last-child, universal) with precomputed cascade rank ordering.
2. Combinator-driven InvalidationSets covering ' ', '>', '+', '~', chained
   sibling-descendant combinators, structural pseudo-classes, and :not(...).
3. Scoped structural invalidation on insert_child, remove_node, and move_node.
4. O(depth) ancestor dirty-bit & dirty-children traversal, cached author
   declarations for set_inline_style fast-paths, and inherited-value early-stop.
"""
from __future__ import annotations

import json
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional, Set, Tuple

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
    cascade_rank: int = 0
    ancestor_mask: int = 0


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
    # Incremental invalidation & caching fields
    selectors_dirty: bool = True
    style_dirty: bool = False
    subtree_dirty: bool = False
    has_dirty_descendant: bool = False
    dirty_children: Dict[str, DOMNode] = field(default_factory=dict)
    subtree_size: int = 1
    cached_author_normal: Dict[str, str] = field(default_factory=dict)
    cached_author_important: Dict[str, str] = field(default_factory=dict)
    cached_specified_inherited: Dict[str, str] = field(default_factory=dict)
    cached_custom_vars: Tuple[str, ...] = ()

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


def _matches_nth_pos(idx_1: int, a: int, b: int) -> bool:
    if a == 0:
        return idx_1 == b
    diff = idx_1 - b
    if a > 0:
        return diff >= 0 and diff % a == 0
    return diff <= 0 and diff % a == 0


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
        return _matches_nth_pos(idx_1, pseudo.a, pseudo.b)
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


class _TargetFilter:
    """Positive rightmost-compound filter for scoped invalidation targets."""

    __slots__ = (
        "any_node",
        "ids",
        "classes",
        "attrs",
        "tags",
        "id_set",
        "class_set",
        "attr_set",
        "tag_set",
        "is_empty",
    )

    def __init__(self) -> None:
        self.any_node: bool = False
        self.ids: Any = set()
        self.classes: Any = set()
        self.attrs: Any = set()
        self.tags: Any = set()
        self.id_set: FrozenSet[str] = frozenset()
        self.class_set: FrozenSet[str] = frozenset()
        self.attr_set: FrozenSet[str] = frozenset()
        self.tag_set: FrozenSet[str] = frozenset()
        self.is_empty: bool = True

    def add_key(self, kind: str, val: Optional[str]) -> None:
        self.is_empty = False
        if self.any_node:
            return
        if kind == "any":
            self.any_node = True
            self.ids.clear()
            self.classes.clear()
            self.attrs.clear()
            self.tags.clear()
        elif kind == "id" and val is not None:
            self.ids.add(val)
        elif kind == "class" and val is not None:
            self.classes.add(val)
        elif kind == "attr" and val is not None:
            self.attrs.add(val)
        elif kind == "tag" and val is not None:
            self.tags.add(val)

    def finalize(self) -> None:
        if self.any_node:
            self.ids = ()
            self.classes = ()
            self.attrs = ()
            self.tags = ()
            self.id_set = frozenset()
            self.class_set = frozenset()
            self.attr_set = frozenset()
            self.tag_set = frozenset()
            self.is_empty = False
            return
        self.ids = tuple(sorted(self.ids))
        self.classes = tuple(sorted(self.classes))
        self.attrs = tuple(sorted(self.attrs))
        self.tags = tuple(sorted(self.tags))
        self.id_set = frozenset(self.ids)
        self.class_set = frozenset(self.classes)
        self.attr_set = frozenset(self.attrs)
        self.tag_set = frozenset(self.tags)
        self.is_empty = not (self.ids or self.classes or self.attrs or self.tags)

    def matches(self, node: DOMNode) -> bool:
        if self.any_node:
            return True
        if self.tag_set and node.tag in self.tag_set:
            return True
        if self.id_set and node.html_id is not None and node.html_id in self.id_set:
            return True
        if self.class_set and not self.class_set.isdisjoint(node.class_set):
            return True
        if self.attr_set and not self.attr_set.isdisjoint(node.attrs.keys()):
            return True
        return False


class _InvalidationSet:
    """Combinator-driven invalidation targets triggered by a feature or structural event."""

    __slots__ = (
        "self_any",
        "self_tags",
        "self_filter",
        "child_filter",
        "descendant_filter",
        "adj_sibling_filters",
        "gen_sibling_filter",
        "adj_sibling_child_filters",
        "adj_sibling_desc_filters",
        "gen_sibling_child_filter",
        "gen_sibling_desc_filter",
    )

    def __init__(self) -> None:
        self.self_any: bool = False
        self.self_tags: Any = set()
        self.self_filter: Optional[_TargetFilter] = None
        self.child_filter: Optional[_TargetFilter] = None
        self.descendant_filter: Optional[_TargetFilter] = None
        self.adj_sibling_filters: Dict[int, _TargetFilter] = {}
        self.gen_sibling_filter: Optional[_TargetFilter] = None
        self.adj_sibling_child_filters: Dict[int, _TargetFilter] = {}
        self.adj_sibling_desc_filters: Dict[int, _TargetFilter] = {}
        self.gen_sibling_child_filter: Optional[_TargetFilter] = None
        self.gen_sibling_desc_filter: Optional[_TargetFilter] = None

    def _get_filter(self, attr_name: str) -> _TargetFilter:
        filt = getattr(self, attr_name)
        if filt is None:
            filt = _TargetFilter()
            setattr(self, attr_name, filt)
        return filt

    def _get_offset_filter(self, mapping: Dict[int, _TargetFilter], offset: int) -> _TargetFilter:
        filt = mapping.get(offset)
        if filt is None:
            filt = _TargetFilter()
            mapping[offset] = filt
        return filt

    def add_tail(
        self,
        tail: Tuple[str, ...],
        fk: Tuple[str, Optional[str]],
        target_comp: CompoundSelector,
        *,
        use_self_filter: bool = False,
    ) -> None:
        if not tail:
            if use_self_filter:
                self._get_filter("self_filter").add_key(fk[0], fk[1])
            else:
                if target_comp.tag is not None:
                    self.self_tags.add(target_comp.tag)
                else:
                    self.self_any = True
            return

        first = tail[0]
        if first in (">", " "):
            if first == ">" and " " not in tail and tail.count(">") == 1:
                self._get_filter("child_filter").add_key(fk[0], fk[1])
            else:
                self._get_filter("descendant_filter").add_key(fk[0], fk[1])
            return

        # Starts with sibling combinator ('+' or '~')
        down_idx: Optional[int] = None
        for idx, comb in enumerate(tail):
            if comb in (">", " "):
                down_idx = idx
                break

        if down_idx is None:
            if "~" not in tail:
                self._get_offset_filter(self.adj_sibling_filters, len(tail)).add_key(fk[0], fk[1])
            else:
                self._get_filter("gen_sibling_filter").add_key(fk[0], fk[1])
            return

        sib_prefix = tail[:down_idx]
        down_suffix = tail[down_idx:]
        is_direct_child = down_suffix[0] == ">" and " " not in down_suffix and down_suffix.count(">") == 1
        if "~" not in sib_prefix:
            p = len(sib_prefix)
            if is_direct_child:
                self._get_offset_filter(self.adj_sibling_child_filters, p).add_key(fk[0], fk[1])
            else:
                self._get_offset_filter(self.adj_sibling_desc_filters, p).add_key(fk[0], fk[1])
        else:
            if is_direct_child:
                self._get_filter("gen_sibling_child_filter").add_key(fk[0], fk[1])
            else:
                self._get_filter("gen_sibling_desc_filter").add_key(fk[0], fk[1])

    def finalize(self) -> None:
        self.self_tags = frozenset(self.self_tags)
        for attr_name in (
            "self_filter",
            "child_filter",
            "descendant_filter",
            "gen_sibling_filter",
            "gen_sibling_child_filter",
            "gen_sibling_desc_filter",
        ):
            filt = getattr(self, attr_name)
            if filt is not None:
                filt.finalize()
        for mapping_name in ("adj_sibling_filters", "adj_sibling_child_filters", "adj_sibling_desc_filters"):
            mapping: Dict[int, _TargetFilter] = getattr(self, mapping_name)
            for filt in mapping.values():
                filt.finalize()
            # Keep deterministic sorted offset order
            setattr(self, mapping_name, dict(sorted(mapping.items())))

    def collect_descendant_filters(self, out: List[_TargetFilter]) -> None:
        if self.descendant_filter is not None and not self.descendant_filter.is_empty:
            out.append(self.descendant_filter)
        for filt in self.adj_sibling_desc_filters.values():
            if not filt.is_empty:
                out.append(filt)
        if self.gen_sibling_desc_filter is not None and not self.gen_sibling_desc_filter.is_empty:
            out.append(self.gen_sibling_desc_filter)


def _extract_compound_features(comp: CompoundSelector, out: Set[Tuple[Any, ...]]) -> None:
    """Extract all mutable/pseudo features referenced in a compound (including inside :not(...))."""
    for req_id in comp.ids:
        out.add(("id", req_id))
    for cls in comp.classes:
        out.add(("class", cls))
    for attr in comp.attrs:
        out.add(("attr", attr.name))
    for pseudo in comp.pseudos:
        if pseudo.kind == "first-child":
            out.add(("pseudo", "first-child"))
        elif pseudo.kind == "last-child":
            out.add(("pseudo", "last-child"))
        elif pseudo.kind == "nth-child":
            out.add(("nth", pseudo.a, pseudo.b))
    for neg in comp.negations:
        _extract_compound_features(neg, out)


class StyleEngine:
    """Incremental CSS style engine with SelectorMap, InvalidationSets, and inherited early-stop."""

    def __init__(self, dom: Dict[str, Any], rules: List[Dict[str, Any]]) -> None:
        self.raw_rule_count = len(rules)
        raw_clauses: List[StyleClause] = []
        clause_counter = 0
        for r_idx, rule in enumerate(rules):
            normal, important = _parse_declarations(rule.get("declarations", {}))
            for complex_sel in parse_selector_list(rule["selector"]):
                raw_clauses.append(
                    StyleClause(
                        rule_index=r_idx,
                        clause_index=clause_counter,
                        selector=complex_sel,
                        normal_decls=normal,
                        important_decls=important,
                    )
                )
                clause_counter += 1

        # Precompute deterministic cascade rank matching (specificity, rule_index, clause_index)
        order = sorted(
            range(len(raw_clauses)),
            key=lambda i: (
                raw_clauses[i].selector.specificity,
                raw_clauses[i].rule_index,
                raw_clauses[i].clause_index,
            ),
        )
        ranks = [0] * len(raw_clauses)
        for rank, idx in enumerate(order):
            ranks[idx] = rank
        # Build deterministic exact ancestor-feature bitset table for O(1) ancestor fast-reject
        self._anc_tag_bit: Dict[str, int] = {}
        self._anc_id_bit: Dict[str, int] = {}
        self._anc_class_bit: Dict[str, int] = {}
        self._anc_attr_bit: Dict[str, int] = {}
        next_bit = 1
        anc_masks: List[int] = []
        for c in raw_clauses:
            compounds = c.selector.compounds
            combinators = c.selector.combinators
            mask = 0
            # Walking left from k - 2: every compound reachable solely via ' ' / '>' MUST match a proper ancestor
            for pos in range(len(compounds) - 2, -1, -1):
                if combinators[pos] not in (" ", ">"):
                    break
                comp = compounds[pos]
                if comp.tag is not None:
                    bit = self._anc_tag_bit.get(comp.tag)
                    if bit is None:
                        bit = next_bit
                        self._anc_tag_bit[comp.tag] = bit
                        next_bit <<= 1
                    mask |= bit
                for req_id in comp.ids:
                    bit = self._anc_id_bit.get(req_id)
                    if bit is None:
                        bit = next_bit
                        self._anc_id_bit[req_id] = bit
                        next_bit <<= 1
                    mask |= bit
                for cls in comp.classes:
                    bit = self._anc_class_bit.get(cls)
                    if bit is None:
                        bit = next_bit
                        self._anc_class_bit[cls] = bit
                        next_bit <<= 1
                    mask |= bit
                for attr in comp.attrs:
                    bit = self._anc_attr_bit.get(attr.name)
                    if bit is None:
                        bit = next_bit
                        self._anc_attr_bit[attr.name] = bit
                        next_bit <<= 1
                    mask |= bit
            anc_masks.append(mask)
        self._has_anc_bits: bool = next_bit > 1

        self.clauses: List[StyleClause] = [
            StyleClause(
                rule_index=c.rule_index,
                clause_index=c.clause_index,
                selector=c.selector,
                normal_decls=c.normal_decls,
                important_decls=c.important_decls,
                cascade_rank=ranks[i],
                ancestor_mask=anc_masks[i],
            )
            for i, c in enumerate(raw_clauses)
        ]

        # Build DOM tree and collect initial DOM feature frequencies for rarest-key selection
        self.nodes: Dict[str, DOMNode] = {}
        self._tracked_ids: FrozenSet[str] = frozenset()
        self._tracked_classes: FrozenSet[str] = frozenset()
        self._tracked_attrs: FrozenSet[str] = frozenset()
        self._tracked_tags: FrozenSet[str] = frozenset()
        self._nodes_by_id: Dict[str, Dict[str, DOMNode]] = {}
        self._nodes_by_class: Dict[str, Dict[str, DOMNode]] = {}
        self._nodes_by_attr: Dict[str, Dict[str, DOMNode]] = {}
        self._nodes_by_tag: Dict[str, Dict[str, DOMNode]] = {}

        self._maint_ops: int = 0
        self._init_index_ops: int = 0
        self.root: DOMNode = self._build_subtree(dom, parent=None, sibling_index=0, track_indices=False)
        self.root.subtree_dirty = True

        # SelectorMap buckets (each clause placed into exactly one bucket)
        self._by_id: Dict[str, List[StyleClause]] = {}
        self._by_class: Dict[str, List[StyleClause]] = {}
        self._by_attr_eq: Dict[Tuple[str, str], List[StyleClause]] = {}
        self._by_attr: Dict[str, List[StyleClause]] = {}
        self._by_tag: Dict[str, List[StyleClause]] = {}
        self._by_first_child: List[StyleClause] = []
        self._by_last_child: List[StyleClause] = []
        self._universal: List[StyleClause] = []

        # Combinator-driven invalidation indices
        self._feature_inval: Dict[Tuple[str, str], _InvalidationSet] = {}
        self._first_child_inval: Optional[_InvalidationSet] = None
        self._last_child_inval: Optional[_InvalidationSet] = None
        self._nth_child_invals: List[Tuple[int, int, _InvalidationSet]] = []
        self._adj_position_inval: Dict[int, _InvalidationSet] = {}
        self._general_sib_triggers: List[Tuple[CompoundSelector, _InvalidationSet]] = []

        self._build_selector_and_invalidation_indices()
        self._populate_initial_tracked_indices()
        self._initialized = False

    def _build_selector_and_invalidation_indices(self) -> None:
        dom_id_freq: Dict[str, int] = {}
        dom_class_freq: Dict[str, int] = {}
        dom_attr_freq: Dict[str, int] = {}
        dom_attr_eq_freq: Dict[Tuple[str, str], int] = {}
        for node in self.nodes.values():
            if node.html_id is not None:
                dom_id_freq[node.html_id] = dom_id_freq.get(node.html_id, 0) + 1
            for cls in node.classes:
                dom_class_freq[cls] = dom_class_freq.get(cls, 0) + 1
            for ak, av in node.attrs.items():
                dom_attr_freq[ak] = dom_attr_freq.get(ak, 0) + 1
                dom_attr_eq_freq[(ak, av)] = dom_attr_eq_freq.get((ak, av), 0) + 1

        rule_class_freq: Dict[str, int] = {}
        rule_attr_freq: Dict[str, int] = {}
        rule_attr_eq_freq: Dict[Tuple[str, str], int] = {}
        for clause in self.clauses:
            rc = clause.selector.compounds[-1]
            for cls in rc.classes:
                rule_class_freq[cls] = rule_class_freq.get(cls, 0) + 1
            for attr in rc.attrs:
                rule_attr_freq[attr.name] = rule_attr_freq.get(attr.name, 0) + 1
                if attr.op == "=":
                    key = (attr.name, attr.value or "")
                    rule_attr_eq_freq[key] = rule_attr_eq_freq.get(key, 0) + 1

        nth_map: Dict[Tuple[int, int], _InvalidationSet] = {}
        gen_sib_map: Dict[CompoundSelector, _InvalidationSet] = {}
        gen_sib_order: List[CompoundSelector] = []

        def pick_filter_key(comp: CompoundSelector) -> Tuple[str, Optional[str]]:
            if comp.ids:
                best_id = min(comp.ids, key=lambda x: (dom_id_freq.get(x, 0), x))
                return ("id", best_id)
            if comp.classes:
                best_cls = min(comp.classes, key=lambda c: (dom_class_freq.get(c, 0), rule_class_freq.get(c, 0), c))
                return ("class", best_cls)
            if comp.attrs:
                best_attr = min(
                    comp.attrs,
                    key=lambda a: (dom_attr_freq.get(a.name, 0), rule_attr_freq.get(a.name, 0), a.name),
                )
                return ("attr", best_attr.name)
            if comp.tag is not None:
                return ("tag", comp.tag)
            return ("any", None)

        def get_feature_iset(key: Tuple[str, str]) -> _InvalidationSet:
            iset = self._feature_inval.get(key)
            if iset is None:
                iset = _InvalidationSet()
                self._feature_inval[key] = iset
            return iset

        def get_nth_iset(a: int, b: int) -> _InvalidationSet:
            key = (a, b)
            iset = nth_map.get(key)
            if iset is None:
                iset = _InvalidationSet()
                nth_map[key] = iset
            return iset

        def get_adj_pos_iset(dist: int) -> _InvalidationSet:
            iset = self._adj_position_inval.get(dist)
            if iset is None:
                iset = _InvalidationSet()
                self._adj_position_inval[dist] = iset
            return iset

        for clause in self.clauses:
            self._init_index_ops += 1
            sel = clause.selector
            compounds = sel.compounds
            combinators = sel.combinators
            k = len(compounds)
            rc = compounds[-1]

            # 1. Insert clause into exactly one SelectorMap bucket
            if rc.ids:
                best_id = min(rc.ids, key=lambda x: (dom_id_freq.get(x, 0), x))
                self._by_id.setdefault(best_id, []).append(clause)
            elif rc.classes:
                best_cls = min(rc.classes, key=lambda c: (dom_class_freq.get(c, 0), rule_class_freq.get(c, 0), c))
                self._by_class.setdefault(best_cls, []).append(clause)
            elif rc.attrs:
                best_attr = min(
                    rc.attrs,
                    key=lambda a: (
                        0 if a.op == "=" else 1,
                        dom_attr_eq_freq.get((a.name, a.value or ""), 0)
                        if a.op == "="
                        else dom_attr_freq.get(a.name, 0),
                        rule_attr_eq_freq.get((a.name, a.value or ""), 0)
                        if a.op == "="
                        else rule_attr_freq.get(a.name, 0),
                        a.name,
                        a.value or "",
                    ),
                )
                if best_attr.op == "=":
                    self._by_attr_eq.setdefault((best_attr.name, best_attr.value or ""), []).append(clause)
                else:
                    self._by_attr.setdefault(best_attr.name, []).append(clause)
            elif rc.tag is not None:
                self._by_tag.setdefault(rc.tag, []).append(clause)
            elif any(p.kind == "first-child" for p in rc.pseudos):
                self._by_first_child.append(clause)
            elif any(p.kind == "last-child" for p in rc.pseudos):
                self._by_last_child.append(clause)
            else:
                self._universal.append(clause)

            # 2. Extract invalidation sets for all compounds (rightmost and non-rightmost)
            fk = pick_filter_key(rc)
            for idx in range(k):
                comp = compounds[idx]
                tail = combinators[idx:]
                feats: Set[Tuple[Any, ...]] = set()
                _extract_compound_features(comp, feats)
                for feat in feats:
                    kind = feat[0]
                    if kind in ("id", "class", "attr"):
                        get_feature_iset((kind, feat[1])).add_tail(tail, fk, rc, use_self_filter=False)
                    elif kind == "pseudo":
                        if feat[1] == "first-child":
                            if self._first_child_inval is None:
                                self._first_child_inval = _InvalidationSet()
                            self._first_child_inval.add_tail(tail, fk, rc, use_self_filter=True)
                        elif feat[1] == "last-child":
                            if self._last_child_inval is None:
                                self._last_child_inval = _InvalidationSet()
                            self._last_child_inval.add_tail(tail, fk, rc, use_self_filter=True)
                    elif kind == "nth":
                        get_nth_iset(feat[1], feat[2]).add_tail(tail, fk, rc, use_self_filter=True)

            # 3. Structural sibling combinator indices ('+' chains and '~' triggers)
            for j in range(1, k):
                if combinators[j - 1] == "+":
                    # Record at the end of a '+' run (before non-'+' or rightmost compound)
                    if j == k - 1 or combinators[j] != "+":
                        run_len = 0
                        m = j - 1
                        while m >= 0 and combinators[m] == "+":
                            run_len += 1
                            m -= 1
                        tail = combinators[j:]
                        for dist in range(1, run_len + 1):
                            get_adj_pos_iset(dist).add_tail(tail, fk, rc, use_self_filter=True)
                elif combinators[j - 1] == "~":
                    left_comp = compounds[j - 1]
                    iset = gen_sib_map.get(left_comp)
                    if iset is None:
                        iset = _InvalidationSet()
                        gen_sib_map[left_comp] = iset
                        gen_sib_order.append(left_comp)
                    tail = combinators[j - 1 :]
                    iset.add_tail(tail, fk, rc, use_self_filter=True)

        # Finalize all invalidation sets and collect tracked keys for global descendant index
        all_desc_filters: List[_TargetFilter] = []
        for iset in self._feature_inval.values():
            iset.finalize()
            iset.collect_descendant_filters(all_desc_filters)
        if self._first_child_inval is not None:
            self._first_child_inval.finalize()
            self._first_child_inval.collect_descendant_filters(all_desc_filters)
        if self._last_child_inval is not None:
            self._last_child_inval.finalize()
            self._last_child_inval.collect_descendant_filters(all_desc_filters)
        for (a_val, b_val) in sorted(nth_map.keys()):
            iset = nth_map[(a_val, b_val)]
            iset.finalize()
            iset.collect_descendant_filters(all_desc_filters)
            self._nth_child_invals.append((a_val, b_val, iset))
        for dist in sorted(self._adj_position_inval.keys()):
            iset = self._adj_position_inval[dist]
            iset.finalize()
            iset.collect_descendant_filters(all_desc_filters)
        self._adj_position_inval = dict(sorted(self._adj_position_inval.items()))
        for left_comp in gen_sib_order:
            iset = gen_sib_map[left_comp]
            iset.finalize()
            iset.collect_descendant_filters(all_desc_filters)
            self._general_sib_triggers.append((left_comp, iset))

        tracked_ids: Set[str] = set()
        tracked_classes: Set[str] = set()
        tracked_attrs: Set[str] = set()
        tracked_tags: Set[str] = set()
        for filt in all_desc_filters:
            if not filt.any_node:
                tracked_ids.update(filt.ids)
                tracked_classes.update(filt.classes)
                tracked_attrs.update(filt.attrs)
                tracked_tags.update(filt.tags)
        self._tracked_ids = frozenset(tracked_ids)
        self._tracked_classes = frozenset(tracked_classes)
        self._tracked_attrs = frozenset(tracked_attrs)
        self._tracked_tags = frozenset(tracked_tags)
        for k in self._tracked_ids:
            self._nodes_by_id[k] = {}
        for k in self._tracked_classes:
            self._nodes_by_class[k] = {}
        for k in self._tracked_attrs:
            self._nodes_by_attr[k] = {}
        for k in self._tracked_tags:
            self._nodes_by_tag[k] = {}

    def _populate_initial_tracked_indices(self) -> None:
        if not (self._tracked_ids or self._tracked_classes or self._tracked_attrs or self._tracked_tags):
            return
        for node in self.nodes.values():
            self._register_node_in_tracked(node, count_ops=False)
            self._init_index_ops += 1

    def _register_node_in_tracked(self, node: DOMNode, count_ops: bool = True) -> None:
        nid = node.node_id
        if self._tracked_ids and node.html_id is not None and node.html_id in self._tracked_ids:
            self._nodes_by_id[node.html_id][nid] = node
            if count_ops:
                self._maint_ops += 1
        if self._tracked_classes and node.classes:
            for cls in node.classes:
                if cls in self._tracked_classes:
                    self._nodes_by_class[cls][nid] = node
                    if count_ops:
                        self._maint_ops += 1
        if self._tracked_attrs and node.attrs:
            for ak in node.attrs:
                if ak in self._tracked_attrs:
                    self._nodes_by_attr[ak][nid] = node
                    if count_ops:
                        self._maint_ops += 1
        if self._tracked_tags and node.tag in self._tracked_tags:
            self._nodes_by_tag[node.tag][nid] = node
            if count_ops:
                self._maint_ops += 1

    def _unregister_node_from_tracked(self, node: DOMNode) -> None:
        nid = node.node_id
        if self._tracked_ids and node.html_id is not None and node.html_id in self._tracked_ids:
            self._nodes_by_id[node.html_id].pop(nid, None)
            self._maint_ops += 1
        if self._tracked_classes and node.classes:
            for cls in node.classes:
                if cls in self._tracked_classes:
                    self._nodes_by_class[cls].pop(nid, None)
                    self._maint_ops += 1
        if self._tracked_attrs and node.attrs:
            for ak in node.attrs:
                if ak in self._tracked_attrs:
                    self._nodes_by_attr[ak].pop(nid, None)
                    self._maint_ops += 1
        if self._tracked_tags and node.tag in self._tracked_tags:
            self._nodes_by_tag[node.tag].pop(nid, None)
            self._maint_ops += 1

    def _build_subtree(
        self,
        spec: Dict[str, Any],
        parent: Optional[DOMNode],
        sibling_index: int,
        track_indices: bool = True,
    ) -> DOMNode:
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
        if track_indices:
            self._maint_ops += 1
            self._register_node_in_tracked(node, count_ops=True)
        total_size = 1
        for idx, child_spec in enumerate(spec.get("children", [])):
            child = self._build_subtree(child_spec, parent=node, sibling_index=idx, track_indices=track_indices)
            node.children.append(child)
            total_size += child.subtree_size
        node.subtree_size = total_size
        return node

    def _unregister_subtree(self, node: DOMNode) -> None:
        self.nodes.pop(node.node_id, None)
        self._maint_ops += 1
        self._unregister_node_from_tracked(node)
        for ch in node.children:
            self._unregister_subtree(ch)

    def _adjust_subtree_size(self, parent: Optional[DOMNode], delta: int) -> None:
        anc = parent
        while anc is not None:
            anc.subtree_size += delta
            self._maint_ops += 1
            anc = anc.parent

    def _mark_ancestors_dirty(self, node: DOMNode) -> None:
        curr = node
        anc = node.parent
        while anc is not None:
            was_dirty = anc.has_dirty_descendant
            anc.dirty_children[curr.node_id] = curr
            anc.has_dirty_descendant = True
            self._maint_ops += 1
            if was_dirty:
                break
            curr = anc
            anc = anc.parent

    def _mark_selectors_dirty(self, node: DOMNode) -> None:
        if node.selectors_dirty or node.subtree_dirty:
            return
        node.selectors_dirty = True
        self._mark_ancestors_dirty(node)

    def _mark_style_dirty(self, node: DOMNode) -> None:
        if node.style_dirty or node.selectors_dirty or node.subtree_dirty:
            return
        node.style_dirty = True
        self._mark_ancestors_dirty(node)

    def _mark_subtree_dirty(self, node: DOMNode) -> None:
        node.subtree_dirty = True
        node.selectors_dirty = True
        self._mark_ancestors_dirty(node)

    def _is_proper_descendant(self, node: DOMNode, ancestor: DOMNode) -> bool:
        curr = node.parent
        while curr is not None:
            self._maint_ops += 1
            if curr is ancestor:
                return True
            curr = curr.parent
        return False

    def _invalidate_direct_children(self, parent: DOMNode, filt: _TargetFilter) -> None:
        for child in parent.children:
            self._maint_ops += 1
            if not child.selectors_dirty and not child.subtree_dirty and filt.matches(child):
                self._mark_selectors_dirty(child)

    def _invalidate_descendants(self, anchor: DOMNode, filt: _TargetFilter) -> None:
        if anchor.subtree_size <= 1 or not anchor.children:
            return
        if not filt.any_node:
            cand_count = 0
            for key in filt.ids:
                cand_count += len(self._nodes_by_id[key])
            for key in filt.classes:
                cand_count += len(self._nodes_by_class[key])
            for key in filt.attrs:
                cand_count += len(self._nodes_by_attr[key])
            for key in filt.tags:
                cand_count += len(self._nodes_by_tag[key])
            if cand_count == 0:
                return
            is_root = anchor is self.root
            mult = 1 if is_root else 6
            if cand_count * mult < anchor.subtree_size - 1:
                for key in filt.ids:
                    for u in self._nodes_by_id[key].values():
                        self._maint_ops += 1
                        if u is anchor or u.selectors_dirty or u.subtree_dirty:
                            continue
                        if is_root or self._is_proper_descendant(u, anchor):
                            self._mark_selectors_dirty(u)
                for key in filt.classes:
                    for u in self._nodes_by_class[key].values():
                        self._maint_ops += 1
                        if u is anchor or u.selectors_dirty or u.subtree_dirty:
                            continue
                        if is_root or self._is_proper_descendant(u, anchor):
                            self._mark_selectors_dirty(u)
                for key in filt.attrs:
                    for u in self._nodes_by_attr[key].values():
                        self._maint_ops += 1
                        if u is anchor or u.selectors_dirty or u.subtree_dirty:
                            continue
                        if is_root or self._is_proper_descendant(u, anchor):
                            self._mark_selectors_dirty(u)
                for key in filt.tags:
                    for u in self._nodes_by_tag[key].values():
                        self._maint_ops += 1
                        if u is anchor or u.selectors_dirty or u.subtree_dirty:
                            continue
                        if is_root or self._is_proper_descendant(u, anchor):
                            self._mark_selectors_dirty(u)
                return

        # Subtree DFS under anchor (skipping already subtree_dirty branches)
        stack: List[DOMNode] = [c for c in reversed(anchor.children) if not c.subtree_dirty]
        while stack:
            u = stack.pop()
            self._maint_ops += 1
            if not u.selectors_dirty and filt.matches(u):
                self._mark_selectors_dirty(u)
            if u.children:
                for ch in reversed(u.children):
                    if not ch.subtree_dirty:
                        stack.append(ch)

    def _apply_invalidation_set(self, target: DOMNode, iset: _InvalidationSet) -> None:
        self._maint_ops += 1
        # 1. Self invalidation
        if not target.selectors_dirty and not target.subtree_dirty:
            if iset.self_any or (iset.self_tags and target.tag in iset.self_tags):
                self._mark_selectors_dirty(target)
            elif iset.self_filter is not None and not iset.self_filter.is_empty:
                if iset.self_filter.matches(target):
                    self._mark_selectors_dirty(target)

        # 2. Direct children of target
        if iset.child_filter is not None and not iset.child_filter.is_empty and target.children:
            self._invalidate_direct_children(target, iset.child_filter)

        # 3. Proper descendants of target
        if iset.descendant_filter is not None and not iset.descendant_filter.is_empty and target.children:
            self._invalidate_descendants(target, iset.descendant_filter)

        # 4. Sibling invalidations require target.parent
        parent = target.parent
        if parent is None:
            return
        siblings = parent.children
        n_sibs = len(siblings)
        base_idx = target.sibling_index

        # 4a. Exact +m adjacent siblings
        if iset.adj_sibling_filters:
            for offset, filt in iset.adj_sibling_filters.items():
                sib_idx = base_idx + offset
                if sib_idx < n_sibs:
                    sib = siblings[sib_idx]
                    self._maint_ops += 1
                    if not sib.selectors_dirty and not sib.subtree_dirty and filt.matches(sib):
                        self._mark_selectors_dirty(sib)

        # 4b. General following siblings (~)
        if iset.gen_sibling_filter is not None and not iset.gen_sibling_filter.is_empty:
            filt = iset.gen_sibling_filter
            for sib_idx in range(base_idx + 1, n_sibs):
                sib = siblings[sib_idx]
                self._maint_ops += 1
                if not sib.selectors_dirty and not sib.subtree_dirty and filt.matches(sib):
                    self._mark_selectors_dirty(sib)

        # 4c. Direct children of +p adjacent siblings
        if iset.adj_sibling_child_filters:
            for offset, filt in iset.adj_sibling_child_filters.items():
                sib_idx = base_idx + offset
                if sib_idx < n_sibs:
                    sib = siblings[sib_idx]
                    if sib.children:
                        self._invalidate_direct_children(sib, filt)

        # 4d. Proper descendants of +p adjacent siblings
        if iset.adj_sibling_desc_filters:
            for offset, filt in iset.adj_sibling_desc_filters.items():
                sib_idx = base_idx + offset
                if sib_idx < n_sibs:
                    sib = siblings[sib_idx]
                    if sib.children:
                        self._invalidate_descendants(sib, filt)

        # 4e. Direct children of all following siblings
        if iset.gen_sibling_child_filter is not None and not iset.gen_sibling_child_filter.is_empty:
            filt = iset.gen_sibling_child_filter
            for sib_idx in range(base_idx + 1, n_sibs):
                sib = siblings[sib_idx]
                if sib.children:
                    self._invalidate_direct_children(sib, filt)

        # 4f. Proper descendants of all following siblings
        if iset.gen_sibling_desc_filter is not None and not iset.gen_sibling_desc_filter.is_empty:
            filt = iset.gen_sibling_desc_filter
            for sib_idx in range(base_idx + 1, n_sibs):
                sib = siblings[sib_idx]
                if sib.children:
                    self._invalidate_descendants(sib, filt)

    def _invalidate_feature(self, target: DOMNode, kind: str, name: str) -> None:
        self._maint_ops += 1
        iset = self._feature_inval.get((kind, name))
        if iset is not None:
            self._apply_invalidation_set(target, iset)

    def _invalidate_general_sib_for_node(self, node: DOMNode) -> None:
        if not self._general_sib_triggers:
            return
        parent = node.parent
        if parent is None or node.sibling_index >= len(parent.children) - 1:
            return
        for left_comp, iset in self._general_sib_triggers:
            self._maint_ops += 1
            if _matches_compound(node, left_comp):
                self._apply_invalidation_set(node, iset)

    def _invalidate_siblings_after_insert(self, parent: DOMNode, idx: int, inserted: DOMNode) -> None:
        children = parent.children
        n = len(children)

        # 1. :first-child (only previous index 0, now at index 1, lost :first-child)
        if self._first_child_inval is not None and idx == 0 and n > 1:
            self._apply_invalidation_set(children[1], self._first_child_inval)

        # 2. :last-child (only previous last child, now at index n - 2, lost :last-child)
        if self._last_child_inval is not None and idx == n - 1 and n > 1:
            self._apply_invalidation_set(children[n - 2], self._last_child_inval)

        # 3. :nth-child(a, b) for shifted existing siblings k in [idx + 1, n - 1]
        #    Sibling at k moved from old_pos = k (1-based) to new_pos = k + 1 (1-based).
        if self._nth_child_invals and idx + 1 < n:
            for a_val, b_val, iset in self._nth_child_invals:
                if a_val == 0:
                    for k in (b_val - 1, b_val):
                        if idx + 1 <= k < n:
                            self._maint_ops += 1
                            if _matches_nth_pos(k, a_val, b_val) != _matches_nth_pos(k + 1, a_val, b_val):
                                self._apply_invalidation_set(children[k], iset)
                elif a_val == 1:
                    k = b_val - 1
                    if idx + 1 <= k < n:
                        self._maint_ops += 1
                        if _matches_nth_pos(k, a_val, b_val) != _matches_nth_pos(k + 1, a_val, b_val):
                            self._apply_invalidation_set(children[k], iset)
                elif a_val > 1:
                    start_k = max(idx + 1, b_val - 1)
                    for k in range(start_k, n):
                        self._maint_ops += 1
                        if _matches_nth_pos(k, a_val, b_val) != _matches_nth_pos(k + 1, a_val, b_val):
                            self._apply_invalidation_set(children[k], iset)
                else:
                    # a_val < 0: only positions <= b_val can match
                    end_k = min(n, b_val + 1)
                    for k in range(idx + 1, end_k):
                        self._maint_ops += 1
                        if _matches_nth_pos(k, a_val, b_val) != _matches_nth_pos(k + 1, a_val, b_val):
                            self._apply_invalidation_set(children[k], iset)

        # 4. Adjacent sibling chains ('+'): siblings at idx + d for d in adj_position_inval
        if self._adj_position_inval and idx + 1 < n:
            for dist, iset in self._adj_position_inval.items():
                sib_idx = idx + dist
                if sib_idx < n:
                    self._apply_invalidation_set(children[sib_idx], iset)

        # 5. General sibling ('~') triggered if inserted node matches left side of '~'
        self._invalidate_general_sib_for_node(inserted)

    def _invalidate_siblings_after_remove(self, parent: DOMNode, old_idx: int) -> None:
        children = parent.children
        n = len(children)
        if n == 0:
            return

        # 1. :first-child (new index 0 gained :first-child if old_idx == 0)
        if self._first_child_inval is not None and old_idx == 0:
            self._apply_invalidation_set(children[0], self._first_child_inval)

        # 2. :last-child (new last child at n - 1 gained :last-child if removed node was last)
        if self._last_child_inval is not None and old_idx == n:
            self._apply_invalidation_set(children[n - 1], self._last_child_inval)

        # 3. :nth-child(a, b) for shifted existing siblings k in [old_idx, n - 1]
        #    Sibling at k moved from old_pos = k + 2 (1-based) to new_pos = k + 1 (1-based).
        if self._nth_child_invals and old_idx < n:
            for a_val, b_val, iset in self._nth_child_invals:
                if a_val == 0:
                    for k in (b_val - 2, b_val - 1):
                        if old_idx <= k < n:
                            self._maint_ops += 1
                            if _matches_nth_pos(k + 2, a_val, b_val) != _matches_nth_pos(k + 1, a_val, b_val):
                                self._apply_invalidation_set(children[k], iset)
                elif a_val == 1:
                    k = b_val - 2
                    if old_idx <= k < n:
                        self._maint_ops += 1
                        if _matches_nth_pos(k + 2, a_val, b_val) != _matches_nth_pos(k + 1, a_val, b_val):
                            self._apply_invalidation_set(children[k], iset)
                elif a_val > 1:
                    start_k = max(old_idx, b_val - 2)
                    for k in range(start_k, n):
                        self._maint_ops += 1
                        if _matches_nth_pos(k + 2, a_val, b_val) != _matches_nth_pos(k + 1, a_val, b_val):
                            self._apply_invalidation_set(children[k], iset)
                else:
                    # a_val < 0: only positions <= b_val can match
                    end_k = min(n, b_val)
                    for k in range(old_idx, end_k):
                        self._maint_ops += 1
                        if _matches_nth_pos(k + 2, a_val, b_val) != _matches_nth_pos(k + 1, a_val, b_val):
                            self._apply_invalidation_set(children[k], iset)

        # 4. Adjacent sibling chains ('+'): siblings at old_idx + d - 1 for d in adj_position_inval
        if self._adj_position_inval and old_idx < n:
            for dist, iset in self._adj_position_inval.items():
                sib_idx = old_idx + dist - 1
                if sib_idx < n:
                    self._apply_invalidation_set(children[sib_idx], iset)

    def _sync_classes(self, node: DOMNode, classes: List[str]) -> None:
        old_set = node.class_set
        old_attr = node.attrs.get("class")
        new_set = set(classes)
        new_attr = " ".join(classes) if classes else None

        added = new_set - old_set
        removed = old_set - new_set
        attr_changed = old_attr != new_attr
        if not added and not removed and not attr_changed:
            return

        nid = node.node_id
        if self._tracked_classes:
            for cls in removed:
                if cls in self._tracked_classes:
                    self._nodes_by_class[cls].pop(nid, None)
                    self._maint_ops += 1
            for cls in added:
                if cls in self._tracked_classes:
                    self._nodes_by_class[cls][nid] = node
                    self._maint_ops += 1

        node.classes = classes
        node.class_set = new_set
        if new_attr is not None:
            node.attrs["class"] = new_attr
            if "class" in self._tracked_attrs and old_attr is None:
                self._nodes_by_attr["class"][nid] = node
                self._maint_ops += 1
        else:
            node.attrs.pop("class", None)
            if "class" in self._tracked_attrs and old_attr is not None:
                self._nodes_by_attr["class"].pop(nid, None)
                self._maint_ops += 1

        for cls in sorted(added | removed):
            self._invalidate_feature(node, "class", cls)
        if attr_changed:
            self._invalidate_feature(node, "attr", "class")

    def _sync_id(self, node: DOMNode, new_id: Optional[str]) -> None:
        norm_new = str(new_id) if (new_id is not None and str(new_id) != "") else None
        old_id = node.html_id
        if old_id == norm_new:
            return

        nid = node.node_id
        if self._tracked_ids:
            if old_id is not None and old_id in self._tracked_ids:
                self._nodes_by_id[old_id].pop(nid, None)
                self._maint_ops += 1
            if norm_new is not None and norm_new in self._tracked_ids:
                self._nodes_by_id[norm_new][nid] = node
                self._maint_ops += 1

        if norm_new is not None:
            node.html_id = norm_new
            node.attrs["id"] = norm_new
            if "id" in self._tracked_attrs and old_id is None:
                self._nodes_by_attr["id"][nid] = node
                self._maint_ops += 1
        else:
            node.html_id = None
            node.attrs.pop("id", None)
            if "id" in self._tracked_attrs and old_id is not None:
                self._nodes_by_attr["id"].pop(nid, None)
                self._maint_ops += 1

        if old_id is not None:
            self._invalidate_feature(node, "id", old_id)
        if norm_new is not None:
            self._invalidate_feature(node, "id", norm_new)
        self._invalidate_feature(node, "attr", "id")

    def _reindex_siblings(self, parent: DOMNode, start: int = 0) -> None:
        children = parent.children
        for idx in range(start, len(children)):
            children[idx].sibling_index = idx
            self._maint_ops += 1

    def _apply_single_mutation(self, mut: Dict[str, Any]) -> None:
        op = mut["op"]
        if op == "set_class":
            node = self.nodes[mut["target"]]
            self._sync_classes(node, _normalize_classes(mut.get("value")))
        elif op == "add_class":
            node = self.nodes[mut["target"]]
            cls = str(mut["value"]).strip()
            if cls and cls not in node.class_set:
                had_class_attr = "class" in node.attrs
                node.classes.append(cls)
                node.class_set.add(cls)
                node.attrs["class"] = " ".join(node.classes)
                nid = node.node_id
                if cls in self._tracked_classes:
                    self._nodes_by_class[cls][nid] = node
                    self._maint_ops += 1
                if not had_class_attr and "class" in self._tracked_attrs:
                    self._nodes_by_attr["class"][nid] = node
                    self._maint_ops += 1
                self._invalidate_feature(node, "class", cls)
                self._invalidate_feature(node, "attr", "class")
        elif op == "remove_class":
            node = self.nodes[mut["target"]]
            cls = str(mut["value"]).strip()
            if cls in node.class_set:
                node.class_set.remove(cls)
                node.classes = [c for c in node.classes if c != cls]
                nid = node.node_id
                if cls in self._tracked_classes:
                    self._nodes_by_class[cls].pop(nid, None)
                    self._maint_ops += 1
                if node.classes:
                    node.attrs["class"] = " ".join(node.classes)
                else:
                    node.attrs.pop("class", None)
                    if "class" in self._tracked_attrs:
                        self._nodes_by_attr["class"].pop(nid, None)
                        self._maint_ops += 1
                self._invalidate_feature(node, "class", cls)
                self._invalidate_feature(node, "attr", "class")
        elif op == "set_attr":
            node = self.nodes[mut["target"]]
            name = str(mut["name"]).strip().lower()
            val = str(mut["value"])
            if name == "id":
                self._sync_id(node, val)
            elif name == "class":
                self._sync_classes(node, _normalize_classes(val))
            else:
                had = name in node.attrs
                if not had or node.attrs[name] != val:
                    node.attrs[name] = val
                    if not had and name in self._tracked_attrs:
                        self._nodes_by_attr[name][node.node_id] = node
                        self._maint_ops += 1
                    self._invalidate_feature(node, "attr", name)
        elif op == "remove_attr":
            node = self.nodes[mut["target"]]
            name = str(mut["name"]).strip().lower()
            if name == "id":
                self._sync_id(node, None)
            elif name == "class":
                self._sync_classes(node, [])
            else:
                if name in node.attrs:
                    node.attrs.pop(name, None)
                    if name in self._tracked_attrs:
                        self._nodes_by_attr[name].pop(node.node_id, None)
                        self._maint_ops += 1
                    self._invalidate_feature(node, "attr", name)
        elif op == "set_id":
            node = self.nodes[mut["target"]]
            self._sync_id(node, mut.get("value"))
        elif op == "set_inline_style":
            node = self.nodes[mut["target"]]
            prop = _normalize_prop_name(str(mut["property"]))
            raw_val = mut.get("value")
            changed = False
            if raw_val is None or str(raw_val).strip() == "":
                if prop in node.inline_normal:
                    del node.inline_normal[prop]
                    changed = True
                if prop in node.inline_important:
                    del node.inline_important[prop]
                    changed = True
            else:
                val, is_imp = _parse_decl_value(str(raw_val))
                if is_imp:
                    if node.inline_important.get(prop) != val or prop in node.inline_normal:
                        node.inline_important[prop] = val
                        node.inline_normal.pop(prop, None)
                        changed = True
                else:
                    if node.inline_normal.get(prop) != val or prop in node.inline_important:
                        node.inline_normal[prop] = val
                        node.inline_important.pop(prop, None)
                        changed = True
            if changed:
                # Fast-path: inline style does not affect any selector matching
                self._mark_style_dirty(node)
        elif op == "insert_child":
            parent = self.nodes[mut["parent"]]
            raw_idx = mut.get("index")
            idx = len(parent.children) if raw_idx is None else max(0, min(int(raw_idx), len(parent.children)))
            new_node = self._build_subtree(mut["node"], parent=parent, sibling_index=idx, track_indices=True)
            parent.children.insert(idx, new_node)
            self._adjust_subtree_size(parent, new_node.subtree_size)
            self._reindex_siblings(parent, idx + 1)
            self._mark_subtree_dirty(new_node)
            self._invalidate_siblings_after_insert(parent, idx, new_node)
        elif op == "remove_node":
            node = self.nodes[mut["target"]]
            if node.parent is None:
                raise ValueError("Cannot remove root node")
            parent = node.parent
            old_idx = node.sibling_index
            # Check '~' triggers before detaching so node's old position/pseudos are intact
            self._invalidate_general_sib_for_node(node)
            parent.children.pop(old_idx)
            parent.dirty_children.pop(node.node_id, None)
            self._adjust_subtree_size(parent, -node.subtree_size)
            self._reindex_siblings(parent, old_idx)
            node.parent = None
            self._unregister_subtree(node)
            self._invalidate_siblings_after_remove(parent, old_idx)
        elif op == "move_node":
            node = self.nodes[mut["target"]]
            if node.parent is None:
                raise ValueError("Cannot move root node")
            old_parent = node.parent
            old_idx = node.sibling_index
            new_parent = self.nodes[mut["new_parent"]]
            raw_idx = mut.get("index")
            if old_parent is new_parent:
                after_len = len(old_parent.children) - 1
                target_idx = after_len if raw_idx is None else max(0, min(int(raw_idx), after_len))
                if target_idx == old_idx:
                    return

            # Detach phase (same invalidation semantics as remove_node)
            self._invalidate_general_sib_for_node(node)
            old_parent.children.pop(old_idx)
            old_parent.dirty_children.pop(node.node_id, None)
            if old_parent is not new_parent:
                self._adjust_subtree_size(old_parent, -node.subtree_size)
            self._reindex_siblings(old_parent, old_idx)
            self._invalidate_siblings_after_remove(old_parent, old_idx)

            # Attach phase (same invalidation semantics as insert_child)
            new_idx = len(new_parent.children) if raw_idx is None else max(0, min(int(raw_idx), len(new_parent.children)))
            node.parent = new_parent
            node.sibling_index = new_idx
            new_parent.children.insert(new_idx, node)
            if old_parent is not new_parent:
                self._adjust_subtree_size(new_parent, node.subtree_size)
            self._reindex_siblings(new_parent, new_idx + 1)
            self._mark_subtree_dirty(node)
            self._invalidate_siblings_after_insert(new_parent, new_idx, node)
        else:
            raise ValueError(f"Unsupported mutation op: {op!r}")

    def _compute_node_anc_bits(self, node: DOMNode) -> int:
        bits = 0
        if self._anc_tag_bit:
            b = self._anc_tag_bit.get(node.tag)
            if b:
                bits |= b
        if self._anc_id_bit and node.html_id is not None:
            b = self._anc_id_bit.get(node.html_id)
            if b:
                bits |= b
        if self._anc_class_bit and node.classes:
            anc_cls = self._anc_class_bit
            for cls in node.classes:
                b = anc_cls.get(cls)
                if b:
                    bits |= b
        if self._anc_attr_bit and node.attrs:
            anc_attr = self._anc_attr_bit
            for ak in node.attrs:
                b = anc_attr.get(ak)
                if b:
                    bits |= b
        return bits

    def _match_complex(
        self,
        node: DOMNode,
        sel: ComplexSelector,
        counters: List[int],
        ancestor_bits: int = -1,
        ancestor_mask: int = 0,
    ) -> bool:
        compounds = sel.compounds
        k = len(compounds)
        counters[0] += 1
        if not _matches_compound(node, compounds[k - 1]):
            return False
        if k == 1:
            return True
        if ancestor_mask and ancestor_bits != -1 and (ancestor_bits & ancestor_mask) != ancestor_mask:
            return False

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

        comb = combinators[k - 2]
        if comb == ">":
            return node.parent is not None and match_at(node.parent, k - 2)
        if comb == " ":
            anc = node.parent
            while anc is not None:
                if match_at(anc, k - 2):
                    return True
                anc = anc.parent
            return False
        if comb == "+":
            prev = node.prev_sibling()
            return prev is not None and match_at(prev, k - 2)
        if comb == "~":
            sib = node.prev_sibling()
            while sib is not None:
                if match_at(sib, k - 2):
                    return True
                sib = sib.prev_sibling()
            return False
        return False

    def _match_author_declarations(self, node: DOMNode, counters: List[int], ancestor_bits: int = -1) -> None:
        matched: List[StyleClause] = []

        if node.html_id is not None and self._by_id:
            bucket = self._by_id.get(node.html_id)
            if bucket:
                for clause in bucket:
                    counters[1] += 1
                    if self._match_complex(node, clause.selector, counters, ancestor_bits, clause.ancestor_mask):
                        matched.append(clause)

        if node.classes and self._by_class:
            by_class = self._by_class
            for cls in node.classes:
                bucket = by_class.get(cls)
                if bucket:
                    for clause in bucket:
                        counters[1] += 1
                        if self._match_complex(node, clause.selector, counters, ancestor_bits, clause.ancestor_mask):
                            matched.append(clause)

        if node.attrs:
            if self._by_attr_eq:
                by_attr_eq = self._by_attr_eq
                for ak, av in node.attrs.items():
                    bucket = by_attr_eq.get((ak, av))
                    if bucket:
                        for clause in bucket:
                            counters[1] += 1
                            if self._match_complex(node, clause.selector, counters, ancestor_bits, clause.ancestor_mask):
                                matched.append(clause)
            if self._by_attr:
                by_attr = self._by_attr
                for ak in node.attrs:
                    bucket = by_attr.get(ak)
                    if bucket:
                        for clause in bucket:
                            counters[1] += 1
                            if self._match_complex(node, clause.selector, counters, ancestor_bits, clause.ancestor_mask):
                                matched.append(clause)

        if self._by_tag:
            bucket = self._by_tag.get(node.tag)
            if bucket:
                for clause in bucket:
                    counters[1] += 1
                    if self._match_complex(node, clause.selector, counters, ancestor_bits, clause.ancestor_mask):
                        matched.append(clause)

        if self._by_first_child and (node.parent is None or node.sibling_index == 0):
            for clause in self._by_first_child:
                counters[1] += 1
                if self._match_complex(node, clause.selector, counters, ancestor_bits, clause.ancestor_mask):
                    matched.append(clause)

        if self._by_last_child and (node.parent is None or node.sibling_index == len(node.parent.children) - 1):
            for clause in self._by_last_child:
                counters[1] += 1
                if self._match_complex(node, clause.selector, counters, ancestor_bits, clause.ancestor_mask):
                    matched.append(clause)

        if self._universal:
            for clause in self._universal:
                counters[1] += 1
                if self._match_complex(node, clause.selector, counters, ancestor_bits, clause.ancestor_mask):
                    matched.append(clause)

        if len(matched) > 1:
            matched.sort(key=lambda c: c.cascade_rank)

        normal_map: Dict[str, str] = {}
        important_map: Dict[str, str] = {}
        for clause in matched:
            for prop, val in clause.normal_decls:
                normal_map[prop] = val
            for prop, val in clause.important_decls:
                important_map[prop] = val

        node.cached_author_normal = normal_map
        node.cached_author_important = important_map

    def _compute_node_style_from_cache(
        self,
        node: DOMNode,
        parent: Optional[DOMNode],
    ) -> Dict[str, str]:
        specified: Dict[str, str] = dict(node.cached_author_normal)
        if node.inline_normal:
            specified.update(node.inline_normal)
        if node.cached_author_important:
            specified.update(node.cached_author_important)
        if node.inline_important:
            specified.update(node.inline_important)

        spec_inh: Dict[str, str] = {}
        for prop, val in specified.items():
            if prop in INHERITED_PROPERTIES or prop.startswith("--"):
                spec_inh[prop] = val
        node.cached_specified_inherited = spec_inh

        parent_style = None if parent is None else parent.computed_style
        style: Dict[str, str] = {}
        if parent_style is None:
            style.update(INHERITED_DEFAULTS)
        else:
            for k in INHERITED_PROPERTIES:
                style[k] = parent_style[k]
            for k in parent.cached_custom_vars:
                style[k] = parent_style[k]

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

        sorted_style = dict(sorted(style.items()))
        node.cached_custom_vars = tuple(k for k in sorted_style if k.startswith("--"))
        return sorted_style

    def _compute_node_style(self, node: DOMNode, parent_style: Optional[Dict[str, str]], counters: List[int]) -> Dict[str, str]:
        self._match_author_declarations(node, counters, -1)
        return self._compute_node_style_from_cache(node, node.parent)

    def _recalculate_dirty(self) -> Tuple[int, int, int, int]:
        counters = [0, 0]  # [selector_checks, rules_evaluated]
        restyled = 0
        invalidated = 0
        has_anc_bits = self._has_anc_bits

        def dfs(
            node: DOMNode,
            parent: Optional[DOMNode],
            inherited_changes: Optional[Set[str]],
            force_dirty: bool,
            ancestor_bits: int,
        ) -> None:
            nonlocal restyled, invalidated

            node_force = force_dirty or node.subtree_dirty
            is_invalid = node_force or node.selectors_dirty or node.style_dirty

            child_inherited_changes: Optional[Set[str]] = None

            if is_invalid:
                invalidated += 1
                old_style = node.computed_style
                old_vars = node.cached_custom_vars
                if node_force or node.selectors_dirty:
                    self._match_author_declarations(node, counters, ancestor_bits)
                new_style = self._compute_node_style_from_cache(node, parent)
                node.computed_style = new_style
                restyled += 1

                # Compute inherited delta for non-force children
                if not node_force and node.children and old_style:
                    new_vars = node.cached_custom_vars
                    delta: Optional[Set[str]] = None
                    for k in INHERITED_PROPERTIES:
                        if old_style.get(k) != new_style.get(k):
                            if delta is None:
                                delta = set()
                            delta.add(k)
                    if old_vars or new_vars:
                        for k in old_vars:
                            if old_style.get(k) != new_style.get(k):
                                if delta is None:
                                    delta = set()
                                delta.add(k)
                        for k in new_vars:
                            if old_style.get(k) != new_style.get(k):
                                if delta is None:
                                    delta = set()
                                delta.add(k)
                    child_inherited_changes = delta

                node.selectors_dirty = False
                node.style_dirty = False
                node.subtree_dirty = False
            elif inherited_changes:
                # Inherited-value early-stop: check if any changed inherited prop is not overridden
                parent_style = parent.computed_style if parent is not None else INHERITED_DEFAULTS
                spec_inh = node.cached_specified_inherited
                cur_style = node.computed_style
                effective: Optional[List[Tuple[str, Optional[str]]]] = None
                for prop in inherited_changes:
                    spec_val = spec_inh.get(prop)
                    if spec_val is not None and spec_val != "inherit":
                        continue
                    new_val = parent_style.get(prop)
                    if cur_style.get(prop) != new_val:
                        if effective is None:
                            effective = []
                        effective.append((prop, new_val))

                if effective is not None:
                    new_style = dict(cur_style)
                    keys_added = False
                    var_keys_changed = False
                    delta_set: Set[str] = set()
                    for prop, new_val in effective:
                        delta_set.add(prop)
                        if new_val is None:
                            if prop in new_style:
                                del new_style[prop]
                                if prop.startswith("--"):
                                    var_keys_changed = True
                        else:
                            if prop not in new_style:
                                keys_added = True
                                if prop.startswith("--"):
                                    var_keys_changed = True
                            new_style[prop] = new_val
                    if keys_added:
                        new_style = dict(sorted(new_style.items()))
                    if var_keys_changed:
                        node.cached_custom_vars = tuple(k for k in new_style if k.startswith("--"))
                    node.computed_style = new_style
                    restyled += 1
                    child_inherited_changes = delta_set

            has_dirty_desc = node.has_dirty_descendant
            node.has_dirty_descendant = False

            if node_force:
                node.dirty_children.clear()
                if node.children:
                    child_anc = (ancestor_bits | self._compute_node_anc_bits(node)) if has_anc_bits else 0
                    for child in node.children:
                        dfs(child, node, None, True, child_anc)
            elif child_inherited_changes:
                node.dirty_children.clear()
                if node.children:
                    child_anc = (ancestor_bits | self._compute_node_anc_bits(node)) if has_anc_bits else 0
                    for child in node.children:
                        dfs(child, node, child_inherited_changes, False, child_anc)
            elif has_dirty_desc:
                if node.dirty_children:
                    dirty_list = list(node.dirty_children.values())
                    node.dirty_children.clear()
                    child_anc = (ancestor_bits | self._compute_node_anc_bits(node)) if has_anc_bits else 0
                    for child in dirty_list:
                        if child.parent is node:
                            self._maint_ops += 1
                            dfs(child, node, None, False, child_anc)

        if self.root.subtree_dirty or self.root.selectors_dirty or self.root.style_dirty or self.root.has_dirty_descendant:
            dfs(self.root, None, None, False, 0)

        return counters[0], restyled, counters[1], invalidated

    def compute_initial(self) -> Dict[str, Any]:
        self._initialized = True
        t0 = time.perf_counter()
        self._maint_ops = self._init_index_ops
        self._init_index_ops = 0
        self.root.subtree_dirty = True
        sel_checks, restyled, rules_eval, invalidated = self._recalculate_dirty()
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 4)
        return {
            "computed_styles": {nid: n.computed_style for nid, n in self.nodes.items()},
            "metrics": {
                "selector_checks": sel_checks,
                "nodes_restyled": restyled,
                "rules_evaluated": rules_eval,
                "invalidated_nodes": invalidated,
                "index_maintenance_ops": self._maint_ops,
                "elapsed_ms": elapsed_ms,
            },
        }

    def apply_mutations(self, mutations: List[Dict[str, Any]]) -> Dict[str, Any]:
        if not self._initialized:
            self.compute_initial()
        t0 = time.perf_counter()
        self._maint_ops = 0
        for mut in mutations:
            self._apply_single_mutation(mut)
        sel_checks, restyled, rules_eval, invalidated = self._recalculate_dirty()
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 4)
        return {
            "computed_styles": {nid: n.computed_style for nid, n in self.nodes.items()},
            "metrics": {
                "selector_checks": sel_checks,
                "nodes_restyled": restyled,
                "rules_evaluated": rules_eval,
                "invalidated_nodes": invalidated,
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
