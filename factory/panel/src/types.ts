// Formas que o servidor de execuções entrega (factory/src/factory/server/app.py).

export type ThreadStatus = "idle" | "busy" | "interrupted" | "error";

export interface Summary {
  titulo?: string;
  item_id?: string;
  run_id?: string;
  etapa?: string;
  change?: string;
  branch?: string;
  gasto_usd?: Record<string, number>;
  gasto_total_usd?: number;
  estado_final?: string;
  causa?: string;
  repositorio?: string;
  iniciada_por?: string;
}

export interface Field {
  nome: string;
  rotulo: string;
  tipo: "texto" | "escolha" | "multipla";
  obrigatorio: boolean;
  opcoes?: string[];
  texto_livre?: boolean;
}

export interface Action {
  id: string;
  rotulo: string;
  resposta: Record<string, unknown>;
  campos: Field[];
  campos_em?: string;
}

export interface InterruptPayload {
  tipo: string;
  contexto: Record<string, unknown>;
  respostas_aceitas?: unknown;
  exemplo?: unknown;
  acoes: Action[];
  resposta_recusada?: string;
}

export interface PendingInterrupt {
  interrupt_id: string;
  thread_id: string;
  kind: string;
  payload: InterruptPayload | null;
  created_at: string;
  summary?: Summary;
}

export interface Thread {
  thread_id: string;
  agent_id: string | null;
  status: ThreadStatus;
  created_at: string;
  updated_at: string;
  ended_at: string | null;
  metadata: Record<string, unknown>;
  summary: Summary;
  final_state: string | null;
  error: string | null;
  interrupts: PendingInterrupt[];
  values?: Record<string, unknown>;
}

export interface GraphStructure {
  agent_id: string;
  nodes: { id: string; kind: "start" | "end" | "human" | "step" | "node" }[];
  edges: { source: string; target: string; conditional: boolean }[];
}

export interface AgentInfo {
  agent_id: string;
  name: string;
  description: string;
  metadata: { protocol_version: string; step_nodes: string[] };
}

export interface Me {
  sub: string;
  username: string;
  roles: string[];
}

/** Evento no envelope do Agent Protocol. */
export interface Envelope {
  type: "event";
  event_id: string;
  seq: number;
  method: "lifecycle" | "tasks" | "custom" | "input.requested" | "input.answered";
  params: { namespace: string[]; timestamp: number; data: Record<string, any> };
}
