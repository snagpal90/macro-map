import { useEffect, useRef } from "react";
import * as maplibregl from "maplibre-gl";
import type { ReitPoint } from "./types";
import { fmtValue } from "./format";
import type { ExpressionSpecification, Map as MLMap, StyleSpecification } from "maplibre-gl";
import { Protocol } from "pmtiles";
import "maplibre-gl/dist/maplibre-gl.css";

const usd = (v: number) => fmtValue(v, "usd", true);
import workerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?url";
import type { BBox, Boundaries, Level } from "./types";

let protocolAdded = false;

const LIGHT = (import.meta.env.VITE_BASEMAP as string | undefined) ?? "https://tiles.openfreemap.org/styles/positron";
const DARK = "https://tiles.openfreemap.org/styles/dark";
const blank = (dark: boolean): StyleSpecification => ({
  version: 8,
  sources: {},
  layers: [{ id: "bg", type: "background", paint: { "background-color": dark ? "#0b0e13" : "#f6f2ea" } }],
});
// Warm the light basemap (paper tone) and deepen the dark one so they match the app's two looks
function tint(m: MLMap, dark: boolean) {
  for (const l of m.getStyle().layers ?? []) {
    try {
      if (l.type === "background") m.setPaintProperty(l.id, "background-color", dark ? "#0b0e13" : "#f3eee4");
      else if (l.type === "fill" && /water|ocean|lake/.test(l.id)) m.setPaintProperty(l.id, "fill-color", dark ? "#080a0e" : "#e3e6e1");
      else if (!dark && l.type === "fill" && /landcover|landuse|park|wood|grass/.test(l.id)) m.setPaintProperty(l.id, "fill-opacity", 0.25);
    } catch { /* layer without that paint property */ }
  }
}
// Extrusion height for a place at the top of the scale, by level (meters; tuned so the US reads like a skyline)
const HEIGHT: Record<string, number> = { state: 420000, cbsa: 260000, county: 160000, tract: 20000 };

/** Tower owner colors (map dots and key), in a fixed order. */
export const TOWER_KEY: [string, string][] = [["American Tower", "#257de0"], ["Crown Castle", "#f47230"], ["SBA", "#00b894"],
  ["Vertical Bridge", "#f2a600"], ["Carrier-owned", "#ee7fac"], ["Other owners", "#8a8f98"]];

/** REIT property dot colors by sector, in a fixed order. */
export const REIT_KEY: [string, string][] = [["Industrial", "#257de0"], ["Residential", "#f47230"], ["Retail", "#00b894"],
  ["Office", "#f2a600"], ["Other", "#8a8f98"]];
const reitGeo = (pts: ReitPoint[] | null | undefined) => ({
  type: "FeatureCollection" as const,
  features: (pts ?? []).map(([t, name, lat, lon, gross, sector, city, state]) => ({
    type: "Feature" as const, geometry: { type: "Point" as const, coordinates: [lon, lat] },
    properties: { ticker: t, name, gross: gross ?? 0, sector, place: city && state ? `${city}, ${state}` : "" } })),
});

export interface HoverInfo {
  level: Level;
  code: string;
  name: string;
  x: number;
  y: number;
}

interface Props {
  boundaries: Boundaries;
  level: Level;
  /** code -> color step (0-6) for the active level */
  bins: Map<string, number>;
  /** code -> position on the scale, 0 (lowest/slowest) to 1 (highest/fastest) */
  tvals: Map<string, number>;
  colors: string[];
  smooth: boolean;
  threeD: boolean;
  dark: boolean;
  /** Show high-voltage transmission lines and substations */
  grid: boolean;
  /** PMTiles with layers "lines" and "subs"; no URL means no grid overlay */
  gridUrl?: string;
  /** Show rail, intermodal ramps, ports and airports */
  freight?: boolean;
  flows?: boolean;
  /** PMTiles with layers "rail", "ramps", "ports", "airports" */
  freightUrl?: string;
  towers?: boolean;
  reits?: ReitPoint[] | null;
  reitFilter?: string | null;
  towersUrl?: string;
  selected: string | null; // geo_id
  fitTo: { bbox: BBox; key: number } | null;
  onHover: (h: HoverInfo | null) => void;
  onSelect: (geoId: string, name: string) => void;
  onZoom: (z: number) => void;
  blankBasemap?: boolean;
}

const srcId = (b: Boundaries, l: Level) => (b.kind === "pmtiles" ? "bounds" : `bounds-${l}`);
const srcLayer = (b: Boundaries, l: Level) => (b.kind === "pmtiles" ? l : undefined);

function colorExpr(colors: string[], smooth: boolean): ExpressionSpecification {
  if (smooth) {
    const stops = colors.flatMap((c, i) => [i / (colors.length - 1), c]);
    return ["interpolate", ["linear"], ["to-number", ["feature-state", "t"], 0], ...stops] as unknown as ExpressionSpecification;
  }
  return ["match", ["to-number", ["feature-state", "bin"], -1], ...colors.flatMap((c, i) => [i, c]), "#000000"] as unknown as ExpressionSpecification;
}
const HAS: ExpressionSpecification = ["==", ["typeof", ["feature-state", "bin"]], "number"];

export default function MapView(p: Props) {
  const el = useRef<HTMLDivElement>(null);
  const map = useRef<MLMap | null>(null);
  const ready = useRef(false);
  const props = useRef(p);
  props.current = p;
  const prevBins = useRef<{ level: Level; codes: string[] } | null>(null);
  const hovered = useRef<{ level: Level; code: string } | null>(null);
  const selectedRef = useRef<{ level: Level; code: string } | null>(null);
  const styleDark = useRef(p.dark);

  function styleFor(dark: boolean) {
    return props.current.blankBasemap ? blank(dark) : dark ? DARK : LIGHT;
  }

  /** Our sources and layers; called after every style load (initial and light/dark switches). */
  function addLayers(m: MLMap) {
    const b = props.current.boundaries;
    const dark = styleDark.current;
    const firstSymbol = m.getStyle().layers.find((l) => l.type === "symbol")?.id;
    if (b.kind === "pmtiles") {
      const url = b.url.startsWith("http") ? b.url : location.origin + b.url;
      if (!m.getSource("bounds"))
        m.addSource("bounds", { type: "vector", url: `pmtiles://${url}`, promoteId: "GEOID", attribution: "Boundaries: US Census Bureau" });
    } else {
      for (const l of b.levels) if (!m.getSource(`bounds-${l}`)) m.addSource(`bounds-${l}`, { type: "geojson", data: b.urls[l]!, promoteId: "GEOID" });
    }
    const line = dark ? "#0d0f13" : "#ffffff";
    for (const l of b.levels) {
      const base = { source: srcId(b, l), ...(srcLayer(b, l) ? { "source-layer": srcLayer(b, l)! } : {}) };
      m.addLayer({ id: `fill-${l}`, type: "fill", ...base, layout: { visibility: "none" },
        paint: { "fill-color": "#000", "fill-opacity": 0 } }, firstSymbol);
      m.addLayer({ id: `line-${l}`, type: "line", ...base, layout: { visibility: "none" },
        paint: { "line-color": line, "line-width": l === "county" || l === "tract" ? 0.3 : 0.6, "line-opacity": dark ? 0.7 : 0.9 } }, firstSymbol);
    }
    if (b.levels.includes("state")) {
      m.addLayer({ id: "state-borders", type: "line", source: srcId(b, "state"),
        ...(srcLayer(b, "state") ? { "source-layer": "state" } : {}), layout: { visibility: "none" },
        paint: { "line-color": dark ? "#9aa0ab" : "#5c5c5c", "line-width": 0.8, "line-opacity": dark ? 0.5 : 1 } }, firstSymbol);
    }
    for (const l of b.levels) {
      const base = { source: srcId(b, l), ...(srcLayer(b, l) ? { "source-layer": srcLayer(b, l)! } : {}) };
      m.addLayer({ id: `hl-${l}`, type: "line", ...base, layout: { visibility: "none" },
        paint: {
          "line-color": dark ? "#ffffff" : "#14171f",
          "line-width": ["case", ["boolean", ["feature-state", "selected"], false], 2.5,
            ["boolean", ["feature-state", "hover"], false], 1.5, 0],
        } });
      // 3D: the same shapes raised by their position on the scale (drawn above labels so they read as solids)
      m.addLayer({ id: `ext-${l}`, type: "fill-extrusion", ...base, layout: { visibility: "none" },
        paint: { "fill-extrusion-color": "#000", "fill-extrusion-opacity": 0.92, "fill-extrusion-height": 0,
          "fill-extrusion-vertical-gradient": true } });
    }
    // Grid overlay: transmission lines by voltage, substations as dots
    const gu = props.current.gridUrl;
    if (gu) {
      const url = gu.startsWith("http") ? gu : location.origin + gu;
      if (!m.getSource("grid"))
        m.addSource("grid", { type: "vector", url: `pmtiles://${url}`, attribution: "Grid: HIFLD (DHS)" });
      const vis = props.current.grid ? "visible" : "none";
      const kvColor: ExpressionSpecification = ["match", ["get", "kv"], 765, "#d4380d", 500, "#fa8c16", 345, "#7c3aed", "#475569"];
      m.addLayer({ id: "grid-lines", type: "line", source: "grid", "source-layer": "lines", layout: { visibility: vis, "line-cap": "round" },
        paint: { "line-color": kvColor, "line-opacity": dark ? 0.9 : 0.8,
          "line-width": ["interpolate", ["linear"], ["zoom"], 3, ["match", ["get", "kv"], 765, 1.6, 500, 1.3, 345, 0.9, 0.6],
            10, ["match", ["get", "kv"], 765, 4, 500, 3.2, 345, 2.4, 1.6]] } });
      m.addLayer({ id: "grid-subs", type: "circle", source: "grid", "source-layer": "subs", layout: { visibility: vis },
        paint: { "circle-color": kvColor, "circle-stroke-color": dark ? "#15171c" : "#ffffff", "circle-stroke-width": 1,
          "circle-radius": ["interpolate", ["linear"], ["zoom"], 4, ["match", ["get", "kv"], 765, 3, 500, 2.6, 345, 2, 1.6],
            10, ["match", ["get", "kv"], 765, 7, 500, 6, 345, 5, 4]] } });
    }
    // Freight overlay: Class I rail, intermodal ramps, ports (sized by tonnage), commercial airports
    const fu = props.current.freightUrl;
    if (fu) {
      const url = fu.startsWith("http") ? fu : location.origin + fu;
      if (!m.getSource("freight"))
        m.addSource("freight", { type: "vector", url: `pmtiles://${url}`, attribution: "Freight: BTS NTAD" });
      const vis = props.current.freight ? "visible" : "none";
      const ring = dark ? "#0b0e13" : "#fffdf8";
      m.addLayer({ id: "freight-flows", type: "line", source: "freight", "source-layer": "flows",
        layout: { visibility: props.current.flows ? "visible" : "none", "line-cap": "round" },
        paint: { "line-color": dark ? "#f0a43a" : "#0b5e57", "line-opacity": 0.45,
          "line-width": ["interpolate", ["linear"], ["sqrt", ["coalesce", ["get", "w"], 0]], 0, 0.4, 0.3, 1.6, 1, 6] } });
      m.addLayer({ id: "freight-rail", type: "line", source: "freight", "source-layer": "rail", layout: { visibility: vis, "line-cap": "round" },
        paint: { "line-color": dark ? "#c9cdd6" : "#3d3a35", "line-opacity": 0.65,
          "line-width": ["interpolate", ["linear"], ["zoom"], 3, 0.5, 8, 1.2, 11, 2] } });
      m.addLayer({ id: "freight-ports", type: "circle", source: "freight", "source-layer": "ports", layout: { visibility: vis },
        paint: { "circle-color": "#2f6fd0", "circle-opacity": 0.85, "circle-stroke-color": ring, "circle-stroke-width": 1.2,
          "circle-radius": ["interpolate", ["linear"], ["sqrt", ["coalesce", ["get", "tons"], 0]], 0, 3, 5000, 7, 16000, 14] } });
      m.addLayer({ id: "freight-airports", type: "circle", source: "freight", "source-layer": "airports", layout: { visibility: vis },
        paint: { "circle-color": "#7c3aed", "circle-stroke-color": ring, "circle-stroke-width": 1,
          "circle-radius": ["interpolate", ["linear"], ["zoom"], 4, 2.5, 10, 5] } });
      m.addLayer({ id: "freight-ramps", type: "circle", source: "freight", "source-layer": "ramps", layout: { visibility: vis },
        paint: { "circle-color": "#d4380d", "circle-stroke-color": ring, "circle-stroke-width": 1,
          "circle-radius": ["interpolate", ["linear"], ["zoom"], 3, 2.5, 10, 6] } });
    }
    // Towers overlay: FCC-registered towers colored by owner; approved-not-built ones hollow
    const tu = props.current.towersUrl;
    if (tu) {
      const url = tu.startsWith("http") ? tu : location.origin + tu;
      if (!m.getSource("towers"))
        m.addSource("towers", { type: "vector", url: `pmtiles://${url}`, attribution: "Towers: FCC ASR" });
      const color: maplibregl.ExpressionSpecification = ["match", ["get", "owner_group"],
        ...TOWER_KEY.slice(0, -1).flatMap(([k, c]) => [k, c]), TOWER_KEY[TOWER_KEY.length - 1][1]] as unknown as maplibregl.ExpressionSpecification;
      const built = ["==", ["get", "built"], 1];
      m.addLayer({ id: "towers-dots", type: "circle", source: "towers", "source-layer": "towers",
        layout: { visibility: props.current.towers ? "visible" : "none" },
        paint: { "circle-color": ["case", built, color, "rgba(0,0,0,0)"] as unknown as maplibregl.ExpressionSpecification,
          "circle-stroke-color": ["case", built, dark ? "#0b0e13" : "#fffdf8", color] as unknown as maplibregl.ExpressionSpecification,
          "circle-stroke-width": ["case", built, 0.6, 1.4] as unknown as maplibregl.ExpressionSpecification,
          "circle-radius": ["interpolate", ["linear"], ["zoom"], 3, 1.2, 7, 2.2, 11, 4.5] } });
    }
    // REIT properties (GeoJSON from the database), colored by sector, sized by gross cost
    if (!m.getSource("reits")) m.addSource("reits", { type: "geojson", data: reitGeo(props.current.reits) });
    m.addLayer({ id: "reits-dots", type: "circle", source: "reits",
      layout: { visibility: props.current.reits ? "visible" : "none" },
      filter: (props.current.reitFilter ? ["==", ["get", "ticker"], props.current.reitFilter] : ["has", "ticker"]) as maplibregl.FilterSpecification,
      paint: { "circle-color": ["match", ["get", "sector"], ...REIT_KEY.slice(0, -1).flatMap(([k, c]) => [k, c]), REIT_KEY[REIT_KEY.length - 1][1]] as unknown as maplibregl.ExpressionSpecification,
        "circle-opacity": 0.85, "circle-stroke-color": dark ? "#0b0e13" : "#fffdf8", "circle-stroke-width": 0.8,
        "circle-radius": ["interpolate", ["linear"], ["sqrt", ["get", "gross"]], 0, 2.5, 5000, 4, 20000, 9] } });
    prevBins.current = null;
    selectedRef.current = null;
    ready.current = true;
    apply();
    applySelected();
  }

  // Create the map once
  useEffect(() => {
    if (!protocolAdded) {
      maplibregl.setWorkerUrl(workerUrl);
      maplibregl.addProtocol("pmtiles", new Protocol().tile);
      protocolAdded = true;
    }
    const m = new maplibregl.Map({
      container: el.current!,
      style: styleFor(p.dark),
      center: [-96.5, 38.5],
      zoom: window.innerWidth < 700 ? 2.6 : 3.4,
      minZoom: 2.5,
      maxZoom: 13,
      maxPitch: 65,
      attributionControl: { compact: true },
      dragRotate: false,
      pitchWithRotate: false,
    });
    m.touchZoomRotate.disableRotation();
    m.addControl(new maplibregl.NavigationControl({ showCompass: false }), "bottom-right");
    map.current = m;
    m.on("style.load", () => { tint(m, props.current.dark); addLayers(m); });

    const b = p.boundaries;
    for (const l of b.levels) {
      for (const lid of [`fill-${l}`, `ext-${l}`]) {
        m.on("mousemove", lid, (e) => {
          const f = e.features?.[0];
          if (!f || props.current.level !== l) return;
          const code = String(f.id ?? f.properties?.GEOID);
          setHover(l, code);
          props.current.onHover({ level: l, code, name: String(f.properties?.NAME ?? code), x: e.point.x, y: e.point.y });
          m.getCanvas().style.cursor = "pointer";
        });
        m.on("mouseleave", lid, () => {
          setHover(null, "");
          props.current.onHover(null);
          m.getCanvas().style.cursor = "";
        });
        m.on("click", lid, (e) => {
          const f = e.features?.[0];
          if (!f || props.current.level !== l) return;
          const code = String(f.id ?? f.properties?.GEOID);
          props.current.onSelect(`${l}:${code}`, String(f.properties?.NAME ?? code));
        });
      }
    }
    // Substation name and voltage on hover
    const popup = new maplibregl.Popup({ closeButton: false, closeOnClick: false, className: "grid-pop", offset: 8 });
    m.on("mousemove", "grid-subs", (e) => {
      const f = e.features?.[0];
      if (!f) return;
      const pr = f.properties ?? {};
      const name = String(pr.name || "Substation").replace(/[<>&]/g, "");
      popup.setLngLat(e.lngLat).setHTML(`<b>${name}</b><br>${pr.volt} kV substation${pr.lines ? ` · ${pr.lines} lines` : ""}`).addTo(m);
    });
    m.on("mouseleave", "grid-subs", () => popup.remove());
    const esc = (v: unknown) => String(v ?? "").replace(/[<>&]/g, "");
    const money = (v: number) => (v >= 1e9 ? `${(v / 1e9).toFixed(1)}B` : `${Math.round(v / 1e6).toLocaleString()}M`);
    const kt = (v: number) => (v >= 1000 ? `${(v / 1000).toFixed(1)}M tons` : `${Math.round(v).toLocaleString()}K tons`);
    const tons = (v: unknown) => (typeof v === "number" && v > 0 ? `${(v / 1e6).toFixed(1)}M tons` : "");
    const FREIGHT_TIP: Record<string, (p: Record<string, unknown>) => string> = {
      "freight-ramps": (p) => `<b>${esc(p.name) || "Intermodal terminal"}</b><br>Rail intermodal ramp · ${esc(p.rail)}<br>${esc(p.city)}`,
      "freight-ports": (p) => `<b>${esc(p.name)}</b><br>Port · ${tons(p.tons)} total${p.foreign ? `, ${tons(p.foreign)} foreign` : ""}<br><span style="opacity:.7">USACE principal ports</span>`,
      "freight-airports": (p) => `<b>${esc(p.name)} (${esc(p.code)})</b><br>Part 139 airport · ${esc(p.city)}`,
      "reits-dots": (p) => `<b>${esc(p.name)}</b><br>${esc(p.ticker)} · ${esc(p.sector)} · ${esc(p.place)}<br>Gross cost ${usd(Number(p.gross))}<br><span style="opacity:.7">10-K Schedule III, city-level location</span>`,
      "towers-dots": (p) => `<b>${esc(p.owner) || "Owner not listed"}</b><br>${esc(p.type_name)}${p.height_m ? ` · ${Math.round(Number(p.height_m) * 3.281)} ft` : ""}<br>${Number(p.built) === 1 ? `Built ${esc(p.year) || "(year not listed)"}` : `Approved ${esc(p.year)}, not built yet`}<br><span style="opacity:.7">FCC ${esc(p.reg)}</span>`,
      "freight-flows": (p) => `<b>${esc(p.from)} to ${esc(p.to)}</b><br>$${money(Number(p.value_m) * 1e6)} of goods · ${kt(Number(p.tons_k))} (${esc(p.year)})`
        + `<br>Mostly ${esc(p.mode)} (${Math.round(Number(p.mode_share) * 100)}%) · ${esc(p.goods)}<br><span style="opacity:.7">FAF5 estimate, excludes pipelines</span>`,
    };
    for (const id of Object.keys(FREIGHT_TIP)) {
      m.on("mousemove", id, (e) => {
        const pr = (e.features?.[0]?.properties ?? {}) as Record<string, unknown>;
        popup.setLngLat(e.lngLat).setHTML(FREIGHT_TIP[id](pr)).addTo(m);
      });
      m.on("mouseleave", id, () => popup.remove());
    }
    m.on("zoomend", () => props.current.onZoom(m.getZoom()));
    m.once("load", () => props.current.onZoom(m.getZoom()));
    return () => m.remove();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function setHover(l: Level | null, code: string) {
    const m = map.current!, b = props.current.boundaries;
    if (hovered.current) {
      const h = hovered.current;
      m.setFeatureState({ source: srcId(b, h.level), sourceLayer: srcLayer(b, h.level), id: h.code }, { hover: false });
    }
    hovered.current = l ? { level: l, code } : null;
    if (l) m.setFeatureState({ source: srcId(b, l), sourceLayer: srcLayer(b, l), id: code }, { hover: true });
  }

  function apply() {
    const m = map.current;
    if (!m || !ready.current || !m.getLayer(`fill-${props.current.level}`)) return;
    const { boundaries: b, level, bins, tvals, colors, smooth, threeD } = props.current;
    for (const l of b.levels) {
      const vis = l === level ? "visible" : "none";
      for (const k of ["fill", "line", "hl"]) m.setLayoutProperty(`${k}-${l}`, "visibility", vis);
      m.setLayoutProperty(`ext-${l}`, "visibility", l === level && threeD ? "visible" : "none");
    }
    if (m.getLayer("state-borders"))
      m.setLayoutProperty("state-borders", "visibility", level !== "state" && !threeD ? "visible" : "none");

    const prev = prevBins.current;
    if (prev) {
      for (const code of prev.codes)
        m.setFeatureState({ source: srcId(b, prev.level), sourceLayer: srcLayer(b, prev.level), id: code }, { bin: null, t: null });
    }
    for (const [code, bin] of bins)
      m.setFeatureState({ source: srcId(b, level), sourceLayer: srcLayer(b, level), id: code }, { bin, t: tvals.get(code) ?? 0 });
    prevBins.current = { level, codes: [...bins.keys()] };

    const color = colorExpr(colors, smooth);
    m.setPaintProperty(`fill-${level}`, "fill-color", color);
    m.setPaintProperty(`fill-${level}`, "fill-opacity", threeD ? 0 :
      ["case", HAS, ["case", ["boolean", ["feature-state", "hover"], false], 0.95, 0.85], 0]);
    m.setPaintProperty(`ext-${level}`, "fill-extrusion-color", color);
    m.setPaintProperty(`ext-${level}`, "fill-extrusion-height",
      ["case", HAS, ["+", 4000, ["*", ["to-number", ["feature-state", "t"], 0], HEIGHT[level] ?? 100000]], 0]);
  }

  function applySelected() {
    const m = map.current;
    if (!m || !ready.current) return;
    const b = props.current.boundaries;
    if (selectedRef.current) {
      const s = selectedRef.current;
      m.setFeatureState({ source: srcId(b, s.level), sourceLayer: srcLayer(b, s.level), id: s.code }, { selected: false });
      selectedRef.current = null;
    }
    const sel = props.current.selected;
    if (sel) {
      const [l, code] = sel.split(":") as [Level, string];
      if (b.levels.includes(l)) {
        m.setFeatureState({ source: srcId(b, l), sourceLayer: srcLayer(b, l), id: code }, { selected: true });
        selectedRef.current = { level: l, code };
      }
    }
  }

  useEffect(apply, [p.bins, p.tvals, p.level, p.colors, p.smooth, p.threeD]);
  useEffect(applySelected, [p.selected, p.boundaries]);

  // Grid overlay on/off
  useEffect(() => {
    const m = map.current;
    if (!m || !ready.current) return;
    for (const id of ["grid-lines", "grid-subs"])
      if (m.getLayer(id)) m.setLayoutProperty(id, "visibility", p.grid ? "visible" : "none");
  }, [p.grid]);
  useEffect(() => {
    const m = map.current;
    if (!m || !ready.current) return;
    for (const id of ["freight-rail", "freight-ports", "freight-airports", "freight-ramps"])
      if (m.getLayer(id)) m.setLayoutProperty(id, "visibility", p.freight ? "visible" : "none");
  }, [p.freight]);
  useEffect(() => {
    const m = map.current;
    if (!m || !ready.current || !m.getLayer("reits-dots")) return;
    (m.getSource("reits") as maplibregl.GeoJSONSource).setData(reitGeo(p.reits));
    m.setLayoutProperty("reits-dots", "visibility", p.reits ? "visible" : "none");
    m.setFilter("reits-dots", (p.reitFilter ? ["==", ["get", "ticker"], p.reitFilter] : ["has", "ticker"]) as maplibregl.FilterSpecification);
  }, [p.reits, p.reitFilter]);
  useEffect(() => {
    const m = map.current;
    if (m?.getLayer("towers-dots")) m.setLayoutProperty("towers-dots", "visibility", p.towers ? "visible" : "none");
  }, [p.towers]);
  useEffect(() => {
    const m = map.current;
    if (m?.getLayer("freight-flows")) m.setLayoutProperty("freight-flows", "visibility", p.flows ? "visible" : "none");
  }, [p.flows]);

  // Tilt for 3D
  useEffect(() => {
    const m = map.current;
    if (!m) return;
    if (p.threeD) { m.dragRotate.enable(); m.easeTo({ pitch: 52, duration: 900 }); }
    else { m.dragRotate.disable(); m.easeTo({ pitch: 0, bearing: 0, duration: 900 }); }
  }, [p.threeD]);

  // Light / dark basemap
  useEffect(() => {
    const m = map.current;
    if (!m || styleDark.current === p.dark) return;
    styleDark.current = p.dark;
    ready.current = false;
    m.setStyle(styleFor(p.dark), { diff: false });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [p.dark]);

  useEffect(() => {
    if (p.fitTo && map.current)
      map.current.fitBounds([[p.fitTo.bbox[0], p.fitTo.bbox[1]], [p.fitTo.bbox[2], p.fitTo.bbox[3]]],
        { padding: 60, maxZoom: 10, duration: 800 });
  }, [p.fitTo]);

  return <div ref={el} className="map" />;
}
