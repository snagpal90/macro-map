"""Which health system each hospital belongs to, from AHRQ's Compendium of U.S. Health Systems (free, no key).

The Compendium's hospital linkage file lists U.S. hospitals by Medicare number (CCN) with the health system that
owns or manages them. We keep the newest year's links in core.hc_system_link; the place panel joins them to the
CMS hospital list to show the biggest systems in a metro by acute beds. No map layer: this is a lookup table.
"""
from __future__ import annotations

import io
import re
from datetime import date
from pathlib import Path

import pandas as pd

from ..validate import Expectations
from .base import Loader, Parsed, RawFile, empty_geos

INDEX = "https://www.ahrq.gov/chsp/data-resources/compendium.html"
MANUAL = Path(__file__).resolve().parents[2] / "data" / "manual"
BASE = "https://www.ahrq.gov"


def linkage_links(html: str) -> dict[int, str]:
    """Year -> hospital linkage data file (CSV or Excel), from the Compendium page's links."""
    out: dict[int, str] = {}
    for href in re.findall(r'href="([^"]+\.(?:csv|xlsx?))"', html, flags=re.I):
        name = href.rsplit("/", 1)[-1].lower()
        if "linkage" not in name or "techdoc" in name:
            continue
        m = re.search(r"(20\d\d)", name)
        if m:
            y = int(m.group(1))
            url = href if href.startswith("http") else BASE + href
            if y not in out or url.lower().endswith(".csv"):
                out[y] = url
    return out


def read_links(data: bytes, url: str) -> pd.DataFrame:
    if url.lower().endswith(".csv"):
        df = pd.read_csv(io.BytesIO(data), dtype=str, encoding="latin-1")
    else:
        df = pd.read_excel(io.BytesIO(data), dtype=str)
    cols = {c.lower().strip(): c for c in df.columns}
    ccn = next((cols[c] for c in cols if c == "ccn" or c.endswith("_ccn")), None)
    sid = next((cols[c] for c in cols if c in ("health_sys_id", "sys_id", "system_id")), None)
    sname = next((cols[c] for c in cols if c in ("health_sys_name", "sys_name", "system_name")), None)
    if not ccn or not sname:
        raise ValueError(f"unexpected columns: {list(df.columns)[:15]}")
    out = pd.DataFrame({"ccn": df[ccn].astype(str).str.strip().str.zfill(6),
                        "system_id": df[sid] if sid else None, "system_name": df[sname].astype(str).str.strip()})
    out = out[out["system_name"].ne("") & out["system_name"].ne("nan") & out["ccn"].str.fullmatch(r"[0-9A-Z]{6}")]
    return out.drop_duplicates("ccn")


class AhrqSystemsLoader(Loader):
    source_id = "ahrq_systems"
    standalone = True   # runs without map layers of its own

    def fetch(self) -> list[RawFile]:
        # AHRQ's site answers automated requests with a bot check (HTTP 202), so a copy downloaded by hand and
        # committed to data/manual/ (any file with "linkage" and a year in its name) is used first
        manual = sorted(p for p in MANUAL.glob("*") if "linkage" in p.name.lower() and re.search(r"20\d\d", p.name)
                        and p.suffix.lower() in (".csv", ".xlsx", ".xls"))
        if manual:
            f = max(manual, key=lambda p: re.search(r"(20\d\d)", p.name).group(1))
            y = re.search(r"(20\d\d)", f.name).group(1)
            return [RawFile(dataset=f"linkage-{y}", data=f.read_bytes(), ext=f.suffix.lstrip("."), url=f.name)]
        # the data files sit on one page per edition (compendium-2023.html); look at the newest few
        try:
            html = self.get(INDEX).text
        except Exception:  # noqa: BLE001
            html = ""
        links = linkage_links(html)
        pages = {int(y): (u if u.startswith("http") else BASE + u)
                 for u, y in re.findall(r'href="([^"]*compendium-(20\d\d)\.html)"', html)}
        this_year = date.today().year
        for y in range(this_year, this_year - 5, -1):
            pages.setdefault(y, f"{BASE}/chsp/data-resources/compendium-{y}.html")
        tried = []
        for y in sorted(pages, reverse=True):
            if links:
                break
            try:
                r = self.http.get(pages[y], timeout=60)
                tried.append(f"{y}:{r.status_code}")
                if r.ok:
                    links = linkage_links(r.text)
            except Exception as e:  # noqa: BLE001
                tried.append(f"{y}:{type(e).__name__}")
        if not links:   # expected while AHRQ blocks automated downloads: wait for a copy in data/manual/
            print(f"::warning::AHRQ hospital linkage file not reachable ({', '.join(tried)}); "
                  "add a hand-downloaded copy to data/manual/ to show health-system names")
            return []
        y = max(links)
        r = self.get(links[y])
        return [RawFile(dataset=f"linkage-{y}", data=r.content, ext=links[y].rsplit(".", 1)[-1], url=links[y])]

    def parse(self, raw: RawFile) -> Parsed:
        year = int(raw.dataset.split("-")[1])
        links = read_links(raw.data, raw.url or f"file.{raw.ext}")
        p = Parsed(obs=pd.DataFrame(columns=["metric_id", "geo_id", "period", "value", "moe"]), geos=empty_geos(),
                   expectations=Expectations(min_rows=0))
        p.notes = {"year": year, "hospital_links": int(len(links)), "systems": int(links["system_name"].nunique())}
        if len(links) < 1000:
            raise ValueError(f"only {len(links)} hospital links; the file layout may have changed")

        def write(conn) -> int:
            with conn.cursor() as cur:
                cur.execute("delete from core.hc_system_link")
                with cur.copy("copy core.hc_system_link (ccn, system_id, system_name, year) from stdin") as cp:
                    for r in links.itertuples(index=False):
                        cp.write_row((r.ccn, None if pd.isna(r.system_id) else str(r.system_id), r.system_name, year))
                cur.execute("select count(*) from core.hc_hospital h join core.hc_system_link l using (ccn)")
                return cur.fetchone()[0]   # links that match a CMS acute hospital
        p.write = write
        return p
