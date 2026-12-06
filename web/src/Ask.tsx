import { useEffect, useRef, useState, type ReactElement } from "react";
import { DEMO, supabase } from "./api";

interface Turn { role: "user" | "assistant"; text: string; error?: boolean }
interface Props { open: boolean; onClose: () => void; contextLabel: string; getContext: () => unknown; suggestions: string[] }

/** Very small Markdown: **bold**, bullet lines, paragraphs, and [Source, date] tags. */
function Rich({ text }: { text: string }) {
  const inline = (s: string, k: string) =>
    s.split(/(\*\*[^*]+\*\*|\[[^\]]{2,60}\])/g).map((p, i) =>
      p.startsWith("**") ? <b key={k + i}>{p.slice(2, -2)}</b>
        : /^\[[^\]]+\]$/.test(p) ? <span key={k + i} className="cite">{p.slice(1, -1)}</span>
        : p);
  const blocks: ReactElement[] = [];
  let list: string[] = [];
  const flush = () => { if (list.length) { blocks.push(<ul key={"u" + blocks.length}>{list.map((l, i) => <li key={i}>{inline(l, "l" + i)}</li>)}</ul>); list = []; } };
  for (const line of text.split("\n")) {
    const m = line.match(/^\s*[-*•]\s+(.*)/);
    if (m) { list.push(m[1]); continue; }
    flush();
    if (line.trim()) blocks.push(<p key={"p" + blocks.length}>{inline(line, "p" + blocks.length)}</p>);
  }
  flush();
  return <>{blocks}</>;
}

export default function Ask({ open, onClose, contextLabel, getContext, suggestions }: Props) {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [q, setQ] = useState("");
  const [busy, setBusy] = useState(false);
  const end = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  useEffect(() => { end.current?.scrollIntoView({ behavior: "smooth" }); }, [turns, busy]);
  useEffect(() => { if (open) input.current?.focus(); }, [open]);
  if (!open) return null;

  async function send(question: string) {
    const text = question.trim();
    if (!text || busy) return;
    const history = turns.filter((t) => !t.error).map(({ role, text }) => ({ role, text }));
    setTurns((t) => [...t, { role: "user", text }]);
    setQ("");
    setBusy(true);
    try {
      let answer: string;
      if (DEMO || !supabase) {
        await new Promise((r) => setTimeout(r, 700));
        answer = "This is the demo, so there's no live answer. In the real app I'd answer from the data on screen, with each number's source and date, like **+3.1%** [BLS CES, Oct 2026].";
      } else {
        const { data } = await supabase.auth.getSession();
        const res = await fetch("/api/ask", {
          method: "POST",
          headers: { "content-type": "application/json", authorization: `Bearer ${data.session?.access_token ?? ""}` },
          body: JSON.stringify({ question: text, context: getContext(), history }),
        });
        const j = await res.json().catch(() => ({ error: `Request failed (${res.status})` }));
        if (!res.ok || j.error) throw new Error(j.error ?? `Request failed (${res.status})`);
        answer = j.answer;
      }
      setTurns((t) => [...t, { role: "assistant", text: answer }]);
    } catch (e) {
      setTurns((t) => [...t, { role: "assistant", text: String((e as Error).message ?? e), error: true }]);
    } finally {
      setBusy(false);
    }
  }

  return (
    <aside className="ask" aria-label="Ask about this view">
      <header className="ask-head">
        <h2>Ask about this view</h2>
        {turns.length > 0 && <button className="linkish small" onClick={() => setTurns([])}>Clear</button>}
        <button className="icon-btn" onClick={onClose} aria-label="Close">✕</button>
      </header>
      <div className="ask-ctx">Looking at: {contextLabel}</div>
      <div className="ask-body">
        {turns.length === 0 && (
          <div className="ask-empty">
            <p className="muted">Ask what a number means, how places compare, or what changed. Answers use only Overlay's data on screen and cite the source and date.</p>
            <div className="ask-sugg">{suggestions.map((s) => <button key={s} className="sugg" onClick={() => send(s)}>{s}</button>)}</div>
          </div>
        )}
        {turns.map((t, i) => t.role === "user"
          ? <div key={i} className="ask-q">{t.text}</div>
          : <div key={i} className={"ask-a" + (t.error ? " error" : "")}><Rich text={t.text} /></div>)}
        {busy && <div className="ask-a muted"><span className="dots"><i /><i /><i /></span></div>}
        <div ref={end} />
      </div>
      <form className="ask-input" onSubmit={(e) => { e.preventDefault(); send(q); }}>
        <textarea ref={input} rows={1} value={q} placeholder={turns.length ? "Ask a follow-up…" : "Ask about what you're looking at…"}
          onChange={(e) => setQ(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(q); } }} />
        <button type="submit" className="send" disabled={!q.trim() || busy} aria-label="Send">↑</button>
      </form>
      <div className="ask-fine">Facts from Overlay's data only. No forecasts or opinions. About 5¢ a question.</div>
    </aside>
  );
}
