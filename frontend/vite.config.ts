import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react()],
  // During development the page runs on 5173 and the API on 8000.
  server: { host: "127.0.0.1", proxy: { "/api": "http://127.0.0.1:8000" } },
  build: { assetsInlineLimit: 0 },
  test: { environment: "jsdom", restoreMocks: true },
});
