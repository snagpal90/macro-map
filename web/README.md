# Overlay (web app)

Vite + React + TypeScript, MapLibre GL for the map, Supabase for sign-in and data, installable as a phone app (PWA).

- `npm run demo` runs the app locally with made-up data and demo boundaries (run `node scripts/make-demo.mjs` once first).
- `npm run build` builds the real app; it needs `VITE_SUPABASE_URL` and `VITE_SUPABASE_KEY` (the publishable key).
- Map shapes come from `public/tiles/boundaries.pmtiles`, built from Census files by `scripts/build_tiles.sh`
  (GitHub Actions does this; see `.github/workflows/web.yml`).
- The app only calls the `public.mm_*` database functions (`db/migrations/006`–`008`), which signed-in users may run.

Files: `src/App.tsx` (state and layout), `MapView.tsx` (map), `Rankings.tsx`, `PlacePanel.tsx`, `Chart.tsx`,
`api.ts` (database calls), `demo.ts` (demo data), `color.ts`, `format.ts`.

Deployed to Cloudflare Pages project `macro-map` by `.github/workflows/web.yml` on every push to `web/`.
