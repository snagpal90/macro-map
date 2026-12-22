"""FEMA National Risk Index: natural hazard risk by county, combining how often hazards hit, what's exposed,
social vulnerability and community resilience. Scores are 0-100 percentiles nationally (higher = more risk);
expected annual loss is in dollars per year across buildings, people (valued) and agriculture.

FEMA republishes the whole table every year or two under the same link; each version is stored at the month
it was downloaded, so older versions stay in the history. Tract-level scores exist too and come with tract maps.
"""
from __future__ import annotations

import io
import re
import zipfile
from datetime import date

import pandas as pd

from ..validate import Expectations
from .base import Loader, Parsed, RawFile, empty_geos

PAGE = "https://hazards.fema.gov/nri/data-resources"
URLS = [
    "https://hazards.fema.gov/nri/Content/StaticDocuments/DataDownload//NRI_Table_Counties/NRI_Table_Counties.zip",
    "https://hazards.fema.gov/nri/Content/StaticDocuments/DataDownload/NRI_Table_Counties/NRI_Table_Counties.zip",
]
# FEMA's own map service carries the same county table; used when the download site blocks the runner (403)
ARCGIS = "https://hazards.geoplatform.gov/server/rest/services/Hosted/NRI_Counties_(October_2020)/FeatureServer/0/query"
BROWSER = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
           "Accept": "application/zip,application/octet-stream,*/*"}
COLS = {
    "nri_risk_score": ["RISK_SCORE"],
    "nri_eal_usd": ["EAL_VALT"],
    "nri_hurricane_score": ["HRCN_RISKS"],
    "nri_riverine_flood_score": ["RFLD_RISKS"],
    "nri_coastal_flood_score": ["CFLD_RISKS"],
    "nri_wildfire_score": ["WFIR_RISKS"],
    "nri_heat_score": ["HWAV_RISKS"],
}


class FemaNriLoader(Loader):
    source_id = "fema_nri"
    http_retries = 0   # FEMA refuses GitHub's servers outright; trying again only adds minutes

    def candidates(self) -> list[str]:
        urls = list(URLS)
        try:
            html = self.http.get(PAGE, timeout=60, headers=BROWSER).text
            for href in re.findall(r"""href=["']([^"']*NRI_Table_Counties[^"']*\.zip)["']""", html, re.I):
                urls.insert(0, href if href.startswith("http") else "https://hazards.fema.gov" + ("" if href.startswith("/") else "/nri/") + href)
        except Exception as e:   # noqa: BLE001
            print(f"::warning::FEMA NRI: couldn't read {PAGE} ({e})")
        return list(dict.fromkeys(urls))

    def fetch(self) -> list[RawFile]:
        for url in self.candidates():
            try:
                r = self.http.get(url, timeout=300, headers=BROWSER | {"Referer": PAGE})
            except Exception as e:   # noqa: BLE001
                print(f"::warning::FEMA NRI: {url} failed ({e})")
                continue
            if r.ok and r.content[:2] == b"PK":
                version = r.headers.get("Last-Modified", "")
                try:
                    d = pd.to_datetime(version).date() if version else date.today()
                except (ValueError, TypeError):
                    d = date.today()
                return [RawFile(dataset=f"{d:%Y-%m}", data=r.content, ext="zip", url=url, published_at=d)]
            print(f"::warning::FEMA NRI: {url} returned {r.status_code} {r.headers.get('content-type')}")
        return self.from_arcgis()

    def from_arcgis(self) -> list[RawFile]:
        """Same county table from FEMA's ArcGIS service, packed as a zipped CSV so parse() treats it alike."""
        cols = sorted({"STCOFIPS", "NRI_VER"} | {c for cs in COLS.values() for c in cs})
        rows, off = [], 0
        try:
            while True:
                r = self.http.get(ARCGIS, timeout=180, headers=BROWSER, params={
                    "where": "1=1", "outFields": ",".join(cols), "returnGeometry": "false",
                    "orderByFields": "STCOFIPS", "resultOffset": off, "resultRecordCount": 1000, "f": "json"})
                js = r.json()
                if "error" in js:   # e.g. a field name differs: retry with every field
                    if cols != ["*"]:
                        cols, rows, off = ["*"], [], 0
                        continue
                    raise RuntimeError(js["error"])
                feats = js.get("features", [])
                rows += [f["attributes"] for f in feats]
                if not feats or (len(feats) < 1000 and not js.get("exceededTransferLimit")):
                    break
                off += len(feats)
        except Exception as e:   # noqa: BLE001
            print(f"::warning::FEMA NRI: map service fallback failed ({e})")
            return []
        if len(rows) < 3000:
            print(f"::warning::FEMA NRI: map service returned only {len(rows)} counties")
            return []
        df = pd.DataFrame(rows)
        df.columns = [c.upper() for c in df.columns]
        ver = str(df["NRI_VER"].dropna().iloc[0]) if "NRI_VER" in df and df["NRI_VER"].notna().any() else ""
        try:
            d = pd.to_datetime(ver).date() if ver else date.today()
        except (ValueError, TypeError):
            d = date.today()
        print(f"FEMA NRI: {len(rows)} counties from the map service, version {ver or 'unknown'}")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("NRI_Table_Counties.csv", df.to_csv(index=False))
        return [RawFile(dataset=f"{d:%Y-%m}", data=buf.getvalue(), ext="zip", url=ARCGIS, published_at=d)]

    def parse(self, raw: RawFile) -> Parsed:
        z = zipfile.ZipFile(io.BytesIO(raw.data))
        name = next(n for n in z.namelist() if n.lower().endswith(".csv") and "count" in n.lower())
        df = pd.read_csv(z.open(name), dtype=str, encoding="latin-1")
        df.columns = [c.strip().upper() for c in df.columns]
        fips = df["STCOFIPS"].str.zfill(5) if "STCOFIPS" in df.columns else \
            df["STATEFIPS"].str.zfill(2) + df["COUNTYFIPS"].str.zfill(3)
        period = date(int(raw.dataset[:4]), int(raw.dataset[5:7]), 1)
        frames = []
        for mid, cands in COLS.items():
            col = next((c for c in cands if c in df.columns), None)
            if mid not in self.metrics or col is None:
                continue
            v = pd.to_numeric(df[col], errors="coerce")
            frames.append(pd.DataFrame({"metric_id": mid, "geo_id": "county:" + fips, "period": period,
                                        "value": v.values, "moe": None}))
        obs = pd.concat(frames, ignore_index=True).dropna(subset=["value"])
        obs = self.keep_declared_levels(obs)
        out = Parsed(obs=obs, geos=empty_geos(),
                     expectations=Expectations(min_rows=3000, min_places={"county": 3000}, max_null_share=0.0,
                                               revision_tolerance=1.0, max_big_revision_share=1.0))
        out.notes = {"file": name, "columns": [c for c in df.columns if c.endswith(("_RISKS", "_SCORE", "_VALT"))][:40]}
        return out
