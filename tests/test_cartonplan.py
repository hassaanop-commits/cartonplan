import json
from collections import OrderedDict
from pathlib import Path

import pytest

from cartonplan import Order, Rules, check_packing_list, parse_ratio, plan_order, read_order, read_packing_list
from cartonplan.cli import main, to_csv

EX = Path(__file__).resolve().parent.parent / "examples"


def order_of(sizes: dict, style="T1", color="Black", po="P1") -> Order:
    o = Order()
    for s, q in sizes.items():
        o.add(po, style, color, s, q)
    return o


def test_forum_example_fills_cartons():
    # 211 S, 322 M, 272 L, 152 XL, 24 XXL into full 90-piece cartons
    o = order_of({"S": 211, "M": 322, "L": 272, "XL": 152, "XXL": 24})
    p = plan_order(o, Rules(90))
    assert p.pcs == 981 and p.cartons == p.lower_bound == 11
    assert all(l.pcs_per_carton == 90 for l in p.lines[:-1])
    nums = [n for l in p.lines for n in range(l.first, l.last + 1)]
    assert nums == list(range(1, 12))


def test_no_mixed_keeps_sizes_apart():
    o = order_of({"S": 100, "M": 100})
    p = plan_order(o, Rules(90, allow_mixed=False))
    assert p.cartons == 4 and all(len(l.pcs) == 1 for l in p.lines)


def test_max_sizes_respected_and_searched():
    o = order_of({"S": 50, "M": 50, "L": 50, "XL": 50})
    p = plan_order(o, Rules(100, max_sizes_mixed=2))
    assert all(len(l.pcs) <= 2 for l in p.lines) and p.pcs == 200 and p.cartons == 2


def test_ratio_prepacks():
    o = order_of({"S": 130, "M": 250, "L": 250, "XL": 130})
    p = plan_order(o, Rules(60, ratio=parse_ratio("S:1,M:2,L:2,XL:1"), packs_per_carton=10))
    ratio = [l for l in p.lines if l.kind == "ratio"]
    assert ratio and ratio[0].pcs == OrderedDict([("S", 10), ("M", 20), ("L", 20), ("XL", 10)])
    assert ratio[0].cartons == 12 and p.pcs == 760


def test_parse_ratio_errors():
    with pytest.raises(ValueError):
        parse_ratio("S1,M2")
    with pytest.raises(ValueError):
        parse_ratio("S:0")


def test_weights_cbm_and_containers():
    o = order_of({"M": 180})
    p = plan_order(o, Rules(90, dims_cm=(60, 40, 35), pc_kg=0.2, tare_kg=1.0))
    assert p.lines[0].net_kg == 18.0 and p.lines[0].gross_kg == 19.0
    assert abs(p.cbm - 2 * 0.084) < 1e-9 and p.containers()["20GP"] == 1


def test_read_order_wide_and_long():
    wide = read_order(EX / "order.csv")
    assert wide.total == 2745 and list(wide.lines[("4501882", "TS-210", "Black")]) == ["S", "M", "L", "XL", "XXL"]
    long_ = read_order(text="style,color,size,qty\nA,Red,M,10\nA,Red,L,5\nA,Red,M,2\n")
    assert long_.lines[("", "A", "Red")] == OrderedDict([("M", 12), ("L", 5)])
    with pytest.raises(ValueError):
        read_order(text="style,color,size,qty\nA,Red,M,ten\n")


def test_roundtrip_plan_then_check_is_clean():
    o = read_order(EX / "order.csv")
    p = plan_order(o, Rules(90, dims_cm=(60, 40, 35), pc_kg=0.18, tare_kg=0.9))
    lines = read_packing_list(text=to_csv(p.lines))
    assert check_packing_list(lines, o, capacity=90, pc_kg=0.18) == []


def test_size_L_is_a_size_not_a_length():
    lines = read_packing_list(text="ctn no,style,color,S,M,L\n1-2,A,Red,,,30\n")
    assert lines[0].pcs == OrderedDict([("L", 30)]) and lines[0].dims_cm is None


def test_factory_list_findings():
    kinds = [i.kind for i in check_packing_list(read_packing_list(EX / "factory_packing_list.csv"),
                                                read_order(EX / "order.csv"), capacity=90, pc_kg=0.18)]
    for k in ("gap", "overlap", "short", "weight_order", "count_mismatch"):
        assert k in kinds


def test_checks_individually():
    base = "ctn no,ctns,style,color,M,total pcs,nw/ctn,gw/ctn\n"
    o = order_of({"M": 300}, po="")
    ok = base + "1-3,3,T1,Black,90,270,18,19\n4,1,T1,Black,30,30,6,7\n"
    assert check_packing_list(read_packing_list(text=ok), o, capacity=90) == []
    over = base + "1-3,3,T1,Black,100,300,20,21\n"
    assert {i.kind for i in check_packing_list(read_packing_list(text=over), o, capacity=90)} == {"over_capacity"}
    tol = base + "1-3,3,T1,Black,90,270,18,19\n4,1,T1,Black,25,25,5,6\n"
    assert [i.kind for i in check_packing_list(read_packing_list(text=tol), o)] == ["short"]
    assert check_packing_list(read_packing_list(text=tol), o, ship_tol_pct=3) == []
    part = base + "1,1,T1,Black,40,40,8,9\n2,1,T1,Black,40,40,8,9\n3,1,T1,Black,40,40,8,9\n"
    assert "underfilled" in [i.kind for i in check_packing_list(read_packing_list(text=part), capacity=90)]


def test_cli(tmp_path, capsys):
    out = tmp_path / "pl.csv"
    assert main(["plan", str(EX / "order.csv"), "--capacity", "90", "--dims", "60x40x35", "--pc-kg", "0.18", "-o", str(out)]) == 0
    assert main(["check", str(out), "--order", str(EX / "order.csv"), "--capacity", "90"]) == 0
    assert main(["check", str(EX / "factory_packing_list.csv"), "--order", str(EX / "order.csv")]) == 1
    capsys.readouterr()
    assert main(["plan", str(EX / "order.csv"), "--capacity", "90", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["cartons"] == 31
    assert main(["plan", str(EX / "order.csv"), "--capacity", "90", "--ratio", "S:1"]) == 2
    assert main(["check", str(EX / "missing.csv")]) == 2
