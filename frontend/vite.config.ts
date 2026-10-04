import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// In development the UI runs on Vite and talks to the Python backend through this proxy.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: { "/api": "http://127.0.0.1:8765" },
  },
});
