"""Deals: owner lock and the deal record functions."""
import psycopg
import pytest

from tests.test_sites import OWNER, as_user

OTHER = "00000000-0000-0000-0000-00000000000b"


def call(conn, sql, *args):
    with conn.cursor() as cur:
        cur.execute(sql, args)
        return cur.fetchone()[0]


def test_only_the_owner_sees_sites_and_deals(conn):
    as_user(conn, OTHER)
    assert call(conn, "select public.mm_whoami()") == {"owner": False}
    for sql in ("select public.mm_deals()", "select public.mm_site(33.9, -84.3, null)"):
        with pytest.raises(psycopg.errors.RaiseException, match="private"):
            call(conn, sql)
        conn.rollback()
    as_user(conn, OWNER, owner=True)
    assert call(conn, "select public.mm_whoami()") == {"owner": True}
    assert call(conn, "select public.mm_deals()") == []
    # the unguarded body is not callable by app users
    with conn.cursor() as cur:
        cur.execute("""select has_function_privilege('public', 'core.site_unguarded(double precision, double precision, text)', 'execute')""")
        assert cur.fetchone()[0] is False


def test_deal_save_update_files_delete(conn):
    as_user(conn, OWNER, owner=True)
    d = call(conn, "select public.mm_deal_save(%s::jsonb)",
             '{"name": "Kempsville Crossing", "city": "Virginia Beach", "state": "VA", "asking_price": 21500000, '
             '"size_sf": 98000, "broker_cap": 0.071, "subtype": "grocery-anchored", "data": {"tenants": 14}}')
    assert d["status"] == "screening" and d["asset_type"] == "retail" and d["updated_by"] == "me@x"
    i = d["deal_id"]
    u = call(conn, "select public.mm_deal_save(%s::jsonb)", f'{{"deal_id": {i}, "status": "pursue", "notes": "Call broker"}}')
    assert u["status"] == "pursue" and u["notes"] == "Call broker" and float(u["asking_price"]) == 21500000
    assert u["data"] == {"tenants": 14}
    conn.commit()
    with pytest.raises(psycopg.errors.CheckViolation):
        call(conn, "select public.mm_deal_save(%s::jsonb)", f'{{"deal_id": {i}, "status": "maybe"}}')
    conn.rollback()
    f = call(conn, "select public.mm_deal_file(%s, %s::jsonb)", i, f'{{"name": "OM.pdf", "key": "deals/{i}/1-OM.pdf", "size": 10}}')
    assert [x["name"] for x in f] == ["OM.pdf"]
    conn.commit()
    with pytest.raises(psycopg.errors.RaiseException, match="bad file key"):
        call(conn, "select public.mm_deal_file(%s, %s::jsonb)", i, '{"name": "x", "key": "tiles/boundaries.pmtiles"}')
    conn.rollback()
    lst = call(conn, "select public.mm_deals()")
    assert len(lst) == 1 and "data" not in lst[0] and lst[0]["files"][0]["name"] == "OM.pdf"
    assert call(conn, "select public.mm_deal_delete(%s)", i) == [f"deals/{i}/1-OM.pdf"]
    assert call(conn, "select public.mm_deals()") == []


def test_packet_resubmit_updates_by_slug(conn):
    as_user(conn, OWNER, owner=True)
    a = call(conn, "select public.mm_deal_save(%s::jsonb)", '{"slug": "lynnhaven-green", "name": "Lynnhaven Green", "asset_type": "cell tower"}')
    b = call(conn, "select public.mm_deal_save(%s::jsonb)", '{"slug": "lynnhaven-green", "name": "Lynnhaven Green", "reviewed_on": "2026-12-22", "decision": "pursue", "decision_reason": "LOI at $5.4M"}')
    assert a["deal_id"] == b["deal_id"] and b["decision"] == "pursue" and b["reviewed_on"] == "2026-12-22" and b["asset_type"] == "cell tower"
    assert call(conn, "select count(*)::int from core.deal_version where deal_id = %s", a["deal_id"]) == 1
    assert call(conn, "select public.mm_deal(%s)", a["deal_id"])["versions"] == 1


# ---- packets ----
from pipeline import deals  # noqa: E402


def test_validate_packet():
    ok = {"slug": "lynnhaven-green", "name": "Lynnhaven Green", "broker_cap": 0.0845, "status": "underwritten",
          "decision": "watch", "reviewed_on": "2026-12-22", "size": 50838, "size_unit": "sf", "data": {"tenants": 5}}
    assert deals.validate(ok) == []
    bad = deals.validate({"slug": "Bad Slug", "name": "", "broker_cap": 8.45, "status": "maybe", "decision": "LOI",
                          "reviewed_on": "12/22/2026", "cap": 1, "size": "50k"})
    joined = " | ".join(bad)
    for word in ("slug", "name", "broker_cap: looks like a percent", "status", "decision", "reviewed_on",
                 "cap: unknown field", "size: must be a number"):
        assert word in joined


class MemArchive:
    def __init__(self):
        self.objects = {}

    def put(self, key, data):
        self.objects[key] = data
        return key


def test_submit_then_load(conn, tmp_path, monkeypatch):
    monkeypatch.setattr(deals, "PUBKEY", tmp_path / "inbox.pub")
    inbox = tmp_path / "inbox"
    # first workflow run creates the key and writes the public half
    assert deals.load_inbox(conn, MemArchive(), inbox) == []
    assert (tmp_path / "inbox.pub").exists()
    pj = tmp_path / "deal.json"
    pj.write_text('{"slug": "lynnhaven-green", "name": "Lynnhaven Green", "status": "underwritten", "levered_irr": 0.12}')
    model = tmp_path / "Lynnhaven Green UW.xlsx"
    model.write_bytes(b"PK fake excel")
    assert deals.submit(str(pj), [str(model)], dry_run=True, inbox=inbox) is None and not inbox.exists()
    out = deals.submit(str(pj), [str(model)], inbox=inbox)
    assert b"Lynnhaven" not in (out / "deal.json.enc").read_bytes()           # sealed, not readable in the repo
    arch = MemArchive()
    res = deals.load_inbox(conn, arch, inbox)
    assert res[0]["files"] == 1 and not out.exists()
    key = next(iter(arch.objects))
    assert key.startswith(f"deals/{res[0]['deal_id']}/") and key.endswith("Lynnhaven_Green_UW.xlsx")
    assert arch.objects[key] == b"PK fake excel"
    with conn.cursor() as cur:
        cur.execute("select status, levered_irr, files from core.deal where slug = 'lynnhaven-green'")
        status, irr, files = cur.fetchone()
    assert status == "underwritten" and float(irr) == 0.12 and files[0]["name"] == "Lynnhaven_Green_UW.xlsx"
    # resubmitting updates the same deal and keeps the old row
    pj.write_text('{"slug": "lynnhaven-green", "name": "Lynnhaven Green", "decision": "pass", "reviewed_on": "2026-12-23"}')
    deals.submit(str(pj), [], inbox=inbox)
    res2 = deals.load_inbox(conn, MemArchive(), inbox)
    assert res2[0]["deal_id"] == res[0]["deal_id"]
    with conn.cursor() as cur:
        cur.execute("select decision, status, (select count(*) from core.deal_version) from core.deal")
        assert cur.fetchone() == ("pass", "underwritten", 2)
