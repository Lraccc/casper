import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The HUD is served by the core from `hud/dist`. In dev, Vite proxies the
// API and the event stream to the running core so the browser stays
// same-origin — there is no CORS, and there never will be.
const CORE = process.env.CASPER_CORE_URL ?? "http://127.0.0.1:8765";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": { target: CORE, changeOrigin: false },
      "/events": { target: CORE, changeOrigin: false },
    },
  },
  build: {
    outDir: "dist",
    emptyOutDir: true,
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./tests/setup.ts"],
    include: ["tests/**/*.test.ts", "tests/**/*.test.tsx"],
  },
});
