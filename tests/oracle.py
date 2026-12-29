"""Independent clean-room full-tree CSS reference oracle & verifier for Order #22938 (Bid #83107).

Completely independent of starter/engine.py and solution/engine.py. Recomputes the full DOM
tree from scratch after every mutation batch, performs field-by-field diffs, extracts the
minimal failing mutation prefix and first differing node on any failure, enforces anti-cheat
metric integrity, and verifies incremental work-reduction budgets (< 20% of full recompute).
"""
from __future__ import annotations

import copy
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

ORACLE_INHERITED_DEFAULTS: Dict[str, str] = {
    "color": "black",
    "font-size": "16px",
    "direction": "ltr",
    "visibility": "visible",
}
ORACLE_INHERITED_PROPS = frozenset(ORACLE_INHERITED_DEFAULTS.keys())
_ORACLE_CACHE: Dict[str, Dict[str, Any]] = {}


def _norm_prop(raw: str) -> str:
    p = raw.strip()
    return p if p.startswith("--") else p.lower()


def _split_imp(raw: Any) -> Tuple[str, bool]:
    s = str(raw).strip()
    if len(s) >= 10 and s[-10:].lower() == "!important":
        return s[:-10].strip(), True
    return s, False


def _norm_classes(raw: Any) -> List[str]:
    if raw is None:
        return []
    seq = raw.split() if isinstance(raw, str) else [str(x).strip() for x in raw]
    out: List[str] = []
    seen: Set[str] = set()
    for tok in seq:
        if tok and tok not in seen:
            seen.add(tok)
            out.append(tok)
    return out


def _oracle_split_top(text: str, sep: str) -> List[str]:
    out: List[str] = []
    cur: List[str] = []
    b = p = 0
    q: Optional[str] = None
    for ch in text:
        if q is not None:
            cur.append(ch)
            if ch == q:
                q = None
            continue
        if ch in ("'", '"'):
            q = ch
            cur.append(ch)
        elif ch == "[":
            b += 1
            cur.append(ch)
        elif ch == "]":
            b -= 1
            cur.append(ch)
        elif ch == "(":
            p += 1
            cur.append(ch)
        elif ch == ")":
            p -= 1
            cur.append(ch)
        elif ch == sep and b == 0 and p == 0:
            part = "".join(cur).strip()
            if part:
                out.append(part)
            cur = []
        else:
            cur.append(ch)
    tail = "".join(cur).strip()
    if tail:
        out.append(tail)
    return out


def _oracle_parse_nth(raw: str) -> Tuple[int, int]:
    c = "".join(raw.strip().lower().split())
    if c == "odd":
        return (2, 1)
    if c == "even":
        return (2, 0)
    if "n" not in c:
        return (0, int(c))
    left, right = c.split("n", 1)
    a = 1 if left in ("", "+") else (-1 if left == "-" else int(left))
    b = 0 if right == "" else int(right)
    return (a, b)


def _oracle_parse_compound(raw: str) -> Dict[str, Any]:
    s = raw.strip()
    i = 0
    n = len(s)
    tag: Optional[str] = None
    ids: List[str] = []
    classes: List[str] = []
    attrs: List[Tuple[str, Optional[str], Optional[str]]] = []
    pseudos: List[Tuple[str, int, int]] = []
    negs: List[Dict[str, Any]] = []
    sa = sb = sc = 0

    def read_tok(pos: int) -> Tuple[str, int]:
        st = pos
        while pos < n and s[pos] not in "#.[:* \t\r\n>+~()":
            pos += 1
        return s[st:pos], pos

    while i < n:
        ch = s[i]
        if ch == "*":
            i += 1
        elif ch == "#":
            tok, i = read_tok(i + 1)
            ids.append(tok)
            sa += 1
        elif ch == ".":
            tok, i = read_tok(i + 1)
            classes.append(tok)
            sb += 1
        elif ch == "[":
            j = i + 1
            q: Optional[str] = None
            while j < n:
                if q:
                    if s[j] == q:
                        q = None
                elif s[j] in ("'", '"'):
                    q = s[j]
                elif s[j] == "]":
                    break
                j += 1
            body = s[i + 1 : j].strip()
            matched_op: Optional[str] = None
            for op in ("~=", "^=", "="):
                k = body.find(op)
                if k != -1:
                    aname = body[:k].strip().lower()
                    aval = body[k + len(op) :].strip()
                    if len(aval) >= 2 and aval[0] == aval[-1] and aval[0] in ("'", '"'):
                        aval = aval[1:-1]
                    attrs.append((aname, op, aval))
                    matched_op = op
                    break
            if matched_op is None:
                attrs.append((body.lower(), None, None))
            sb += 1
            i = j + 1
        elif ch == ":":
            name, i = read_tok(i + 1)
            ln = name.lower()
            if ln in ("first-child", "last-child"):
                pseudos.append((ln, 0, 0))
                sb += 1
            else:
                depth = 1
                j = i + 1
                q = None
                while j < n and depth > 0:
                    if q:
                        if s[j] == q:
                            q = None
                    elif s[j] in ("'", '"'):
                        q = s[j]
                    elif s[j] == "(":
                        depth += 1
                    elif s[j] == ")":
                        depth -= 1
                    j += 1
                arg = s[i + 1 : j - 1].strip()
                i = j
                if ln == "nth-child":
                    a, b = _oracle_parse_nth(arg)
                    pseudos.append(("nth-child", a, b))
                    sb += 1
                elif ln == "not":
                    sub = _oracle_parse_compound(arg)
                    negs.append(sub)
                    sa += sub["spec"][0]
                    sb += sub["spec"][1]
                    sc += sub["spec"][2]
        else:
            tok, i = read_tok(i)
            tag = tok.lower()
            sc += 1

    return {
        "tag": tag,
        "ids": tuple(ids),
        "classes": tuple(classes),
        "attrs": tuple(attrs),
        "pseudos": tuple(pseudos),
        "negs": tuple(negs),
        "spec": (sa, sb, sc),
    }


def _oracle_parse_complex(raw: str) -> Dict[str, Any]:
    s = raw.strip()
    n = len(s)
    i = 0
    b = p = 0
    q: Optional[str] = None
    buf: List[str] = []
    comps: List[Dict[str, Any]] = []
    combs: List[str] = []
    while i < n:
        ch = s[i]
        if q is not None:
            buf.append(ch)
            if ch == q:
                q = None
            i += 1
            continue
        if ch in ("'", '"'):
            q = ch
            buf.append(ch)
            i += 1
            continue
        if ch == "[":
            b += 1
            buf.append(ch)
            i += 1
            continue
        if ch == "]":
            b -= 1
            buf.append(ch)
            i += 1
            continue
        if ch == "(":
            p += 1
            buf.append(ch)
            i += 1
            continue
        if ch == ")":
            p -= 1
            buf.append(ch)
            i += 1
            continue
        if b == 0 and p == 0 and (ch.isspace() or ch in ">+~"):
            tok = "".join(buf).strip()
            if tok:
                comps.append(_oracle_parse_compound(tok))
                buf = []
            comb = " "
            while i < n and (s[i].isspace() or s[i] in ">+~"):
                if s[i] in ">+~":
                    comb = s[i]
                i += 1
            if comps and i < n:
                combs.append(comb)
            continue
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        comps.append(_oracle_parse_compound(tail))
    spec = (
        sum(c["spec"][0] for c in comps),
        sum(c["spec"][1] for c in comps),
        sum(c["spec"][2] for c in comps),
    )
    return {"comps": tuple(comps), "combs": tuple(combs), "spec": spec}


class _OracleNode:
    __slots__ = ("node_id", "tag", "html_id", "classes", "class_set", "attrs", "inl_n", "inl_i", "parent", "children", "idx")

    def __init__(self, spec: Dict[str, Any], parent: Optional[_OracleNode], idx: int) -> None:
        self.node_id = str(spec["node_id"])
        self.tag = str(spec.get("tag", "div")).strip().lower()
        self.attrs: Dict[str, str] = {str(k).strip().lower(): str(v) for k, v in spec.get("attrs", {}).items() if v is not None}
        hid = spec.get("id")
        if hid is not None and str(hid) != "":
            self.html_id: Optional[str] = str(hid)
            self.attrs["id"] = self.html_id
        elif self.attrs.get("id"):
            self.html_id = self.attrs["id"]
        else:
            self.html_id = None
            self.attrs.pop("id", None)
        raw_cls = spec.get("classes")
        self.classes = _norm_classes(self.attrs["class"]) if (raw_cls is None and "class" in self.attrs) else _norm_classes(raw_cls)
        self.class_set = set(self.classes)
        if self.classes:
            self.attrs["class"] = " ".join(self.classes)
        else:
            self.attrs.pop("class", None)
        self.inl_n: Dict[str, str] = {}
        self.inl_i: Dict[str, str] = {}
        for k, v in spec.get("inline_style", {}).items():
            if v is None:
                continue
            prop = _norm_prop(str(k))
            val, imp = _split_imp(v)
            (self.inl_i if imp else self.inl_n)[prop] = val
        self.parent = parent
        self.children: List[_OracleNode] = []
        self.idx = idx


class FullTreeOracle:
    """Ground-truth full-tree CSS evaluator."""

    def __init__(self, dom: Dict[str, Any], rules: List[Dict[str, Any]]) -> None:
        self.clauses: List[Dict[str, Any]] = []
        c_idx = 0
        for r_idx, rule in enumerate(rules):
            norm_d: List[Tuple[str, str]] = []
            imp_d: List[Tuple[str, str]] = []
            for rk, rv in rule.get("declarations", {}).items():
                if rv is None:
                    continue
                prop = _norm_prop(str(rk))
                val, imp = _split_imp(rv)
                (imp_d if imp else norm_d).append((prop, val))
            for part in _oracle_split_top(rule["selector"], ","):
                sel = _oracle_parse_complex(part)
                self.clauses.append(
                    {
                        "r": r_idx,
                        "c": c_idx,
                        "sel": sel,
                        "norm": tuple(norm_d),
                        "imp": tuple(imp_d),
                    }
                )
                c_idx += 1

        self.nodes: Dict[str, _OracleNode] = {}
        self.root = self._mount(dom, None, 0)

    def _mount(self, spec: Dict[str, Any], parent: Optional[_OracleNode], idx: int) -> _OracleNode:
        node = _OracleNode(spec, parent, idx)
        self.nodes[node.node_id] = node
        for ci, ch in enumerate(spec.get("children", [])):
            node.children.append(self._mount(ch, node, ci))
        return node

    def _unmount(self, node: _OracleNode) -> None:
        self.nodes.pop(node.node_id, None)
        for ch in node.children:
            self._unmount(ch)

    def _reindex(self, parent: _OracleNode, start: int = 0) -> None:
        for i in range(start, len(parent.children)):
            parent.children[i].idx = i

    def apply_mutation(self, mut: Dict[str, Any]) -> None:
        op = mut["op"]
        if op == "set_class":
            nd = self.nodes[mut["target"]]
            nd.classes = _norm_classes(mut.get("value"))
            nd.class_set = set(nd.classes)
            if nd.classes:
                nd.attrs["class"] = " ".join(nd.classes)
            else:
                nd.attrs.pop("class", None)
        elif op == "add_class":
            nd = self.nodes[mut["target"]]
            cls = str(mut["value"]).strip()
            if cls and cls not in nd.class_set:
                nd.classes.append(cls)
                nd.class_set.add(cls)
                nd.attrs["class"] = " ".join(nd.classes)
        elif op == "remove_class":
            nd = self.nodes[mut["target"]]
            cls = str(mut["value"]).strip()
            if cls in nd.class_set:
                nd.class_set.remove(cls)
                nd.classes = [c for c in nd.classes if c != cls]
                if nd.classes:
                    nd.attrs["class"] = " ".join(nd.classes)
                else:
                    nd.attrs.pop("class", None)
        elif op == "set_attr":
            nd = self.nodes[mut["target"]]
            name = str(mut["name"]).strip().lower()
            val = str(mut["value"])
            if name == "id":
                nd.html_id = val if val != "" else None
                if nd.html_id is not None:
                    nd.attrs["id"] = nd.html_id
                else:
                    nd.attrs.pop("id", None)
            elif name == "class":
                nd.classes = _norm_classes(val)
                nd.class_set = set(nd.classes)
                if nd.classes:
                    nd.attrs["class"] = " ".join(nd.classes)
                else:
                    nd.attrs.pop("class", None)
            else:
                nd.attrs[name] = val
        elif op == "remove_attr":
            nd = self.nodes[mut["target"]]
            name = str(mut["name"]).strip().lower()
            if name == "id":
                nd.html_id = None
                nd.attrs.pop("id", None)
            elif name == "class":
                nd.classes = []
                nd.class_set = set()
                nd.attrs.pop("class", None)
            else:
                nd.attrs.pop(name, None)
        elif op == "set_id":
            nd = self.nodes[mut["target"]]
            val = mut.get("value")
            nd.html_id = str(val) if (val is not None and str(val) != "") else None
            if nd.html_id is not None:
                nd.attrs["id"] = nd.html_id
            else:
                nd.attrs.pop("id", None)
        elif op == "set_inline_style":
            nd = self.nodes[mut["target"]]
            prop = _norm_prop(str(mut["property"]))
            rv = mut.get("value")
            if rv is None or str(rv).strip() == "":
                nd.inl_n.pop(prop, None)
                nd.inl_i.pop(prop, None)
            else:
                val, imp = _split_imp(rv)
                if imp:
                    nd.inl_i[prop] = val
                    nd.inl_n.pop(prop, None)
                else:
                    nd.inl_n[prop] = val
                    nd.inl_i.pop(prop, None)
        elif op == "insert_child":
            par = self.nodes[mut["parent"]]
            ri = mut.get("index")
            idx = len(par.children) if ri is None else max(0, min(int(ri), len(par.children)))
            new_nd = self._mount(mut["node"], par, idx)
            par.children.insert(idx, new_nd)
            self._reindex(par, idx)
        elif op == "remove_node":
            nd = self.nodes[mut["target"]]
            par = nd.parent
            assert par is not None
            old_i = nd.idx
            par.children.pop(old_i)
            self._reindex(par, old_i)
            nd.parent = None
            self._unmount(nd)
        elif op == "move_node":
            nd = self.nodes[mut["target"]]
            old_p = nd.parent
            assert old_p is not None
            old_i = nd.idx
            old_p.children.pop(old_i)
            self._reindex(old_p, old_i)
            new_p = self.nodes[mut["new_parent"]]
            ri = mut.get("index")
            ni = len(new_p.children) if ri is None else max(0, min(int(ri), len(new_p.children)))
            nd.parent = new_p
            new_p.children.insert(ni, nd)
            self._reindex(new_p, ni)

    def _match_comp(self, nd: _OracleNode, comp: Dict[str, Any]) -> bool:
        if comp["tag"] is not None and nd.tag != comp["tag"]:
            return False
        for req_id in comp["ids"]:
            if nd.html_id != req_id:
                return False
        for cls in comp["classes"]:
            if cls not in nd.class_set:
                return False
        for aname, op, aval in comp["attrs"]:
            if aname not in nd.attrs:
                return False
            if op is not None:
                actual = nd.attrs[aname]
                val = aval or ""
                if op == "=" and actual != val:
                    return False
                if op == "~=" and (not val or any(ch.isspace() for ch in val) or val not in actual.split()):
                    return False
                if op == "^=" and (not val or not actual.startswith(val)):
                    return False
        for pkind, pa, pb in comp["pseudos"]:
            idx1 = 1 if nd.parent is None else (nd.idx + 1)
            cnt = 1 if nd.parent is None else len(nd.parent.children)
            if pkind == "first-child" and idx1 != 1:
                return False
            if pkind == "last-child" and idx1 != cnt:
                return False
            if pkind == "nth-child":
                if pa == 0:
                    if idx1 != pb:
                        return False
                else:
                    d = idx1 - pb
                    if (pa > 0 and (d < 0 or d % pa != 0)) or (pa < 0 and (d > 0 or d % pa != 0)):
                        return False
        for neg in comp["negs"]:
            if self._match_comp(nd, neg):
                return False
        return True

    def _match_complex(self, nd: _OracleNode, sel: Dict[str, Any], checks: List[int]) -> bool:
        comps = sel["comps"]
        combs = sel["combs"]

        def rec(curr: _OracleNode, idx: int) -> bool:
            checks[0] += 1
            if not self._match_comp(curr, comps[idx]):
                return False
            if idx == 0:
                return True
            comb = combs[idx - 1]
            if comb == ">":
                return curr.parent is not None and rec(curr.parent, idx - 1)
            if comb == " ":
                p = curr.parent
                while p is not None:
                    if rec(p, idx - 1):
                        return True
                    p = p.parent
                return False
            if comb == "+":
                if curr.parent is None or curr.idx <= 0:
                    return False
                return rec(curr.parent.children[curr.idx - 1], idx - 1)
            if comb == "~":
                if curr.parent is None:
                    return False
                for si in range(curr.idx - 1, -1, -1):
                    if rec(curr.parent.children[si], idx - 1):
                        return True
                return False
            return False

        return rec(nd, len(comps) - 1)

    def compute_full_tree(self) -> Tuple[Dict[str, Dict[str, str]], Dict[str, int], List[str]]:
        styles: Dict[str, Dict[str, str]] = {}
        preorder: List[str] = []
        checks = [0]
        rules_eval = 0

        def dfs(nd: _OracleNode, pstyle: Optional[Dict[str, str]]) -> None:
            nonlocal rules_eval
            preorder.append(nd.node_id)
            matched = []
            for cl in self.clauses:
                rules_eval += 1
                if self._match_complex(nd, cl["sel"], checks):
                    matched.append(cl)
            matched.sort(key=lambda c: (c["sel"]["spec"], c["r"], c["c"]))
            spec_n: Dict[str, str] = {}
            spec_i: Dict[str, str] = {}
            for cl in matched:
                for k, v in cl["norm"]:
                    spec_n[k] = v
                for k, v in cl["imp"]:
                    spec_i[k] = v
            spec_n.update(nd.inl_n)
            spec_i.update(nd.inl_i)
            spec = dict(spec_n)
            spec.update(spec_i)

            st: Dict[str, str] = {}
            if pstyle is None:
                st.update(ORACLE_INHERITED_DEFAULTS)
            else:
                for k in ORACLE_INHERITED_PROPS:
                    st[k] = pstyle[k]
                for k, v in pstyle.items():
                    if k.startswith("--"):
                        st[k] = v
            for prop, val in spec.items():
                if val == "inherit" and (prop in ORACLE_INHERITED_PROPS or prop.startswith("--")):
                    if pstyle is not None and prop in pstyle:
                        st[prop] = pstyle[prop]
                    elif prop in ORACLE_INHERITED_DEFAULTS:
                        st[prop] = ORACLE_INHERITED_DEFAULTS[prop]
                    else:
                        st.pop(prop, None)
                else:
                    st[prop] = val
            st = dict(sorted(st.items()))
            styles[nd.node_id] = st
            for ch in nd.children:
                dfs(ch, st)

        dfs(self.root, None)
        return styles, {
            "selector_checks": checks[0],
            "rules_evaluated": rules_eval,
            "nodes_restyled": len(preorder),
        }, preorder


def get_oracle_reference(case: Dict[str, Any]) -> Dict[str, Any]:
    cid = case["id"]
    if cid in _ORACLE_CACHE:
        return _ORACLE_CACHE[cid]

    wl = case["workload"]
    oracle = FullTreeOracle(wl["dom"], wl.get("rules", []))
    init_styles, init_metrics, init_order = oracle.compute_full_tree()
    batch_refs: List[Dict[str, Any]] = []
    prev_styles = init_styles
    for batch in wl.get("batches", []):
        for mut in batch:
            oracle.apply_mutation(mut)
        b_styles, b_metrics, b_order = oracle.compute_full_tree()
        changed_nodes = [nid for nid in b_order if (nid not in prev_styles or prev_styles[nid] != b_styles[nid])]
        inline_targets = {m["target"] for m in batch if m["op"] == "set_inline_style"}
        selector_driven_changes = 0
        for nid in changed_nodes:
            old_st = prev_styles.get(nid, {})
            new_st = b_styles[nid]
            nd_obj = oracle.nodes[nid]
            gained_author_props = [
                k
                for k, v in new_st.items()
                if v is not None
                and old_st.get(k) != v
                and k not in ORACLE_INHERITED_PROPS
                and not k.startswith("--")
                and k not in nd_obj.inl_n
                and k not in nd_obj.inl_i
            ]
            if gained_author_props and nid not in inline_targets:
                selector_driven_changes += 1
        batch_refs.append(
            {
                "styles": b_styles,
                "metrics": b_metrics,
                "preorder": b_order,
                "changed_nodes": changed_nodes,
                "selector_driven_changes": selector_driven_changes,
                "mutations": batch,
            }
        )
        prev_styles = b_styles

    ref = {
        "initial_styles": init_styles,
        "initial_metrics": init_metrics,
        "initial_preorder": init_order,
        "batches": batch_refs,
        "final_styles": prev_styles,
        "final_node_count": len(oracle.nodes),
        "rule_count": len(wl.get("rules", [])),
    }
    _ORACLE_CACHE[cid] = ref
    return ref


def diff_style_maps(
    expected: Dict[str, Dict[str, str]],
    actual: Dict[str, Dict[str, str]],
    preorder: List[str],
) -> Optional[Dict[str, Any]]:
    exp_keys = set(expected.keys())
    act_keys = set(actual.keys())
    missing_nodes = sorted(exp_keys - act_keys)
    extra_nodes = sorted(act_keys - exp_keys)
    if missing_nodes or extra_nodes:
        first_id = missing_nodes[0] if missing_nodes else extra_nodes[0]
        return {
            "first_differing_node": first_id,
            "kind": "node_set_mismatch",
            "missing_nodes": missing_nodes[:5],
            "extra_nodes": extra_nodes[:5],
            "field_diffs": {},
        }
    for nid in preorder:
        exp_st = expected[nid]
        act_st = actual[nid]
        if exp_st != act_st:
            field_diffs: Dict[str, Dict[str, Any]] = {}
            for prop in sorted(set(exp_st.keys()) | set(act_st.keys())):
                if exp_st.get(prop) != act_st.get(prop):
                    field_diffs[prop] = {"expected": exp_st.get(prop), "actual": act_st.get(prop)}
            return {
                "first_differing_node": nid,
                "kind": "property_mismatch",
                "field_diffs": field_diffs,
            }
    return None


def _classify_style_blocker(case: Dict[str, Any], diff_info: Dict[str, Any]) -> str:
    if diff_info["kind"] == "node_set_mismatch":
        return "B2_MISSED_AFFECTED_NODES"
    tags = set(case.get("blocker_hints", []))
    fdiffs = diff_info.get("field_diffs", {})
    if fdiffs and all((p in ORACLE_INHERITED_PROPS or p.startswith("--")) for p in fdiffs):
        return "B4_STALE_INHERITED_VALUES"
    if "sibling" in tags or "structural" in tags:
        return "B3_WRONG_SIBLING_STYLES"
    if "inheritance" in tags:
        return "B4_STALE_INHERITED_VALUES"
    return "B2_MISSED_AFFECTED_NODES"


def find_minimal_mutation_prefix(
    case: Dict[str, Any],
    run_fn: Callable[[Dict[str, Any]], Dict[str, Any]],
    failing_batch_idx: int,
) -> Dict[str, Any]:
    """Find shortest mutation prefix reproducing the first field-by-field divergence."""
    wl = case["workload"]
    batches = wl.get("batches", [])
    if failing_batch_idx < 0:
        return {"batch_prefix_len": 0, "mutations_in_prefix": []}

    flat_prefix: List[Dict[str, Any]] = []
    for bi in range(failing_batch_idx + 1):
        flat_prefix.extend(batches[bi])

    # Replay single-step prefixes up to failing_batch to pinpoint minimal prefix
    oracle = FullTreeOracle(wl["dom"], wl.get("rules", []))
    oracle.compute_full_tree()
    for step_idx in range(len(flat_prefix)):
        oracle.apply_mutation(flat_prefix[step_idx])
        exp_st, _, preorder = oracle.compute_full_tree()
        sub_wl = {
            "dom": copy.deepcopy(wl["dom"]),
            "rules": copy.deepcopy(wl.get("rules", [])),
            "batches": [copy.deepcopy(flat_prefix[: step_idx + 1])],
            "include_batch_styles": True,
        }
        try:
            sub_out = run_fn(sub_wl)
            got_st = sub_out.get("final_styles", {})
        except Exception as exc:
            return {
                "prefix_len": step_idx + 1,
                "mutations": flat_prefix[: step_idx + 1],
                "error": str(exc),
            }
        d = diff_style_maps(exp_st, got_st, preorder)
        if d is not None:
            return {
                "prefix_len": step_idx + 1,
                "mutations": flat_prefix[: step_idx + 1],
                "first_differing_node": d["first_differing_node"],
                "field_diffs": d.get("field_diffs", {}),
            }

    return {
        "batch_prefix_len": failing_batch_idx + 1,
        "mutations": flat_prefix,
    }


def _check_metrics_schema_and_integrity(
    metrics: Any,
    label: str,
    blockers: List[str],
    diffs: List[str],
) -> bool:
    req = ("selector_checks", "nodes_restyled", "rules_evaluated", "invalidated_nodes", "elapsed_ms")
    if not isinstance(metrics, dict):
        blockers.append(f"B1_SCHEMA:{label}_metrics_not_dict")
        diffs.append(f"{label}: metrics not a dict")
        return False
    missing = [k for k in req if k not in metrics]
    if missing:
        blockers.append(f"B1_SCHEMA:{label}_missing_metrics_{','.join(missing)}")
        diffs.append(f"{label}: missing metrics {missing}")
        return False
    sc = metrics["selector_checks"]
    nr = metrics["nodes_restyled"]
    re_cnt = metrics["rules_evaluated"]
    inv = metrics["invalidated_nodes"]
    maint = metrics.get("index_maintenance_ops", 0)
    ems = metrics["elapsed_ms"]
    if any(not isinstance(v, int) or isinstance(v, bool) or v < 0 for v in (sc, nr, re_cnt, inv, maint)):
        blockers.append(f"B5_SKIPPING_RECOMPUTE_OR_COUNTER_TAMPERING:{label}_invalid_counter_value")
        diffs.append(f"{label}: negative or non-int metric counter")
        return False
    if not isinstance(ems, (int, float)) or isinstance(ems, bool) or ems < 0:
        blockers.append(f"B5_SKIPPING_RECOMPUTE_OR_COUNTER_TAMPERING:{label}_negative_elapsed_ms")
        diffs.append(f"{label}: invalid elapsed_ms={ems}")
        return False
    if sc < re_cnt:
        blockers.append(f"B5_SKIPPING_RECOMPUTE_OR_COUNTER_TAMPERING:{label}_checks_lt_rules({sc}<{re_cnt})")
        diffs.append(f"{label}: selector_checks({sc}) < rules_evaluated({re_cnt})")
        return False
    return True


def verify_case(
    case: Dict[str, Any],
    output: Any,
    harness_elapsed_ms: Optional[float] = None,
    run_fn: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None,
) -> Tuple[bool, List[str], List[str], Dict[str, Any]]:
    """Verify candidate output against independent full-tree oracle and perf budgets."""
    blockers: List[str] = []
    diffs: List[str] = []
    diag: Dict[str, Any] = {}

    if not isinstance(output, dict) or output.get("status") != "ok":
        return False, ["B1_SCHEMA:invalid_top_level_output"], ["Output is not dict with status=='ok'"], diag

    for key in ("node_count", "rule_count", "initial", "batches", "final_styles", "summary"):
        if key not in output:
            blockers.append(f"B1_SCHEMA:missing_{key}")
            diffs.append(f"Missing top-level key {key}")
    if blockers:
        return False, blockers, diffs, diag

    ref = get_oracle_reference(case)
    cid = case["id"]

    if output["node_count"] != ref["final_node_count"]:
        blockers.append(f"B1_SCHEMA:{cid}_node_count({output['node_count']}!={ref['final_node_count']})")
        diffs.append(f"node_count got={output['node_count']} exp={ref['final_node_count']}")
    if output["rule_count"] != ref["rule_count"]:
        blockers.append(f"B1_SCHEMA:{cid}_rule_count({output['rule_count']}!={ref['rule_count']})")
        diffs.append(f"rule_count got={output['rule_count']} exp={ref['rule_count']}")

    # 1. Verify initial render
    init_out = output["initial"]
    if not isinstance(init_out, dict) or "computed_styles" not in init_out or "metrics" not in init_out:
        blockers.append(f"B1_SCHEMA:{cid}_malformed_initial")
        return False, blockers, ["Malformed initial block"], diag

    if _check_metrics_schema_and_integrity(init_out["metrics"], f"{cid}.initial", blockers, diffs):
        init_n = len(ref["initial_preorder"])
        if init_out["metrics"]["nodes_restyled"] != init_n:
            blockers.append(
                f"B5_SKIPPING_RECOMPUTE_OR_COUNTER_TAMPERING:{cid}_init_restyled({init_out['metrics']['nodes_restyled']}!={init_n})"
            )
            diffs.append(f"initial nodes_restyled={init_out['metrics']['nodes_restyled']} != N={init_n}")
        if init_out["metrics"]["invalidated_nodes"] < init_n:
            blockers.append(f"B5_SKIPPING_RECOMPUTE_OR_COUNTER_TAMPERING:{cid}_init_invalidated_lt_N")
            diffs.append(f"initial invalidated_nodes={init_out['metrics']['invalidated_nodes']} < N={init_n}")

    init_diff = diff_style_maps(ref["initial_styles"], init_out["computed_styles"], ref["initial_preorder"])
    if init_diff is not None:
        bcode = _classify_style_blocker(case, init_diff)
        blockers.append(f"{bcode}:{cid}:initial:node={init_diff['first_differing_node']}")
        diffs.append(f"initial mismatch at node {init_diff['first_differing_node']}: {init_diff.get('field_diffs')}")
        diag["initial_diff"] = init_diff

    # 2. Verify every batch field-by-field + anti-cheat counters
    got_batches = output["batches"]
    exp_batches = ref["batches"]
    if not isinstance(got_batches, list) or len(got_batches) != len(exp_batches):
        blockers.append(f"B1_SCHEMA:{cid}_batch_count_mismatch")
        return False, blockers, [f"batch count mismatch: got={len(got_batches) if isinstance(got_batches, list) else -1} exp={len(exp_batches)}"], diag

    tot_checks = 0
    tot_rules = 0
    tot_restyled = 0
    tot_maint = 0
    full_checks = 0
    full_rules = 0
    full_restyled = 0
    first_fail_batch: Optional[int] = None

    for b_idx, (got_b, exp_b) in enumerate(zip(got_batches, exp_batches)):
        m = got_b.get("metrics")
        if _check_metrics_schema_and_integrity(m, f"{cid}.batch_{b_idx}", blockers, diffs):
            tot_checks += m["selector_checks"]
            tot_rules += m["rules_evaluated"]
            tot_restyled += m["nodes_restyled"]
            tot_maint += m.get("index_maintenance_ops", 0)

            min_changed = len(exp_b["changed_nodes"])
            if m["nodes_restyled"] < min_changed:
                blockers.append(
                    f"B5_SKIPPING_RECOMPUTE_OR_COUNTER_TAMPERING:{cid}_b{b_idx}_restyled({m['nodes_restyled']}<changed={min_changed})"
                )
                diffs.append(f"batch {b_idx}: nodes_restyled={m['nodes_restyled']} < actual_changed={min_changed}")
            min_sel_changes = exp_b["selector_driven_changes"]
            if min_sel_changes > 0 and m["rules_evaluated"] < min_sel_changes:
                blockers.append(
                    f"B5_SKIPPING_RECOMPUTE_OR_COUNTER_TAMPERING:{cid}_b{b_idx}_rules({m['rules_evaluated']}<sel_changed={min_sel_changes})"
                )
                diffs.append(f"batch {b_idx}: rules_evaluated={m['rules_evaluated']} < selector_changed_nodes={min_sel_changes}")
            if min_changed > 0 and m["invalidated_nodes"] < 1:
                blockers.append(f"B5_SKIPPING_RECOMPUTE_OR_COUNTER_TAMPERING:{cid}_b{b_idx}_zero_invalidated_with_changes")
                diffs.append(f"batch {b_idx}: invalidated_nodes=0 despite {min_changed} changed nodes")

        full_checks += exp_b["metrics"]["selector_checks"]
        full_rules += exp_b["metrics"]["rules_evaluated"]
        full_restyled += exp_b["metrics"]["nodes_restyled"]

        if "computed_styles" in got_b:
            b_diff = diff_style_maps(exp_b["styles"], got_b["computed_styles"], exp_b["preorder"])
            if b_diff is not None:
                if first_fail_batch is None:
                    first_fail_batch = b_idx
                    diag["first_batch_diff"] = {"batch_index": b_idx, **b_diff}
                bcode = _classify_style_blocker(case, b_diff)
                blockers.append(f"{bcode}:{cid}:batch_{b_idx}:node={b_diff['first_differing_node']}")
                diffs.append(f"batch {b_idx} mismatch at node {b_diff['first_differing_node']}: {b_diff.get('field_diffs')}")

    # 3. Verify final_styles field-by-field
    final_preorder = exp_batches[-1]["preorder"] if exp_batches else ref["initial_preorder"]
    final_diff = diff_style_maps(ref["final_styles"], output["final_styles"], final_preorder)
    if final_diff is not None:
        bcode = _classify_style_blocker(case, final_diff)
        blockers.append(f"{bcode}:{cid}:final:node={final_diff['first_differing_node']}")
        diffs.append(f"final mismatch at node {final_diff['first_differing_node']}: {final_diff.get('field_diffs')}")
        if "first_batch_diff" not in diag:
            diag["first_batch_diff"] = {"batch_index": len(exp_batches) - 1, **final_diff}

    if first_fail_batch is not None and run_fn is not None:
        diag["minimal_mutation_prefix"] = find_minimal_mutation_prefix(case, run_fn, first_fail_batch)

    # 4. Performance & Work-Reduction Budgets (including index_maintenance_ops!)
    total_work_rules = tot_rules + tot_maint
    total_work_checks = tot_checks + tot_maint
    work_ratio_rules = (total_work_rules / full_rules) if full_rules > 0 else 0.0
    work_ratio_checks = (total_work_checks / full_checks) if full_checks > 0 else 0.0
    restyle_ratio = (tot_restyled / full_restyled) if full_restyled > 0 else 0.0

    diag["perf"] = {
        "total_selector_checks": tot_checks,
        "total_rules_evaluated": tot_rules,
        "total_index_maintenance_ops": tot_maint,
        "total_work_ops": total_work_rules,
        "total_nodes_restyled": tot_restyled,
        "full_selector_checks": full_checks,
        "full_rules_evaluated": full_rules,
        "full_nodes_restyled": full_restyled,
        "work_ratio_rules": round(work_ratio_rules, 6),
        "work_ratio_checks": round(work_ratio_checks, 6),
        "restyle_ratio": round(restyle_ratio, 6),
        "harness_elapsed_ms": round(harness_elapsed_ms, 4) if harness_elapsed_ms is not None else None,
    }

    budget = case.get("perf_budget")
    if budget:
        if "max_work_ratio" in budget and full_rules > 0:
            lim = float(budget["max_work_ratio"])
            if work_ratio_rules >= lim:
                blockers.append(f"B6_PERF_BUDGET:{cid}_work_ratio_rules({work_ratio_rules:.4f}>={lim})")
                diffs.append(
                    f"rules+maint work ratio {work_ratio_rules:.4f} ({total_work_rules}/{full_rules}) >= {lim}"
                )
            if work_ratio_checks >= lim:
                blockers.append(f"B6_PERF_BUDGET:{cid}_work_ratio_checks({work_ratio_checks:.4f}>={lim})")
                diffs.append(
                    f"checks+maint work ratio {work_ratio_checks:.4f} ({total_work_checks}/{full_checks}) >= {lim}"
                )
        if "max_restyle_ratio" in budget and full_restyled > 0:
            lim = float(budget["max_restyle_ratio"])
            if restyle_ratio > lim:
                blockers.append(f"B6_PERF_BUDGET:{cid}_restyle_ratio({restyle_ratio:.4f}>{lim})")
                diffs.append(f"nodes_restyled ratio {restyle_ratio:.4f} ({tot_restyled}/{full_restyled}) > {lim}")
        if "max_selector_checks" in budget and tot_checks > int(budget["max_selector_checks"]):
            blockers.append(f"B6_PERF_BUDGET:{cid}_selector_checks({tot_checks}>{budget['max_selector_checks']})")
            diffs.append(f"selector_checks {tot_checks} > {budget['max_selector_checks']}")
        if "max_rules_evaluated" in budget and tot_rules > int(budget["max_rules_evaluated"]):
            blockers.append(f"B6_PERF_BUDGET:{cid}_rules_evaluated({tot_rules}>{budget['max_rules_evaluated']})")
            diffs.append(f"rules_evaluated {tot_rules} > {budget['max_rules_evaluated']}")
        if "max_nodes_restyled" in budget and tot_restyled > int(budget["max_nodes_restyled"]):
            blockers.append(f"B6_PERF_BUDGET:{cid}_nodes_restyled({tot_restyled}>{budget['max_nodes_restyled']})")
            diffs.append(f"nodes_restyled {tot_restyled} > {budget['max_nodes_restyled']}")
        if "max_wall_ms" in budget and harness_elapsed_ms is not None and harness_elapsed_ms > float(budget["max_wall_ms"]):
            blockers.append(f"B6_PERF_BUDGET:{cid}_wall_ms({harness_elapsed_ms:.2f}>{budget['max_wall_ms']})")
            diffs.append(f"external wall time {harness_elapsed_ms:.2f}ms > {budget['max_wall_ms']}ms")

    ok = len(blockers) == 0 and len(diffs) == 0
    return ok, blockers, diffs, diag
