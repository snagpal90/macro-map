"""Census American Community Survey 5-year estimates for nation, states, metros and counties.

Two kinds of layers:
- Single published values (median income, rent, home value, median age, average household size, population).
- Shares built from a published table (e.g. households earning $100k+ out of all households). These are found by the
  variable's label, not its number, so a renumbered table can't silently feed the wrong rows. If a label match in some
  year doesn't find exactly the expected number of variables, that layer is skipped for that year and noted.

A "2024" 5-year estimate pools surveys from 2020 to 2024, so it trails fast-moving markets; we store it at the end
year. Single values keep their margin of error in the moe column; computed shares don't have one.
"""
from __future__ import annotations

import json
import re
from datetime import date

import pandas as pd

from ..validate import Expectations
from .base import Loader, Parsed, RawFile, empty_geos

URL = "https://api.census.gov/data/{y}/acs/acs5"
GROUPS = "https://api.census.gov/data/{y}/acs/acs5/groups/{t}.json"
FIRST_YEAR = 2012
# Tracts: from the 2022 5-year estimate, the first on 2020 tract lines (the boundaries the map draws). Map only;
# no growth or rankings at this level.
TRACT_FIRST_YEAR = 2022
STATES = ["01", "02", "04", "05", "06", "08", "09", "10", "11", "12", "13", "15", "16", "17", "18", "19", "20", "21",
          "22", "23", "24", "25", "26", "27", "28", "29", "30", "31", "32", "33", "34", "35", "36", "37", "38", "39",
          "40", "41", "42", "44", "45", "46", "47", "48", "49", "50", "51", "53", "54", "55", "56", "72"]
CHUNK = 45   # the API takes at most 50 variables per call
VARS = {
    "acs_median_hh_income": "B19013_001", "acs_median_gross_rent": "B25064_001", "acs_median_home_value": "B25077_001",
    "acs_pop": "B01003_001", "acs_median_age": "B01002_001", "acs_avg_hh_size": "B25010_001",
    "acs_housing_units": "B25001_001",
}
SEX = r"(Male|Female)"
# metric -> (table, numerator label pattern, how many variables it must match). Denominator is the table's "Total",
# or, when given, (denominator label pattern, how many variables it must match) summed.
AGE65 = r"(65 to 74 years|75 years and over)"
SHARES: dict[str, tuple] = {
    "acs_under18_pct": ("B01001", rf"Total!!{SEX}!!(Under 5 years|5 to 9 years|10 to 14 years|15 to 17 years)", 8),
    "acs_age_25_44_pct": ("B01001", rf"Total!!{SEX}!!(25 to 29|30 to 34|35 to 39|40 to 44) years", 8),
    "acs_age_65plus_pct": ("B01001", rf"Total!!{SEX}!!(65 and 66 years|67 to 69 years|70 to 74 years|75 to 79 years|80 to 84 years|85 years and over)", 12),
    "acs_age_75plus_pct": ("B01001", rf"Total!!{SEX}!!(75 to 79 years|80 to 84 years|85 years and over)", 6),
    "acs_age_85plus_pct": ("B01001", rf"Total!!{SEX}!!85 years and over", 2),
    "acs_hh_income_under35k_pct": ("B19001", r"Total!!(Less than \$10,000|\$10,000 to \$14,999|\$15,000 to \$19,999|\$20,000 to \$24,999|\$25,000 to \$29,999|\$30,000 to \$34,999)", 6),
    "acs_hh_income_100k_plus_pct": ("B19001", r"Total!!(\$100,000 to \$124,999|\$125,000 to \$149,999|\$150,000 to \$199,999|\$200,000 or more)", 4),
    "acs_hh_income_200k_plus_pct": ("B19001", r"Total!!\$200,000 or more", 1),
    "acs_bachelors_plus_pct": ("B15003", r"Total!!(Bachelor's degree|Master's degree|Professional school degree|Doctorate degree)", 4),
    "acs_renter_share": ("B25003", r"Total!!Renter occupied", 1),
    "acs_wfh_pct": ("B08301", r"Total!!Worked (from|at) home", 1),
    "acs_commute_60plus_pct": ("B08303", r"Total!!(60 to 89 minutes|90 or more minutes)", 2),
    "acs_occ_mgmt_prof_pct": ("C24010", rf"Total!!{SEX}!!Management, business, science, and arts occupations", 2),
    "acs_occ_service_pct": ("C24010", rf"Total!!{SEX}!!Service occupations", 2),
    # Health insurance (civilian residents outside institutions). People can hold several types, so shares overlap.
    "acs_uninsured_pct": ("B27001", rf"Total!!{SEX}!![^!]+!!No health insurance coverage", 18),
    "acs_private_ins_pct": ("B27002", rf"Total!!{SEX}!![^!]+!!With private health insurance", 18),
    "acs_medicare_pct": ("C27006", rf"Total!!{SEX}!![^!]+!!With Medicare coverage", 6),
    "acs_medicaid_pct": ("C27007", rf"Total!!{SEX}!![^!]+!!With Medicaid/means-tested public coverage", 6),
    "acs_65plus_private_ins_pct": ("B27002", rf"Total!!{SEX}!!{AGE65}!!With private health insurance", 4,
                                   rf"Total!!{SEX}!!{AGE65}", 4),
    "acs_65plus_medicaid_pct": ("C27007", rf"Total!!{SEX}!!65 years and over!!With Medicaid/means-tested public coverage", 2,
                                rf"Total!!{SEX}!!65 years and over", 2),
    "acs_occ_production_pct": ("C24010", rf"Total!!{SEX}!!Production, transportation, and material moving occupations", 2),
}
GEOS = {
    "nation": {"for": "us:1"},
    "state": {"for": "state:*"},
    "cbsa": {"for": "metropolitan statistical area/micropolitan statistical area:*"},
    "county": {"for": "county:*"},
}


def norm(label: str) -> str:
    """'Estimate!!Total:!!Male:!!25 to 29 years' -> 'Total!!Male!!25 to 29 years' (older years have no colons)."""
    s = label.replace(":", "").strip()
    return s[len("Estimate!!"):] if s.startswith("Estimate!!") else s


def resolve(labels: dict[str, str], metrics) -> tuple[dict[str, tuple[list[str], str]], list[str]]:
    """For each share metric: (numerator variables, denominator variable), using the tables' labels."""
    out, notes = {}, []
    for mid, spec in SHARES.items():
        if mid not in metrics:
            continue
        table, pat, n = spec[:3]
        dpat, dn = spec[3:] if len(spec) == 5 else ("Total", 1)
        in_table = {v: norm(l) for v, l in labels.items() if v.startswith(table + "_") and v.endswith("E")}
        num = sorted(v for v, l in in_table.items() if re.fullmatch(pat, l))
        den = sorted(v for v, l in in_table.items() if re.fullmatch(dpat, l))
        if len(num) == n and len(den) == dn:
            out[mid] = (num, den)
        elif in_table:
            notes.append(f"{mid}: expected {n}/{dn} matching variables in {table}, found {len(num)}/{len(den)}; skipped")
    return out, notes


class CensusAcsLoader(Loader):
    source_id = "census_acs5"

    def wanted_years(self, today: date | None = None) -> list[int]:
        today = today or date.today()
        years = list(range(FIRST_YEAR, today.year))
        if not self.ctx:
            return years[-2:]
        # A year is done once every layer has it, so newly added layers backfill their history
        have = None
        for mid in self.metrics:
            got = {p.year for p in self.ctx.existing_periods([mid])}
            have = got if have is None else have & got
        return [y for y in years if y not in (have or set())]

    def tract_years(self, today: date | None = None) -> dict[int, set[str]]:
        """Year -> tract layers missing for that year (a new layer fetches just its own columns)."""
        want = {m for m, x in self.metrics.items() if "tract" in x.levels}
        if not want or not self.ctx:
            return {}
        today = today or date.today()
        with self.ctx.conn.cursor() as cur:
            cur.execute("""select distinct m.metric_id, o.period from core.observation o join core.metric m using (metric_key)
                           join core.geography g using (geo_key)
                           where m.metric_id = any(%s) and g.level = 'tract' and o.period >= %s""",
                        (sorted(want), date(TRACT_FIRST_YEAR, 1, 1)))
            have: dict[int, set[str]] = {}
            for mid, period in cur.fetchall():
                have.setdefault(period.year, set()).add(mid)
        out = {}
        for y in range(TRACT_FIRST_YEAR, today.year):
            missing = want - have.get(y, set())
            if missing:
                out[y] = missing
        return out

    def _labels(self, y: int, metrics=None) -> dict[str, str]:
        metrics = self.metrics if metrics is None else metrics
        labels: dict[str, str] = {}
        for t in sorted({SHARES[m][0] for m in metrics if m in SHARES}):
            r = self.http.get(GROUPS.format(y=y, t=t), timeout=120)
            if r.ok and r.text.strip().startswith("{"):
                labels.update({k: v.get("label", "") for k, v in r.json().get("variables", {}).items()})
        return labels

    def _columns(self, labels: dict[str, str], metrics=None) -> list[str]:
        metrics = self.metrics if metrics is None else metrics
        shares, _ = resolve(labels, metrics)
        cols = [VARS[m] + s for m in VARS if m in metrics for s in ("E", "M")]
        return cols + sorted({v for num, den in shares.values() for v in [*num, *den]})

    def _table(self, y: int, geo: dict, cols: list[str]) -> list[list] | None:
        """One geography's table, all columns (the API takes ~50 per call). None if the year isn't published."""
        parts = []
        for i in range(0, len(cols), CHUNK):
            params = {"get": ",".join(["NAME"] + cols[i:i + CHUNK]), **geo}
            if self.api_key:
                params["key"] = self.api_key
            r = self.http.get(URL.format(y=y), params=params, timeout=180)
            if r.status_code in (204, 400, 404) or not r.text.strip().startswith("["):
                return None
            r.raise_for_status()
            parts.append(r.json())
        head, rows = list(parts[0][0]), [list(r) for r in parts[0][1:]]
        key = [c for c in head if c not in cols and c != "NAME"]          # geography columns
        for p in parts[1:]:   # join on the geography columns, not row order
            ph = p[0]
            new = [c for c in ph if c not in head]
            by = {tuple(r[ph.index(k)] for k in key): r for r in p[1:]}
            head += new
            for row in rows:
                other = by.get(tuple(row[head.index(k)] for k in key))
                row += [other[ph.index(c)] if other else None for c in new]
        return [head] + rows

    def fetch(self) -> list[RawFile]:
        out = []
        for y in self.wanted_years():
            labels = self._labels(y)
            cols = self._columns(labels)
            payload: dict = {"labels": {k: v for k, v in labels.items() if k in cols}}
            for lv, geo in GEOS.items():
                t = self._table(y, geo, cols)
                if t is None:
                    payload = {}
                    break   # that year isn't published yet
                payload[lv] = t
            if payload:
                payload["_layers"] = sorted(self.metrics)   # new layers change the file's hash, so it is parsed again
                out.append(RawFile(dataset=str(y), data=json.dumps(payload).encode(), ext="json", url=URL.format(y=y)))
        for y, missing in self.tract_years().items():
            labels = self._labels(y, missing)
            cols = self._columns(labels, missing)
            rows: list = []
            for st in STATES:
                t = self._table(y, {"for": "tract:*", "in": f"state:{st}"}, cols)
                if t is None:
                    rows = []
                    break
                rows = rows or [t[0]]
                rows += t[1:]
            if rows:
                payload = {"labels": {k: v for k, v in labels.items() if k in cols}, "tract": rows,
                           "_layers": sorted(missing)}
                out.append(RawFile(dataset=f"tract-{y}", data=json.dumps(payload).encode(), ext="json", url=URL.format(y=y)))
        return out

    def parse(self, raw: RawFile) -> Parsed:
        payload = json.loads(raw.data)
        labels = payload.pop("labels", {})
        payload.pop("_layers", None)
        shares, notes = resolve(labels, self.metrics)
        period = date(int(raw.dataset.removeprefix("tract-")), 1, 1)
        frames = []
        for lv, table in payload.items():
            df = pd.DataFrame(table[1:], columns=table[0])
            if lv == "nation":
                gid = pd.Series(["nation:US"] * len(df))
            elif lv == "state":
                gid = "state:" + df["state"].str.zfill(2)
            elif lv == "tract":
                gid = "tract:" + df["state"].str.zfill(2) + df["county"].str.zfill(3) + df["tract"].str.zfill(6)
            elif lv == "county":
                gid = "county:" + df["state"].str.zfill(2) + df["county"].str.zfill(3)
            else:
                gid = "cbsa:" + df[[c for c in df.columns if c.startswith("metropolitan")][0]].str.zfill(5)
            num = lambda c: pd.to_numeric(df[c], errors="coerce")
            for mid, v in VARS.items():
                if mid not in self.metrics or v + "E" not in df.columns:
                    continue
                est = num(v + "E")
                moe = num(v + "M") if v + "M" in df.columns else None
                est = est.where(est > 0)            # negative codes mean "not available"
                if moe is not None:
                    moe = moe.where(moe >= 0)
                frames.append(pd.DataFrame({"metric_id": mid, "geo_id": gid.values, "period": period,
                                            "value": est.values, "moe": moe.values if moe is not None else None}))
            for mid, (nvars, dens) in shares.items():
                if not all(c in df.columns for c in [*nvars, *dens]):
                    continue
                d = sum(num(c).clip(lower=0) for c in dens).where(lambda x: x > 0)
                n = sum(num(c).clip(lower=0) for c in nvars)
                frames.append(pd.DataFrame({"metric_id": mid, "geo_id": gid.values, "period": period,
                                            "value": (100 * n / d).round(2).values, "moe": None}))
        obs = pd.concat(frames, ignore_index=True).dropna(subset=["value"])
        obs = self.keep_declared_levels(obs)
        exp = (Expectations(min_rows=50000, min_places={"tract": 70000}, max_null_share=0.0) if "tract" in payload
               else Expectations(min_rows=3000, min_places={"state": 50, "county": 3000, "cbsa": 800}, max_null_share=0.0))
        p = Parsed(obs=obs, geos=empty_geos(), expectations=exp)
        p.notes = {"layers": sorted(obs["metric_id"].unique().tolist()), "skipped": notes}
        return p
