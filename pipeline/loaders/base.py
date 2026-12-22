"""Base class every source loader follows: fetch() raw files, parse() each into tidy observations."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from ..registry import Metric
from ..validate import Expectations

USER_AGENT = "macro-map-pipeline/0.1 (private research tool)"
# Worth another try: rate limits, server errors and gateway timeouts (520-524 are Cloudflare's)
RETRY_STATUS = (429, 500, 502, 503, 504, 520, 521, 522, 523, 524)


def retrying_session(retries: int) -> requests.Session:
    """A session that repeats a failed call after 10, 20, 40... seconds. When every try fails the caller gets the
    last response (or error), as without retries. Timeouts are slow already, so those get one more try only.
    Every POST the loaders make is a query, so repeating one is safe."""
    s = requests.Session()
    if retries:
        policy = Retry(total=retries, connect=1, read=1, status=retries, backoff_factor=10,
                       status_forcelist=RETRY_STATUS, allowed_methods=None, raise_on_status=False,
                       respect_retry_after_header=False)   # a server may ask for hours; the next run is soon enough
        s.mount("https://", HTTPAdapter(max_retries=policy))
        s.mount("http://", HTTPAdapter(max_retries=policy))
    return s


@dataclass
class RawFile:
    dataset: str            # stable name for this file within the source, e.g. 'MORTGAGE30US'
    data: bytes             # untouched bytes as downloaded
    ext: str                # 'csv', 'json', 'xlsx'
    url: str | None = None
    published_at: date | None = None


@dataclass
class Parsed:
    obs: pd.DataFrame       # columns: metric_id, geo_id, period, value, moe
    geos: pd.DataFrame      # columns: geo_id, level, code, name, state_fips
    expectations: Expectations = field(default_factory=Expectations)
    crosswalk: pd.DataFrame | None = None   # columns: from_geo, to_geo, weight, method


def empty_geos() -> pd.DataFrame:
    return pd.DataFrame(columns=["geo_id", "level", "code", "name", "state_fips"])


class Context:
    """What a loader may ask the database. None in dry runs."""

    def __init__(self, conn):
        self.conn = conn

    def existing_periods(self, metric_ids: list[str]) -> set[date]:
        with self.conn.cursor() as cur:
            cur.execute("""select distinct o.period from core.observation o join core.metric m using (metric_key)
                           where m.metric_id = any(%s)""", (metric_ids,))
            return {r[0] for r in cur.fetchall()}

    def geo_codes(self, level: str, with_shape_only: bool = True) -> list[str]:
        with self.conn.cursor() as cur:
            cur.execute("select code from core.geography where level = %s"
                        + (" and boundary_vintage is not null" if with_shape_only else "") + " order by code", (level,))
            return [r[0] for r in cur.fetchall()]


class Loader:
    source_id: str = ""
    http_retries: int = 3       # 0 for loaders that pace and repeat their own calls

    def __init__(self, metrics: list[Metric], api_key: str | None = None, session: requests.Session | None = None,
                 context: Context | None = None):
        self.metrics = {m.metric_id: m for m in metrics}
        self.api_key = api_key
        self.ctx = context
        self.http = session or retrying_session(self.http_retries)
        self.http.headers.setdefault("User-Agent", USER_AGENT)

    def get(self, url: str, **params) -> requests.Response:
        r = self.http.get(url, params=params or None, timeout=120)
        r.raise_for_status()
        return r

    def fetch(self) -> list[RawFile]:
        raise NotImplementedError

    def parse(self, raw: RawFile) -> Parsed:
        raise NotImplementedError

    def keep_declared_levels(self, obs: pd.DataFrame) -> pd.DataFrame:
        """Drop rows at geo levels a metric doesn't declare in the registry."""
        if obs.empty:
            return obs
        level = obs["geo_id"].str.split(":").str[0]
        allowed = obs["metric_id"].map(lambda m: self.metrics[m].levels)
        mask = [lv in al for lv, al in zip(level, allowed)]
        return obs[mask].reset_index(drop=True)
