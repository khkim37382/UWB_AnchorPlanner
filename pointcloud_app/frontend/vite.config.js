import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import path from "node:path";
// Sibling 3D app. Its own dev server (5174) and its own backend (8001) so it
// runs alongside the blueprint app (5173 → 8000) without collision.
// Start the backend with:
//   .venv/bin/uvicorn pointcloud_app.backend.main:app --reload --port 8001
export default defineConfig({
    plugins: [react()],
    resolve: {
        alias: { "@": path.resolve(__dirname, "./src") },
    },
    server: {
        port: 5174,
        proxy: {
            "/api": {
                target: "http://localhost:8001",
                changeOrigin: true,
            },
        },
    },
});
