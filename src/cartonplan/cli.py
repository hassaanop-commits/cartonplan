"""cartonplan command line: plan | check."""

from __future__ import annotations

import argparse
import csv
import io
import json
import sys

from . import __version__
from .check import check_packing_list
from .model import CartonLine, read_order, read_packing_list
from .plan import Plan, Rules, parse_ratio, plan_order


def to_csv(lines: list[CartonLine]) -> str:
    """The plan as a packing list CSV that ``cartonplan check`` reads back."""
    sizes: list[str] = []
    for l in lines:
        for s in l.pcs:
            if s not in sizes:
                sizes.append(s)
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["ctn no", "ctns", "po", "style", "color", "type", *sizes, "pcs/ctn", "total pcs",
                "nw/ctn", "gw/ctn", "length cm", "width cm", "height cm", "cbm"])
    for l in lines:
        rng = f"{l.first}" if l.first == l.last else f"{l.first}-{l.last}"
        d = l.dims_cm or ("", "", "")
        w.writerow([rng, l.cartons, l.po, l.style, l.color, l.kind, *[l.pcs.get(s, "") for s in sizes],
                    l.pcs_per_carton, l.total_pcs, "" if l.net_kg is None else l.net_kg,
                    "" if l.gross_kg is None else l.gross_kg, *d, "" if l.cbm is None else round(l.cbm, 3)])
    return buf.getvalue()


def summary(plan: Plan) -> str:
    kinds: dict[str, int] = {}
    for l in plan.lines:
        kinds[l.kind] = kinds.get(l.kind, 0) + l.cartons
    parts = [f"{plan.cartons} cartons ({', '.join(f'{v} {k}' for k, v in kinds.items())}), "
             f"{plan.pcs} pcs packed of {plan.order_total} ordered"]
    if plan.cartons > plan.lower_bound:
        parts.append(f"{plan.cartons - plan.lower_bound} more than the {plan.lower_bound} needed with free size mixing")
    if plan.cbm is not None:
        cont = plan.containers()
        fits = [k for k, v in cont.items() if v == 1]
        if fits:
            from .plan import CONTAINERS
            k = fits[0]
            parts.append(f"{plan.cbm:.2f} CBM: fits one {k} ({100 * plan.cbm / CONTAINERS[k]:.0f}% of its volume)")
        else:
            parts.append(f"{plan.cbm:.2f} CBM: needs " + " or ".join(f"{v} x {k}" for k, v in cont.items()) + " (at 85% loadable volume)")
    net = sum(l.net_kg * l.cartons for l in plan.lines if l.net_kg is not None)
    gross = sum(l.gross_kg * l.cartons for l in plan.lines if l.gross_kg is not None)
    if gross:
        parts.append(f"net {net:.1f} kg, gross {gross:.1f} kg")
    return "\n".join(parts)


def cmd_plan(a) -> int:
    order = read_order(a.order)
    by_style = {}
    for item in a.capacity_style or []:
        st, n = item.rsplit("=", 1)
        by_style[st] = int(n)
    dims = None
    if a.dims:
        dims = tuple(float(x) for x in a.dims.lower().replace("*", "x").split("x"))
        if len(dims) != 3:
            raise ValueError("--dims needs LxWxH in cm, e.g. 60x40x30")
    rules = Rules(a.capacity, by_style, parse_ratio(a.ratio) if a.ratio else None, a.packs_per_carton,
                  a.max_sizes, not a.no_mixed, dims, a.pc_kg, a.tare_kg)
    if rules.ratio and not rules.packs_per_carton:
        raise ValueError("--ratio needs --packs-per-carton")
    plan = plan_order(order, rules, a.start)
    if a.json:
        print(json.dumps({"cartons": plan.cartons, "pcs": plan.pcs, "lower_bound": plan.lower_bound,
                          "cbm": plan.cbm, "containers": plan.containers(),
                          "lines": [{"first": l.first, "last": l.last, "po": l.po, "style": l.style, "color": l.color,
                                     "kind": l.kind, "pcs": dict(l.pcs), "net_kg": l.net_kg, "gross_kg": l.gross_kg}
                                    for l in plan.lines]}, indent=2))
        return 0
    text = to_csv(plan.lines)
    if a.out:
        with open(a.out, "w", encoding="utf-8", newline="") as f:
            f.write(text)
    else:
        print(text, end="")
    print(summary(plan), file=sys.stderr)
    return 0


def cmd_check(a) -> int:
    lines = read_packing_list(a.packing_list)
    order = read_order(a.order) if a.order else None
    issues = check_packing_list(lines, order, capacity=a.capacity, pc_kg=a.pc_kg, start=a.start,
                                ship_tol_pct=a.ship_tolerance)
    if a.json:
        print(json.dumps([i.to_dict() for i in issues], indent=2))
    else:
        ctns = sum(l.cartons for l in lines)
        pcs = sum(l.total_pcs for l in lines)
        print(f"{len(lines)} lines, {ctns} cartons, {pcs} pcs")
        if not issues:
            print("no problems found")
        for i in issues:
            where = f"line {i.line}: " if i.line else ""
            print(f"  {i.severity.upper():7} {i.kind:14} {where}{i.message}")
        errs = sum(i.severity == "error" for i in issues)
        print(f"{errs} error(s), {len(issues) - errs} warning(s)")
    return 1 if any(i.severity == "error" for i in issues) or (a.strict and issues) else 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="cartonplan", description="Plan and check garment export packing lists.")
    p.add_argument("--version", action="version", version=f"cartonplan {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    pl = sub.add_parser("plan", help="make a carton-by-carton packing list from an order")
    pl.add_argument("order", help="CSV: po, style, color, size, qty (or one column per size)")
    pl.add_argument("--capacity", type=int, required=True, help="pcs per carton")
    pl.add_argument("--capacity-style", action="append", metavar="STYLE=N", help="capacity for one style (repeatable)")
    pl.add_argument("--ratio", help="prepack size ratio, e.g. S:1,M:2,L:2,XL:1")
    pl.add_argument("--packs-per-carton", type=int, default=0)
    pl.add_argument("--max-sizes", type=int, help="most sizes allowed in one mixed carton")
    pl.add_argument("--no-mixed", action="store_true", help="never mix sizes: leftovers ship as part-filled solid cartons")
    pl.add_argument("--dims", help="carton size in cm, LxWxH")
    pl.add_argument("--pc-kg", type=float, help="net weight of one garment in kg")
    pl.add_argument("--tare-kg", type=float, default=0.0, help="empty carton and packing material per carton, kg")
    pl.add_argument("--start", type=int, default=1, help="first carton number")
    pl.add_argument("-o", "--out", help="write the packing list CSV here (default: stdout)")
    pl.add_argument("--json", action="store_true")
    pl.set_defaults(fn=cmd_plan)

    ck = sub.add_parser("check", help="check a packing list (and match it to the order)")
    ck.add_argument("packing_list")
    ck.add_argument("--order", help="order CSV to reconcile against")
    ck.add_argument("--capacity", type=int, help="max pcs per carton")
    ck.add_argument("--pc-kg", type=float, help="net weight of one garment, to sanity-check carton weights")
    ck.add_argument("--ship-tolerance", type=float, default=0.0, help="allowed over/short shipment in percent")
    ck.add_argument("--start", type=int, default=1, help="expected first carton number")
    ck.add_argument("--strict", action="store_true", help="exit 1 on warnings too")
    ck.add_argument("--json", action="store_true")
    ck.set_defaults(fn=cmd_check)
    return p


def main(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    try:
        return a.fn(a)
    except (ValueError, FileNotFoundError) as e:
        print(f"cartonplan: error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
