import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { VitePWA } from "vite-plugin-pwa";

export default defineConfig({
  plugins: [
    react(),
    VitePWA({
      registerType: "autoUpdate",
      includeAssets: ["icon.svg", "apple-touch-icon.png"],
      manifest: {
        name: "Overlay",
        short_name: "Overlay",
        description: "Layers of data and observations on US places",
        theme_color: "#0f1a24",
        background_color: "#f9f9f9",
        display: "standalone",
        start_url: "/",
        icons: [
          { src: "icon-192.png", sizes: "192x192", type: "image/png" },
          { src: "icon-512.png", sizes: "512x512", type: "image/png" },
          { src: "icon-maskable-512.png", sizes: "512x512", type: "image/png", purpose: "maskable" }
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
