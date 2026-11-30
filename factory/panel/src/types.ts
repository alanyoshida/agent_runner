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
  /** Run de um template de fluxo: nome, versão fixada, escopo de rede e versões congeladas dos agentes. */
  template?: string;
  versao?: number;
  escopo?: string;
  agentes?: Record<string, number>;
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
  /** Portão de um fluxo declarado: o título declarado no template. */
  titulo?: string;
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

export type TaskKind = "agent" | "gate" | "forEach" | "repeatUntil" | "aggregate";

export interface GraphStructure {
  agent_id: string;
  nodes: { id: string; kind: "start" | "end" | "human" | "step" | "node"; task?: string; task_kind?: TaskKind }[];
  edges: { source: string; target: string; conditional: boolean }[];
  /** Num template: a versão e as tarefas declaradas. */
  version?: number;
  tasks?: { name: string; kind: TaskKind; dependencies: string[]; block: string | null }[];
}

export interface FlowParameter {
  name: string;
  type: "string" | "number" | "boolean" | "cidr";
  required: boolean;
  default: unknown;
  description: string;
}

export interface AgentInfo {
  agent_id: string;
  name: string;
  description: string;
  metadata: {
    protocol_version: string;
    step_nodes: string[];
    kind?: "code" | "flow";
    version?: number;
    parameters?: FlowParameter[];
  };
}

export interface CidrSummary {
  cidr: string;
  addresses: number;
  excluded_inside: string[];
  machine: string[];
}

export type Collection = "templates" | "agents";

export interface CatalogEntry {
  name: string;
  version: number;
  description: string;
  updated_by: string;
  updated_at: string;
}

export interface CatalogVersion {
  version: number;
  created_by: string;
  created_at: string;
}

export interface CatalogDocument {
  name: string;
  version: number;
  current_version: number | null;
  document: Record<string, any>;
  yaml: string;
  created_by: string;
  created_at: string;
  versions: CatalogVersion[];
}

export interface SaveResult {
  kind: "FlowTemplate" | "Agent";
  name: string;
  version: number;
  changed: boolean;
}

/** Erro de validação de um documento: o caminho do campo e o motivo. */
export interface DocumentError {
  path: string;
  message: string;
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
