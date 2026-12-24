import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
    proxy: {
      "/api/v1/": {
        target: process.env.NEXUS_API_TARGET ?? "http://127.0.0.1:8000",
        changeOrigin: true,
        ws: true,
      },
      "/llm/v1/": {
        target: process.env.NEXUS_API_TARGET ?? "http://127.0.0.1:8000",
        changeOrigin: true,
      },
      "/mcp/v1/": {
        target: process.env.NEXUS_API_TARGET ?? "http://127.0.0.1:8000",
        changeOrigin: true,
      },
      "/__nexus_auth/": {
        target: process.env.NEXUS_API_TARGET ?? "http://127.0.0.1:8000",
        changeOrigin: true,
        xfwd: true,
      },
    },
  },
});
