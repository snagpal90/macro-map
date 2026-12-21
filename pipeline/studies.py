"""Copies each study's app file (studies/<name>/projections.json) into core.study for the Projections tab."""
from __future__ import annotations

import hashlib
from pathlib import Path

STUDIES = Path(__file__).resolve().parent.parent / "studies"


def files() -> dict[str, Path]:
    return {p.parent.name: p for p in sorted(STUDIES.glob("*/projections.json"))}


def sync(conn) -> list[str]:
    """Upserts studies whose file changed; returns the names written."""
    written = []
    with conn.cursor() as cur:
        for name, path in files().items():
            text = path.read_text()
            sha = hashlib.sha256(text.encode()).hexdigest()
            cur.execute("select sha256 from core.study where name = %s", (name,))
            row = cur.fetchone()
            if row and row[0] == sha:
                continue
            cur.execute("""insert into core.study (name, body, sha256, updated_at) values (%s, %s::jsonb, %s, now())
                           on conflict (name) do update set body = excluded.body, sha256 = excluded.sha256, updated_at = now()""",
                        (name, text, sha))
            written.append(name)
    conn.commit()
    return written
