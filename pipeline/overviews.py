"""Copies hand-researched market stories (overviews/<geo>.json, e.g. overviews/cbsa-47260.json) into core.market_overview.

Stories written in the app are saved there too, as newer versions. A changed file is added as a new version; a file that
was already loaded is never loaded again, so it can't bury a newer story from the app.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

OVERVIEWS = Path(__file__).resolve().parent.parent / "overviews"


def files() -> dict[str, Path]:
    return {p.stem.replace("-", ":", 1): p for p in sorted(OVERVIEWS.glob("*.json"))}


def sync(conn) -> list[str]:
    """Adds stories whose file is new or changed; returns the places written. Skips places not loaded yet."""
    written = []
    with conn.cursor() as cur:
        for geo_id, path in files().items():
            text = path.read_text()
            if json.loads(text)["geo_id"] != geo_id:
                raise ValueError(f"{path.name} holds the story for another place")
            cur.execute("""insert into core.market_overview (geo_id, doc, origin, sha256)
                           select %s, %s::jsonb, 'repo', %s where exists (select 1 from core.geography where geo_id = %s)
                           on conflict (geo_id, sha256) do nothing returning geo_id""",
                        (geo_id, text, hashlib.sha256(text.encode()).hexdigest(), geo_id))
            if cur.fetchone():
                written.append(geo_id)
    conn.commit()
    return written
