// Address lookup for the Sites tab: one typed address -> matches with latitude, longitude and census tract.
// Tries the Census Bureau geocoder first (free, returns the 2020 census tract), then OpenStreetMap's Nominatim for
// places the Census address file doesn't know (new streets, named buildings). Signed-in Overlay users only.

interface Env {
  SUPABASE_URL: string;
  SUPABASE_PUBLISHABLE_KEY?: string;
}

export interface Match { label: string; lat: number; lon: number; tract: string | null; source: "census" | "osm" }

const CENSUS = "https://geocoding.geo.census.gov/geocoder/geographies/onelineaddress";
const OSM = "https://nominatim.openstreetmap.org/search";
const UA = "Overlay/1.0 (private research tool)";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json", "cache-control": "no-store" } });

async function census(q: string): Promise<Match[]> {
  const u = new URL(CENSUS);
  u.search = new URLSearchParams({ address: q, benchmark: "Public_AR_Current", vintage: "Current_Current",
    layers: "Census Tracts", format: "json" }).toString();
  const r = await fetch(u, { headers: { "user-agent": UA } });
  if (!r.ok) return [];
  const d = (await r.json()) as { result?: { addressMatches?: Array<{
    matchedAddress: string; coordinates: { x: number; y: number };
    geographies?: Record<string, Array<{ GEOID?: string }>> }> } };
  return (d.result?.addressMatches ?? []).slice(0, 5).map((m) => ({
    label: m.matchedAddress, lat: m.coordinates.y, lon: m.coordinates.x,
    tract: m.geographies?.["Census Tracts"]?.[0]?.GEOID ?? null, source: "census" as const,
  }));
}

async function osm(q: string): Promise<Match[]> {
  const u = new URL(OSM);
  u.search = new URLSearchParams({ q, format: "jsonv2", countrycodes: "us", limit: "5" }).toString();
  const r = await fetch(u, { headers: { "user-agent": UA, "accept-language": "en" } });
  if (!r.ok) return [];
  const d = (await r.json()) as Array<{ display_name: string; lat: string; lon: string }>;
  return d.map((m) => ({ label: m.display_name, lat: Number(m.lat), lon: Number(m.lon), tract: null, source: "osm" as const }));
}

export const onRequestGet: PagesFunction<Env> = async ({ request, env }) => {
  const auth = request.headers.get("authorization") ?? "";
  if (!auth.startsWith("Bearer ") || !env.SUPABASE_PUBLISHABLE_KEY) return json({ error: "Sign in first." }, 401);
  const who = await fetch(`${env.SUPABASE_URL}/auth/v1/user`, { headers: { authorization: auth, apikey: env.SUPABASE_PUBLISHABLE_KEY } });
  if (!who.ok) return json({ error: "Your session expired. Sign in again." }, 401);

  const q = (new URL(request.url).searchParams.get("q") ?? "").trim().slice(0, 300);
  if (q.length < 4) return json({ error: "Type a street address." }, 400);
  try {
    let matches = await census(q);
    if (!matches.length) matches = await osm(q);
    return json({ matches });
  } catch {
    return json({ error: "The address lookup didn't answer. Try again." }, 502);
  }
};
