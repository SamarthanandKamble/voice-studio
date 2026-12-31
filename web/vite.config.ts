import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const engine = "http://127.0.0.1:8765";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  build: {
    assetsInlineLimit: 0,
    rolldownOptions: { input: ["index.html", "guest.html"] }, // guest.html: a friend's private link
  },
  server: { host: "127.0.0.1", proxy: { "/api": { target: engine, changeOrigin: true, ws: true } } },
});
