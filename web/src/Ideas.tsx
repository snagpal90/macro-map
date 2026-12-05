import { useEffect, useState } from "react";
import type { Api, Idea, IdeaDraft, IdeaStatus } from "./types";

export const STATUS_ORDER: IdeaStatus[] = ["in_progress", "scoping", "idea", "live", "parked"];
export const STATUS_NAME: Record<IdeaStatus, string> = {
  in_progress: "In progress", scoping: "Scoping", idea: "Idea", live: "Live", parked: "Parked",
};

function Editor({ draft, onSave, onCancel, onDelete }: {
  draft: IdeaDraft; onSave: (d: IdeaDraft) => Promise<void>; onCancel: () => void; onDelete?: () => Promise<void>;
}) {
  const [d, setD] = useState<IdeaDraft>(draft);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [confirmDel, setConfirmDel] = useState(false);
  const set = (k: keyof IdeaDraft, v: string) => setD((x) => ({ ...x, [k]: v }));
  async function run(f: () => Promise<void>) {
    setBusy(true); setErr(null);
    try { await f(); } catch (e) { setErr(String((e as Error).message ?? e)); setBusy(false); }
  }
  return (
    <form className="idea-edit" onSubmit={(e) => { e.preventDefault(); run(() => onSave(d)); }}>
      <input className="input title-in" placeholder="Idea or project" value={d.title} onChange={(e) => set("title", e.target.value)} autoFocus />
      <div className="idea-edit-row">
        <select value={d.status ?? "idea"} onChange={(e) => set("status", e.target.value)} aria-label="Status">
          {STATUS_ORDER.map((s) => <option key={s} value={s}>{STATUS_NAME[s]}</option>)}
        </select>
        <input className="input" placeholder="Category (e.g. New layer)" value={d.category ?? ""} onChange={(e) => set("category", e.target.value)} />
      </div>
      <textarea className="input" rows={4} placeholder="Notes: what, why, next step" value={d.notes ?? ""} onChange={(e) => set("notes", e.target.value)} />
      <input className="input" placeholder="Link (optional)" value={d.link ?? ""} onChange={(e) => set("link", e.target.value)} />
      {err && <div className="error small">{err}</div>}
      <div className="idea-edit-actions">
        {onDelete && (confirmDel
          ? <span className="confirm">Delete this? <button type="button" className="link danger" onClick={() => run(onDelete)}>Yes, delete</button> <button type="button" className="link" onClick={() => setConfirmDel(false)}>No</button></span>
          : <button type="button" className="link danger" onClick={() => setConfirmDel(true)}>Delete</button>)}
        <span className="spacer" />
        <button type="button" className="btn" onClick={onCancel} disabled={busy}>Cancel</button>
        <button type="submit" className="btn primary" disabled={busy || !d.title.trim()}>{busy ? "Saving…" : "Save"}</button>
      </div>
    </form>
  );
}

export default function Ideas({ api }: { api: Api }) {
  const [rows, setRows] = useState<Idea[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [editing, setEditing] = useState<number | "new" | null>(null);
  const [filter, setFilter] = useState<IdeaStatus | "all">("all");

  const load = () => api.ideas().then(setRows).catch((e) => setErr(String(e.message ?? e)));
  useEffect(() => { load(); }, []); // eslint-disable-line react-hooks/exhaustive-deps

  async function save(d: IdeaDraft) {
    await api.saveIdea(d);
    setEditing(null);
    await load();
  }
  async function del(id: number) {
    await api.deleteIdea(id);
    setEditing(null);
    await load();
  }

  const counts = Object.fromEntries(STATUS_ORDER.map((s) => [s, (rows ?? []).filter((r) => r.status === s).length]));
  const shown = STATUS_ORDER.filter((s) => filter === "all" || filter === s);

  return (
    <div className="rankings ideas">
      <div className="rank-toolbar">
        <div>
          <h2>Ideas & work in progress</h2>
          <div className="muted small">Layers and projects we're thinking about or building. Anyone signed in can add or edit.</div>
        </div>
        <div className="row gap">
          <div className="seg">
            <button className={filter === "all" ? "on" : ""} onClick={() => setFilter("all")}>All</button>
            {STATUS_ORDER.map((s) => counts[s] > 0 && (
              <button key={s} className={filter === s ? "on" : ""} onClick={() => setFilter(s)}>{STATUS_NAME[s]} <span className="muted">{counts[s]}</span></button>
            ))}
          </div>
          <button className="btn primary" onClick={() => setEditing("new")}>+ New idea</button>
        </div>
      </div>
      {err && <div className="error">{err}</div>}
      {!rows && !err && <div className="muted pad">Loading…</div>}
      <div className="ideas-body">
        {editing === "new" && (
          <div className="idea-card editing">
            <Editor draft={{ title: "", status: "idea" }} onSave={save} onCancel={() => setEditing(null)} />
          </div>
        )}
        {rows && shown.map((s) => {
          const items = rows.filter((r) => r.status === s);
          if (!items.length) return null;
          return (
            <section key={s}>
              <h3><span className={`dot st-${s}`} />{STATUS_NAME[s]}</h3>
              <div className="idea-grid">
                {items.map((r) => editing === r.id ? (
                  <div key={r.id} className="idea-card editing">
                    <Editor draft={{ id: r.id, title: r.title, status: r.status, category: r.category, notes: r.notes, link: r.link }}
                      onSave={save} onCancel={() => setEditing(null)} onDelete={() => del(r.id)} />
                  </div>
                ) : (
                  <button key={r.id} className="idea-card" onClick={() => setEditing(r.id)} title="Click to edit">
                    <div className="idea-top">
                      <span className={`tag st-${r.status}`}>{STATUS_NAME[r.status]}</span>
                      {r.category && <span className="idea-cat">{r.category}</span>}
                    </div>
                    <div className="idea-title">{r.title}</div>
                    {r.notes && <div className="idea-notes">{r.notes}</div>}
                    <div className="idea-foot">
                      {r.link && <a href={r.link} target="_blank" rel="noreferrer" onClick={(e) => e.stopPropagation()}>Link ↗</a>}
                      <span className="spacer" />
                      <span>Updated {new Date(r.updated_at).toLocaleDateString("en-US", { month: "short", day: "numeric" })}
                        {r.updated_by && r.updated_by !== "app" && r.updated_by !== "registry" ? ` by ${r.updated_by.split("@")[0]}` : ""}</span>
                    </div>
                  </button>
                ))}
              </div>
            </section>
          );
        })}
      </div>
    </div>
  );
}
