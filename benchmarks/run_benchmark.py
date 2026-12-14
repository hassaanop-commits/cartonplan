"""Seeded benchmark for cartonplan.

Part A: how many cartons the planner needs vs part-filled solid cartons and vs
the lower bound, on random orders with realistic size curves.
Part B: inject one known mistake into a packing list and check that
``cartonplan check`` reports it, and that clean lists come back clean.

    python benchmarks/run_benchmark.py [n_orders] [seed]
"""

from __future__ import annotations

import csv
import io
import random
import sys
import statistics

from cartonplan import Order, Rules, check_packing_list, plan_order, read_packing_list
from cartonplan.cli import to_csv

CURVES = {  # share of each size in a typical buy
    "XS-XXL": (["XS", "S", "M", "L", "XL", "XXL"], [0.06, 0.16, 0.28, 0.27, 0.16, 0.07]),
    "S-XL": (["S", "M", "L", "XL"], [0.2, 0.32, 0.31, 0.17]),
    "28-38": (["28", "30", "32", "34", "36", "38"], [0.08, 0.18, 0.27, 0.25, 0.15, 0.07]),
    "kids": (["2T", "3T", "4T", "5", "6", "7"], [0.13, 0.17, 0.19, 0.19, 0.17, 0.15]),
}


def random_order(rng: random.Random) -> tuple[Order, int]:
    order = Order()
    po = str(rng.randint(4500000, 4599999))
    for st in range(rng.randint(1, 3)):
        sizes, shares = CURVES[rng.choice(list(CURVES))]
        for co in rng.sample(["Black", "White", "Navy", "Heather", "Olive", "Red"], rng.randint(1, 3)):
            total = rng.randint(120, 3000)
            for s, sh in zip(sizes, shares):
                q = max(0, round(total * sh * rng.uniform(0.8, 1.2)))
                if q:
                    order.add(po, f"ST-{st}", co, s, q)
    return order, rng.choice([24, 36, 48, 60, 72, 90])


def part_a(n: int, rng: random.Random) -> None:
    rows = {k: [] for k in ("no_mix", "mix", "mix_2", "mix_3")}
    lb = []
    for _ in range(n):
        order, cap = random_order(rng)
        p_no = plan_order(order, Rules(cap, allow_mixed=False))
        p_mix = plan_order(order, Rules(cap))
        p_2 = plan_order(order, Rules(cap, max_sizes_mixed=2))
        p_3 = plan_order(order, Rules(cap, max_sizes_mixed=3))
        for k, p in (("no_mix", p_no), ("mix", p_mix), ("mix_2", p_2), ("mix_3", p_3)):
            assert p.pcs == order.total
            rows[k].append(p.cartons)
        lb.append(p_mix.lower_bound)
    tot = {k: sum(v) for k, v in rows.items()}
    print(f"Part A: {n} random orders, {sum(lb)} cartons at the lower bound\n")
    print("| packing rule | cartons | vs lower bound | orders at the lower bound | cartons saved vs no mixing |")
    print("|---|---|---|---|---|")
    names = {"no_mix": "solid only, leftovers in part-filled cartons", "mix": "mixed leftovers, any sizes",
             "mix_3": "mixed leftovers, at most 3 sizes per carton", "mix_2": "mixed leftovers, at most 2 sizes per carton"}
    for k in ("no_mix", "mix_3", "mix_2", "mix"):
        at = sum(1 for a, b in zip(rows[k], lb) if a == b)
        saved = "" if k == "no_mix" else f"{tot['no_mix'] - tot[k]} ({100 * (tot['no_mix'] - tot[k]) / tot['no_mix']:.1f}%)"
        print(f"| {names[k]} | {tot[k]} | +{tot[k] - sum(lb)} | {at}/{n} | {saved} |")
    per_order = [a - b for a, b in zip(rows["no_mix"], rows["mix"])]
    print(f"\nmedian cartons saved per order by mixing leftovers: {statistics.median(per_order)}, max {max(per_order)}")


KINDS = ["gap", "overlap", "short_cell", "over_cell", "count_typo", "total_typo", "gross_below_net", "not_ordered"]
DETECT = {"gap": {"gap"}, "overlap": {"overlap"}, "short_cell": {"short", "count_mismatch"}, "over_cell": {"over", "count_mismatch", "over_capacity"},
          "count_typo": {"count_mismatch"}, "total_typo": {"count_mismatch"}, "gross_below_net": {"weight_order"},
          "not_ordered": {"not_ordered", "gap", "overlap"}}


def mutate(text: str, kind: str, rng: random.Random) -> str:
    rows = list(csv.reader(io.StringIO(text)))
    hdr, body = rows[0], rows[1:]
    sizes = hdr[hdr.index("type") + 1: hdr.index("pcs/ctn")]
    i = rng.randrange(1 if kind == "gap" and len(body) > 1 else 0, len(body))
    r = body[i]

    def rng_of(row):
        a, _, b = row[0].partition("-")
        return int(a), int(b or a)

    if kind == "gap":
        a, b = rng_of(r)
        r[0] = f"{a + 1}-{b}" if b > a else f"{a + 1}"
        if b == a:
            r[0] = str(a + 1)
            # shift every later row by one so the only change is the missing number
            for rr in body[i + 1:]:
                x, y = rng_of(rr)
                rr[0] = f"{x + 1}-{y + 1}" if y > x else str(x + 1)
        r[1] = str(rng_of(r)[1] - rng_of(r)[0] + 1)
        r[hdr.index("total pcs")] = str(int(r[1]) * int(r[hdr.index("pcs/ctn")]))
    elif kind == "overlap":
        if i == 0:
            i, r = 1, body[1]
        a, b = rng_of(r)
        r[0] = f"{a - 1}-{b}"
        r[1] = str(b - a + 2)
        r[hdr.index("total pcs")] = str(int(r[1]) * int(r[hdr.index("pcs/ctn")]))
    elif kind in ("short_cell", "over_cell"):
        filled = [s for s in sizes if r[hdr.index(s)]]
        s = rng.choice(filled)
        v = int(r[hdr.index(s)])
        r[hdr.index(s)] = str(v - rng.randint(1, min(10, v)) if kind == "short_cell" else v + rng.randint(1, 10))
    elif kind == "count_typo":
        r[1] = str(int(r[1]) + rng.choice([-1, 1, 10]) if int(r[1]) > 1 else int(r[1]) + 1)
    elif kind == "total_typo":
        r[hdr.index("total pcs")] = str(int(r[hdr.index("total pcs")]) + rng.choice([-10, -1, 1, 10]))
    elif kind == "gross_below_net":
        n_ = r[hdr.index("nw/ctn")]
        r[hdr.index("gw/ctn")] = str(round(float(n_) - rng.uniform(0.2, 2), 2))
    elif kind == "not_ordered":
        extra = list(body[-1])
        a, b = rng_of(extra)
        extra[0] = str(b + 1)
        extra[1] = "1"
        extra[hdr.index("color")] = "Sample-Pink"
        extra[hdr.index("total pcs")] = extra[hdr.index("pcs/ctn")]
        body.append(extra)
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerows([hdr, *body])
    return out.getvalue()


def part_b(n: int, rng: random.Random) -> None:
    print(f"\nPart B: {n} packing lists per row, one injected mistake each\n")
    print("| injected mistake | caught with the right finding | caught at all | false alarms on clean lists |")
    print("|---|---|---|---|")
    clean_alarms = 0
    for kind in ["clean"] + KINDS:
        right = caught = 0
        for _ in range(n):
            order, cap = random_order(rng)
            plan = plan_order(order, Rules(cap, dims_cm=(60, 40, 35), pc_kg=0.2, tare_kg=0.8))
            text = to_csv(plan.lines)
            if kind != "clean":
                text = mutate(text, kind, rng)
            issues = check_packing_list(read_packing_list(text=text), order, capacity=cap, pc_kg=0.2)
            errs = [i for i in issues if i.severity == "error"]
            if kind == "clean":
                clean_alarms += len(issues)
                continue
            caught += bool(errs)
            right += any(i.kind in DETECT[kind] for i in errs)
        if kind == "clean":
            print(f"| none | - | - | {clean_alarms} findings on {n} lists |")
        else:
            print(f"| {kind.replace('_', ' ')} | {right}/{n} | {caught}/{n} | - |")


if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 300
    rng = random.Random(int(sys.argv[2]) if len(sys.argv) > 2 else 7)
    part_a(n, rng)
    part_b(n, rng)
