import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Dev server on :5174. /router goes to router_api and /inclusion to inclusion_api, as nginx does in Docker.
// 127.0.0.1, not "localhost": on Windows localhost can resolve to IPv6 ::1 while uvicorn listens on IPv4.
const router = process.env.ROUTER_TARGET || "http://127.0.0.1:8080";
const inclusion = process.env.INCLUSION_TARGET || "http://127.0.0.1:8081";
const strip = (prefix) => (path) => path.slice(prefix.length) || "/";

export default defineConfig({
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    port: 5174,
    fs: { allow: [".."] },   // the sample requests live in ../inclusion_api/samples
    proxy: {
      "/router": { target: router, changeOrigin: true, rewrite: strip("/router") },
      "/inclusion": { target: inclusion, changeOrigin: true, rewrite: strip("/inclusion"), timeout: 600000, proxyTimeout: 600000 },
    },
  },
});
