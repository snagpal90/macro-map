// Serves map tile archives from R2 with HTTP byte ranges. The map reads a .pmtiles file a few kilobytes at a time;
// Cloudflare Pages' static hosting ignores Range requests, so tiles live in R2 and come through this function.
interface Env {
  TILES: R2Bucket;
}

export const onRequestGet: PagesFunction<Env> = async ({ request, env, params }) => {
  const parts = Array.isArray(params.path) ? params.path : [String(params.path)];
  const key = "tiles/" + parts.join("/");
  if (!/^tiles\/[\w.-]+\.pmtiles$/.test(key)) return new Response("Not found", { status: 404 });
  const range = request.headers.get("range");
  const obj = await env.TILES.get(key, range ? { range: request.headers } : undefined);
  if (!obj) return new Response("Not found", { status: 404 });
  const headers = new Headers();
  obj.writeHttpMetadata(headers);
  headers.set("etag", obj.httpEtag);
  headers.set("accept-ranges", "bytes");
  headers.set("cache-control", "public, max-age=3600");
  headers.set("content-type", "application/octet-stream");
  if (range && obj.range && "offset" in obj.range) {
    const offset = obj.range.offset ?? 0;
    const length = obj.range.length ?? obj.size - offset;
    headers.set("content-range", `bytes ${offset}-${offset + length - 1}/${obj.size}`);
    headers.set("content-length", String(length));
    return new Response(obj.body, { status: 206, headers });
  }
  headers.set("content-length", String(obj.size));
  return new Response(obj.body, { headers });
};
