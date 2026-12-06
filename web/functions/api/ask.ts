// "Ask about this view": sends the question plus the data on screen to Claude and returns a facts-only answer.
// Only signed-in Overlay users can call it (the Supabase session token is checked on every request).
// The Anthropic key lives in Cloudflare as the secret ANTHROPIC_API_KEY; web.yml copies it from the GitHub secret.
import Anthropic from "@anthropic-ai/sdk";

interface Env {
  ANTHROPIC_API_KEY?: string;
  SUPABASE_URL: string;
  SUPABASE_PUBLISHABLE_KEY?: string;
}

interface Turn { role: "user" | "assistant"; text: string }
interface Body { question?: string; context?: unknown; history?: Turn[] }

const SYSTEM = `You answer questions inside Overlay, a private map of US economic, housing, power and credit data used by a real estate investor.

Rules:
- Use only the data in the "On screen" JSON and the layer list. Do not bring in outside numbers, news, or memory of other figures.
- State facts, not opinions. No forecasts, no predictions, no investment advice, no "this suggests" or "likely because" reasoning. If the question asks why, say plainly what the data shows and that it can't explain the cause on its own, then name Overlay layers that could help look into it.
- Every number you quote carries its source and date in brackets, like [BLS CES, Oct 2026]. Use the exact values given; don't round in ways that change meaning.
- Explain terms in plain English the first time they appear (e.g. "CMBS: commercial mortgages pooled into bonds").
- If the data on screen doesn't cover the question, say so in one line and say which layer, place, or window would.
- Be brief: at most about 150 words, short bullets are fine. No headings.`;

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json", "cache-control": "no-store" } });

export const onRequestPost: PagesFunction<Env> = async ({ request, env }) => {
  const auth = request.headers.get("authorization") ?? "";
  if (!auth.startsWith("Bearer ") || !env.SUPABASE_PUBLISHABLE_KEY) return json({ error: "Sign in first." }, 401);
  const who = await fetch(`${env.SUPABASE_URL}/auth/v1/user`, { headers: { authorization: auth, apikey: env.SUPABASE_PUBLISHABLE_KEY } });
  if (!who.ok) return json({ error: "Your session expired. Sign in again." }, 401);
  if (!env.ANTHROPIC_API_KEY) return json({ error: "Ask isn't switched on yet: the ANTHROPIC_API_KEY secret hasn't been added." }, 503);

  let body: Body;
  try { body = await request.json(); } catch { return json({ error: "Bad request" }, 400); }
  const question = String(body.question ?? "").trim().slice(0, 1500);
  if (!question) return json({ error: "Type a question." }, 400);
  const context = JSON.stringify(body.context ?? {}).slice(0, 60000);
  const history = (body.history ?? []).slice(-6).map((t) => ({
    role: t.role === "assistant" ? ("assistant" as const) : ("user" as const),
    content: String(t.text ?? "").slice(0, 4000),
  }));

  const client = new Anthropic({ apiKey: env.ANTHROPIC_API_KEY });
  try {
    const msg = await client.beta.messages.create({
      model: "claude-opus-5-5",
      max_tokens: 4000,
      output_config: { effort: "low" },
      betas: ["server-side-fallback-2026-07-01"],
      fallbacks: "default",
      system: SYSTEM,
      messages: [
        ...history,
        { role: "user", content: `On screen (JSON):\n${context}\n\nQuestion: ${question}` },
      ],
    });
    if (msg.stop_reason === "refusal") return json({ answer: "I can't answer that one. Try asking about the data on screen." });
    const answer = msg.content.flatMap((b) => (b.type === "text" ? [b.text] : [])).join("\n").trim();
    return json({ answer: answer || "No answer came back. Try rephrasing.", usage: { in: msg.usage.input_tokens, out: msg.usage.output_tokens } });
  } catch (e) {
    if (e instanceof Anthropic.RateLimitError) return json({ error: "Too many questions at once. Try again in a minute." }, 429);
    if (e instanceof Anthropic.AuthenticationError) return json({ error: "The Anthropic key was rejected. It may need replacing." }, 502);
    if (e instanceof Anthropic.APIError) {
      const m = String(e.message);
      if (/credit|billing|spend/i.test(m)) return json({ error: "The Anthropic account is out of credit or hit its spend limit." }, 402);
      return json({ error: "Claude couldn't answer right now (" + e.status + ")." }, 502);
    }
    return json({ error: "Couldn't reach Claude. Try again." }, 502);
  }
};
