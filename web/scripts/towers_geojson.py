"""Writes FCC-registered towers as line-delimited GeoJSON for the map's Towers overlay: every structure standing
today plus those approved in the past 3 years and not yet built (hollow dots), with owner and owner group.
Exits 0 with nothing written if the FCC file is unreachable, so the other tiles still build.

  python web/scripts/towers_geojson.py OUT_DIR
"""
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from pipeline.loaders.fcc_asr import URL, is_built, towers  # noqa: E402

TYPE_NAMES = {"GTOWER": "Guyed tower", "LTOWER": "Lattice tower", "MTOWER": "Monopole", "TOWER": "Tower",
              "MAST": "Mast", "POLE": "Pole", "UPOLE": "Utility pole", "TREE": "Disguised tower (tree)",
              "BMAST": "Mast on building", "BPOLE": "Pole on building", "BTWR": "Tower on building",
              "BANT": "Antenna on building", "TANK": "Water tank", "STACK": "Smokestack", "SIGN": "Sign",
              "RIG": "Oil rig", "SILO": "Silo", "BRIDG": "Bridge"}


def main(out: Path) -> None:
    try:
        r = requests.get(URL, timeout=600, headers={"User-Agent": "overlay-map (data pipeline)"})
        r.raise_for_status()
        t, notes = towers(r.content)
    except Exception as e:  # noqa: BLE001
        print(f"::warning::Towers: {e}")
        return
    print("Towers:", notes)
    built = is_built(t)
    recent = t["issued"] > datetime.now() - timedelta(days=365 * 3)
    keep = t[(built & t["down"].isna()) | (~built & recent & t["down"].isna() & ~t["status"].isin(["D", "I", "T"]))]
    out.mkdir(parents=True, exist_ok=True)
    n = 0
    with open(out / "towers.geojsonl", "w") as f:
        for row in keep.itertuples(index=False):
            b = bool(row.built == row.built and row.built is not None) or row.status == "C"
            when = row.built if b and row.built == row.built else row.issued
            year = int(when.year) if when == when and when is not None else None
            props = {"owner": row.owner[:60], "owner_group": row.owner_group, "type_name": TYPE_NAMES.get(row.type, row.type),
                     "built": 1 if b else 0, "year": year, "reg": row.reg}
            big = row.owner_group in ("American Tower", "Crown Castle", "SBA")
            f.write(json.dumps({"type": "Feature", "geometry": {"type": "Point", "coordinates": [round(row.lon, 5), round(row.lat, 5)]},
                                "properties": props, "tippecanoe": {"minzoom": 3 if big else 5}}) + "\n")
            n += 1
    print(f"Towers: wrote {n} points")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
