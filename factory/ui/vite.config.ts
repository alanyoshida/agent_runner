import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

// Desenvolvimento: `npm run dev` (porta 5173) com o backend em `factory ui --dev` (porta 8710).
// O proxy repassa /api mantendo o cabeçalho X-Factory-UI que o cliente sempre envia.
export default defineConfig({
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    port: 5173,
    proxy: { "/api": { target: "http://127.0.0.1:8710", changeOrigin: false } },
  },
  build: { outDir: "dist", emptyOutDir: true },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test-setup.ts"],
  },
});
