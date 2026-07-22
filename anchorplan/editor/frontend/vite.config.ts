import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// The Streamlit custom component pattern:
//   - dev: Vite dev server on :3001; Python wrapper points at http://localhost:3001
//   - prod: `npm run build` outputs to ./dist; Python wrapper points at that path
//
// `base: ""` produces relative asset URLs so the bundle works regardless of
// where Streamlit mounts the iframe.
export default defineConfig({
  base: "",
  plugins: [react()],
  build: {
    outDir: "dist",
    assetsDir: "assets",
    sourcemap: true,
    // Streamlit's component runtime expects a single entry HTML.
    rollupOptions: {
      input: "index.html",
    },
  },
  server: {
    port: 3001,
    strictPort: true,
    cors: true,
  },
});
