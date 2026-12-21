// Two pages from one build: the operator console (index.html, served at / by the console process)
// and the managed viewer (viewer.html, served at /viewer/ by the gateway). Relative asset paths,
// so each page loads its assets from beside itself. No source maps, no inline scripts (the
// servers' CSP allows scripts and styles from 'self' only).
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  base: "./",
  plugins: [react()],
  build: {
    outDir: "dist",
    emptyOutDir: true,
    sourcemap: false,
    assetsInlineLimit: 0,
    modulePreload: { polyfill: false },
    rollupOptions: { input: { index: "index.html", viewer: "viewer.html" } },
  },
});
