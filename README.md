# Macro Map

A private, self-updating map of US demographic, economic and housing data. Every night it checks
the agencies for new releases, archives the original files, validates the numbers, and loads them
into a database that keeps every past release (vintage). The web app (coming in phase 2) maps any
layer from state down to census tract, ranks places by growth over any window, and correlates
drivers (population, jobs, GDP) with outcomes (rents, home values).

Plan and architecture: see the plan doc shared in the project.

## How it fits together

| Piece | Where | Job |
| --- | --- | --- |
| `registry/` | this repo | The list of sources and layers. Add or remove a layer here. |
| `pipeline/` | this repo, run nightly by GitHub Actions | Fetch, archive, validate, load. One loader per source. |
| `db/migrations/` | Supabase (Postgres + PostGIS) | Tables for places, releases, layers and values; ranking function. |
| Raw archive | Cloudflare R2 | Untouched copy of every downloaded file. |
| Web app | Cloudflare Pages (phase 2) | Map, rankings, correlations. |

## Sites tab (one address)

Type an address and get a market sheet: rings of 3, 5 and 10 miles built from census tracts (ACS 5-year, LODES jobs),
points of interest nearby (Overture Maps places, OurAirports), and the county, metro and US numbers Overlay already loads.

| Piece | Where |
| --- | --- |
| Address lookup | `web/functions/api/geocode.ts` (Census Geocoder, then OpenStreetMap Nominatim) |
| Everything for one point | `public.mm_site(lat, lon, tract)` in `db/migrations/024_sites.sql` |
| Jobs by workplace | `pipeline/loaders/lodes.py` (nightly; loads the newest year and the year five before) |
| Points of interest | `pipeline/loaders/overture_places.py`, run by `.github/workflows/places.yml` (weekly check, monthly data) |
| Page | `web/src/Sites.tsx` |

## What's new (Data tab)

What each update changed: layers with a newer period, the places whose growth swung most, revisions to older values and
files held back by a quality check. After every load `python -m pipeline changes` compares the values before and after
that day's releases (the value store keeps every vintage) and saves a summary to `core.data_change` (migration 032). The
page reads it through `mm_data_changes` and `mm_data_change`. How swings are measured: top of `pipeline/changes.py`.

## Studies and the Projections tab

Research built on the data lives in `studies/<name>/` (code, results and a README). A study that the app shows
writes `studies/<name>/projections.json`; the nightly job copies it into `core.study` (`python -m pipeline sync-studies`,
migration `027_studies.sql`) and the Projections tab reads it through `mm_study`. First study: `studies/rent_growth/`.

## Adding a layer

1. If the source already has a loader, add an entry to `registry/metrics.yaml` with `status: live`.
2. If it is a new source, add it to `registry/sources.yaml`, write `pipeline/loaders/<source>.py`
   (subclass `Loader`: `fetch()` returns raw files, `parse()` returns tidy rows), and register it in
   `pipeline/loaders/__init__.py`.
3. Run `python -m pipeline check` and `python -m pytest`.

Removing a layer: set `active: false`. Its history stays in the database.

## Running locally

```bash
pip install -r requirements.txt
python -m pipeline check                       # validate the registry
python -m pipeline run --source fred --dry-run # fetch + validate, no database
```

With a database: set `DATABASE_URL`, then `python -m pipeline migrate`, `sync-registry`, `run`.

## Secrets (GitHub > Settings > Secrets and variables > Actions)

`FRED_API_KEY`, `CENSUS_API_KEY`, `BLS_API_KEY`, `BEA_API_KEY`, `DATABASE_URL`,
`R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BUCKET`.
Never commit keys to the code.

## Data rules

- Values are append-only. A new release adds rows only where a value is new or revised.
- A release that fails validation is recorded as `held` and does not reach the map. Every run checks it
  again, and fails until it passes.
- Geography ids look like `county:36061`, `cbsa:35620`, `state:36`, `tract:36061000100`.

## Deals tab (owner only)

A private log of every deal screened: stage, decision, reviewed-on date, the underwriting numbers and the files
(model, memo, OM). Only the owner sees Sites and Deals (`core.app_owner`, seeded with the oldest Supabase account;
`core.is_owner()` checks the request's user). Files live in R2 under `deals/<deal_id>/` and download through
`web/functions/api/deal-file.ts` after the same check.

A finished underwriting arrives as a packet: `deal.json` (fields in `pipeline/deals.py`) plus its files. Submit it in
the app ("Submit packet"), or from a cloud session with `python -m pipeline submit-deal deal.json --file model.xlsx`,
which seals it for `deals/inbox/` (see `deals/README.md`); the Deals inbox workflow loads it. Every change keeps the
previous row in `core.deal_version`.
