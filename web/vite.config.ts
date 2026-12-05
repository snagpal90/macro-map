import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { VitePWA } from "vite-plugin-pwa";

export default defineConfig({
  plugins: [
    react(),
    VitePWA({
      registerType: "autoUpdate",
      includeAssets: ["icon.svg"],
      manifest: {
        name: "Macro Map",
        short_name: "Macro Map",
        description: "US demographic, economic and housing data by place",
        theme_color: "#0e3d7e",
        background_color: "#f9f9f9",
        display: "standalone",
        start_url: "/",
        icons: [
          { src: "icon-192.png", sizes: "192x192", type: "image/png" },
          { src: "icon-512.png", sizes: "512x512", type: "image/png" },
          { src: "icon-512.png", sizes: "512x512", type: "image/png", purpose: "maskable" }
        ]
      },
      workbox: {
        // Map tiles are fetched in byte ranges; keep them out of the offline cache.
        globIgnores: ["**/*.pmtiles", "demo/**"],
        navigateFallbackDenylist: [/^\/tiles\//],
        maximumFileSizeToCacheInBytes: 4 * 1024 * 1024
      }
    })
  ],
  build: { chunkSizeWarningLimit: 2000 }
});
