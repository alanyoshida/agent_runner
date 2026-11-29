// Cliente da API do backend local. Toda requisição leva X-Factory-UI (o backend recusa POST sem ele).

export type NodeState = "nao_visitado" | "visitado" | "em_execucao" | "em_pausa" | "final" | "erro";
export type FrontState = "em_andamento" | "em_pausa" | "encerrada" | "erro";
export type Role = "dev" | "revisor" | "produto" | "humano" | "sistema";

export interface GraphData {
  nos: { id: string; papel: Role }[];
  arestas: { origem: string; destino: string; condicional: boolean }[];
}

export interface FrontSummary {
  thread_id: string;
  run_id: string | null;
  titulo: string;
  item_id: string | null;
  estado: FrontState;
  pausa: string | null;
  estado_final: string | null;
  etapa: string | null;
  gasto_usd: number;
  atualizada_em: string | null;
}

export interface Interrupt {
  no: string;
  id?: string | null;
  tipo: "pergunta" | "aprovacao_specs" | "revisao_esgotada" | "falha_etapa";
  contexto: Record<string, any>;
  respostas_aceitas: unknown;
  exemplo: unknown;
  resposta_recusada?: string;
}

export interface FrontDetail extends FrontSummary {
  causa: string;
  change: string | null;
  branch: string | null;
  repositorio: string | null;
  volta_revisao: number;
  gasto: Record<string, number>;
  erro: string | null;
  interrupcao: Interrupt | null;
  nos: Record<string, NodeState>;
  sessoes: { dev: string | null; revisor: number[] };
  relatorio_existe?: boolean;
}

export type ChatPart =
  | { tipo: "texto"; texto: string }
  | { tipo: "ferramenta"; ferramenta: string; estado: string; resumo: string; erro?: string }
  | { tipo: "pergunta"; perguntas: { pergunta: string; opcoes: string[] }[] };

export interface ChatMessage {
  id: string;
  papel: string;
  partes: ChatPart[];
}

export interface AgentChat {
  fonte: string | null;
  mensagens: ChatMessage[];
}

export interface ProductChat {
  fonte: string;
  perguntas: Record<string, any>[];
  em_curso: Record<string, any>[];
  prerevisao: { verdict: string; divergences: { tipo: string; trecho: string; referencia?: string }[]; cause?: string } | null;
}

export interface DiffData {
  disponivel: boolean;
  motivo?: string;
  base?: string;
  branch?: string;
  truncado: boolean;
  arquivos: { arquivo: string; adicionadas: number | null; removidas: number | null; patch: string | null }[];
}

export class ApiError extends Error {
  constructor(message: string, readonly status: number) {
    super(message);
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const resp = await fetch(path, {
    ...init,
    headers: { "X-Factory-UI": "1", "Content-Type": "application/json", ...(init.headers ?? {}) },
  });
  const body = await resp.json().catch(() => ({}));
  if (!resp.ok) throw new ApiError(body?.erro ?? `HTTP ${resp.status}`, resp.status);
  return body as T;
}

export const api = {
  graph: () => request<GraphData>("/api/grafo"),
  fronts: () => request<FrontSummary[]>("/api/frentes"),
  front: (id: string) => request<FrontDetail>(`/api/frentes/${id}`),
  start: (item: string, resumo_decisoes: string, repositorio: string) =>
    request<{ thread_id: string }>("/api/frentes", {
      method: "POST",
      body: JSON.stringify({ item, resumo_decisoes, repositorio }),
    }),
  answer: (id: string, resposta: unknown) =>
    request<{ ok: boolean }>(`/api/frentes/${id}/resposta`, { method: "POST", body: JSON.stringify({ resposta }) }),
  chat: (id: string, agente: string) => request<AgentChat>(`/api/frentes/${id}/chat/${agente}`),
  productChat: (id: string) => request<ProductChat>(`/api/frentes/${id}/chat/produto`),
  report: (id: string) => request<{ existe: boolean; markdown?: string }>(`/api/frentes/${id}/relatorio`),
  diff: (id: string) => request<DiffData>(`/api/frentes/${id}/diff`),
};
