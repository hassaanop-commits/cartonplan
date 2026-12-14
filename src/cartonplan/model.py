"""Orders, packing rules and carton lines."""

from __future__ import annotations

import csv
import io
import re
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path

Key = tuple[str, str, str]  # (po, style, color)


@dataclass
class Order:
    """Quantities per (po, style, color), each an ordered {size: qty}."""
    lines: "OrderedDict[Key, OrderedDict[str, int]]" = field(default_factory=OrderedDict)

    def add(self, po: str, style: str, color: str, size: str, qty: int) -> None:
        sizes = self.lines.setdefault((po, style, color), OrderedDict())
        sizes[size] = sizes.get(size, 0) + qty

    @property
    def total(self) -> int:
        return sum(sum(s.values()) for s in self.lines.values())


def _sniff_rows(text: str) -> list[dict]:
    try:
        dialect = csv.Sniffer().sniff(text[:2048], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    rows = list(csv.DictReader(io.StringIO(text), dialect=dialect))
    return [{(k or "").strip().lower(): (v or "").strip() for k, v in r.items()} for r in rows]


def _int(v: str, what: str) -> int:
    s = v.replace(",", "").strip()
    if not s:
        return 0
    if not re.fullmatch(r"\d+(\.0+)?", s):
        raise ValueError(f"{what}: {v!r} is not a whole number")
    return int(float(s))


ID_COLS = {"po", "po no", "po number", "order", "style", "style no", "article", "color", "colour", "color name", "size", "qty", "quantity", "pcs"}


def read_order(path: str | Path | None = None, *, text: str | None = None) -> Order:
    """Long format (po, style, color, size, qty) or wide format
    (po, style, color, then one column per size)."""
    if text is None:
        text = Path(path).read_text(encoding="utf-8-sig")
    rows = _sniff_rows(text)
    if not rows:
        raise ValueError("order file is empty")
    cols = list(rows[0].keys())

    def pick(*names, required=True):
        for n in names:
            if n in cols:
                return n
        if required:
            raise ValueError(f"order needs a column named one of {names}")
        return None

    c_po = pick("po", "po no", "po number", "order", required=False)
    c_style = pick("style", "style no", "article")
    c_color = pick("color", "colour", "color name", required=False)
    c_size = pick("size", required=False)
    c_qty = pick("qty", "quantity", "pcs", required=False)
    order = Order()
    if c_size and c_qty:
        for r in rows:
            q = _int(r[c_qty], f"qty for {r[c_style]} {r[c_size]}")
            if q:
                order.add(r.get(c_po, "") if c_po else "", r[c_style], r.get(c_color, "") if c_color else "", r[c_size], q)
    else:
        size_cols = [c for c in cols if c and c not in ID_COLS and not c.startswith(("total", "remark", "note"))]
        if not size_cols:
            raise ValueError("no size columns found (use long format with size and qty columns, or one column per size)")
        for r in rows:
            for s in size_cols:
                q = _int(r[s], f"{r[c_style]} size {s}")
                if q:
                    order.add(r.get(c_po, "") if c_po else "", r[c_style], r.get(c_color, "") if c_color else "", s.upper(), q)
    if not order.lines:
        raise ValueError("order has no quantities")
    return order


@dataclass
class CartonLine:
    """A run of identical cartons: numbers first..last, each holding ``pcs``."""
    first: int
    last: int
    po: str
    style: str
    color: str
    pcs: "OrderedDict[str, int]"  # per carton
    kind: str = "solid"           # solid | ratio | mixed
    net_kg: float | None = None   # per carton
    gross_kg: float | None = None
    dims_cm: tuple[float, float, float] | None = None
    line: int = 0                 # source line when read from a file
    stated_ctns: int | None = None  # what the file's own carton-count column says
    stated_total: int | None = None  # what the file's own total-pcs column says

    @property
    def label(self) -> str:
        return f"carton {self.first}" if self.first == self.last else f"cartons {self.first}-{self.last}"

    @property
    def cartons(self) -> int:
        return self.last - self.first + 1

    @property
    def pcs_per_carton(self) -> int:
        return sum(self.pcs.values())

    @property
    def total_pcs(self) -> int:
        return self.cartons * self.pcs_per_carton

    @property
    def cbm(self) -> float | None:
        if not self.dims_cm:
            return None
        l, w, h = self.dims_cm
        return self.cartons * l * w * h / 1_000_000

    @property
    def key(self) -> Key:
        return (self.po, self.style, self.color)


_RANGE = re.compile(r"^\s*(\d+)\s*(?:[-–to]+\s*(\d+))?\s*$", re.I)
PL_FIXED = {"ctn", "ctn no", "carton", "carton no", "cartons", "from", "to", "ctn from", "ctn to", "no of ctns", "ctns",
            "pcs/ctn", "pcs per ctn", "total", "total pcs", "nw", "gw", "n.w", "g.w", "nw/ctn", "gw/ctn", "net kg", "gross kg",
            "length cm", "width cm", "height cm", "length", "width", "height", "dims", "cbm", "type", "remarks"}


def read_packing_list(path: str | Path | None = None, *, text: str | None = None) -> list[CartonLine]:
    """A packing list with one row per carton range: carton numbers
    (``ctn no`` like ``1-23``, or ``ctn from``/``ctn to``), po, style, color,
    then one column per size holding pieces *per carton*. Optional ``nw/ctn``,
    ``gw/ctn`` (kg) and ``length cm``/``width cm``/``height cm`` columns are
    checked too. (Plain ``L`` is read as a size, not a length.)"""
    if text is None:
        text = Path(path).read_text(encoding="utf-8-sig")
    rows = _sniff_rows(text)
    if not rows:
        raise ValueError("packing list is empty")
    cols = list(rows[0].keys())
    size_cols = [c for c in cols if c and c not in PL_FIXED and c not in ID_COLS]
    out: list[CartonLine] = []
    for n, r in enumerate(rows, start=2):
        if "ctn from" in r or "from" in r:
            a = r.get("ctn from") or r.get("from") or ""
            b = r.get("ctn to") or r.get("to") or a
            rng = f"{a}-{b}"
        else:
            rng = r.get("ctn no") or r.get("carton no") or r.get("ctn") or r.get("carton") or ""
        m = _RANGE.match(rng)
        if not m:
            if not any(r.values()):
                continue
            if any((r.get(k) or "").lower().startswith("total") for k in cols):
                continue  # totals row
            raise ValueError(f"line {n}: carton numbers {rng!r} not understood (use 12 or 12-30)")
        first = int(m.group(1))
        last = int(m.group(2) or first)
        pcs = OrderedDict((s.upper(), _int(r[s], f"line {n} size {s}")) for s in size_cols if (r.get(s) or "").strip())
        pcs = OrderedDict((k, v) for k, v in pcs.items() if v)

        def num(*names):
            for k in names:
                if (r.get(k) or "").strip():
                    return float(r[k].replace(",", ""))
            return None

        dims = None
        L, W, H = num("length cm", "length"), num("width cm", "width"), num("height cm", "height")
        if L and W and H:
            dims = (L, W, H)
        sc, st = num("ctns", "no of ctns", "cartons"), num("total pcs", "total")
        out.append(CartonLine(first, last, r.get("po") or r.get("po no") or "", r.get("style") or r.get("style no") or "",
                              r.get("color") or r.get("colour") or "", pcs, (r.get("type") or "").lower() or "solid",
                              num("nw/ctn", "nw", "n.w", "net kg"), num("gw/ctn", "gw", "g.w", "gross kg"), dims, n,
                              None if sc is None else int(sc), None if st is None else int(st)))
    return out
