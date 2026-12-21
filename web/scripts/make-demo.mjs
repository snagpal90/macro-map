// Builds demo boundary files (states, counties) from the us-atlas package for local development without a database.
// Demo shapes are from Census 2017 files and are only for trying the app; the real app uses current Census tiles.
import { readFileSync, writeFileSync, mkdirSync } from "node:fs";
import { feature } from "topojson-client";

const topo = JSON.parse(readFileSync(new URL("../node_modules/us-atlas/counties-10m.json", import.meta.url)));
mkdirSync(new URL("../public/demo/", import.meta.url), { recursive: true });
for (const [obj, level] of [["states", "state"], ["counties", "county"]]) {
  const fc = feature(topo, topo.objects[obj]);
  fc.features = fc.features
    .filter((f) => f.geometry)
    .map((f) => ({ type: "Feature", geometry: f.geometry, properties: { GEOID: String(f.id), NAME: f.properties.name } }));
  writeFileSync(new URL(`../public/demo/${level}.geojson`, import.meta.url), JSON.stringify(fc));
  console.log(level, fc.features.length);
}

// The Projections tab reads the rent growth study's app file (real study output, not made up)
import { copyFileSync } from "node:fs";
copyFileSync(new URL("../../studies/rent_growth/projections.json", import.meta.url), new URL("../public/demo/rent_growth.json", import.meta.url));
console.log("study rent_growth");
