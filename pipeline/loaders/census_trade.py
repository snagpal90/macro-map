"""U.S. imports by port of entry, from the Census Bureau international trade API (imports/porths).

Each port's monthly import value is summed over the trailing 12 months and credited to the metro whose name
contains the port's city (and state), to the port's state, and to the nation:

  trade_imports_12m_usd      all imports (general imports value)
  trade_container_12m_usd    imports that arrived by containerized vessel
  trade_air_12m_usd          imports that arrived by air
  trade_vessel_tons_12m      shipping weight of imports that arrived by vessel, metric tons

It also keeps, for each port, the trailing-12-month mix by country of origin and by HS2 product chapter
(core.trade_port_mix), which the place panel lists as "where imports come from". Twelve-month totals are built as
latest year-to-date + (last December's full year - the same months a year earlier), so they need only three calls.
Port data is at the port of entry: goods often clear customs at one port and are used somewhere else.
"""
from __future__ import annotations

import json
import re
from datetime import date

import pandas as pd

from ..validate import Expectations
from .base import Loader, Parsed, RawFile, empty_geos
from .defense import STATE_FIPS as ABBR_FIPS

API = "https://api.census.gov/data/timeseries/intltrade/imports/porths"
FIRST = date(2018, 1, 1)
TOTAL_VARS = {"GEN_VAL_MO": "trade_imports_12m_usd", "CNT_VAL_MO": "trade_container_12m_usd",
              "AIR_VAL_MO": "trade_air_12m_usd", "VES_WGT_MO": "trade_vessel_tons_12m"}


def month_str(d: date) -> str:
    return f"{d.year}-{d.month:02d}"


def add_months(d: date, n: int) -> date:
    m = d.year * 12 + d.month - 1 + n
    return date(m // 12, m % 12 + 1, 1)


def port_city_state(name: str) -> tuple[list[str], str | None]:
    """'Dallas-Fort Worth, TX' -> (['dallas', 'fort worth'], 'TX'); names without a state get None."""
    m = re.match(r"^(.*?),\s*([A-Z]{2})\b", str(name or "").strip())
    if not m:
        return [], None
    cities = [re.sub(r"\s+", " ", c).strip().lower() for c in re.split(r"[-/]", m.group(1)) if c.strip()]
    return cities, m.group(2)


def match_cbsa(port_name: str, cbsas: list[tuple[str, str]]) -> str | None:
    """Metro whose name lists the port's city and state. cbsas: (code, 'Los Angeles-Long Beach-Anaheim, CA')."""
    cities, st = port_city_state(port_name)
    if not cities:
        return None
    for code, name in cbsas:
        if "," not in name:
            continue
        head, tail = name.rsplit(",", 1)
        states = re.findall(r"[A-Z]{2}", tail)
        if st not in states:
            continue
        names = {c.strip().lower() for c in re.split(r"-", head)}
        if any(c in names for c in cities):
            return code
    return None


def rows(js) -> pd.DataFrame:
    if not js:
        return pd.DataFrame()
    return pd.DataFrame(js[1:], columns=js[0])


def is_country(code) -> bool:
    """Individual trading partners have 4-digit codes from 1000 up that aren't region totals like 5XXX."""
    s = str(code or "")
    return s.isdigit() and len(s) == 4 and int(s) >= 1000 and not s.endswith("XXX")


class CensusTradeLoader(Loader):
    source_id = "census_trade"

    def _q(self, **params) -> list | None:
        if self.api_key:
            params["key"] = self.api_key
        r = self.http.get(API, params=params, timeout=180)
        if r.status_code == 204 or not r.text.strip():
            return None
        r.raise_for_status()
        return r.json()

    def latest_month(self) -> date:
        d = date.today().replace(day=1)
        for _ in range(8):
            d = add_months(d, -1)
            if self._q(get="PORT,GEN_VAL_MO", time=month_str(d), PORT="2704"):   # Los Angeles
                return d
        raise RuntimeError("No recent month of port import data found")

    def fetch(self) -> list[RawFile]:
        last = self.latest_month()
        totals = {}
        d = FIRST
        while d <= last:
            totals[month_str(d)] = self._q(get="PORT,PORT_NAME," + ",".join(TOTAL_VARS), time=month_str(d))
            d = add_months(d, 1)
        # mix: latest YTD, last December full year, and the same YTD a year earlier
        months = [last] if last.month == 12 else [last, date(last.year - 1, 12, 1), add_months(last, -12)]
        mix = {}
        for m in months:
            t = month_str(m)
            mix[f"country|{t}"] = self._q(get="PORT,CTY_CODE,CTY_NAME,GEN_VAL_YR", time=t, SUMMARY_LVL="DET")
            mix[f"product|{t}"] = self._q(get="PORT,I_COMMODITY,I_COMMODITY_SDESC,GEN_VAL_YR", time=t, COMM_LVL="HS2")
        payload = {"last": month_str(last), "totals": totals, "mix": mix}
        return [RawFile(dataset="porths", data=json.dumps(payload).encode(), ext="json", url=API)]

    # ---- parse ----
    def _cbsas(self) -> list[tuple[str, str]]:
        if not self.ctx:
            return []
        with self.ctx.conn.cursor() as cur:
            cur.execute("select code, name from core.geography where level = 'cbsa' order by code")
            return [(c, n) for c, n in cur.fetchall()]

    @staticmethod
    def trailing(df: pd.DataFrame, key: list[str], col: str, last: str) -> pd.DataFrame:
        """Trailing-12 value from YTD frames keyed by time: YTD(last) + FY(prev Dec) - YTD(last - 12)."""
        y, m = map(int, last.split("-"))
        cur = df[df["time"] == last].groupby(key)[col].sum()
        if m == 12:
            out = cur
        else:
            fy = df[df["time"] == f"{y - 1}-12"].groupby(key)[col].sum()
            prev = df[df["time"] == f"{y - 1}-{m:02d}"].groupby(key)[col].sum()
            out = cur.add(fy, fill_value=0).sub(prev, fill_value=0)
        return out.clip(lower=0).rename("value").reset_index()

    def parse(self, raw: RawFile) -> Parsed:
        js = json.loads(raw.data)
        last = js["last"]
        frames = []
        for t, data in (js.get("totals") or {}).items():
            df = rows(data)
            if len(df):
                frames.append(df.assign(time=t))
        tot = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=["PORT", "PORT_NAME", "time"])
        for v in TOTAL_VARS:
            tot[v] = pd.to_numeric(tot.get(v), errors="coerce").fillna(0)
        tot = tot[tot["PORT"].astype(str).str.fullmatch(r"\d{4}")]
        names = tot.sort_values("time").groupby("PORT")["PORT_NAME"].last()
        cbsas = self._cbsas()
        ports = pd.DataFrame({"port": names.index, "port_name": names.values})
        ports["cbsa"] = ports["port_name"].map(lambda n: match_cbsa(n, cbsas))
        ports["state"] = ports["port_name"].map(lambda n: port_city_state(n)[1]).map(ABBR_FIPS)

        # monthly -> trailing 12 months per port
        tot["period"] = pd.to_datetime(tot["time"] + "-01")
        wide = tot.groupby(["PORT", "period"])[list(TOTAL_VARS)].sum().sort_index()
        full = pd.MultiIndex.from_product([wide.index.levels[0], pd.date_range(wide.index.levels[1].min(),
                                                                                 wide.index.levels[1].max(), freq="MS")],
                                          names=["PORT", "period"])
        wide = wide.reindex(full, fill_value=0)
        t12 = wide.groupby(level=0).rolling(12, min_periods=12).sum().droplevel(0).dropna().reset_index()
        t12 = t12.merge(ports.rename(columns={"port": "PORT"}), on="PORT", how="left")
        t12["VES_WGT_MO"] = t12["VES_WGT_MO"] / 1000   # kg -> metric tons
        parts = []
        for level, col, fmt in (("cbsa", "cbsa", "cbsa:{}"), ("state", "state", "state:{}"), ("nation", None, None)):
            g = t12 if col is None else t12[t12[col].notna()]
            key = ["period"] if col is None else [col, "period"]
            s = g.groupby(key)[list(TOTAL_VARS)].sum().reset_index()
            s["geo_id"] = "nation:US" if col is None else s[col].map(fmt.format)
            for v, mid in TOTAL_VARS.items():
                if mid in self.metrics:
                    parts.append(pd.DataFrame({"metric_id": mid, "geo_id": s["geo_id"], "period": s["period"].dt.date,
                                               "value": s[v].round(0), "moe": None}))
        obs = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=["metric_id", "geo_id", "period", "value", "moe"])
        if self.ctx:
            known = {f"cbsa:{c}" for c, _ in cbsas}
            obs = obs[~obs["geo_id"].str.startswith("cbsa:") | obs["geo_id"].isin(known)]
        obs = self.keep_declared_levels(obs.reset_index(drop=True))

        mix = self.build_mix(js.get("mix") or {}, last)
        latest = t12[t12["period"] == t12["period"].max()] if len(t12) else t12
        if self.ctx:
            self.save_ports(ports, latest, mix, date.fromisoformat(last + "-01"))
        val_latest = latest.groupby("PORT")["GEN_VAL_MO"].sum() if len(latest) else pd.Series(dtype=float)
        matched = ports.set_index("port")["cbsa"].notna().reindex(val_latest.index, fill_value=False)
        p = Parsed(obs=obs, geos=empty_geos(),
                   expectations=Expectations(min_rows=500, min_places={"cbsa": 50, "state": 40}, max_null_share=0.0,
                                             revision_tolerance=1.0, max_big_revision_share=1.0))
        p.notes = {"latest_month": last, "ports": int(len(ports)),
                   "ports_matched_to_metro": int(ports["cbsa"].notna().sum()),
                   "import_value_share_in_matched_metros": round(float(val_latest[matched].sum() / val_latest.sum()), 3)
                   if val_latest.sum() else None,
                   "mix_rows": int(len(mix))}
        return p

    def build_mix(self, mix: dict, last: str) -> pd.DataFrame:
        out = []
        for kind, code, name in (("country", "CTY_CODE", "CTY_NAME"), ("product", "I_COMMODITY", "I_COMMODITY_SDESC")):
            frames = []
            for k, data in mix.items():
                kk, t = k.split("|")
                df = rows(data)
                if kk == kind and len(df):
                    frames.append(df.assign(time=t))
            if not frames:
                continue
            df = pd.concat(frames, ignore_index=True)
            df["GEN_VAL_YR"] = pd.to_numeric(df["GEN_VAL_YR"], errors="coerce").fillna(0)
            df = df[df["PORT"].astype(str).str.fullmatch(r"\d{4}")]
            df = df[df[code].map(is_country)] if kind == "country" else df[df[code].astype(str).str.fullmatch(r"\d{2}")]
            labels = df.sort_values("time").groupby(code)[name].last()
            t = self.trailing(df, ["PORT", code], "GEN_VAL_YR", last)
            t = t[t["value"] > 0]
            out.append(pd.DataFrame({"port": t["PORT"], "kind": kind, "code": t[code],
                                     "name": t[code].map(labels).fillna(""), "value_usd": t["value"]}))
        return pd.concat(out, ignore_index=True) if out else pd.DataFrame(columns=["port", "kind", "code", "name", "value_usd"])

    def save_ports(self, ports: pd.DataFrame, latest: pd.DataFrame, mix: pd.DataFrame, period: date) -> None:
        t = latest.set_index("PORT") if len(latest) else pd.DataFrame()
        with self.ctx.conn.cursor() as cur:
            cur.execute("delete from core.trade_port")
            with cur.copy("copy core.trade_port (port, port_name, cbsa_geo, state_fips, period, imports_12m_usd, "
                          "container_12m_usd, air_12m_usd, vessel_tons_12m) from stdin") as cp:
                for r in ports.itertuples(index=False):
                    v = t.loc[r.port] if r.port in t.index else None
                    vals = [None if v is None else float(v[c]) for c in TOTAL_VARS]
                    cp.write_row((r.port, r.port_name, f"cbsa:{r.cbsa}" if r.cbsa else None,
                                  r.state if isinstance(r.state, str) else None, period, *vals))
            cur.execute("delete from core.trade_port_mix")
            with cur.copy("copy core.trade_port_mix (port, kind, code, name, value_usd) from stdin") as cp:
                for r in mix.itertuples(index=False):
                    cp.write_row((r.port, r.kind, r.code, r.name, float(r.value_usd)))
