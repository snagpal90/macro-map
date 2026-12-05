"""Loads and validates the YAML layer registry (registry/sources.yaml, registry/metrics.yaml)."""
from __future__ import annotations

import hashlib

import json
from dataclasses import dataclass, field
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
LEVELS = ("nation", "state", "cbsa", "county", "zip", "tract")
ROLES = ("driver", "outcome", "context")
FREQS = ("annual", "quarterly", "monthly", "weekly", "daily")
GROWTH = ("pct", "diff", "none")
STATUSES = ("live", "planned")


@dataclass(frozen=True)
class Source:
    source_id: str
    name: str
    agency: str
    homepage: str | None = None
    terms_note: str | None = None
    secret: str | None = None
    schedule: str = "daily"
    lag: str | None = None
    stale_after_days: int | None = None


@dataclass(frozen=True)
class Metric:
    metric_id: str
    name: str
    unit: str
    source: str
    role: str
    frequency: str
    levels: tuple[str, ...]
    growth: str = "pct"
    is_flow: bool = False
    active: bool = True
    status: str = "planned"
    description: str | None = None
    config: dict = field(default_factory=dict)


class RegistryError(ValueError):
    pass


@dataclass
class Registry:
    sources: dict[str, Source]
    metrics: dict[str, Metric]

    def metrics_for(self, source_id: str, live_only: bool = True) -> list[Metric]:
        return [m for m in self.metrics.values()
                if m.source == source_id and (m.status == "live" or not live_only)]


def load(root: Path = ROOT) -> Registry:
    src_raw = yaml.safe_load((root / "registry" / "sources.yaml").read_text())["sources"]
    met_raw = yaml.safe_load((root / "registry" / "metrics.yaml").read_text())["metrics"]
    sources = {k: Source(source_id=k, **v) for k, v in src_raw.items()}
    metrics: dict[str, Metric] = {}
    errors: list[str] = []
    for k, v in met_raw.items():
        v = dict(v)
        v["levels"] = tuple(v.get("levels", ()))
        v["config"] = v.get("config") or {}
        try:
            m = Metric(metric_id=k, **v)
        except TypeError as e:
            errors.append(f"{k}: {e}")
            continue
        if m.source not in sources:
            errors.append(f"{k}: unknown source '{m.source}'")
        if m.role not in ROLES:
            errors.append(f"{k}: role must be one of {ROLES}")
        if m.frequency not in FREQS:
            errors.append(f"{k}: frequency must be one of {FREQS}")
        if m.growth not in GROWTH:
            errors.append(f"{k}: growth must be one of {GROWTH}")
        if m.status not in STATUSES:
            errors.append(f"{k}: status must be one of {STATUSES}")
        bad = [lv for lv in m.levels if lv not in LEVELS]
        if not m.levels or bad:
            errors.append(f"{k}: levels must be a non-empty subset of {LEVELS}")
        metrics[k] = m
    if errors:
        raise RegistryError("Registry problems:\n  " + "\n  ".join(errors))
    return Registry(sources=sources, metrics=metrics)


def sync_to_db(reg: Registry, conn) -> None:
    """Upsert sources and metrics so the app's layer menu matches the YAML."""
    with conn.cursor() as cur:
        for s in reg.sources.values():
            cur.execute(
                """insert into core.source (source_id, name, agency, homepage, terms_note, lag, stale_after_days)
                   values (%s, %s, %s, %s, %s, %s, %s)
                   on conflict (source_id) do update set name = excluded.name, agency = excluded.agency,
                     homepage = excluded.homepage, terms_note = excluded.terms_note, lag = excluded.lag,
                     stale_after_days = excluded.stale_after_days,
                     updated_at = now()""",
                (s.source_id, s.name, s.agency, s.homepage, s.terms_note, s.lag, s.stale_after_days),
            )
        for m in reg.metrics.values():
            cur.execute(
                """insert into core.metric (metric_id, name, description, unit, source_id, role, frequency,
                                            levels, growth, is_flow, active, config)
                   values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                   on conflict (metric_id) do update set name = excluded.name, description = excluded.description,
                     unit = excluded.unit, source_id = excluded.source_id, role = excluded.role,
                     frequency = excluded.frequency, levels = excluded.levels, growth = excluded.growth,
                     is_flow = excluded.is_flow, active = excluded.active, config = excluded.config,
                     updated_at = now()""",
                (m.metric_id, m.name, m.description, m.unit, m.source, m.role, m.frequency, list(m.levels),
                 m.growth, m.is_flow, m.active and m.status == "live", json.dumps(m.config | {"status": m.status})),
            )
    sync_ideas(conn)
    conn.commit()


def load_ideas(root: Path = ROOT) -> dict[str, dict]:
    p = root / "registry" / "ideas.yaml"
    return (yaml.safe_load(p.read_text()) or {}).get("ideas", {}) if p.exists() else {}


def sync_ideas(conn, root: Path = ROOT) -> None:
    """Add new ideas from YAML; update one only when its YAML text changed (app edits stick otherwise)."""
    with conn.cursor() as cur:
        cur.execute("select to_regclass('core.idea')")
        if cur.fetchone()[0] is None:
            return
        for i, (key, v) in enumerate(load_ideas(root).items()):
            digest = hashlib.sha256(json.dumps(v, sort_keys=True).encode()).hexdigest()[:16]
            cur.execute(
                """insert into core.idea (key, title, status, category, notes, link, sort, yaml_hash, updated_by)
                   values (%s, %s, %s, %s, %s, %s, %s, %s, 'registry')
                   on conflict (key) do update set title = excluded.title, status = excluded.status,
                     category = excluded.category, notes = excluded.notes, link = excluded.link,
                     yaml_hash = excluded.yaml_hash, updated_at = now(), updated_by = 'registry'
                   where core.idea.yaml_hash is distinct from excluded.yaml_hash""",
                (key, v["title"], v.get("status", "idea"), v.get("category"), (v.get("notes") or "").strip() or None,
                 v.get("link"), i, digest),
            )
