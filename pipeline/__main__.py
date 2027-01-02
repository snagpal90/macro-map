"""Command line entry point.

  python -m pipeline check                  validate the registry YAML
  python -m pipeline migrate                apply database migrations
  python -m pipeline sync-registry          push registry YAML into the database
  python -m pipeline run [--source fred]    fetch, archive, validate and load new releases
  python -m pipeline run --dry-run          fetch and validate only; no database writes
  python -m pipeline geo [--year Y]         load state, metro, county and tract boundaries
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import traceback

from . import db, registry, storage
from .loaders import LOADERS
from .validate import ADDITIVE_UNITS, run_checks


def run_source(reg, source_id: str, dry_run: bool, archive: storage.Archive) -> dict:
    src = reg.sources[source_id]
    metrics = reg.metrics_for(source_id)
    conn = None if dry_run else db.connect()
    from .loaders.base import Context
    loader = LOADERS[source_id](metrics, api_key=os.environ.get(src.secret) if src.secret else None,
                                context=Context(conn) if conn else None)
    summary = {"source": source_id, "files": []}
    def note_failures():
        if getattr(loader, "failures", None):
            summary["partial_failures"] = loader.failures
    try:
        for raw in loader.fetch():
            digest = storage.sha256(raw.data)
            item = {"dataset": raw.dataset, "sha256": digest[:12]}
            if conn and db.release_seen(conn, source_id, raw.dataset, digest):
                item["result"] = "unchanged"
                summary["files"].append(item)
                continue
            key = archive.put(storage.object_key(source_id, raw.dataset, digest, raw.ext), raw.data)
            parsed = loader.parse(raw)
            if conn and not parsed.obs.empty:
                db.upsert_geographies(conn, parsed.geos)
                known = db.known_geo_ids(conn, sorted(parsed.obs["geo_id"].unique()))
                unknown = ~parsed.obs["geo_id"].isin(known)
                if unknown.any():
                    item["dropped_unknown_places"] = sorted(parsed.obs.loc[unknown, "geo_id"].unique())[:20]
                    parsed.obs = parsed.obs[~unknown].reset_index(drop=True)
            prev, prev_places = None, None
            if conn and not parsed.obs.empty:
                mids = sorted(parsed.obs["metric_id"].unique())
                prev = db.latest_values(conn, mids, sorted(parsed.obs["period"].unique()))
                prev_places = db.place_counts(conn, mids)
            additive = {mid for mid, m in reg.metrics.items()
                        if (m.config or {}).get("reconcile", m.unit in ADDITIVE_UNITS)}
            checks = run_checks(parsed.obs, parsed.expectations, prev, additive=additive, prev_places=prev_places)
            item.update(rows=len(parsed.obs), checks=checks)
            if getattr(parsed, "notes", None):
                item["notes"] = parsed.notes
            if conn:
                status = "loaded" if checks["ok"] else "held"
                rid = db.record_release(conn, source_id=source_id, dataset=raw.dataset, digest=digest,
                                        file_key=key, row_count=len(parsed.obs), status=status,
                                        checks={**checks, "notes": item["notes"]} if "notes" in item else checks)
                item["inserted"] = db.load_observations(conn, rid, parsed.obs) if checks["ok"] else 0
                item["result"] = status
                if parsed.crosswalk is not None and checks["ok"]:
                    item["crosswalk_rows"] = db.replace_crosswalk(conn, parsed.crosswalk, "membership")
                if getattr(parsed, "write", None) is not None and checks["ok"]:
                    item["side_rows"] = parsed.write(conn)
                if getattr(parsed, "flows", None) is not None and checks["ok"]:
                    from .loaders.irs_migration import PAIR_YEARS
                    item["flow_rows"] = db.replace_flows(conn, parsed.flows, PAIR_YEARS)
                conn.commit()
            else:
                item["result"] = "dry-run ok" if checks["ok"] else "dry-run would hold"
            summary["files"].append(item)
        note_failures()
    finally:
        if conn:
            conn.close()
    return summary


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="pipeline")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    sub.add_parser("migrate")
    sub.add_parser("sync-registry")
    sub.add_parser("sync-studies")
    sub.add_parser("sync-overviews")
    sub.add_parser("report")
    sub.add_parser("derive")
    sub.add_parser("changes", help="work out what the newest releases changed (the app's What's new page)")
    run = sub.add_parser("run")
    run.add_argument("--source", action="append", help="source_id; repeatable. Default: every source with a loader")
    run.add_argument("--dry-run", action="store_true")
    geo = sub.add_parser("geo")
    geo.add_argument("--year", type=int)
    geo.add_argument("--levels", default="state,cbsa,county,tract")
    geo.add_argument("--if-empty", action="store_true", help="skip if boundaries are already loaded")
    sd = sub.add_parser("submit-deal", help="seal a finished underwriting into deals/inbox/ for the deals workflow")
    sd.add_argument("deal_json")
    sd.add_argument("--file", action="append", default=[], help="a file to attach (model, memo, OM); repeatable")
    sd.add_argument("--dry-run", action="store_true", help="validate only")
    sub.add_parser("deals-load", help="load deals/inbox/ into the database (deals workflow)")
    args = ap.parse_args(argv)

    if args.cmd == "submit-deal":
        from . import deals
        deals.submit(args.deal_json, args.file, args.dry_run)
        return 0
    if args.cmd == "deals-load":
        from . import deals
        with db.connect() as conn:
            print(json.dumps(deals.load_inbox(conn, storage.Archive())))
        return 0

    reg = registry.load()
    if args.cmd == "check":
        live = sum(m.status == "live" for m in reg.metrics.values())
        print(f"Registry OK: {len(reg.sources)} sources, {len(reg.metrics)} metrics ({live} live)")
        missing = [s for s in {m.source for m in reg.metrics.values() if m.status == "live"} if s not in LOADERS and s != "overlay"]
        if missing:
            print(f"Live metrics without a loader: {missing}")
            return 1
        return 0
    if args.cmd == "migrate":
        with db.connect() as conn:
            print("Applied:", db.migrate(conn) or "nothing new")
        return 0
    if args.cmd == "sync-studies":
        from . import studies
        with db.connect() as conn:
            print("Studies updated:", studies.sync(conn) or "nothing new")
        return 0
    if args.cmd == "sync-overviews":
        from . import overviews
        with db.connect() as conn:
            print("Market stories added:", overviews.sync(conn) or "nothing new")
        return 0
    if args.cmd == "derive":
        from . import derive
        with db.connect() as conn:
            print(json.dumps({"derived_rows": derive.run(conn)}))
        return 0
    if args.cmd == "changes":
        from . import changes
        with db.connect() as conn:
            print(json.dumps(changes.run(conn)))
        return 0
    if args.cmd == "report":
        with db.connect() as conn, conn.cursor() as cur:
            cur.execute("select pg_size_pretty(pg_database_size(current_database()))")
            print("Database size:", cur.fetchone()[0])
            cur.execute("""select relname, pg_size_pretty(pg_total_relation_size(c.oid)) from pg_class c
                           join pg_namespace n on n.oid = c.relnamespace
                           where n.nspname = 'core' and c.relkind = 'r' order by pg_total_relation_size(c.oid) desc""")
            for name, size in cur.fetchall():
                print(f"  {name}: {size}")
            cur.execute("select name, latest_period, age_days, stale_after_days from core.source_freshness where stale")
            for name, latest, age, limit in cur.fetchall():
                print(f"::warning::{name} looks stale: newest data {latest} is {age} days old (expected within {limit}). "
                      "Its download link or format may have changed.")
            cur.execute("select method, count(*), count(distinct to_geo) from core.geo_crosswalk group by 1")
            for method, n, metros in cur.fetchall():
                print(f"  crosswalk {method}: {n:,} county links into {metros:,} metros")
            # from the small coverage table, not the value store: whole-table scans here slowed the app
            cur.execute("""select m.metric_id, sum(c.places) from core.metric_coverage c join core.metric m using (metric_key)
                           where c.level = 'cbsa' group by 1 order by 1""")
            print("  metro values by layer:", ", ".join(f"{r[0]}={r[1]:,}" for r in cur.fetchall()))
            cur.execute("""select m.metric_id, sum(c.places), min(c.period), max(c.period),
                                  string_agg(distinct c.level, ',')
                           from core.metric_coverage c join core.metric m using (metric_key) group by 1 order by 1""")
            for r in cur.fetchall():
                print(f"  {r[0]}: {r[1]:,} values, {r[2]} to {r[3]}, levels {r[4]}")
            cur.execute("""select geo_id, name, rank, round(annual_rate_pct::numeric, 2), percentile
                           from core.growth_rank('pop_total', 'state', date '2020-07-01', date '2025-07-01')
                           order by rank limit 10""")
            print("Top 10 states by population growth, July 2020 to July 2025 (annual rate %):")
            for r in cur.fetchall():
                print(f"  {r[2]:>2}. {r[1]}: {r[3]}% (percentile {r[4]})")
        return 0
    if args.cmd == "sync-registry":
        with db.connect() as conn:
            registry.sync_to_db(reg, conn)
        print("Registry synced")
        return 0

    if args.cmd == "geo":
        from . import geo as geo_mod
        with db.connect() as conn:
            if args.if_empty:
                with conn.cursor() as cur:
                    cur.execute("select count(*) from core.geography where level = 'tract' and centroid is not null")
                    if cur.fetchone()[0] > 80000:
                        print("Boundaries already loaded")
                        return 0
            print(json.dumps(geo_mod.load(conn, args.year, args.levels.split(","), storage.Archive())))
        return 0

    # sources with their own workflow (long reads) run only when named with --source
    sources = args.source or [s for s in LOADERS if (reg.metrics_for(s) or getattr(LOADERS[s], "standalone", False))
                              and not getattr(LOADERS[s], "own_workflow", False)]
    archive = storage.Archive()
    failures = 0
    for s in sources:
        try:
            summary = run_source(reg, s, args.dry_run, archive)
        except Exception as e:  # one broken source must not stop the others
            failures += 1
            summary = {"source": s, "error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc(limit=3)}
        held = any(f.get("result") in ("held", "dry-run would hold") for f in summary.get("files", []))
        failures += int(held)
        print(json.dumps(summary, indent=2, default=str))
        for f in summary.get("files", []):    # surface check findings on the Actions run page
            for w in (f.get("checks") or {}).get("warnings", [])[:5]:
                print(f"::warning::{s} {f.get('dataset')}: {w}")
            for h in (f.get("checks") or {}).get("hard", [])[:5]:
                print(f"::error::{s} {f.get('dataset')} held: {h}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
