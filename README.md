# cartonplan

**Plan carton-by-carton packing lists for garment export orders, and check factory packing lists against the PO before the shipment leaves.**

[![CI](https://github.com/hassaanop-commits/cartonplan/actions/workflows/ci.yml/badge.svg)](https://github.com/hassaanop-commits/cartonplan/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.10%20%7C%203.12%20%7C%203.13-blue)
![Dependencies](https://img.shields.io/badge/dependencies-none-brightgreen)
![License](https://img.shields.io/badge/license-MIT-green)

## The problem

Every apparel export carries a packing list that says what is in each carton: carton numbers, style, colour, pieces per size, net and gross weight, carton size and CBM. The commercial invoice and the customs documents are prepared from it, so its quantities have to match the invoice line by line, and a mismatch can trigger a customs query or hold ([GoWin Tools](https://gowintools.pages.dev/blog/how-to-create-a-packing-list/)). Factories still build these lists by hand in Excel. A question on a spreadsheet forum shows how hard that is. It asks how to pack an order of 211 S, 322 M, 272 L, 152 XL and 24 XXL tees into cartons of 90 that all have to be full ([Excel Forum](https://www.excelforum.com/excel-general/840633-packing-list-help.html)).

`cartonplan` does two jobs:

- **`plan`** turns a PO's size breakdown into a numbered packing list. It packs ratio prepacks first, then solid cartons, then mixes the leftovers into as few cartons as possible. It can respect a buyer rule such as "at most 2 sizes in an assorted carton". It also adds net and gross weights, CBM, and which container the shipment fits.
- **`check`** reads a packing list, from the factory or your own, and reconciles it with the PO. It finds missing or doubled carton numbers, sizes packed over or short, totals that don't add up, cartons over capacity, gross weight below net, and part-filled cartons that could be combined.

It has no dependencies and works on CSV, so an Excel sheet only needs to be exported first.

## Results

`python benchmarks/run_benchmark.py 300`. The benchmark uses seeded random orders: 1–3 styles and 1–3 colours per PO, 120–3,000 pieces per colour, spread over realistic size curves (XS–XXL, S–XL, waist 28–38, kids 2T–7) with ±20% noise, and carton capacities of 24–90 pieces.

**Cartons needed** (300 orders). The lower bound is the total pieces in each PO/style/colour divided by the carton capacity, rounded up. It ignores any limit on the number of sizes per carton.

| packing rule | cartons | above the lower bound | orders at the lower bound | cartons saved vs no mixing |
|---|---|---|---|---|
| solid only, leftovers in part-filled cartons | 43,521 | +2,694 | 1/300 | – |
| mixed leftovers, at most 3 sizes per carton | 40,855 | +28 | 272/300 | 2,666 (6.1%) |
| mixed leftovers, at most 2 sizes per carton | 41,123 | +296 | 111/300 | 2,398 (5.5%) |
| mixed leftovers, any sizes | 40,827 | +0 | 300/300 | 2,694 (6.2%) |

Mixing the leftovers saves a median of 8 cartons per order, and up to 23. Each saved carton is one less box to buy, fill, label and pay freight on. When a size limit applies, the planner tries every order of combining the leftovers (there are at most 8 leftover sizes per colour) and keeps the one that needs the fewest cartons. That cut the cartons above the lower bound from 108 to 28 at the 3-size limit, and from 567 to 296 at the 2-size limit.

**Checking** (300 packing lists per row, one mistake injected into each):

| injected mistake | reported with the right finding | false alarms |
|---|---|---|
| none (clean list) | – | 0 findings on 300 lists |
| missing carton number | 300/300 | – |
| carton number used twice | 300/300 | – |
| pieces in a size cell reduced | 300/300 | – |
| pieces in a size cell increased | 300/300 | – |
| wrong carton count in the row | 300/300 | – |
| wrong total pieces in the row | 300/300 | – |
| gross weight below net | 300/300 | – |
| extra carton of an item not on the order | 300/300 | – |

The checks are plain arithmetic, so these rates are expected. What this part of the benchmark tests is that the reader and the reconciliation hold up on realistic lists. The orders are synthetic.

## Install

```bash
pip install "git+https://github.com/hassaanop-commits/cartonplan.git"
```

Python 3.10+, no dependencies.

## Usage

### Plan a packing list

The order is a CSV with `po, style, color` and one column per size (wide format), or `po, style, color, size, qty` (long format). Here is the forum's order:

```text
$ cartonplan plan examples/forum_order.csv --capacity 90
ctn no,ctns,po,style,color,type,S,M,L,XL,XXL,pcs/ctn,total pcs,...
1-2,2,,TEE,White,solid,90,,,,,90,180,...
3-5,3,,TEE,White,solid,,90,,,,90,270,...
6-8,3,,TEE,White,solid,,,90,,,90,270,...
9,1,,TEE,White,solid,,,,90,,90,90,...
10,1,,TEE,White,mixed,31,52,2,5,,90,90,...
11,1,,TEE,White,mixed,,,,57,24,81,81,...
11 cartons (9 solid, 2 mixed), 981 pcs packed of 981 ordered
```

That is 11 cartons, ten of them full. Keeping every size in its own carton would take 14 (`--no-mixed`).

The packing rules are set with options:

```bash
cartonplan plan order.csv --capacity 72 --capacity-style PL-044=48 \
    --ratio S:1,M:2,L:2,XL:1 --packs-per-carton 6 --max-sizes 2 \
    --dims 60x40x35 --pc-kg 0.18 --tare-kg 0.9 -o packing_list.csv
```

What each option does:
- `--capacity-style` packs a heavier style fewer to a carton.
- `--ratio` and `--packs-per-carton` pack ratio prepacks first.
- `--max-sizes` is the buyer's limit on sizes in an assorted carton.
- `--dims`, `--pc-kg` and `--tare-kg` add CBM and weights.

The summary goes to stderr:

```text
31 cartons (28 solid, 3 mixed), 2745 pcs packed of 2745 ordered
2.60 CBM: fits one 20GP (8% of its volume)
net 494.1 kg, gross 522.0 kg
```

### Check a packing list against the PO

```text
$ cartonplan check examples/factory_packing_list.csv --order examples/order.csv --capacity 90 --pc-kg 0.18
16 lines, 30 cartons, 2635 pcs
  ERROR   gap            carton numbers missing: 14, 21
  ERROR   short          4501882 / PL-044 / Navy size L: packed 172 of 192 ordered (20 short)
  ERROR   short          4501882 / TS-210 / White size M: packed 270 of 360 ordered (90 short)
  ERROR   count_mismatch line 9: cartons 15-17: 3 x 90 pcs = 270, the row's total says 360
  ERROR   overlap        line 10: carton 17 also listed on line 9
  ERROR   weight_order   line 12: carton 24: gross 10.2 kg is below net 10.8 kg
  ERROR   count_mismatch line 15: cartons 28-29: 2 x 80 pcs = 160, the row's total says 180
7 error(s), 0 warning(s)
```

The packing list needs one row per carton range: `ctn no` as `12` or `12-30` (or `ctn from` / `ctn to`), then `po`, `style`, `color`, and one column per size holding pieces **per carton**. Optional columns are checked too:
- `ctns` and `total pcs`
- `nw/ctn` and `gw/ctn`, in kg
- `length cm`, `width cm` and `height cm`

A column headed `L` is read as a size, never as a length. `--ship-tolerance 3` accepts the ±3% over/short shipment that many buyers allow. `check` exits with 1 when it finds an error (with `--strict`, on warnings too), so it can sit in a document workflow.

### Python API

```python
from cartonplan import read_order, Rules, plan_order, read_packing_list, check_packing_list

order = read_order("order.csv")
plan = plan_order(order, Rules(capacity=72, max_sizes_mixed=2, dims_cm=(60, 40, 35), pc_kg=0.18))
print(plan.cartons, plan.cbm, plan.containers())

for issue in check_packing_list(read_packing_list("factory_pl.csv"), order, capacity=72):
    print(issue.severity, issue.kind, issue.message)
```

## Limitations

- Container fit is estimated by volume, at 85% of the nominal internal volume, the share that is usually loadable with cartons. Payload limits and a real load plan (carton orientation, pallets) are not modelled.
- Cartons are planned per PO, style and colour. Styles and colours are never mixed in one carton, which is the usual buyer rule.
- The leftover search under a size limit tries every order only when there are 8 or fewer leftover sizes. Above that it uses size order.

## License

MIT
