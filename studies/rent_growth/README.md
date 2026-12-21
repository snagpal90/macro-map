# Rent growth study: which layers predict metro rent growth

Done 21 December 2026. Shown in the app on the **Projections** tab. The proposed score is parked: it is shown
for reading, not built into the map layers, and has not been validated out of sample.

## Question
Do any of Overlay's layers forecast a metro's rent growth over the next three years better than simple momentum?

## Setup
- **Target:** log growth in Zillow's observed rent index (ZORI, all rentals) from December of the start year
  to December three years later. Robustness: 1-year ZORI, multifamily-only ZORI, FHFA home prices.
- **Universe:** metros (2023 CBSA definitions) with 250,000+ people, about 185 a year. Start years 2015-2023.
- **Point in time:** every input uses only data published by December of the start year (publication lags are
  noted in `code/build_panel.py`; Census population uses the real vintage files, 2009-2025). Overlay's own
  archive only starts in December 2026, so the panel was rebuilt from the public sources directly.
- **Tests:** each layer's yearly rank correlation with forward growth (information coefficient, IC), also
  region-neutral; Fama-MacBeth regressions; walk-forward ridge and gradient-boosted models on 24 layers;
  incremental tests of one layer added to momentum.

## Findings
- Rent growth over the last 12 months is the best single predictor: average IC +0.35, right sign in 7 of 8 years.
  Worst start year 2021 (-0.35), when the Sun Belt supply wave arrived.
- Models using all 24 layers did worse than momentum out of sample.
- Population, migration, job growth and total permits **flip sign**: positive for 2015-2020 starts, strongly
  negative for 2021-2023 starts.
- Consistently negative: 5+ unit permits per capita, growth in for-sale listings, income per person, share aged
  25-44. Share aged 65+ is consistently positive. Gross rent yield carried no growth penalty.
- ZORI leads CPI rent by about a year (correlation 0.86).

## Score (a supply-risk filter, not a forecast)
Percentile rank of each input among the metros that year, equal weights: rent growth 12 months +20%; 5+ unit
permits over 3 years per 1,000 people -20%; for-sale listings vs a year ago -20%; income per person -20%; share
aged 25-44 -20%.

| Backtest (metros 250k+) | Score, equal weights | First proposal (fitted) | Momentum alone |
|---|---|---|---|
| Next 3 years, 2016-2023 starts (overlapping) | 0.43, worst +0.20 | 0.46, worst +0.05 | 0.35, worst -0.35 |
| Next 12 months, 2016-2025 starts (separate) | 0.39, worst +0.13 | 0.45, worst +0.19 | 0.43, worst +0.01 |

The first proposal (+35% momentum, -20% permits, -15% each for the rest) was fitted after seeing the results,
so the app uses equal weights. On separate 1-year windows the score has no edge over momentum (better in 4 of 10
years); what it buys is milder bad years, mostly by avoiding the 2021-22 supply wave.

**Net absorption test (added Dec 2026, after the main study).** Proxy: households implied by 3-year population
growth (people / 2.5) minus 3 years of permits, over the 2021 housing stock. Average IC +0.29 on 3-year targets
(positive 7 of 8 years) vs -0.01 for population growth alone (worst -0.54): netting out supply fixes the post-2021
sign flip. As a sixth input it lifts the score to 0.48 (3y) / 0.44 (1y), but it is not added: another post-hoc choice.

## Caveats
- The inputs were picked after seeing the results, so even the equal-weight backtest flatters the score.
- Eight start years with overlapping 3-year windows: roughly three independent periods. One rate cycle.
- ZORI measures asking rents on new leases, weighted to listed units, not in-place rents.
- Rent growth is not return: no cap rates, pricing or liquidity.

## Files
| Path | What |
| --- | --- |
| `code/build_panel.py` | Builds the point-in-time metro panel from raw public files (Zillow, FHFA, Census PEP, permits, QCEW, BEA, IRS, Realtor.com, ACS) |
| `code/analyze.py` | ICs, region-neutral ICs, Fama-MacBeth, walk-forward ridge/GBM |
| `code/incremental.py` | Out-of-sample gain from adding one layer to momentum |
| `code/lean_and_cpi.py` | The 5-input score vs momentum, and the CPI rent cross-check |
| `results/` | The panel (`panel.parquet`) and every result table |
| `export.py` | Builds `projections.json` for the Projections tab (see its docstring for the fresh-data options) |
| `projections.json` | What the app shows; copied into the database by `python -m pipeline sync-studies` in the nightly job |

To refresh the "Latest" reading, download the newest Zillow ZORI metro file and Realtor.com metro inventory
history, run `python studies/rent_growth/export.py --zori ... --rdc ...`, and commit `projections.json`.
The raw files the panel was built from are not kept in the repo (they are large and public).
