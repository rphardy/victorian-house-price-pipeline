README

# Victorian house price movements by area: a data-quality-first pipeline

A reproducible Python + SQL + Power BI project that cleans public Victorian property sales statistics, assigns suburbs to ABS statistical areas, and builds an **illustrative** chain-linked house price index by SA2 and LGA, with data quality made visible at every step.

> **Not an indexation factor.** The public data are suburb *medians*, not unit-record sales. The index below is a market-movement indicator for demonstrating method and data-quality practice. It is not a statutory valuation or indexation product.

## Questions the project answers

1. How have median house prices moved by area from 2015 to 2025?
2. How reliable is each number? (sales volumes, flags, boundary matching, how many suburbs sit behind each estimate)

## Dashboard

![Overview](docs/overview.png)
![Trends](docs/trends.png)
![Data quality](docs/data_quality.png)
![Methods and caveats](docs/methods.png)

## Repository contents

| Path | What it is |
|---|---|
| `clean_sales.py`, `spatial_join.py`, `build_index.py` | The three pipeline stages |
| `ProjDash.pdf` | Power BI report (see the refresh note below) |
| `sample_output/` | Small CSV outputs: SA2, LGA and Victoria indexes, plus QA logs |
| `docs/` | Dashboard screenshots |
| `requirements.txt` | Python packages |

## Data sources

| | Suburb time series | Quarterly regional summary |
|---|---|---|
| Dataset | Victorian Property Sales Report: median house by suburb time series | Victorian Property Sales Report: yearly summary |
| Package ID | `a0eab9e7-4143-47ee-99a6-27341dc52651` | `aa682994-163d-4fcb-84ee-d2af552ce708` |
| Period | 1 Jan 2015 to 31 Dec 2025, plus preliminary 2026 | 1 Oct 2024 to 31 Mar 2026 |
| Released | 9 September 2026 | 9 September 2026 |
| Source format | XLSX | XLS (re-saved as XLSX in Excel, values unchanged) |
| Licence | CC BY 4.0 | CC BY 4.0 |
| Used for | Suburb-level index | Regional cross-check |

Symbol definitions come from the explanatory notes of *A Guide to Property Values, January to December 2025* (Valuer-General Victoria).

**Boundaries (ABS ASGS, CC BY 4.0):** Suburbs and Localities 2021 and SA2 2021 (ASGS Edition 3, GDA2020); Local Government Areas 2025. ABS Edition 4 boundaries (from July 2026) were **not** used. The shapefiles are large and are not in this repository; download them from the ABS digital boundary files page.

## Pipeline

| Step | Script | What it does |
|---|---|---|
| 1 | `clean_sales.py` | Loads both files, converts text prices to numbers, applies the symbol rules, writes long-format tables to `sales.db` and a QA log |
| 2 | `spatial_join.py` | Matches suburb names to ABS suburbs, assigns each suburb its dominant SA2 and LGA by area overlap |
| 3 | `build_index.py` | Builds the chain-linked index by SA2, LGA and Victoria, with confidence grades |
| 4 | Power BI | Dashboard: map, trends, data quality page, method page |

Run in order (Python 3; `pip install -r requirements.txt`):

```
python clean_sales.py --suburb houses-by-suburb-2015-2025.xlsx --summary yearly-summary-march-quarter-2026.xlsx --out output
python spatial_join.py --db output/sales.db --sal SAL_2021_AUST_GDA2020.shp --sa2 SA2_2021_AUST_GDA2020.shp --lga LGA_2025_AUST_GDA2020.shp --out output
python build_index.py --suburbs output/suburb_median_house_long.csv --geo output/suburb_geography.csv --out output --db output/sales.db
```

If you run the sales files as downloaded, the yearly summary is an old-format `.xls`; either re-save it as `.xlsx` in Excel or `pip install xlrd`.

## Data quality rules

| Symbol / field | Meaning (per the Guide) | Treatment |
|---|---|---|
| `^` | Fewer than 10 sales in that year | Kept, flagged `low_sales`, excluded from the index |
| `*` | Value carried forward from the previous year (zero sales) | Flagged `carried_forward`, not an observation, excluded |
| `-` / blank | Missing | `missing` |
| Prelim 2026 | Preliminary, based on a small number of sales recorded at publication | Stored separately, excluded from the index |
| 2025 | About 5% of 2025 sales still to be recorded | Noted as a limitation |

**Results of the cleaning step:** 797 suburbs; 8,618 cells `ok`, 875 `low_sales` (398 of them in Prelim 2026), 11 `carried_forward`, 60 `missing`; 8,251 cells eligible for the index. 151 annual swings above 40% are logged for review (41 involve a low-sales cell). Recomputed quarterly % changes in the regional file match the published ones.

## Geography matching

- 766 of 797 sales suburbs matched to an ABS suburb (593 exact, 166 unique base name, 7 base name plus council).
- 30 unmatched and 1 ambiguous (`HILLSIDE (GREATER MELBOURNE)`, left unresolved). Many unmatched names look like sub-areas (for example `COBURG EAST`, `KEW NORTH`). The Guide uses gazetted neighbourhoods and localities, which the 2021 ABS suburb file may not include. These suburbs are reported, not guessed at.
- Each suburb is assigned the SA2 and LGA with the largest overlapping area (equal-area projection). 54 suburbs are flagged `split_suburb` because no single SA2 holds 60% or more.
- Council names in brackets agreed with the 2025 LGA for all 7 suburbs checked.
- Boundary vintages differ (SAL and SA2 2021; LGA 2025). Sales history is mapped onto the boundaries as they are now.

## Index method

1. For each suburb and year, take the log change in median price, only when **both** years are `ok`.
2. For each area and year, take the **median** of its suburbs' log changes. Require at least 3 suburbs for LGAs. SA2s are small (often one or two suburbs in this dataset), so n of 1 is allowed but graded.
3. Chain from 100 in 2015.

**Confidence (SA2):** High if every year has at least 5 suburbs; Medium 3 to 4; Low 1 to 2; None if the index cannot be calculated for the full period.

| Result | |
|---|---|
| Usable suburb-year pairs | 7,290 of 7,660 possible (91%) |
| SA2s with a matched suburb | 427 (412 complete chains) |
| SA2 confidence | High 9, Medium 38, Low 365, None 15 |
| LGAs with a complete chain | 66 of 79 |
| Excluding split suburbs | moves 8 SA2s' 2025 index by more than 5 points |

**Equal-weight caveat.** The Victoria-wide index rises 76.8% from 2015 to 2025, compared with a published statewide median change of 52%. A direct comparison of each suburb's 2015 and 2025 medians gives 78.4%, so the chaining is not the cause. The published figure is driven by where sales occur, while this index weights every suburb equally. The two are not comparable.

## Power BI report

The report has four pages: Overview (cards, SA2 map, LGA growth), Trends (LGA and Victoria index lines), Data quality, and Methods and caveats. It was built from the CSV outputs of the pipeline. If you open it, the data are stored in the file, so it displays without the original folders. To refresh it, point each data source at your own `output` folder (File > Options and settings > Data source settings).

## Limitations

- Medians only: no repeat-sales adjustment, no mix control.
- Most SA2 estimates rest on one or two suburbs and should be read as indicative; LGA estimates are more robust.
- Suburbs below the Guide's inclusion threshold are absent from the source.
- About 4% of suburbs are unmatched to ABS geography.

## Attribution

Contains data from Valuer-General Victoria and the Department of Transport and Planning (CC BY 4.0) and the Australian Bureau of Statistics (ASGS Edition 3, CC BY 4.0). Outputs in `sample_output/` are derived from these data.

## AI assistance

This project was built with assistance from Claude (Anthropic) for code drafting and iteration. I ran each stage on my own machine, checked the outputs against the published figures, and built the dashboard myself.

## Licence

Data: see the sources above.
