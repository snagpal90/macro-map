// Runs the story writer (functions/api/overview.ts): reads Claude's stream, continues it when a long run pauses, checks
// the sources, adds up the cost and saves. Runs live outside the page component so switching tabs doesn't stop one.
import type { BetaContentBlockParam, BetaMessage, BetaMessageParam } from "@anthropic-ai/sdk/resources/beta/messages/messages";
import { supabase } from "./api";
import { checkDraft, type Fact, type OverviewDoc, type StorySource } from "./overviewData";
import type { Api, MarketNote } from "./types";

export interface Job { step: string; searches: number; started: number; cost: number; error?: string; done?: boolean; dropped?: number }
const jobs = new Map<string, Job>();
const listeners = new Set<() => void>();
export const jobFor = (geo: string) => jobs.get(geo) ?? null;
export function onJobs(f: () => void) { listeners.add(f); return () => { listeners.delete(f); }; }
export function clearJob(geo: string) { jobs.delete(geo); listeners.forEach((f) => f()); }
function set(geo: string, j: Partial<Job>) {
  jobs.set(geo, { step: "", searches: 0, started: Date.now(), cost: 0, ...jobs.get(geo), ...j });
  listeners.forEach((f) => f());
}

/** Claude Opus 5.6 list prices, dollars per million tokens, and web search per search (platform.claude.com, Dec 2026) */
const PRICE = { input: 4, cacheWrite: 5, cacheRead: 0.2, output: 20, search: 0.01 };
/** A run that pauses after spending this much is stopped, so one story can't eat the monthly cap */
const STOP_AT_USD = 4;
export function costOf(u: BetaMessage["usage"]): number {
  return ((u.input_tokens ?? 0) * PRICE.input + (u.cache_creation_input_tokens ?? 0) * PRICE.cacheWrite
    + (u.cache_read_input_tokens ?? 0) * PRICE.cacheRead + (u.output_tokens ?? 0) * PRICE.output) / 1e6
    + (u.server_tool_use?.web_search_requests ?? 0) * PRICE.search;
}

const EVENTS = /^(message_(start|delta|stop)|content_block_(start|delta|stop))$/;
/** Server-sent events to the one-JSON-per-line form the SDK's stream reader takes */
export function toLines(): TransformStream<string, string> {
  let buf = "";
  const line = (l: string, c: TransformStreamDefaultController<string>) => {
    if (!l.startsWith("data:")) return;
    const e = JSON.parse(l.slice(5)) as { type: string; error?: { message?: string } };
    if (e.type === "error") throw new Error(e.error?.message ?? "Claude stopped early");
    if (EVENTS.test(e.type)) c.enqueue(JSON.stringify(e) + "\n");
  };
  return new TransformStream({
    transform(chunk, c) {
      buf += chunk;
      const ls = buf.split("\n");
      buf = ls.pop()!;
      ls.forEach((l) => line(l, c));
    },
    flush(c) { if (buf) line(buf, c); },
  });
}

/** Every web address the search and fetch tools really returned */
export function seenUrls(messages: { content: unknown }[]): Set<string> {
  const out = new Set<string>();
  for (const m of messages) for (const b of (Array.isArray(m.content) ? m.content : []) as { type: string; content?: unknown }[]) {
    if (b.type === "web_search_tool_result" && Array.isArray(b.content)) for (const r of b.content as { url?: string }[]) if (r.url) out.add(r.url);
    if (b.type === "web_fetch_tool_result") { const u = (b.content as { url?: string } | undefined)?.url; if (u) out.add(u); }
  }
  return out;
}

async function ask(geo: string, body: unknown, spent: number): Promise<BetaMessage> {
  const { BetaMessageStream } = await import("@anthropic-ai/sdk/lib/BetaMessageStream");
  const token = (await supabase?.auth.getSession())?.data.session?.access_token;
  const r = await fetch("/api/overview", { method: "POST", headers: { "content-type": "application/json", authorization: `Bearer ${token ?? ""}` }, body: JSON.stringify(body) });
  if (!r.ok || !r.body) throw new Error(((await r.json().catch(() => ({}))) as { error?: string }).error ?? `The writer didn't start (${r.status})`);
  const stream = BetaMessageStream.fromReadableStream(r.body.pipeThrough(new TextDecoderStream()).pipeThrough(toLines()).pipeThrough(new TextEncoderStream()));
  stream.on("streamEvent", (e, snap) => {
    if (e.type === "content_block_start") {
      const b = e.content_block;
      const searches = (jobs.get(geo)?.searches ?? 0) + (b.type === "server_tool_use" && b.name === "web_search" ? 1 : 0);
      if (b.type === "tool_use") set(geo, { step: "Writing the story", searches });
      else if (b.type === "server_tool_use") set(geo, { step: b.name === "web_fetch" ? "Reading a source" : "Searching the news", searches });
      else if (b.type === "thinking") set(geo, { step: "Thinking it through" });
    }
    if (e.type === "message_delta") set(geo, { cost: spent + costOf(snap.usage) });
  });
  return stream.finalMessage();
}

export async function writeStory(api: Api, geo: string, name: string, facts: Record<string, Fact>, notes: MarketNote[]): Promise<void> {
  if (jobs.get(geo) && !jobs.get(geo)!.done && !jobs.get(geo)!.error) return;
  jobs.delete(geo);
  set(geo, { step: "Starting" });
  const warn = (e: BeforeUnloadEvent) => e.preventDefault();
  window.addEventListener("beforeunload", warn);
  try {
    const mine: StorySource[] = notes.map((n) => ({ id: `note-${n.id}`, title: "Your note", publisher: "You", url: null, date: n.created_at.slice(0, 10) }));
    const today = new Date().toISOString().slice(0, 10);
    const turns: BetaMessageParam[] = [];
    const got: BetaMessage[] = [];
    let container: string | null = null, nudged = false;
    for (let i = 0; i < 6; i++) {
      const spent = got.reduce((a, m) => a + costOf(m.usage), 0);
      if (spent > STOP_AT_USD) throw new Error(`Stopped after spending about $${spent.toFixed(2)} without finishing. Nothing was saved.`);
      const msg = await ask(geo, { name, today, facts, notes: notes.map((n) => ({ id: `note-${n.id}`, date: n.created_at.slice(0, 10), body: n.body })), turns, container }, spent);
      got.push(msg);
      container = msg.container?.id ?? container;
      if (msg.stop_reason === "refusal") throw new Error("Claude declined to write this one. Nothing was saved.");
      // schema_enforcement_failed is newer than the SDK's list of stop reasons
      if (["schema_enforcement_failed", "max_tokens"].includes(msg.stop_reason as string)) throw new Error("The story came back incomplete, so nothing was saved. Try again.");
      const call = msg.stop_reason === "tool_use" ? msg.content.find((b) => b.type === "tool_use" && b.name === "save_overview") : undefined;
      if (call && call.type === "tool_use") {
        set(geo, { step: "Checking sources" });
        const c = checkDraft(call.input, facts, seenUrls(got), mine);
        const cost = got.reduce((a, m) => a + costOf(m.usage), 0);
        const doc: OverviewDoc = { version: 1, geo_id: geo, written_at: new Date().toISOString(), written_by: `Claude (${msg.model})`, ...c.draft, facts: c.facts,
          cost_usd: Math.round(cost * 100) / 100, searches: got.reduce((a, m) => a + (m.usage.server_tool_use?.web_search_requests ?? 0), 0) };
        await api.saveOverview(geo, doc);
        set(geo, { step: "Saved", done: true, cost, dropped: c.dropped });
        return;
      }
      turns.push({ role: "assistant", content: msg.content as BetaContentBlockParam[] });
      if (msg.stop_reason !== "pause_turn") {
        if (nudged) break;
        nudged = true;
        turns.push({ role: "user", content: "Call save_overview now with the finished story." });
      }
    }
    throw new Error("Claude finished without a story, so nothing was saved. Try again.");
  } catch (e) {
    set(geo, { error: e instanceof Error ? e.message : String(e) });
  } finally {
    window.removeEventListener("beforeunload", warn);
  }
}
