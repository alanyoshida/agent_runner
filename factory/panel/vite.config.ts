/// <reference types="vitest/config" />
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// O painel é servido pelo próprio servidor de execuções, na raiz. Em desenvolvimento (`npm run dev`),
// as chamadas de API vão para o servidor em 127.0.0.1:4420; o login precisa ter sido feito lá.
const API = ["/threads", "/agents", "/runs", "/api", "/auth", "/health"];

export default defineConfig({
  plugins: [react()],
  build: {
    outDir: "dist",
    emptyOutDir: true,
    // Nada embutido como data: na página: a política de conteúdo só permite a própria origem.
    assetsInlineLimit: 0,
    sourcemap: false,
  },
  server: {
    host: "127.0.0.1",
    proxy: Object.fromEntries(API.map((p) => [p, { target: "http://127.0.0.1:4420", changeOrigin: false }])),
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test-setup.ts"],
    css: false,
  },
});
