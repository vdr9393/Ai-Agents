import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In dev, the API runs on :8000 and Vite proxies to it. In production FastAPI serves dist/ at /dashboard.
const api = process.env.API_URL ?? "http://localhost:8000";
const paths = ["/goals", "/tasks", "/agents", "/deploys", "/assistant", "/demo", "/health", "/preview"];

export default defineConfig({
  plugins: [react()],
  base: "/dashboard/",
  server: { proxy: Object.fromEntries(paths.map((p) => [p, api])) },
});
