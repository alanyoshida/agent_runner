/// <reference types="vite/client" />
// O painel só pode falar com a própria origem (spec operator-panel, "Nada carregado de fora da origem").
// A política de conteúdo do servidor bloqueia o resto no navegador; aqui se confere que o código nem tenta.
import { describe, expect, it } from "vitest";

import html from "../index.html?raw";

const sources = import.meta.glob(["./**/*.{ts,tsx,css}", "!./**/*.test.{ts,tsx}", "!./test-setup.ts"],
                                 { query: "?raw", import: "default", eager: true }) as Record<string, string>;

describe("origem das requisições", () => {
  it("o código do painel não cita endereço de outra origem", () => {
    const files = { "index.html": html, ...sources };
    expect(Object.keys(files).length).toBeGreaterThan(15);
    expect(Object.keys(files)).toContain("./api.ts");
    const found = Object.entries(files).flatMap(([name, text]) =>
      [...text.matchAll(/(?:https?:|wss?:)?\/\/[\w.-]+\.[a-z]{2,}[^\s"'`)]*/gi)].map((m) => `${name}: ${m[0]}`));
    expect(found).toEqual([]);
  });

  it("toda chamada de rede usa caminho relativo à origem", () => {
    const calls = [...sources["./api.ts"].matchAll(/fetch\(\s*([^,)]+)/g)].map((m) => m[1].trim());
    expect(calls.length).toBeGreaterThan(0);
    for (const target of calls) expect(target === "path" || target.startsWith("`/")).toBe(true);
    const others = Object.entries(sources).filter(([name, text]) =>
      name !== "./api.ts" && /\bfetch\(|XMLHttpRequest|WebSocket\(|EventSource\(|sendBeacon/.test(text)).map(([name]) => name);
    expect(others).toEqual([]);
  });
});
