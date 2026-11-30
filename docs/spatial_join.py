"""
spatial_join.py - Assign each sales suburb to an ABS SA2 and a 2025 LGA.

Inputs
  --db      sales.db produced by clean_sales.py (table suburb_median_house)
  --sal     SAL_2021_AUST_GDA2020.shp   (ASGS Ed.3 Suburbs and Localities)
  --sa2     SA2_2021_AUST_GDA2020.shp   (ASGS Ed.3 SA2)
  --lga     LGA_2025_AUST_GDA2020.shp   (LGA 2025)
Outputs (in --out): suburb_geography.csv, unmatched_suburbs.csv, spatial_qa.csv,
and tables suburb_geography / spatial_qa added to the --db SQLite file.

Method
  1. Keep Victoria (STE_CODE21 == '2'), repair geometries, project to an
     equal-area CRS (GDA94 Australian Albers, EPSG:3577; the ~1.8 m GDA94/GDA2020
     difference is irrelevant for area shares).
  2. Overlay SAL x SA2 and SAL x LGA. Each suburb is assigned the SA2 / LGA with
     the largest overlapping area ('dominant'); the share is stored so split
     suburbs can be flagged.
  3. Match sales names to SAL names: exact -> unique base name -> base name plus
     the council hint in brackets, e.g. 'HILLSIDE (MELTON)'.
Note: sales suburbs come from Valuer-General (LASSI) boundaries, not ABS SAL,
so some unmatched names are expected and are reported, not hidden.
"""
import argparse
import re
import sqlite3
from pathlib import Path

import pandas as pd

AREA_CRS = "EPSG:3577"
SPLIT_THRESHOLD = 0.60  # dominant share below this => 'split_suburb'


# ---------- name handling (pure pandas; no geo libraries needed) ----------
def norm(s):
    s = re.sub(r"\s+", " ", str(s).upper().strip())
    return s.replace("’", "'")


def base_name(s):
    """'HILLSIDE (MELTON)' -> 'HILLSIDE'."""
    return norm(re.sub(r"\s*\(.*?\)\s*$", "", str(s)))


def council_key(s):
    """Reduce council names to a comparable token set."""
    s = norm(s)
    for w in ("GREATER ", "CITY OF ", "SHIRE OF ", "RURAL CITY OF ", " (C)", " (S)",
              " (RC)", " CITY", " SHIRE", " RURAL", " BOROUGH"):
        s = s.replace(w, " ")
    return re.sub(r"[^A-Z ]", "", s).strip()


def council_matches(hint, lga_name):
    if not hint or pd.isna(hint) or not lga_name or pd.isna(lga_name):
        return False
    h, l = council_key(hint), council_key(lga_name)
    return h == l or h in l or l in h


def match_names(sales_names, sal_tbl):
    """sales_names: Series of locality strings (uppercase, maybe '(COUNCIL)').
    sal_tbl: DataFrame with sal_code, sal_name, lga_name (dominant LGA).
    Returns DataFrame: locality, sal_code, sal_name, match_method."""
    sal = sal_tbl.copy()
    sal["n_full"] = sal.sal_name.map(norm)
    sal["n_base"] = sal.sal_name.map(base_name)
    full_idx = sal.groupby("n_full")
    base_idx = sal.groupby("n_base")
    rows = []
    for loc in sales_names.unique():
        full, base = norm(loc), base_name(loc)
        hint = None
        m = re.search(r"\((.*?)\)\s*$", str(loc))
        if m:
            hint = m.group(1)
        pick, how = None, "unmatched"
        if full in full_idx.groups and len(full_idx.get_group(full)) == 1:
            pick, how = full_idx.get_group(full).iloc[0], "exact"
        elif base in base_idx.groups:
            cand = base_idx.get_group(base)
            if len(cand) == 1 and hint is None:
                pick, how = cand.iloc[0], "base_unique"
            else:
                ok = cand[cand.lga_name.map(lambda x: council_matches(hint, x))] if hint else cand.iloc[0:0]
                if len(ok) == 1:
                    pick, how = ok.iloc[0], "base_plus_council"
                elif len(cand) == 1:
                    pick, how = cand.iloc[0], "base_unique_council_mismatch"
                else:
                    how = "ambiguous"
        rows.append({"locality": loc,
                     "sal_code": None if pick is None else pick.sal_code,
                     "sal_name": None if pick is None else pick.sal_name,
                     "match_method": how})
    return pd.DataFrame(rows)


# ---------- spatial part ----------
def load_vic(path, code_field, name_field, rename):
    import geopandas as gpd
    g = gpd.read_file(path)
    if "STE_CODE21" in g.columns:
        g = g[g["STE_CODE21"].astype(str) == "2"]
    g = g[[code_field, name_field, "geometry"]].rename(columns=rename)
    g = g[g.geometry.notna() & ~g.geometry.is_empty].copy()
    g["geometry"] = g.geometry.make_valid()
    return g.to_crs(AREA_CRS)


def dominant(sal, other, code, name, prefix):
    """For each SAL, the polygon in `other` with the largest overlap."""
    import geopandas as gpd
    inter = gpd.overlay(sal[["sal_code", "geometry"]], other, how="intersection", keep_geom_type=True)
    inter["a"] = inter.geometry.area
    tot = inter.groupby("sal_code")["a"].transform("sum")
    inter["share"] = inter["a"] / tot
    top = inter.sort_values("a", ascending=False).drop_duplicates("sal_code")
    n = inter.groupby("sal_code").size().rename(f"{prefix}_n_overlapping")
    top = top.set_index("sal_code").join(n)
    out = top[[code, name, "share", f"{prefix}_n_overlapping"]].rename(
        columns={"share": f"{prefix}_dominance"})
    return out.reset_index()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--sal", required=True)
    ap.add_argument("--sa2", required=True)
    ap.add_argument("--lga", required=True)
    ap.add_argument("--out", default="output")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    qa = []

    def log(k, v):
        qa.append((k, v))
        print(f"[QA] {k}: {v}")

    sal = load_vic(a.sal, "SAL_CODE21", "SAL_NAME21", {"SAL_CODE21": "sal_code", "SAL_NAME21": "sal_name"})
    sa2 = load_vic(a.sa2, "SA2_CODE21", "SA2_NAME21", {"SA2_CODE21": "sa2_code", "SA2_NAME21": "sa2_name"})
    lga = load_vic(a.lga, "LGA_CODE25", "LGA_NAME25", {"LGA_CODE25": "lga_code", "LGA_NAME25": "lga_name"})
    log("Victorian SAL / SA2 / LGA polygons", f"{len(sal)} / {len(sa2)} / {len(lga)}")

    d_sa2 = dominant(sal, sa2, "sa2_code", "sa2_name", "sa2")
    d_lga = dominant(sal, lga, "lga_code", "lga_name", "lga")
    sal_tbl = (sal[["sal_code", "sal_name"]].drop_duplicates()
               .merge(d_sa2, on="sal_code", how="left").merge(d_lga, on="sal_code", how="left"))
    log("SAL polygons with an SA2 / LGA assigned", f"{sal_tbl.sa2_code.notna().sum()} / {sal_tbl.lga_code.notna().sum()}")

    with sqlite3.connect(a.db) as con:
        loc = pd.read_sql("select distinct locality from suburb_median_house", con)["locality"]
    m = match_names(loc, sal_tbl)
    geo = m.merge(sal_tbl.drop(columns="sal_name"), on="sal_code", how="left")
    geo["split_suburb"] = (geo.sa2_dominance < SPLIT_THRESHOLD).astype("Int64")

    for k, n in geo.match_method.value_counts().items():
        log(f"match method = {k}", int(n))
    matched = geo[geo.sal_code.notna()]
    log("sales suburbs matched to an SAL", f"{len(matched)} of {len(geo)}")
    log("suburbs flagged split (dominant SA2 share < 60%)", int(geo.split_suburb.fillna(0).sum()))
    log("two sales suburbs mapped to the same SAL", int(matched.sal_code.duplicated().sum()))

    # Council-suffix check promised in the plan: hint vs 2025 LGA
    hint = geo.locality.str.extract(r"\((.*?)\)\s*$")[0]
    has = hint.notna() & geo.lga_name.notna()
    mism = has & ~pd.Series([council_matches(h, l) for h, l in zip(hint, geo.lga_name)], index=geo.index)
    log("council-suffixed suburbs checked / mismatching 2025 LGA", f"{int(has.sum())} / {int(mism.sum())}")

    geo.to_csv(out / "suburb_geography.csv", index=False)
    geo[geo.sal_code.isna()].to_csv(out / "unmatched_suburbs.csv", index=False)
    qdf = pd.DataFrame(qa, columns=["check", "value"])
    qdf.to_csv(out / "spatial_qa.csv", index=False)
    with sqlite3.connect(a.db) as con:
        geo.to_sql("suburb_geography", con, if_exists="replace", index=False)
        qdf.to_sql("spatial_qa", con, if_exists="replace", index=False)
        con.execute("drop view if exists suburb_median_house_geo")
        con.execute("""create view suburb_median_house_geo as
                       select s.*, g.sal_code, g.sa2_code, g.sa2_name, g.lga_code, g.lga_name,
                              g.sa2_dominance, g.split_suburb, g.match_method
                       from suburb_median_house s left join suburb_geography g using (locality)""")
    print(f"\nWrote outputs to {out.resolve()}")


if __name__ == "__main__":
    main()
