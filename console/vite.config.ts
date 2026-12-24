// Three pages from one build: the operator console (index.html, served at / by the console
// process), the managed viewer (viewer.html, at /viewer/ by the gateway) and the private
// workspace (workspace.html, at /workspace/ by the gateway; W1, ADR-0035). Relative asset paths,
// so each page loads its assets from beside itself. No source maps, no inline scripts (the
// servers' CSP allows scripts and styles from 'self' only). Tailwind (owner approved 2026-12-24)
// applies only where a stylesheet imports it: the workspace's; the console and viewer keep their
// own plain CSS. Files in public/ (the workspace's manifest, service worker and icons) are copied
// to dist/ as they are.
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  base: "./",
  plugins: [react(), tailwindcss()],
  build: {
    outDir: "dist",
    emptyOutDir: true,
    sourcemap: false,
    assetsInlineLimit: 0,
    modulePreload: { polyfill: false },
    rollupOptions: {
      input: { index: "index.html", viewer: "viewer.html", workspace: "workspace.html" },
    },
  },
});
