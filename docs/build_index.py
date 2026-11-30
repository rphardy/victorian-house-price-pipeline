"""
build_index.py - Chain-linked house price index by SA2 (and LGA, and Victoria).

Why this method: the public data are suburb *medians* (no unit-record sales or
sales counts per suburb), so a true stratified or repeat-sales index cannot be
built. Instead this is a matched-pair 'median of suburb relatives' index:

  1. For each suburb and year t, take log(median_t / median_t-1) ONLY if both
     years are 'ok' (use_in_index = 1: observed, >=10 sales, not carried forward,
     not preliminary).
  2. For each area (SA2 / LGA) and year, take the median of its suburbs' log
     changes. Require at least MIN_N suburbs (LGA 3, SA2 1 with a confidence
     grade); otherwise the chain breaks.
  3. Chain: index_2015 = 100, index_t = index_t-1 * exp(median log change).

This is an illustrative market-movement indicator, NOT a statutory indexation
factor. Prelim 2026 is excluded by construction.

Inputs : suburb_median_house_long.csv (clean_sales.py), suburb_geography.csv
         (spatial_join.py)
Outputs: sa2_index.csv, sa2_index_summary.csv, lga_index.csv, state_index.csv,
         index_qa.csv  (and tables in --db if given)
Run    : python build_index.py --suburbs <csv> --geo <csv> --out <dir> [--db sales.db]
"""
import argparse
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd

YEARS = list(range(2015, 2026))
MIN_N = 3          # LGA / state: minimum suburbs contributing to an area-year change
MIN_N_SA2 = 1      # SA2 is small (often 1-2 suburbs): allow n>=1 but grade confidence
HIGH_N = 5         # confidence tiers use the smallest n in any year:
                   #   High >=5, Medium 3-4, Low 1-2 (chain complete), None = chain breaks
QA = []


def qa(k, v):
    QA.append((k, v))
    print(f"[QA] {k}: {v}")


def relatives(sub):
    d = sub[sub.is_prelim == 0][["locality", "year", "median_price", "use_in_index"]].copy()
    d = d.sort_values(["locality", "year"])
    g = d.groupby("locality")
    d["prev_p"], d["prev_ok"], d["prev_year"] = g.median_price.shift(1), g.use_in_index.shift(1), g.year.shift(1)
    ok = (d.use_in_index == 1) & (d.prev_ok == 1) & (d.year - d.prev_year == 1)
    d["lr"] = np.where(ok, np.log(d.median_price / d.prev_p), np.nan)
    return d[d.lr.notna()][["locality", "year", "lr"]]


def build(rel, geo, keys, min_n=MIN_N):
    """rel: suburb log relatives; geo: locality -> keys. Returns long index table."""
    r = rel.merge(geo[["locality"] + keys], on="locality", how="inner")
    agg = (r.groupby(keys + ["year"]).lr.agg(med_lr="median", n_suburbs="count").reset_index())
    rows = []
    for k, grp in geo.groupby(keys):
        k = k if isinstance(k, tuple) else (k,)
        a = agg.set_index(keys + ["year"]) if False else agg
        sel = a
        for kc, kv in zip(keys, k):
            sel = sel[sel[kc] == kv]
        sel = sel.set_index("year")
        idx = 100.0
        rows.append({**dict(zip(keys, k)), "year": 2015, "n_suburbs": np.nan, "med_lr": np.nan, "index": 100.0})
        for y in YEARS[1:]:
            n = int(sel.n_suburbs.get(y, 0)) if y in sel.index else 0
            m = sel.med_lr.get(y, np.nan) if y in sel.index else np.nan
            idx = idx * np.exp(m) if (n >= min_n and not np.isnan(idx)) else np.nan
            rows.append({**dict(zip(keys, k)), "year": y, "n_suburbs": n, "med_lr": m, "index": idx})
    return pd.DataFrame(rows)


def summarise(ix, geo, keys, names):
    out = []
    for k, g in ix.groupby(keys):
        g = g.sort_values("year")
        last = g[g.year == 2025]["index"].iloc[0]
        chain = bool(g["index"].notna().all())
        nmin = g[g.year > 2015].n_suburbs.min()
        covered = int(g["index"].notna().sum())
        k = k if isinstance(k, tuple) else (k,)
        sel = geo
        for kc, kv in zip(keys, k):
            sel = sel[sel[kc] == kv]
        conf = "None" if not chain else ("High" if nmin >= HIGH_N else ("Medium" if nmin >= 3 else "Low"))
        out.append({**dict(zip(keys, k)),
                    **{n: sel[n].iloc[0] for n in names},
                    "n_suburbs_total": len(sel),
                    "n_split_suburbs": int(sel.split_suburb.fillna(0).sum()),
                    "years_covered": covered, "chain_complete": chain,
                    "min_n_suburbs": nmin, "index_2025": last,
                    "growth_2015_25_pct": (last / 100 - 1) * 100 if chain else np.nan,
                    "cagr_pct": ((last / 100) ** (1 / 10) - 1) * 100 if chain else np.nan,
                    "confidence": conf})
    return pd.DataFrame(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--suburbs", required=True)
    ap.add_argument("--geo", required=True)
    ap.add_argument("--out", default="output")
    ap.add_argument("--db")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    sub = pd.read_csv(a.suburbs)
    geo = pd.read_csv(a.geo)
    geo = geo[geo.sal_code.notna() & geo.sa2_code.notna()].copy()
    geo["sa2_code"] = geo.sa2_code.astype(int).astype(str)
    geo["lga_code"] = geo.lga_code.astype(int).astype(str)
    qa("suburbs with geography (matched)", len(geo))

    rel = relatives(sub)
    qa("suburb-year log relatives (both years ok)", len(rel))
    qa("possible suburb-year pairs (matched suburbs x 10)", len(geo) * 10)
    rel_geo = rel.merge(geo[["locality"]], on="locality")
    qa("share of possible pairs usable", f"{len(rel_geo) / (len(geo) * 10):.1%}")

    # SA2 index (main) and sensitivity without split suburbs
    sa2 = build(rel, geo, ["sa2_code"], MIN_N_SA2)
    names = geo.drop_duplicates("sa2_code").set_index("sa2_code").sa2_name
    sa2["sa2_name"] = sa2.sa2_code.map(names)
    summ = summarise(sa2, geo, ["sa2_code"], ["sa2_name"])
    qa("SA2s with at least one matched suburb", len(summ))
    for c, n in summ.confidence.value_counts().items():
        qa(f"SA2 confidence = {c}", int(n))
    qa("SA2s with complete 2015-2025 chain (n>=1)", int(summ.chain_complete.sum()))

    geo_ns = geo[geo.split_suburb.fillna(0) == 0]
    sa2_ns = build(rel, geo_ns, ["sa2_code"], MIN_N_SA2)
    cmp_ = (sa2[sa2.year == 2025][["sa2_code", "index"]]
            .merge(sa2_ns[sa2_ns.year == 2025][["sa2_code", "index"]], on="sa2_code", suffixes=("", "_nosplit")))
    cmp_ = cmp_.dropna()
    qa("sensitivity: SA2s complete both ways", len(cmp_))
    qa("sensitivity: SA2s where excluding split suburbs moves 2025 index by >5 points",
       int(((cmp_["index"] - cmp_["index_nosplit"]).abs() > 5).sum()))

    # LGA and Victoria indices (more suburbs per area -> more robust)
    lga = build(rel, geo, ["lga_code"])
    lga["lga_name"] = lga.lga_code.map(geo.drop_duplicates("lga_code").set_index("lga_code").lga_name)
    geo["state"] = "Victoria"
    vic = build(rel, geo, ["state"])
    v25 = vic[vic.year == 2025]["index"].iloc[0]
    qa("Victoria index 2025 (median of suburb relatives, 2015=100)", round(v25, 1))
    qa("Victoria growth 2015-25 per this index", f"{v25 - 100:.1f}%")
    qa("Published statewide median house growth 2015-25 (Guide to Property Values 2025)", "52% (sales-weighted; this index is equal-weight by suburb, so not directly comparable)")
    ls = summarise(lga, geo, ["lga_code"], ["lga_name"])
    qa("LGAs with complete chain", f"{int(ls.chain_complete.sum())} of {len(ls)}")

    sa2.to_csv(out / "sa2_index.csv", index=False)
    summ.to_csv(out / "sa2_index_summary.csv", index=False)
    lga.to_csv(out / "lga_index.csv", index=False)
    vic.to_csv(out / "state_index.csv", index=False)
    qdf = pd.DataFrame(QA, columns=["check", "value"])
    qdf.to_csv(out / "index_qa.csv", index=False)
    if a.db:
        with sqlite3.connect(a.db) as con:
            for n, d in [("sa2_index", sa2), ("sa2_index_summary", summ), ("lga_index", lga),
                         ("state_index", vic), ("index_qa", qdf)]:
                d.to_sql(n, con, if_exists="replace", index=False)
    print(f"\nWrote outputs to {out.resolve()}")


if __name__ == "__main__":
    main()
