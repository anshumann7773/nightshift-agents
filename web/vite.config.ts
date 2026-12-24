import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  base: "./",  // works on GitHub Pages and behind the API
  plugins: [react()],
  server: { proxy: { "/api": "http://localhost:8000" } },
});
