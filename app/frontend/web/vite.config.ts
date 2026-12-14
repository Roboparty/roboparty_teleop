import path from "node:path";
import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

const backendOrigin = process.env.RP_BACKEND_ORIGIN || "http://127.0.0.1:8090";

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      "@assets": path.resolve(import.meta.dirname, "../assets"),
      // Test-only aliases: mirrored test folders would otherwise need deep relative imports.
      "@src": path.resolve(import.meta.dirname, "src"),
      "@tests": path.resolve(import.meta.dirname, "tests"),
    },
  },
  server: {
    host: "127.0.0.1",
    port: 5173,
    fs: {
      allow: [path.resolve(import.meta.dirname, "..")],
    },
    proxy: {
      "/api": {
        target: backendOrigin,
        changeOrigin: false,
        ws: true,
      },
      "/preview": {
        target: backendOrigin,
        changeOrigin: false,
        ws: true,
      },
      "/replay": {
        target: backendOrigin,
        changeOrigin: false,
      },
    },
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: "./tests/setup.ts",
    css: true,
    clearMocks: true,
    restoreMocks: true,
    unstubGlobals: true,
  },
});
