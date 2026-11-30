// Cliente da API do servidor de execuções. Todas as requisições vão para a própria origem.
//
// O cabeçalho X-Factory-Panel é o que o servidor exige de quem altera estado com o cookie da sessão:
// um formulário de outro site não consegue enviá-lo.

import type {
  AgentInfo,
  CatalogDocument,
  CatalogEntry,
  CatalogVersion,
  CidrSummary,
  Collection,
  Envelope,
  GraphStructure,
  Me,
  PendingInterrupt,
  SaveResult,
  Thread,
  ThreadStatus,
} from "./types";

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly code: string,
    readonly details: Record<string, unknown> = {},
  ) {
    super(message);
  }
}

/** Leva ao login quando o servidor responde "não autenticado". Trocável nos testes. */
export const session = {
  onUnauthenticated: () => window.location.assign("/auth/login"),
};

const HEADERS = { "X-Factory-Panel": "1" };

async function request<T>(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const response = await fetch(path, {
    method,
    credentials: "same-origin",
    headers: body === undefined ? HEADERS : { ...HEADERS, "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
    signal,
  });
  if (response.status === 401) {
    session.onUnauthenticated();
    throw new ApiError("Sua sessão terminou. Entre de novo.", 401, "unauthenticated");
  }
  const text = await response.text();
  if (!response.ok) {
    let parsed: Record<string, unknown> = {};
    try {
      parsed = JSON.parse(text);
    } catch {
      /* resposta sem JSON */
    }
    const { message, error, ...details } = parsed as { message?: string; error?: string };
    throw new ApiError(message || `O servidor respondeu ${response.status}.`, response.status, error || "unknown_error", details);
  }
  const type = response.headers.get("content-type") || "";
  return (type.includes("json") ? JSON.parse(text) : text) as T;
}

async function command<T>(threadId: string, method: string, params: Record<string, unknown>): Promise<T> {
  const reply = await request<{ result: T }>("POST", `/threads/${threadId}/commands`, { id: Date.now(), method, params });
  return reply.result;
}

export const api = {
  me: () => request<Me>("GET", "/api/me"),
  threads: (status?: ThreadStatus) => request<Thread[]>("POST", "/threads/search", status ? { status } : {}),
  thread: (id: string) => request<Thread>("GET", `/threads/${id}`),
  pending: () => request<PendingInterrupt[]>("GET", "/api/pending"),
  repos: () => request<{ repos: string[] }>("GET", "/api/repos").then((r) => r.repos),
  limits: () => request<{ active: number; limit: number }>("GET", "/api/limits"),
  agent: (id: string) => request<AgentInfo>("GET", `/agents/${id}`),
  agents: () => request<AgentInfo[]>("POST", "/agents/search", {}),
  graph: (id: string, version?: number) =>
    request<GraphStructure>("GET", `/api/agents/${encodeURIComponent(id)}/graph${version ? `?version=${version}` : ""}`),
  threadGraph: (threadId: string) => request<GraphStructure>("GET", `/api/threads/${threadId}/graph`),
  report: (threadId: string) => request<string>("GET", `/api/threads/${threadId}/report`),
  createThread: () => request<Thread>("POST", "/threads", {}),
  start: (threadId: string, input: { item: string; resumo_decisoes: string; repositorio: string }) =>
    command<{ run_id: string }>(threadId, "run.start", { assistant_id: "frente", input }),
  startFlow: (threadId: string, template: string, args: Record<string, unknown>) =>
    command<{ run_id: string }>(threadId, "run.start", { assistant_id: template, input: { arguments: args } }),
  cidr: (value: string) => request<CidrSummary>("GET", `/api/catalog/cidr?value=${encodeURIComponent(value)}`),
  retry: (threadId: string) => command<{ run_id: string }>(threadId, "run.start", {}),
  respond: (threadId: string, interruptId: string, response: unknown) =>
    command<{ run_id: string }>(threadId, "input.respond", { interrupt_id: interruptId, response }),
  cancel: (runId: string) => request<{ run_id: string }>("POST", `/runs/${runId}/cancel`, {}),
  logout: () => request<{ ok: boolean; sso_logout_url?: string }>("POST", "/auth/logout", {}),
};

/** Catálogo de templates e agentes, com versões (spec flow-catalog). */
export const catalog = {
  list: (coll: Collection) => request<CatalogEntry[]>("GET", `/api/catalog/${coll}`),
  get: (coll: Collection, name: string, version?: number) =>
    request<CatalogDocument>("GET", `/api/catalog/${coll}/${encodeURIComponent(name)}${version ? `?version=${version}` : ""}`),
  versions: (coll: Collection, name: string) => request<CatalogVersion[]>("GET", `/api/catalog/${coll}/${encodeURIComponent(name)}/versions`),
  saveYaml: (coll: Collection, yaml: string) => request<SaveResult>("POST", `/api/catalog/${coll}`, { yaml }),
  saveDocument: (coll: Collection, document: Record<string, unknown>) => request<SaveResult>("POST", `/api/catalog/${coll}`, { document }),
  /** Endereço de download do YAML de uma versão (GET da própria origem, com o cookie da sessão). */
  exportPath: (coll: Collection, name: string, version: number) =>
    `/api/catalog/${coll}/${encodeURIComponent(name)}/export?version=${version}`,
};

/** Lê blocos SSE de um texto acumulado. Devolve os eventos completos e o resto ainda incompleto. */
export function parseSse(buffer: string): { events: Envelope[]; rest: string } {
  const events: Envelope[] = [];
  let rest = buffer;
  for (;;) {
    const end = rest.indexOf("\n\n");
    if (end < 0) break;
    const block = rest.slice(0, end);
    rest = rest.slice(end + 2);
    const data = block
      .split("\n")
      .filter((line) => line.startsWith("data: "))
      .map((line) => line.slice(6))
      .join("\n");
    if (block.split("\n").includes("event: closed")) continue; // o servidor encerrou o fluxo (sessão terminada)
    if (data) events.push(JSON.parse(data) as Envelope);
  }
  return { events, rest };
}

/**
 * Abre o fluxo de eventos da thread a partir de `since` e chama `onEvent` para cada um, em ordem.
 * Termina quando o servidor fecha a conexão ou `signal` é abortado; quem chama decide reabrir.
 */
export async function streamEvents(
  threadId: string,
  since: number,
  onEvent: (event: Envelope) => void,
  signal: AbortSignal,
): Promise<void> {
  const response = await fetch(`/threads/${threadId}/stream`, {
    method: "POST",
    credentials: "same-origin",
    headers: { ...HEADERS, "Content-Type": "application/json", Accept: "text/event-stream" },
    body: JSON.stringify({ channels: ["lifecycle", "tasks", "custom", "input"], since }),
    signal,
  });
  if (response.status === 401) {
    session.onUnauthenticated();
    throw new ApiError("Sua sessão terminou. Entre de novo.", 401, "unauthenticated");
  }
  if (!response.ok || !response.body) throw new ApiError(`O fluxo de eventos respondeu ${response.status}.`, response.status, "stream");
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return;
    buffer += decoder.decode(value, { stream: true });
    const parsed = parseSse(buffer);
    buffer = parsed.rest;
    parsed.events.forEach(onEvent);
  }
}
