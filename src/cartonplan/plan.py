"""Turn an order into a carton-by-carton packing plan.

Packing follows the usual export rules, in this order, per PO/style/colour:

1. **Ratio prepacks** (optional). A pack holds a fixed size ratio, for
   example S:1 M:2 L:2 XL:1, and a carton holds a fixed number of packs.
2. **Solid cartons.** Full cartons of a single size.
3. **Mixed cartons** for what is left. Sizes are kept in size order, and a
   buyer limit on the number of sizes per mixed carton is respected.

Cartons are numbered consecutively across the shipment, and identical
consecutive cartons are merged into one line (``1-23``).
"""

from __future__ import annotations

import itertools
import math
from collections import OrderedDict
from dataclasses import dataclass, field

from .model import CartonLine, Key, Order

# Nominal internal volume (m³) and the share that is usually loadable with cartons.
CONTAINERS = {"20GP": 33.2, "40GP": 67.7, "40HC": 76.3}


@dataclass
class Rules:
    capacity: int                                   # pcs per carton (solid and mixed)
    capacity_by_style: dict[str, int] = field(default_factory=dict)
    ratio: "OrderedDict[str, int] | None" = None    # size -> pcs per prepack
    packs_per_carton: int = 0
    max_sizes_mixed: int | None = None              # buyer rule for assorted cartons
    allow_mixed: bool = True                        # False: leftovers go as partial solid cartons
    dims_cm: tuple[float, float, float] | None = None
    pc_kg: float | None = None                      # net weight of one garment
    tare_kg: float = 0.0                            # empty carton + packing material

    def cap(self, style: str) -> int:
        return self.capacity_by_style.get(style, self.capacity)


@dataclass
class Plan:
    lines: list[CartonLine]
    order_total: int
    lower_bound: int  # fewest cartons possible ignoring the size-mixing limit

    @property
    def cartons(self) -> int:
        return sum(l.cartons for l in self.lines)

    @property
    def pcs(self) -> int:
        return sum(l.total_pcs for l in self.lines)

    @property
    def cbm(self) -> float | None:
        vols = [l.cbm for l in self.lines]
        return None if any(v is None for v in vols) else sum(vols)

    def containers(self, load_factor: float = 0.85) -> dict[str, int] | None:
        """How many of each container the cartons need, at a typical loadable share."""
        if self.cbm is None:
            return None
        return {k: math.ceil(self.cbm / (v * load_factor)) for k, v in CONTAINERS.items()}


def parse_ratio(text: str) -> "OrderedDict[str, int]":
    out: OrderedDict[str, int] = OrderedDict()
    for part in text.replace(";", ",").split(","):
        if not part.strip():
            continue
        if ":" not in part:
            raise ValueError(f"ratio part {part!r} should look like M:2")
        s, n = part.split(":", 1)
        out[s.strip().upper()] = int(n)
    if not out or any(v <= 0 for v in out.values()):
        raise ValueError("ratio needs positive counts, e.g. S:1,M:2,L:2,XL:1")
    return out


def _pack_group(key: Key, sizes: "OrderedDict[str, int]", rules: Rules) -> list[tuple[str, OrderedDict]]:
    """Cartons for one PO/style/colour as (kind, pcs-per-size) tuples, one per carton."""
    left = OrderedDict((s.upper(), q) for s, q in sizes.items())
    cap = rules.cap(key[1])
    cartons: list[tuple[str, OrderedDict]] = []

    if rules.ratio and rules.packs_per_carton:
        r = rules.ratio
        if all(s in left for s in r):
            packs = min(left[s] // n for s, n in r.items())
            full = packs // rules.packs_per_carton
            per = OrderedDict((s, n * rules.packs_per_carton) for s, n in r.items())
            for _ in range(full):
                cartons.append(("ratio", per.copy()))
            for s, n in per.items():
                left[s] -= n * full

    for s, q in left.items():
        for _ in range(q // cap):
            cartons.append(("solid", OrderedDict([(s, cap)])))
        left[s] = q % cap

    rest = [(s, q) for s, q in left.items() if q > 0]
    if not rules.allow_mixed:
        for s, q in rest:
            cartons.append(("solid", OrderedDict([(s, q)])))
        return cartons
    best = _fill(rest, cap, rules.max_sizes_mixed)
    if rules.max_sizes_mixed is not None and 2 < len(rest) <= 8:
        # With a limit on sizes per carton, the order in which leftovers are
        # combined matters. Leftovers are few, so try every order and keep the
        # first one (size order first) that needs the fewest cartons.
        for perm in itertools.permutations(rest):
            cand = _fill(list(perm), cap, rules.max_sizes_mixed)
            if len(cand) < len(best):
                best = cand
    cartons.extend(best)
    return cartons


def _fill(rest: list[tuple[str, int]], cap: int, max_sizes: int | None) -> list[tuple[str, OrderedDict]]:
    out: list[tuple[str, OrderedDict]] = []
    cur: OrderedDict[str, int] = OrderedDict()
    for s, q in rest:
        while q > 0:
            limit_hit = max_sizes is not None and len(cur) >= max_sizes and s not in cur
            room = cap - sum(cur.values())
            if room == 0 or limit_hit:
                out.append(("mixed" if len(cur) > 1 else "solid", cur))
                cur = OrderedDict()
                room = cap
            take = min(room, q)
            cur[s] = cur.get(s, 0) + take
            q -= take
    if cur:
        out.append(("mixed" if len(cur) > 1 else "solid", cur))
    return out


def plan_order(order: Order, rules: Rules, start: int = 1) -> Plan:
    lines: list[CartonLine] = []
    n = start
    lb = 0
    for key, sizes in order.lines.items():
        cap = rules.cap(key[1])
        if cap <= 0:
            raise ValueError(f"carton capacity for {key[1]} must be positive")
        lb += math.ceil(sum(sizes.values()) / cap)
        for kind, pcs in _pack_group(key, sizes, rules):
            prev = lines[-1] if lines else None
            if prev and prev.key == key and prev.kind == kind and prev.pcs == pcs:
                prev.last = n
            else:
                net = None if rules.pc_kg is None else round(sum(pcs.values()) * rules.pc_kg, 3)
                gross = None if net is None else round(net + rules.tare_kg, 3)
                lines.append(CartonLine(n, n, key[0], key[1], key[2], pcs, kind, net, gross, rules.dims_cm))
            n += 1
    return Plan(lines, order.total, lb)
