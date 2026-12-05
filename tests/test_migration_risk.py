import io
import zipfile
from datetime import date

import pandas as pd

from pipeline import db, registry
from pipeline.loaders.base import RawFile
from pipeline.loaders.fema_nri import FemaNriLoader
from pipeline.loaders.irs_migration import IrsMigrationLoader

IN = """y2_statefips,y2_countyfips,y1_statefips,y1_countyfips,y1_state,y1_countyname,n1,n2,agi
48,453,96,000,TX,Travis County Total Migration-US and Foreign,50000,80000,5000000
48,453,06,037,CA,Los Angeles County,3000,5000,600000
48,453,48,453,TX,Travis County Non-migrants,400000,900000,90000000
48,453,58,000,SS,Other flows - Same State,-1,-1,-1
06,037,96,000,CA,LA Total Migration-US and Foreign,40000,70000,3000000
06,037,48,453,TX,Travis County,1000,1500,90000
"""
OUT = """y1_statefips,y1_countyfips,y2_statefips,y2_countyfips,y2_state,y2_countyname,n1,n2,agi
48,453,96,000,TX,Travis County Total Migration-US and Foreign,45000,70000,4000000
06,037,96,000,CA,LA Total Migration-US and Foreign,60000,110000,7000000
"""


def test_irs_parse():
    ld = IrsMigrationLoader(registry.load().metrics_for("irs_migration"))
    p = ld.parse(RawFile("2324", IN.encode() + b"\n#OUTFLOW\n" + OUT.encode(), "csv"))
    v = p.obs.set_index(["metric_id", "geo_id"])["value"]
    assert v[("irs_net_people", "county:48453")] == 10000
    assert v[("irs_net_people", "county:06037")] == -40000
    assert v[("irs_net_agi", "county:48453")] == 1_000_000_000
    assert set(p.obs["period"]) == {date(2023, 1, 1)}
    f = p.flows.set_index(["from_geo", "to_geo"])["people"]
    assert p.flows is None or len(p.flows) == 2


def test_flows_roundtrip(conn):
    ld = IrsMigrationLoader(registry.load().metrics_for("irs_migration"))
    p = ld.parse(RawFile("2324", IN.encode() + IN.encode().split(b"\n", 1)[1] + b"\n#OUTFLOW\n" + OUT.encode(), "csv"))
    db.upsert_geographies(conn, pd.DataFrame([("county:48453", "county", "48453", "Travis County, Texas", "48"),
                                              ("county:06037", "county", "06037", "Los Angeles County, California", "06")],
                                             columns=db.GEO_COLUMNS))
    assert db.replace_flows(conn, p.flows, 3) == 2
    with conn.cursor() as cur:
        cur.execute("select public.mm_flows('county:48453')")
        r = cur.fetchone()[0]
    assert r["year"] == 2023 and r["from"][0]["name"].startswith("Los Angeles")
    assert r["net"]["06037"] == 2 * (5000 - 1500)   # duplicated pair rows are summed


def test_nri_parse():
    csv = "STCOFIPS,COUNTY,RISK_SCORE,EAL_VALT,HRCN_RISKS,WFIR_RISKS\n12086,Miami-Dade,99.9,1500000000,99.5,40.1\n04013,Maricopa,95.0,600000000,,90.2\n"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("NRI_Table_Counties.csv", csv)
    ld = FemaNriLoader(registry.load().metrics_for("fema_nri"))
    p = ld.parse(RawFile("2025-03", buf.getvalue(), "zip"))
    v = p.obs.set_index(["metric_id", "geo_id"])["value"]
    assert v[("nri_risk_score", "county:12086")] == 99.9 and v[("nri_wildfire_score", "county:04013")] == 90.2
    assert ("nri_hurricane_score", "county:04013") not in v.index


def test_irs_parse_with_bom():
    ld = IrsMigrationLoader(registry.load().metrics_for("irs_migration"))
    bom = b"\xef\xbb\xbf"
    p = ld.parse(RawFile("2324", bom + IN.encode() + b"\n#OUTFLOW\n" + bom + OUT.encode(), "csv"))
    v = p.obs.set_index(["metric_id", "geo_id"])["value"]
    assert v[("irs_net_people", "county:48453")] == 10000


def test_nri_arcgis_fallback():
    class R:
        def __init__(self, ok, content=b"", js=None):
            self.ok, self.content, self.status_code, self.headers, self._js = ok, content, 403 if not ok else 200, {}, js
            self.text = ""

        def json(self):
            return self._js

    feats = [{"attributes": {"STCOFIPS": f"{i:05d}", "NRI_VER": "March 2023", "RISK_SCORE": 50.0}} for i in range(1001, 4201)]

    class S:
        headers: dict = {}

        def get(self, url, **kw):
            if "query" not in url:
                return R(False)
            off = kw["params"]["resultOffset"]
            return R(True, js={"features": feats[off:off + 1000]})

    ld = FemaNriLoader(registry.load().metrics_for("fema_nri"), session=S())
    files = ld.fetch()
    assert files and files[0].dataset == "2023-03"
    p = ld.parse(files[0])
    assert len(p.obs[p.obs.metric_id == "nri_risk_score"]) == 3200
