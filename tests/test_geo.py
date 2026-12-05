import io
import tempfile
import zipfile
from pathlib import Path

import geopandas as gpd
from shapely.geometry import box

from pipeline import geo


def _zip(gdf: gpd.GeoDataFrame) -> bytes:
    with tempfile.TemporaryDirectory() as tmp:
        gdf.to_file(Path(tmp) / "x.shp")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for f in Path(tmp).iterdir():
                z.write(f, f.name)
        return buf.getvalue()


def test_cbsa_keeps_metro_and_micro_only():
    g = gpd.GeoDataFrame({"GEOID": ["35620", "99999"], "NAME": ["New York", "Other"], "LSAD": ["M1", "M9"]},
                         geometry=[box(-74, 40, -73, 41), box(0, 0, 1, 1)], crs=4326)
    rows = geo.to_rows("cbsa", geo.read_zip(_zip(g)), 2024)
    assert list(rows["geo_id"]) == ["cbsa:35620"]


def test_tract_rows_and_upsert(conn):
    g = gpd.GeoDataFrame({"STATEFP": ["36"], "GEOID": ["36061000100"], "NAME": ["1"],
                          "NAMELSAD": ["Census Tract 1"], "NAMELSADCO": ["New York County"], "STUSPS": ["NY"]},
                         geometry=[box(-74.02, 40.69, -74.0, 40.70)], crs=4326)
    rows = geo.to_rows("tract", geo.read_zip(_zip(g)), 2024)
    assert rows.iloc[0]["name"] == "Census Tract 1, New York County, NY"
    assert geo.upsert(conn, "tract", rows) == 1
    with conn.cursor() as cur:
        cur.execute("select geom is null, ST_X(centroid) between -74.02 and -74.0 from core.geography where geo_id='tract:36061000100'")
        assert cur.fetchone() == (True, True)
