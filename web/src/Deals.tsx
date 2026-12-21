// Deals: a private log of every deal screened, one row per OM. Visible only to the app's owner.
// Deals arrive three ways: "New deal" here, "Save as deal" on a Sites sheet, or a finished underwriting packet
// (deal.json plus its files), submitted here or by a Claude session with `python -m pipeline submit-deal`.
import { useEffect, useMemo, useRef, useState } from "react";
import { DEAL_DECISION, DEAL_STATUS, type Api, type Deal, type DealStatus } from "./types";

type Kind = "text" | "usd" | "pct" | "num" | "int" | "date" | "status" | "decision" | "long" | "url";
const FIELDS: { k: keyof Deal; label: string; kind: Kind }[] = [
  { k: "name", label: "Name", kind: "text" },
  { k: "address", label: "Address", kind: "text" },
  { k: "city", label: "City", kind: "text" },
  { k: "state", label: "State", kind: "text" },
  { k: "asset_type", label: "Property type", kind: "text" },
  { k: "subtype", label: "Subtype", kind: "text" },
  { k: "status", label: "Stage", kind: "status" },
  { k: "asking_price", label: "Asking price", kind: "usd" },
  { k: "our_price", label: "Our price", kind: "usd" },
  { k: "size", label: "Size", kind: "num" },
  { k: "size_unit", label: "Size unit (sf, units, towers, acres, keys)", kind: "text" },
  { k: "year_built", label: "Year built", kind: "int" },
  { k: "occupancy", label: "Occupancy", kind: "pct" },
  { k: "noi_inplace", label: "Broker NOI (Year 1)", kind: "usd" },
  { k: "our_noi", label: "Our NOI (Year 1)", kind: "usd" },
  { k: "broker_cap", label: "Broker cap rate", kind: "pct" },
  { k: "our_cap", label: "Our cap rate", kind: "pct" },
  { k: "exit_cap", label: "Exit cap rate", kind: "pct" },
  { k: "levered_irr", label: "Levered IRR", kind: "pct" },
  { k: "unlevered_irr", label: "Unlevered IRR", kind: "pct" },
  { k: "equity_multiple", label: "Equity multiple", kind: "num" },
  { k: "dscr_year1", label: "DSCR, Year 1", kind: "num" },
  { k: "walt_years", label: "WALT (years)", kind: "num" },
  { k: "anchors", label: "Anchors / key tenants", kind: "text" },
  { k: "broker", label: "Broker", kind: "text" },
  { k: "received", label: "OM received", kind: "date" },
  { k: "reviewed_on", label: "Reviewed on", kind: "date" },
  { k: "decision", label: "Decision", kind: "decision" },
  { k: "decision_reason", label: "Why", kind: "long" },
  { k: "memo_url", label: "Memo link", kind: "url" },
  { k: "model_url", label: "Model link", kind: "url" },
  { k: "notes", label: "Notes", kind: "long" },
];

const usd = (v: number | null | undefined) => (v == null ? "–" : v >= 1e6 ? `$${(v / 1e6).toFixed(2)}M` : `$${Math.round(v).toLocaleString()}`);
const pct = (v: number | null | undefined, d = 1) => (v == null ? "–" : `${(v * 100).toFixed(d)}%`);
const day = (s: string | null | undefined) => (s ? new Date(s.length === 10 ? s + "T12:00:00" : s).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" }) : "–");
const perUnit = (d: Deal) => (d.asking_price && d.size ? d.asking_price / d.size : null);
const unitLabel = (u: string | null) => (u === "sf" || !u ? "SF" : u.replace(/s$/, ""));
const STAGE: Record<string, string> = Object.fromEntries(DEAL_STATUS.map((s) => [s, s[0].toUpperCase() + s.slice(1)]));
const today = () => new Date().toISOString().slice(0, 10);

function toInput(v: unknown, kind: Kind): string {
  if (v == null) return "";
  if (kind === "pct") return String(Math.round(Number(v) * 100000) / 1000);
  return String(v);
}
function fromInput(s: string, kind: Kind): unknown {
  const t = s.trim();
  if (!t) return null;
  if (kind === "usd" || kind === "num" || kind === "int") {
    const n = Number(t.replace(/[$,\s]/g, ""));
    return Number.isFinite(n) ? (kind === "int" ? Math.round(n) : n) : null;
  }
  if (kind === "pct") {
    const n = Number(t.replace(/[%\s]/g, ""));
    return Number.isFinite(n) ? n / 100 : null;
  }
  return t;
}

function Editor({ api, deal, onSaved, onDeleted, onOpenSite, onClose }: {
  api: Api; deal: Deal | null; onSaved: (d: Deal) => void; onDeleted: () => void;
  onOpenSite: (lat: number, lon: number, label: string, tract: string | null) => void; onClose: () => void;
}) {
  const [form, setForm] = useState<Record<string, string>>(() =>
    Object.fromEntries(FIELDS.map((f) => [f.k, toInput(deal?.[f.k] ?? (f.k === "status" ? "screening" : f.k === "asset_type" ? "retail" : f.k === "size_unit" ? "sf" : null), f.kind)])));
  const [files, setFiles] = useState(deal?.files ?? []);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [confirmDel, setConfirmDel] = useState(false);
  const fileIn = useRef<HTMLInputElement>(null);

  async function run(label: string, f: () => Promise<void>) {
    setBusy(label); setErr(null);
    try { await f(); } catch (e) { setErr(String((e as Error).message ?? e)); }
    setBusy(null);
  }
  const payload = (extra: Record<string, unknown> = {}) => {
    const p: Record<string, unknown> = Object.fromEntries(FIELDS.map((f) => [f.k, fromInput(form[f.k] ?? "", f.kind)]));
    if (deal) p.deal_id = deal.deal_id;
    return { ...p, ...extra } as Partial<Deal>;
  };
  const save = (extra?: Record<string, unknown>) => run("save", async () => {
    const d = await api.saveDeal(payload(extra));
    onSaved(d);
  });
  const set = (k: string, v: string) => setForm((x) => ({ ...x, [k]: v }));

  async function download(key: string, name: string) {
    await run("file", async () => {
      const blob = await api.dealFile("get", { key });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = name;
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 5000);
    });
  }

  return (
    <div className="deal-edit">
      <div className="deal-edit-h">
        <h3>{deal ? deal.name : "New deal"}</h3>
        <span className="spacer" />
        {deal?.lat != null && deal.lon != null && (
          <button className="btn" onClick={() => onOpenSite(deal.lat!, deal.lon!, deal.address ?? deal.name, deal.tract)}>Market sheet</button>
        )}
        {deal && <button className="btn" disabled={!!busy} onClick={() => { set("reviewed_on", today()); save({ reviewed_on: today() }); }}>Mark reviewed today</button>}
        <button className="btn" onClick={onClose}>Close</button>
      </div>
      <form className="deal-form" onSubmit={(e) => { e.preventDefault(); save(); }}>
        {FIELDS.map((f) => (
          <label key={f.k} className={f.kind === "long" ? "wide" : ""}>
            <span>{f.label}{f.kind === "pct" ? " (%)" : ""}</span>
            {f.kind === "status" ? (
              <select value={form[f.k]} onChange={(e) => set(f.k, e.target.value)}>{DEAL_STATUS.map((s) => <option key={s} value={s}>{STAGE[s]}</option>)}</select>
            ) : f.kind === "decision" ? (
              <select value={form[f.k]} onChange={(e) => set(f.k, e.target.value)}><option value="">Not decided</option>{DEAL_DECISION.map((s) => <option key={s} value={s}>{s[0].toUpperCase() + s.slice(1)}</option>)}</select>
            ) : f.kind === "long" ? (
              <textarea className="input" rows={3} value={form[f.k]} onChange={(e) => set(f.k, e.target.value)} />
            ) : (
              <input className="input" type={f.kind === "date" ? "date" : "text"} inputMode={["usd", "pct", "num", "int"].includes(f.kind) ? "decimal" : undefined}
                value={form[f.k]} onChange={(e) => set(f.k, e.target.value)} />
            )}
          </label>
        ))}
        <div className="deal-files wide">
          <span>Files</span>
          {deal ? (
            <>
              {files.length === 0 && <div className="muted small">No files yet. Attach the model, memo or OM.</div>}
              <ul>
                {files.map((f) => (
                  <li key={f.key}>
                    <button type="button" className="link" onClick={() => download(f.key, f.name)}>{f.name}</button>
                    <span className="muted small"> {(f.size / 1048576).toFixed(1)} MB · {day(f.added)}</span>
                    <button type="button" className="link danger" onClick={() => run("file", async () => setFiles(await api.dealFile("delete", { deal: deal.deal_id, key: f.key })))}>Remove</button>
                  </li>
                ))}
              </ul>
              <input ref={fileIn} type="file" multiple hidden onChange={(e) => {
                const list = Array.from(e.target.files ?? []);
                e.target.value = "";
                run("file", async () => { for (const file of list) setFiles(await api.dealFile("put", { deal: deal.deal_id, file })); });
              }} />
              <button type="button" className="btn" disabled={!!busy} onClick={() => fileIn.current?.click()}>{busy === "file" ? "Working…" : "Attach files"}</button>
            </>
          ) : <div className="muted small">Save the deal first, then attach files.</div>}
        </div>
        {err && <div className="error small wide">{err}</div>}
        <div className="deal-actions wide">
          {deal && (confirmDel
            ? <span className="confirm">Delete this deal and its files? <button type="button" className="link danger" onClick={() => run("delete", async () => {
                const keys = await api.deleteDeal(deal.deal_id);
                for (const key of keys) await api.dealFile("delete", { deal: deal.deal_id, key }).catch(() => null);
                onDeleted();
              })}>Yes, delete</button> <button type="button" className="link" onClick={() => setConfirmDel(false)}>No</button></span>
            : <button type="button" className="link danger" onClick={() => setConfirmDel(true)}>Delete deal</button>)}
          {deal?.versions ? <span className="muted small">{deal.versions} earlier version{deal.versions === 1 ? "" : "s"} kept</span> : null}
          <span className="spacer" />
          <button type="submit" className="btn primary" disabled={!!busy || !form.name?.trim()}>{busy === "save" ? "Saving…" : "Save"}</button>
        </div>
      </form>
    </div>
  );
}

type SortKey = "updated_at" | "name" | "asking_price" | "per_unit" | "broker_cap" | "our_cap" | "levered_irr" | "reviewed_on" | "status";

export default function Deals({ api, onOpenSite, draft, onDraftUsed }: {
  api: Api;
  onOpenSite: (lat: number, lon: number, label: string, tract: string | null) => void;
  /** a new deal started from a Sites sheet */
  draft?: Partial<Deal> | null;
  onDraftUsed?: () => void;
}) {
  const [rows, setRows] = useState<Deal[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [open, setOpen] = useState<Deal | "new" | null>(null);
  const [stage, setStage] = useState<DealStatus | "all">("all");
  const [type, setType] = useState("all");
  const [q, setQ] = useState("");
  const [sort, setSort] = useState<{ k: SortKey; desc: boolean }>({ k: "updated_at", desc: true });
  const [note, setNote] = useState<string | null>(null);
  const packetIn = useRef<HTMLInputElement>(null);

  const load = () => api.deals().then(setRows).catch((e) => setErr(String(e.message ?? e)));
  useEffect(() => { load(); }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // "Save as deal" from Sites: create it right away, then open it
  useEffect(() => {
    if (!draft) return;
    api.saveDeal(draft).then(async (d) => { onDraftUsed?.(); await load(); openDeal(d.deal_id); })
      .catch((e) => { onDraftUsed?.(); setErr(String(e.message ?? e)); });
  }, [draft]); // eslint-disable-line react-hooks/exhaustive-deps

  async function openDeal(id: number) {
    const d = await api.deal(id);
    setOpen(d);
  }

  async function submitPacket(list: File[]) {
    setErr(null); setNote(null);
    const json = list.find((f) => f.name.toLowerCase().endsWith(".json"));
    if (!json) { setErr("Pick the packet's deal.json, plus any files that go with it (model, memo, OM)."); return; }
    try {
      const p = JSON.parse(await json.text()) as Partial<Deal>;
      if (!p.name) throw new Error("deal.json needs a name.");
      const d = await api.saveDeal(p);
      for (const f of list) if (f !== json) await api.dealFile("put", { deal: d.deal_id, file: f });
      setNote(`${d.name}: saved${list.length > 1 ? ` with ${list.length - 1} file${list.length > 2 ? "s" : ""}` : ""}.`);
      await load();
      openDeal(d.deal_id);
    } catch (e) {
      setErr(`Couldn't submit the packet: ${String((e as Error).message ?? e)}`);
    }
  }

  const types = useMemo(() => Array.from(new Set((rows ?? []).map((r) => r.asset_type))).sort(), [rows]);
  const counts = Object.fromEntries(DEAL_STATUS.map((s) => [s, (rows ?? []).filter((r) => r.status === s).length]));
  const shown = useMemo(() => {
    const needle = q.trim().toLowerCase();
    const val = (r: Deal): number | string => (sort.k === "per_unit" ? perUnit(r) ?? -Infinity : (r[sort.k] as number | string | null) ?? (typeof r[sort.k] === "string" ? "" : -Infinity));
    return (rows ?? [])
      .filter((r) => (stage === "all" || r.status === stage) && (type === "all" || r.asset_type === type))
      .filter((r) => !needle || [r.name, r.city, r.state, r.address, r.anchors, r.broker, r.notes].some((x) => x?.toLowerCase().includes(needle)))
      .sort((a, b) => {
        const x = val(a), y = val(b);
        const c = typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y));
        return sort.desc ? -c : c;
      });
  }, [rows, stage, type, q, sort]);
  const th = (k: SortKey, label: string, num = true) => (
    <th className={(num ? "num " : "") + "sortable"} onClick={() => setSort((s) => ({ k, desc: s.k === k ? !s.desc : true }))}>
      {label}{sort.k === k ? (sort.desc ? " ↓" : " ↑") : ""}
    </th>
  );

  return (
    <div className="rankings deals">
      <div className="rank-toolbar">
        <div>
          <h2>Deals</h2>
          <div className="muted small">Every deal screened, with its underwriting and your decision. Private to you.</div>
        </div>
        <div className="row gap">
          <input className="input" placeholder="Search name, city, tenant" value={q} onChange={(e) => setQ(e.target.value)} />
          {types.length > 1 && (
            <select value={type} onChange={(e) => setType(e.target.value)} aria-label="Property type">
              <option value="all">All types</option>{types.map((t) => <option key={t} value={t}>{t}</option>)}
            </select>
          )}
          <input ref={packetIn} type="file" multiple hidden accept=".json,.xlsx,.xlsm,.pdf,.docx,.csv,.png,.jpg"
            onChange={(e) => { const l = Array.from(e.target.files ?? []); e.target.value = ""; submitPacket(l); }} />
          <button className="btn" onClick={() => packetIn.current?.click()} title="Pick a deal.json and the files that go with it">Submit packet</button>
          <button className="btn primary" onClick={() => setOpen("new")}>+ New deal</button>
        </div>
      </div>
      <div className="seg deal-stages">
        <button className={stage === "all" ? "on" : ""} onClick={() => setStage("all")}>All <span className="muted">{rows?.length ?? 0}</span></button>
        {DEAL_STATUS.map((s) => counts[s] > 0 && (
          <button key={s} className={stage === s ? "on" : ""} onClick={() => setStage(s)}>{STAGE[s]} <span className="muted">{counts[s]}</span></button>
        ))}
      </div>
      {err && <div className="error">{err}</div>}
      {note && <div className="note-ok small">{note}</div>}
      {open && (
        <Editor key={open === "new" ? "new" : open.deal_id + open.updated_at} api={api} deal={open === "new" ? null : open}
          onOpenSite={onOpenSite} onClose={() => setOpen(null)}
          onSaved={async (d) => { await load(); openDeal(d.deal_id); setNote(`${d.name}: saved.`); }}
          onDeleted={async () => { setOpen(null); await load(); }} />
      )}
      {!rows && !err && <div className="muted pad">Loading…</div>}
      {rows && rows.length === 0 && !open && (
        <div className="muted pad">No deals yet. Add one with "+ New deal", save one from a Sites sheet, or submit an underwriting packet.</div>
      )}
      {rows && rows.length > 0 && (
        <div className="table-wrap">
          <table className="ts-table deals-table">
            <thead>
              <tr>
                {th("name", "Deal", false)}
                <th>Type</th>
                {th("status", "Stage", false)}
                <th>Decision</th>
                {th("reviewed_on", "Reviewed", false)}
                {th("asking_price", "Asking")}
                {th("per_unit", "Per unit")}
                {th("broker_cap", "Broker cap")}
                {th("our_cap", "Our cap")}
                {th("levered_irr", "Levered IRR")}
                <th className="num">Occupancy</th>
                <th className="num">Files</th>
                {th("updated_at", "Updated", false)}
              </tr>
            </thead>
            <tbody>
              {shown.map((r) => (
                <tr key={r.deal_id} className={"clickable" + (open !== "new" && open?.deal_id === r.deal_id ? " on" : "")} onClick={() => openDeal(r.deal_id)}>
                  <td><b>{r.name}</b><div className="muted tiny">{[r.city, r.state].filter(Boolean).join(", ")}</div></td>
                  <td>{r.asset_type}{r.subtype ? <div className="muted tiny">{r.subtype}</div> : null}</td>
                  <td><span className={`tag ds-${r.status.replace(/ /g, "-")}`}>{STAGE[r.status]}</span></td>
                  <td>{r.decision ? <span className={`tag dd-${r.decision}`}>{r.decision[0].toUpperCase() + r.decision.slice(1)}</span> : <span className="muted">–</span>}</td>
                  <td>{day(r.reviewed_on)}</td>
                  <td className="num">{usd(r.asking_price)}</td>
                  <td className="num">{perUnit(r) != null ? `$${Math.round(perUnit(r)!).toLocaleString()}/${unitLabel(r.size_unit)}` : "–"}</td>
                  <td className="num">{pct(r.broker_cap, 2)}</td>
                  <td className="num">{pct(r.our_cap, 2)}</td>
                  <td className="num">{pct(r.levered_irr)}</td>
                  <td className="num">{pct(r.occupancy, 0)}</td>
                  <td className="num">{r.files.length || "–"}</td>
                  <td>{day(r.updated_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
