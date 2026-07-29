import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    host: "0.0.0.0",
    // FRONTEND_PORT (compose/.env) with the historical 5173 as the standalone default.
    port: Number(process.env.FRONTEND_PORT) || 5173,
    strictPort: true,
  },
});
