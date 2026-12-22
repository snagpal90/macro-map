"""Chapter 11 scanner: new Chapter 11 cases from CourtListener's RECAP archive (free; a free token raises limits).

RECAP holds the bankruptcy dockets that anyone has pulled from PACER. Large and newsworthy cases are nearly always
there; small single-asset cases often are not, so this is a watchlist, not a complete count (the county filing
counts come from US Courts F-5A). Each day we list Chapter 11 dockets filed in the last few weeks, sort them into
real estate-relevant categories by the words in the debtor's name, and keep two years in core.bankruptcy_case.
"""
from __future__ import annotations

import json
import re
import time
from datetime import date, timedelta

import pandas as pd
import requests

from ..validate import Expectations
from .base import Loader, Parsed, RawFile

API = "https://www.courtlistener.com/api/rest/v4/search/"
LOOKBACK_DAYS = 21
MAX_PAGES = 15
KEEP_DAYS = 730

# first match wins; checked against the lower-cased case name
CATEGORIES = [
    ("Hotel", r"\b(hotel|hotels|inn|inns|suites|resort|resorts|hospitality|lodging|motel)\b"),
    ("Senior living & healthcare", r"\b(senior living|assisted living|nursing|skilled nursing|rehab\w*|health ?care|"
                                   r"hospital|medical|clinic|memory care|retirement|care center|healthcare)\b"),
    ("Retail", r"\b(stores?|retail|outlet|mart|shop|shops|boutique|furniture|apparel|pharmacy|grocer\w*|"
               r"supermarket|department)\b"),
    ("Restaurant", r"\b(restaurants?|grill|pizza|burger|cafe|kitchen|bar & grill|steakhouse|diner|bakery|brew\w*|"
                   r"franchise\w*|foods?)\b"),
    ("Office & coworking", r"\b(office|offices|cowork\w*|workspace|business center)\b"),
    ("Multifamily", r"\b(apartments?|residences|residential|multifamily|housing|lofts|townhomes|village)\b"),
    ("Industrial & storage", r"\b(warehouse|logistics|industrial|storage|cold storage|distribution|manufactur\w*)\b"),
    ("Real estate owner", r"\b(properties|property|realty|real estate|land|development|developers?|tower|towers|"
                          r"plaza|center|centre|building|estates?|acres|partners lp|reit|owner|venture|ventures|"
                          r"\d{2,6} [a-z]+ (street|st|avenue|ave|road|rd|boulevard|blvd|drive|dr|way|lane|place))\b"),
]
RX = [(name, re.compile(p)) for name, p in CATEGORIES]


def categorize(name: str) -> tuple[str, str | None]:
    s = (name or "").lower()
    for cat, rx in RX:
        m = rx.search(s)
        if m:
            return cat, m.group(0)
    return "Other", None


def state_of(court_id: str) -> str | None:
    """Bankruptcy court ids start with the state: 'txsb' -> TX, 'deb' -> DE, 'njb' -> NJ."""
    c = (court_id or "").lower()
    return c[:2].upper() if len(c) >= 3 and c.endswith("b") and c[:2].isalpha() else None


class CourtListenerCh11Loader(Loader):
    source_id = "courtlistener"
    http_retries = 0   # stops at its first refusal and resumes the next day
    standalone = True   # writes cases, not map values

    def fetch(self) -> list[RawFile]:
        if not self.api_key:
            print("::warning::courtlistener: COURTLISTENER_TOKEN secret not set (the search API needs it); scanner skipped")
            return []
        since = date.today() - timedelta(days=LOOKBACK_DAYS)
        params = {"type": "d", "q": f"chapter:11 AND dateFiled:[{since.isoformat()} TO *]", "order_by": "dateFiled desc"}
        headers = {"Authorization": f"Token {self.api_key}"} if self.api_key else {}
        results, url, pages = [], API, 0
        while url and pages < MAX_PAGES:
            try:
                r = self.http.get(url, params=params if pages == 0 else None, headers=headers, timeout=120)
            except requests.RequestException as e:   # their search is often slow; keep what we have
                print(f"::warning::CourtListener didn't answer ({type(e).__name__}); keeping {len(results)} dockets")
                break
            if r.status_code == 429:
                print("::warning::CourtListener rate limit reached; scanner resumes tomorrow")
                break
            r.raise_for_status()
            js = r.json()
            results += js.get("results", [])
            url = js.get("next")
            pages += 1
            time.sleep(1.5)
        print(f"  courtlistener: {len(results)} Chapter 11 dockets filed since {since} ({pages} pages, "
              f"{'token' if self.api_key else 'no token'})")
        if not results:
            return []
        return [RawFile(dataset=f"ch11-{date.today():%Y-%m-%d}", data=json.dumps(results).encode(), ext="json",
                        url=API)]

    def parse(self, raw: RawFile) -> Parsed:
        rows = []
        for d in json.loads(raw.data):
            did = d.get("docket_id") or d.get("id")
            name = d.get("caseName") or d.get("case_name") or ""
            if not did or not name:
                continue
            cat, matched = categorize(name)
            court = d.get("court_id") or ""
            link = d.get("docket_absolute_url") or d.get("absolute_url") or ""
            rows.append({"docket_id": int(did), "case_name": name[:300], "court_id": court, "state": state_of(court),
                         "date_filed": (d.get("dateFiled") or "")[:10] or None, "chapter": str(d.get("chapter") or "11"),
                         "category": cat, "matched": matched, "docket_number": d.get("docketNumber"),
                         "url": ("https://www.courtlistener.com" + link) if link.startswith("/") else link or None})
        cases = pd.DataFrame(rows).drop_duplicates("docket_id") if rows else pd.DataFrame()
        p = Parsed(obs=pd.DataFrame(columns=["metric_id", "geo_id", "period", "value", "moe"]), geos=pd.DataFrame(
            columns=["geo_id", "level", "code", "name", "state_fips"]), expectations=Expectations(min_rows=0))
        p.notes = {"dockets": int(len(cases)),
                   "by_category": cases["category"].value_counts().to_dict() if len(cases) else {}}
        p.write = lambda conn: write_cases(conn, cases)
        return p


def write_cases(conn, cases: pd.DataFrame) -> int:
    if cases.empty:
        return 0
    cols = ["docket_id", "case_name", "court_id", "state", "date_filed", "chapter", "category", "matched",
            "docket_number", "url"]
    with conn.cursor() as cur:
        for r in cases[cols].itertuples(index=False):
            cur.execute(f"""insert into core.bankruptcy_case ({", ".join(cols)}) values ({", ".join(["%s"] * len(cols))})
                            on conflict (docket_id) do update set case_name = excluded.case_name,
                              category = excluded.category, matched = excluded.matched, url = excluded.url,
                              date_filed = excluded.date_filed""",
                        tuple(None if (isinstance(v, float) and pd.isna(v)) else v for v in r))
        cur.execute("delete from core.bankruptcy_case where date_filed < current_date - %s", (KEEP_DAYS,))
    return len(cases)
