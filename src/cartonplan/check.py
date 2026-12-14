"""Check a packing list against itself and against the purchase order.

The packing list must agree with the commercial invoice and the PO line by
line. A gap in the carton numbers, a carton listed twice, or a size total
that is over or short means re-work at the warehouse and can hold the
shipment at customs. Each check here is plain arithmetic.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass

from .model import CartonLine, Order

SEVERITY = {
    "overlap": "error", "gap": "error", "bad_range": "error", "short": "error", "over": "error",
    "not_ordered": "error", "over_capacity": "error", "count_mismatch": "error", "weight_order": "error", "empty": "error",
    "weight_vs_pcs": "warning", "underfilled": "warning", "dims_mixed": "warning", "not_first": "warning",
}


@dataclass
class Issue:
    kind: str
    message: str
    line: int | None = None

    @property
    def severity(self) -> str:
        return SEVERITY[self.kind]

    def to_dict(self) -> dict:
        d = asdict(self)
        d["severity"] = self.severity
        return d


def _ranges(nums: list[int]) -> str:
    """[3, 4, 5, 9] -> '3-5, 9'"""
    out, i = [], 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        out.append(str(nums[i]) if i == j else f"{nums[i]}-{nums[j]}")
        i = j + 1
    return ", ".join(out)


def check_packing_list(lines: list[CartonLine], order: Order | None = None, *, capacity: int | None = None,
                       pc_kg: float | None = None, weight_tol: float = 0.15, start: int = 1,
                       ship_tol_pct: float = 0.0) -> list[Issue]:
    """``ship_tol_pct`` is the over/short shipment allowance agreed with the buyer (e.g. 3 for ±3%)."""
    issues: list[Issue] = []

    # carton numbering
    seen: dict[int, int] = {}
    for l in lines:
        if l.last < l.first:
            issues.append(Issue("bad_range", f"carton range {l.first}-{l.last} runs backwards", l.line))
            continue
        if not l.pcs:
            issues.append(Issue("empty", f"{l.label} hold no pieces", l.line))
        dup = [c for c in range(l.first, l.last + 1) if c in seen]
        if dup:
            issues.append(Issue("overlap", f"carton {_ranges(dup)} also listed on line {seen[dup[0]]}", l.line))
        for c in range(l.first, l.last + 1):
            seen.setdefault(c, l.line)
        if l.stated_ctns is not None and l.stated_ctns != l.cartons:
            issues.append(Issue("count_mismatch", f"{l.label} are {l.cartons} cartons, the row says {l.stated_ctns}", l.line))
        if l.stated_total is not None and l.stated_total != l.total_pcs:
            issues.append(Issue("count_mismatch", f"{l.label}: {l.cartons} x {l.pcs_per_carton} pcs = {l.total_pcs}, "
                                f"the row's total says {l.stated_total}", l.line))
    if seen:
        nums = sorted(seen)
        if nums[0] != start:
            issues.append(Issue("not_first", f"carton numbers start at {nums[0]}, not {start}"))
        missing = sorted(set(range(nums[0], nums[-1] + 1)) - set(nums))
        if missing:
            issues.append(Issue("gap", "carton numbers missing: " + _ranges(missing)))

    # per-line checks
    for l in lines:
        n = l.pcs_per_carton
        if capacity and n > capacity:
            issues.append(Issue("over_capacity", f"{l.label} hold {n} pcs each, more than {capacity}", l.line))
        if l.net_kg is not None and l.gross_kg is not None and l.gross_kg < l.net_kg:
            issues.append(Issue("weight_order", f"{l.label}: gross {l.gross_kg} kg is below net {l.net_kg} kg", l.line))
        if pc_kg and l.net_kg is not None and n:
            expect = n * pc_kg
            if abs(l.net_kg - expect) > weight_tol * expect:
                issues.append(Issue("weight_vs_pcs", f"{l.label}: net {l.net_kg} kg for {n} pcs, "
                                    f"expected about {expect:.2f} kg at {pc_kg} kg/pc", l.line))

    # several part-filled cartons of the same style/colour can usually be consolidated
    if capacity:
        partial = defaultdict(list)
        for l in lines:
            if l.pcs_per_carton < capacity:
                partial[l.key].append(l)
        for key, ls in partial.items():
            n_part = sum(x.cartons for x in ls)
            pcs = sum(x.total_pcs for x in ls)
            if n_part >= 2 and -(-pcs // capacity) < n_part:
                issues.append(Issue("underfilled", f"{' / '.join(k for k in key if k)}: {n_part} part-filled cartons hold {pcs} pcs, "
                                    f"which fit in {-(-pcs // capacity)}", ls[0].line))

    dims = {l.dims_cm for l in lines if l.dims_cm}
    if len(dims) > 1:
        issues.append(Issue("dims_mixed", f"{len(dims)} different carton sizes used: " +
                            ", ".join("x".join(f"{d:g}" for d in x) for x in sorted(dims))))

    # against the order
    if order is not None:
        packed: dict[tuple, int] = defaultdict(int)
        for l in lines:
            for s, q in l.pcs.items():
                packed[(l.po, l.style, l.color, s)] += q * l.cartons
        ordered: dict[tuple, int] = {}
        for (po, st, co), sizes in order.lines.items():
            for s, q in sizes.items():
                ordered[(po, st, co, s.upper())] = q
        # a packing list without a PO column matches the order on style/colour/size
        if not any(k[0] for k in packed) and any(k[0] for k in ordered):
            merged: dict[tuple, int] = defaultdict(int)
            for (po, st, co, s), q in ordered.items():
                merged[("", st, co, s)] += q
            ordered = dict(merged)
        for k in sorted(set(ordered) | set(packed), key=lambda x: tuple(str(v) for v in x)):
            o, p = ordered.get(k, 0), packed.get(k, 0)
            if o and abs(p - o) <= o * ship_tol_pct / 100:
                continue
            label = " / ".join(v for v in k[:3] if v) + f" size {k[3]}"
            if o == 0 and p:
                issues.append(Issue("not_ordered", f"{label}: {p} pcs packed but not on the order"))
            elif p < o:
                issues.append(Issue("short", f"{label}: packed {p} of {o} ordered ({o - p} short)"))
            elif p > o:
                issues.append(Issue("over", f"{label}: packed {p} of {o} ordered ({p - o} over)"))

    order_rank = {"error": 0, "warning": 1}
    issues.sort(key=lambda i: (order_rank[i.severity], i.line or 0))
    return issues
