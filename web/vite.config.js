import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import path from "node:path";
// The dev server proxies /api to the FastAPI backend so the browser makes
// same-origin requests (no CORS in dev). Start the backend with:
//   .venv/bin/uvicorn anchorplan.api.main:app --reload --port 8000
export default defineConfig({
    plugins: [react()],
    resolve: {
        alias: { "@": path.resolve(__dirname, "./src") },
    },
    server: {
        port: 5173,
        proxy: {
            "/api": {
                target: "http://localhost:8000",
                changeOrigin: true,
            },
        },
    },
});
