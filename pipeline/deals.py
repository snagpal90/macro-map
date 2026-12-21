"""Deal packets: a finished underwriting (deal.json plus files such as the Excel model) submitted to Overlay.

Cloud sessions can reach GitHub but not the database, so a packet travels as an encrypted folder in the repo:

    python -m pipeline submit-deal path/to/deal.json --file model.xlsx [--file om.pdf] [--dry-run]

validates deal.json, seals it and the files to the public key in deals/inbox.pub (libsodium sealed box, so repo
collaborators see only ciphertext) and writes deals/inbox/<slug>-<UTC time>/. Commit that folder. On main, the
deals.yml workflow runs `python -m pipeline deals-load`, which decrypts with the private key kept in the database,
upserts the deal by slug (the old row goes to core.deal_version), stores the files in R2 under deals/<deal_id>/ and
deletes the inbox folder. Field list: deals/SUBMIT-INTERFACE.md in the project files, and FIELDS below.
"""
from __future__ import annotations

import base64
import json
import re
import shutil
from datetime import date, datetime, timezone
from pathlib import Path

from nacl.public import PrivateKey, PublicKey, SealedBox

ROOT = Path(__file__).resolve().parent.parent
PUBKEY = ROOT / "deals" / "inbox.pub"
INBOX = ROOT / "deals" / "inbox"
SECRET_NAME = "deals_inbox_private_key"
MAX_FILE = 45 * 1024 * 1024          # GitHub refuses files over 100 MB; keep packets well under

TEXT = {"slug", "name", "address", "city", "state", "tract", "asset_type", "subtype", "status", "size_unit", "anchors",
        "broker", "decision", "decision_reason", "memo_url", "model_url", "notes"}
NUMBER = {"lat", "lon", "asking_price", "our_price", "size", "occupancy", "noi_inplace", "our_noi", "broker_cap", "our_cap",
          "exit_cap", "levered_irr", "unlevered_irr", "equity_multiple", "dscr_year1", "walt_years"}
INTEGER = {"year_built"}
DATES = {"received", "reviewed_on"}
FIELDS = TEXT | NUMBER | INTEGER | DATES | {"data"}
STATUS = {"screening", "underwritten", "pursue", "offer", "under contract", "closed", "pass", "dead"}
DECISION = {"pass", "pursue", "watch"}
FRACTIONS = {"occupancy", "broker_cap", "our_cap", "exit_cap", "levered_irr", "unlevered_irr"}


def validate(d: dict) -> list[str]:
    """Problems with a deal.json, empty when it can be submitted."""
    errs = []
    if not isinstance(d, dict):
        return ["deal.json must be an object"]
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,79}", str(d.get("slug", ""))):
        errs.append("slug: required, lowercase letters, digits and dashes (e.g. lynnhaven-green)")
    if not str(d.get("name", "")).strip():
        errs.append("name: required")
    for k, v in d.items():
        if k not in FIELDS:
            errs.append(f"{k}: unknown field (put type-specific detail under data)")
        elif v is None:
            continue
        elif k in TEXT and not isinstance(v, str):
            errs.append(f"{k}: must be text")
        elif k in NUMBER and (isinstance(v, bool) or not isinstance(v, (int, float))):
            errs.append(f"{k}: must be a number")
        elif k in INTEGER and (isinstance(v, bool) or not isinstance(v, int)):
            errs.append(f"{k}: must be a whole number")
        elif k in DATES:
            try:
                date.fromisoformat(str(v))
            except ValueError:
                errs.append(f"{k}: must be a date like 2026-12-21")
        elif k == "data" and not isinstance(v, dict):
            errs.append("data: must be an object")
    if d.get("status") is not None and d["status"] not in STATUS:
        errs.append(f"status: one of {sorted(STATUS)}")
    if d.get("decision") is not None and d["decision"] not in DECISION:
        errs.append(f"decision: one of {sorted(DECISION)}")
    for k in FRACTIONS:
        v = d.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) > 1.5:
            errs.append(f"{k}: looks like a percent ({v}); use a fraction (0.0845)")
    return errs


def _box() -> SealedBox:
    if not PUBKEY.exists():
        raise SystemExit("deals/inbox.pub is missing: the deals workflow creates it on its first run. Pull main and retry.")
    return SealedBox(PublicKey(base64.b64decode(PUBKEY.read_text().strip())))


def submit(deal_path: str, files: list[str], dry_run: bool = False, inbox: Path = INBOX) -> Path | None:
    d = json.loads(Path(deal_path).read_text())
    errs = validate(d)
    for f in files:
        p = Path(f)
        if not p.is_file():
            errs.append(f"--file {f}: not found")
        elif p.stat().st_size > MAX_FILE:
            errs.append(f"--file {f}: over {MAX_FILE // 2**20} MB; leave it out and keep it in the project files")
    if errs:
        raise SystemExit("deal.json has problems:\n  " + "\n  ".join(errs))
    if dry_run:
        print(f"OK: {d['slug']} ({d['name']}), {len(files)} file(s). Nothing written (--dry-run).")
        return None
    box = _box()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = inbox / f"{d['slug']}-{stamp}"
    out.mkdir(parents=True)
    (out / "deal.json.enc").write_bytes(box.encrypt(json.dumps(d).encode()))
    for f in files:
        name = re.sub(r"[^\w.-]+", "_", Path(f).name)
        (out / f"{name}.enc").write_bytes(box.encrypt(Path(f).read_bytes()))
    print(f"Wrote {out.relative_to(ROOT) if out.is_relative_to(ROOT) else out}. Commit it; the deals workflow loads it on main.")
    return out


# ---- loading (runs in the deals workflow, with the database) ----
def ensure_key(conn) -> PrivateKey:
    """The inbox private key from the database, created on first use (its public half is written to deals/inbox.pub)."""
    with conn.cursor() as cur:
        cur.execute("select value from core.app_secret where name = %s", (SECRET_NAME,))
        row = cur.fetchone()
        if row:
            key = PrivateKey(base64.b64decode(row[0]))
        else:
            key = PrivateKey.generate()
            cur.execute("insert into core.app_secret (name, value) values (%s, %s)",
                        (SECRET_NAME, base64.b64encode(bytes(key)).decode()))
            conn.commit()
    pub = base64.b64encode(bytes(key.public_key)).decode()
    if not PUBKEY.exists() or PUBKEY.read_text().strip() != pub:
        PUBKEY.parent.mkdir(parents=True, exist_ok=True)
        PUBKEY.write_text(pub + "\n")
    return key


def load_inbox(conn, archive, inbox: Path = INBOX) -> list[dict]:
    key = ensure_key(conn)
    box = SealedBox(key)
    done = []
    for folder in sorted(p for p in inbox.glob("*") if p.is_dir()):
        try:
            d = json.loads(box.decrypt((folder / "deal.json.enc").read_bytes()))
            errs = validate(d)
            if errs:
                raise ValueError("; ".join(errs))
            with conn.cursor() as cur:
                cur.execute("select (core.deal_upsert(%s::jsonb, 'submit-deal')).deal_id", (json.dumps(d),))
                deal_id = cur.fetchone()[0]
                added = []
                for f in sorted(folder.glob("*.enc")):
                    if f.name == "deal.json.enc":
                        continue
                    data = box.decrypt(f.read_bytes())
                    name = f.name[:-4]
                    k = archive.put(f"deals/{deal_id}/{folder.name.rsplit('-', 1)[-1]}-{name}", data)
                    added.append({"name": name, "key": k, "size": len(data),
                                  "added": datetime.now(timezone.utc).isoformat(timespec="seconds")})
                if added:
                    cur.execute("update core.deal set files = files || %s::jsonb where deal_id = %s",
                                (json.dumps(added), deal_id))
            conn.commit()
            shutil.rmtree(folder)
            done.append({"folder": folder.name, "deal_id": deal_id, "files": len(added)})
        except Exception as e:  # noqa: BLE001 - one bad packet must not block the rest
            conn.rollback()
            print(f"::error::{folder.name}: {e}")
            done.append({"folder": folder.name, "error": str(e)})
    return done
