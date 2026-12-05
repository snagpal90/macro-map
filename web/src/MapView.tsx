import { useEffect, useRef } from "react";
import * as maplibregl from "maplibre-gl";
import type { Map as MLMap, StyleSpecification } from "maplibre-gl";
import { Protocol } from "pmtiles";
import "maplibre-gl/dist/maplibre-gl.css";
import workerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?url";
import type { BBox, Boundaries, Level } from "./types";

let protocolAdded = false;

const BASEMAP = (import.meta.env.VITE_BASEMAP as string | undefined) ?? "https://tiles.openfreemap.org/styles/positron";
const BLANK: StyleSpecification = {
  version: 8,
  sources: {},
  layers: [{ id: "bg", type: "background", paint: { "background-color": "#f4f4f2" } }],
};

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
  /** code -> color index for the active level */
  bins: Map<string, number>;
  colors: string[];
  selected: string | null; // geo_id
  fitTo: { bbox: BBox; key: number } | null;
  onHover: (h: HoverInfo | null) => void;
  onSelect: (geoId: string, name: string) => void;
  onZoom: (z: number) => void;
  blankBasemap?: boolean;
}

const srcId = (b: Boundaries, l: Level) => (b.kind === "pmtiles" ? "bounds" : `bounds-${l}`);
const srcLayer = (b: Boundaries, l: Level) => (b.kind === "pmtiles" ? l : undefined);

export default function MapView(p: Props) {
  const el = useRef<HTMLDivElement>(null);
  const map = useRef<MLMap | null>(null);
  const ready = useRef(false);
  const props = useRef(p);
  props.current = p;
  const prevBins = useRef<{ level: Level; codes: string[] } | null>(null);
  const hovered = useRef<{ level: Level; code: string } | null>(null);
  const selectedRef = useRef<{ level: Level; code: string } | null>(null);

  // Create the map once
  useEffect(() => {
    if (!protocolAdded) {
      maplibregl.setWorkerUrl(workerUrl);
      maplibregl.addProtocol("pmtiles", new Protocol().tile);
      protocolAdded = true;
    }
    const m = new maplibregl.Map({
      container: el.current!,
      style: p.blankBasemap ? BLANK : BASEMAP,
      center: [-96.5, 38.5],
      zoom: window.innerWidth < 700 ? 2.6 : 3.4,
      minZoom: 2.5,
      maxZoom: 13,
      attributionControl: { compact: true },
      dragRotate: false,
      pitchWithRotate: false,
    });
    m.touchZoomRotate.disableRotation();
    m.addControl(new maplibregl.NavigationControl({ showCompass: false }), "bottom-right");
    map.current = m;

    m.on("load", () => {
      const b = props.current.boundaries;
      const firstSymbol = m.getStyle().layers.find((l) => l.type === "symbol")?.id;
      if (b.kind === "pmtiles") {
        const url = b.url.startsWith("http") ? b.url : location.origin + b.url;
        m.addSource("bounds", { type: "vector", url: `pmtiles://${url}`, promoteId: "GEOID",
          attribution: "Boundaries: US Census Bureau" });
      } else {
        for (const l of b.levels) m.addSource(`bounds-${l}`, { type: "geojson", data: b.urls[l]!, promoteId: "GEOID" });
      }
      for (const l of b.levels) {
        const base = { source: srcId(b, l), ...(srcLayer(b, l) ? { "source-layer": srcLayer(b, l)! } : {}) };
        m.addLayer({ id: `fill-${l}`, type: "fill", ...base, layout: { visibility: "none" },
          paint: { "fill-color": "#000", "fill-opacity": 0 } }, firstSymbol);
        m.addLayer({ id: `line-${l}`, type: "line", ...base, layout: { visibility: "none" },
          paint: { "line-color": "#ffffff", "line-width": l === "county" ? 0.3 : 0.6, "line-opacity": 0.9 } }, firstSymbol);
      }
      // State borders on top of finer levels, then hover/selected outlines
      if (b.levels.includes("state")) {
        m.addLayer({ id: "state-borders", type: "line", source: srcId(b, "state"),
          ...(srcLayer(b, "state") ? { "source-layer": "state" } : {}), layout: { visibility: "none" },
          paint: { "line-color": "#5c5c5c", "line-width": 0.8 } }, firstSymbol);
      }
      for (const l of b.levels) {
        m.addLayer({ id: `hl-${l}`, type: "line", source: srcId(b, l),
          ...(srcLayer(b, l) ? { "source-layer": srcLayer(b, l)! } : {}), layout: { visibility: "none" },
          paint: {
            "line-color": "#191919",
            "line-width": ["case", ["boolean", ["feature-state", "selected"], false], 2.5,
              ["boolean", ["feature-state", "hover"], false], 1.5, 0],
          } });
        m.on("mousemove", `fill-${l}`, (e) => {
          const f = e.features?.[0];
          if (!f || props.current.level !== l) return;
          const code = String(f.id ?? f.properties?.GEOID);
          setHover(l, code);
          props.current.onHover({ level: l, code, name: String(f.properties?.NAME ?? code), x: e.point.x, y: e.point.y });
          m.getCanvas().style.cursor = "pointer";
        });
        m.on("mouseleave", `fill-${l}`, () => {
          setHover(null, "");
          props.current.onHover(null);
          m.getCanvas().style.cursor = "";
        });
        m.on("click", `fill-${l}`, (e) => {
          const f = e.features?.[0];
          if (!f || props.current.level !== l) return;
          const code = String(f.id ?? f.properties?.GEOID);
          props.current.onSelect(`${l}:${code}`, String(f.properties?.NAME ?? code));
        });
      }
      m.on("zoomend", () => props.current.onZoom(m.getZoom()));
      ready.current = true;
      props.current.onZoom(m.getZoom());
      apply();
    });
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
    if (!m || !ready.current) return;
    const { boundaries: b, level, bins, colors } = props.current;
    for (const l of b.levels) {
      const vis = l === level ? "visible" : "none";
      for (const k of ["fill", "line", "hl"]) m.setLayoutProperty(`${k}-${l}`, "visibility", vis);
    }
    if (m.getLayer("state-borders"))
      m.setLayoutProperty("state-borders", "visibility", level !== "state" ? "visible" : "none");

    // Clear old color states, then set new ones
    const prev = prevBins.current;
    if (prev) {
      for (const code of prev.codes)
        m.setFeatureState({ source: srcId(b, prev.level), sourceLayer: srcLayer(b, prev.level), id: code }, { bin: null });
    }
    for (const [code, bin] of bins)
      m.setFeatureState({ source: srcId(b, level), sourceLayer: srcLayer(b, level), id: code }, { bin });
    prevBins.current = { level, codes: [...bins.keys()] };

    m.setPaintProperty(`fill-${level}`, "fill-color",
      ["match", ["to-number", ["feature-state", "bin"], -1], ...colors.flatMap((c, i) => [i, c]), "#000000"] as any);
    m.setPaintProperty(`fill-${level}`, "fill-opacity",
      ["case", ["==", ["typeof", ["feature-state", "bin"]], "number"],
        ["case", ["boolean", ["feature-state", "hover"], false], 0.95, 0.82], 0]);
  }

  // Re-apply colors when data or level change
  useEffect(apply, [p.bins, p.level, p.colors]);

  // Selected outline
  useEffect(() => {
    const m = map.current;
    if (!m || !ready.current) return;
    const b = p.boundaries;
    if (selectedRef.current) {
      const s = selectedRef.current;
      m.setFeatureState({ source: srcId(b, s.level), sourceLayer: srcLayer(b, s.level), id: s.code }, { selected: false });
      selectedRef.current = null;
    }
    if (p.selected) {
      const [l, code] = p.selected.split(":") as [Level, string];
      if (b.levels.includes(l)) {
        m.setFeatureState({ source: srcId(b, l), sourceLayer: srcLayer(b, l), id: code }, { selected: true });
        selectedRef.current = { level: l, code };
      }
    }
  }, [p.selected, p.boundaries]);

  useEffect(() => {
    if (p.fitTo && map.current)
      map.current.fitBounds([[p.fitTo.bbox[0], p.fitTo.bbox[1]], [p.fitTo.bbox[2], p.fitTo.bbox[3]]],
        { padding: 60, maxZoom: 10, duration: 800 });
  }, [p.fitTo]);

  return <div ref={el} className="map" />;
}
