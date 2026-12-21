// Deal files (models, memos, OMs) for the private Deals tab. They live in R2 under deals/<deal_id>/ and are served
// only to the app's owner: every request is checked with the signed-in user's own token against mm_whoami, and the
// file list on the deal is changed through mm_deal_file, which repeats the owner check in the database.
//   GET    ?key=deals/12/....xlsx           download
//   POST   ?deal=12&name=OM.pdf  (body)     upload, max 95 MB
//   DELETE ?deal=12&key=deals/12/...        remove

interface Env {
  TILES: R2Bucket;              // the project's R2 bucket (tiles/, raw/ and deals/ prefixes)
  SUPABASE_URL: string;
  SUPABASE_PUBLISHABLE_KEY?: string;
}

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json", "cache-control": "no-store" } });

async function rpc(env: Env, auth: string, fn: string, args: Record<string, unknown>) {
  const r = await fetch(`${env.SUPABASE_URL}/rest/v1/rpc/${fn}`, {
    method: "POST",
    headers: { authorization: auth, apikey: env.SUPABASE_PUBLISHABLE_KEY ?? "", "content-type": "application/json" },
    body: JSON.stringify(args),
  });
  const body = await r.json().catch(() => null);
  return { ok: r.ok, body };
}

const KEY = /^deals\/(\d+)\/[\w.-]+$/;
const MAX = 95 * 1024 * 1024;

export const onRequest: PagesFunction<Env> = async ({ request, env }) => {
  const auth = request.headers.get("authorization") ?? "";
  if (!auth.startsWith("Bearer ") || !env.SUPABASE_PUBLISHABLE_KEY) return json({ error: "Sign in first." }, 401);
  const who = await rpc(env, auth, "mm_whoami", {});
  if (!who.ok) return json({ error: "Your session expired. Sign in again." }, 401);
  if (!(who.body as { owner?: boolean } | null)?.owner) return json({ error: "Deals are private to the owner." }, 403);

  const u = new URL(request.url);
  if (request.method === "GET") {
    const key = u.searchParams.get("key") ?? "";
    if (!KEY.test(key)) return json({ error: "Bad file." }, 400);
    const obj = await env.TILES.get(key);
    if (!obj) return json({ error: "File not found." }, 404);
    const name = key.split("/").pop()!.replace(/^\d{8}T\d{6}Z-/, "");
    return new Response(obj.body, { headers: {
      "content-type": obj.httpMetadata?.contentType ?? "application/octet-stream",
      "content-disposition": `attachment; filename="${name}"`, "cache-control": "no-store" } });
  }

  const deal = Number(u.searchParams.get("deal"));
  if (!Number.isInteger(deal) || deal <= 0) return json({ error: "Bad deal." }, 400);

  if (request.method === "POST") {
    const raw = (u.searchParams.get("name") ?? "file").slice(0, 120);
    const name = raw.replace(/[^\w.-]+/g, "_") || "file";
    const len = Number(request.headers.get("content-length") ?? 0);
    if (len > MAX) return json({ error: "That file is over 95 MB." }, 413);
    const stamp = new Date().toISOString().replace(/[-:]/g, "").replace(/\.\d+Z$/, "Z");
    const key = `deals/${deal}/${stamp}-${name}`;
    const put = await env.TILES.put(key, request.body, {
      httpMetadata: { contentType: request.headers.get("content-type") ?? "application/octet-stream" } });
    const file = { name, key, size: put?.size ?? len, added: new Date().toISOString() };
    const rec = await rpc(env, auth, "mm_deal_file", { p_id: deal, p_file: file, p_remove: false });
    if (!rec.ok) {
      await env.TILES.delete(key);
      return json({ error: "Couldn't attach the file to the deal." }, 400);
    }
    return json({ files: rec.body });
  }

  if (request.method === "DELETE") {
    const key = u.searchParams.get("key") ?? "";
    const m = KEY.exec(key);
    if (!m || Number(m[1]) !== deal) return json({ error: "Bad file." }, 400);
    const rec = await rpc(env, auth, "mm_deal_file", { p_id: deal, p_file: { key }, p_remove: true });
    if (!rec.ok) return json({ error: "Couldn't update the deal." }, 400);
    await env.TILES.delete(key);
    return json({ files: rec.body });
  }
  return json({ error: "Method not allowed." }, 405);
};
