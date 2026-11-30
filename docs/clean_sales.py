"""
clean_sales.py - Load, clean and quality-check Victorian Property Sales data.

Inputs (CC BY 4.0, Valuer-General Victoria / DTP, released 2026-09-09):
  1. houses-by-suburb-2015-2025.xlsx            (annual median house price by suburb)
  2. yearly-summary-march-quarter-2026.xlsx     (quarterly regional summary)

Symbol rules (A Guide to Property Values, Jan-Dec 2025, explanatory notes):
  ^  fewer than 10 sales in that year  -> 'low_sales' (kept, flagged)
  *  value carried forward, zero sales -> 'carried_forward' (NOT an observation)
  Prelim 2026 is a partial-year figure based on few sales -> is_prelim = 1

Outputs (in --out): sales.db (SQLite), three CSVs, qa_log.csv.
Run:  python clean_sales.py --suburb <file> --summary <file> --out <dir>
Requires: pandas, openpyxl.
"""
import argparse
import re
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd

YEARS = list(range(2015, 2026))
VALUE_COLS = [1 + 2 * i for i in range(12)]  # 12 value columns: 2015..2025, Prelim
FIRST_DATA_ROW = 5
QA = []  # (check, value)


def qa(check, value):
    QA.append((check, value))
    print(f"[QA] {check}: {value}")


def to_num(v):
    """Numbers are a mix of text and floats; '-' / blanks become NaN."""
    if isinstance(v, str):
        v = v.strip().replace(",", "")
        if v in ("", "-"):
            return np.nan
    return pd.to_numeric(v, errors="coerce")


def load_suburb(path):
    raw = pd.read_excel(path, header=None)
    hdr = raw.iloc[1]
    # Structure check: header years must sit where we expect them
    found = [hdr[c] for c in VALUE_COLS[:11]]
    assert [int(y) for y in found] == YEARS, f"Unexpected year headers: {found}"
    assert str(hdr[VALUE_COLS[11]]).strip().lower() == "prelim", "Prelim column moved"

    d = raw.iloc[FIRST_DATA_ROW:].copy()
    d = d[d[0].notna() & d[0].astype(str).str.strip().ne("")]
    d["locality"] = d[0].astype(str).str.strip().str.upper()
    qa("suburb rows loaded", len(d))
    qa("duplicate locality names", int(d["locality"].duplicated().sum()))

    recs = []
    for i, col in enumerate(VALUE_COLS):
        label = YEARS[i] if i < 11 else 2026
        is_prelim = int(i == 11)
        price = d[col].map(to_num)
        sym = d[col + 1].astype(str).str.strip()
        part = pd.DataFrame({
            "locality": d["locality"].values,
            "year": label,
            "is_prelim": is_prelim,
            "median_price": price.values,
            "symbol": sym.where(sym.isin(["^", "*"]), "").values,
        })
        recs.append(part)
    long = pd.concat(recs, ignore_index=True)

    def status(r):
        if pd.isna(r.median_price):
            return "missing"
        if r.symbol == "*":
            return "carried_forward"
        if r.symbol == "^":
            return "low_sales"
        return "ok"

    long["status"] = long.apply(status, axis=1)
    # Disambiguated names e.g. 'HILLSIDE (MELTON)' -> base name + council
    m = long["locality"].str.extract(r"^(.*?)\s*\((.*)\)$")
    long["locality_base"] = m[0].fillna(long["locality"])
    long["council_hint"] = m[1]
    # Usable for the price index = observed, not low-sales, not preliminary
    long["use_in_index"] = ((long.status == "ok") & (long.is_prelim == 0)).astype(int)

    qa("suburb names with council suffix", int(long.loc[long.council_hint.notna(), "locality"].nunique()))
    for s, n in long.groupby("status").size().items():
        qa(f"cells status={s}", int(n))
    prelim = long[long.is_prelim == 1]
    qa("prelim cells flagged low_sales", int((prelim.status == "low_sales").sum()))
    qa("index-eligible cells", int(long.use_in_index.sum()))
    # Sanity: implausible prices
    bad = long[(long.median_price < 20_000) | (long.median_price > 20_000_000)]
    qa("implausible price values (<20k or >20m)", len(bad))
    # Large year-on-year swings among annual (non-prelim) values
    ann = long[long.is_prelim == 0].sort_values(["locality", "year"]).copy()
    ann["yoy"] = ann.groupby("locality")["median_price"].pct_change()
    ann["swing"] = (ann.yoy.abs() > 0.40) & ann.median_price.notna()
    qa("annual YoY swings >40% (review)", int(ann.swing.sum()))
    qa("  of which involve a low_sales cell", int((ann.swing & (ann.status == "low_sales")).sum()))
    long = long.merge(ann[["locality", "year", "yoy", "swing"]], on=["locality", "year"], how="left")
    return long


QTR = re.compile(r"^(Jan-Mar|Apr-Jun|Jul-Sep|Oct-Dec)$")
REGIONS = {"COUNTRY VICTORIA", "MELBOURNE METROPOLITAN", "VICTORIA"}
# Column map confirmed against the file: units/vacant % change sit in merged cells
COLS = {
    "house": (3, 4, 5),
    "unit": (6, 7, 9),
    "vacant_block": (10, 11, 13),
}


def load_summary(path):
    raw = pd.read_excel(path, header=None)
    region, rows = None, []
    for _, r in raw.iterrows():
        c0 = str(r[0]).strip().upper() if pd.notna(r[0]) else ""
        # Region title cells may carry extra words; match by prefix
        for reg in sorted(REGIONS, key=len, reverse=True):
            if c0.startswith(reg):
                region = reg.title()
                break
        label = str(r[1]).strip() if pd.notna(r[1]) else ""
        if region and QTR.match(label) and pd.notna(r[2]):
            for ptype, (cs, cm, cc) in COLS.items():
                rows.append({
                    "region": region,
                    "quarter": label,
                    "year": int(r[2]),
                    "property_type": ptype,
                    "n_sales": to_num(r[cs]),
                    "median_price": to_num(r[cm]),
                    "pct_change_reported": to_num(r[cc]),
                })
    out = pd.DataFrame(rows)
    qa("summary rows (region x quarter x type)", len(out))
    qa("summary regions", ", ".join(sorted(out.region.unique())))
    qa("summary quarters", f"{out.year.min()}-{out.year.max()}, {out[['year','quarter']].drop_duplicates().shape[0]} distinct")
    # Recompute change and compare with the reported value
    out["qkey"] = out.year * 10 + out.quarter.map({"Jan-Mar": 1, "Apr-Jun": 2, "Jul-Sep": 3, "Oct-Dec": 4})
    out = out.sort_values(["region", "property_type", "qkey"])
    out["pct_change_calc"] = out.groupby(["region", "property_type"])["median_price"].pct_change() * 100
    diff = (out.pct_change_calc - out.pct_change_reported).abs()
    qa("reported vs recomputed % change differs by >0.6 pts", int((diff > 0.6).sum()))
    return out.drop(columns="qkey")


def cross_check(sub, summ):
    """Compare suburb-file Prelim 2026 volatility with regional context (info only)."""
    ann25 = sub[(sub.year == 2025) & (sub.is_prelim == 0) & sub.median_price.notna()]
    qa("suburbs with a 2025 median", len(ann25))
    qa("median of suburb 2025 medians", float(ann25.median_price.median()))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--suburb", required=True)
    ap.add_argument("--summary", required=True)
    ap.add_argument("--out", default="output")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    sub = load_suburb(a.suburb)
    summ = load_summary(a.summary)
    cross_check(sub, summ)

    sub.to_csv(out / "suburb_median_house_long.csv", index=False)
    summ.to_csv(out / "regional_quarterly_long.csv", index=False)
    pd.DataFrame(QA, columns=["check", "value"]).to_csv(out / "qa_log.csv", index=False)
    with sqlite3.connect(out / "sales.db") as con:
        sub.to_sql("suburb_median_house", con, if_exists="replace", index=False)
        summ.to_sql("regional_quarterly", con, if_exists="replace", index=False)
        pd.DataFrame(QA, columns=["check", "value"]).to_sql("qa_log", con, if_exists="replace", index=False)
    print(f"\nWrote outputs to {out.resolve()}")


if __name__ == "__main__":
    main()
