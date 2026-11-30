import type { Thread } from "./types";

export const KIND_LABEL: Record<string, string> = {
  pergunta: "Pergunta do Dev",
  aprovacao_specs: "Aprovação das specs",
  revisao_esgotada: "Revisão esgotada",
  falha_etapa: "Falha de etapa",
  portao: "Portão",
  falha_tarefa: "Falha de tarefa",
  falha_ramos: "Falha de ramos",
};

/** Título de uma execução: o item da frente ou o template com a versão fixada no Run. */
export function runTitle(summary: { titulo?: string; template?: string; versao?: number }): string {
  if (summary.template) return `${summary.template} v${summary.versao ?? "?"}`;
  return summary.titulo ?? "(sem título)";
}

/** Subtítulo de uma execução: o repositório da frente ou o escopo de rede do Run. */
export function runPlace(summary: { repositorio?: string; escopo?: string; template?: string }): string {
  if (summary.template) return summary.escopo ? `escopo ${summary.escopo}` : "sem escopo de rede";
  return summary.repositorio ?? "—";
}

export function addresses(n: number): string {
  return `${n.toLocaleString("pt-BR")} ${n === 1 ? "endereço" : "endereços"}`;
}

export function kindLabel(kind: string): string {
  return KIND_LABEL[kind] ?? kind.replace(/_/g, " ");
}

export type Situation = "andamento" | "aguardando" | "encerrada" | "erro" | "nova";

export function situation(thread: Pick<Thread, "status" | "final_state" | "agent_id">): { kind: Situation; label: string } {
  if (thread.status === "busy") return { kind: "andamento", label: "em andamento" };
  if (thread.status === "interrupted") return { kind: "aguardando", label: "aguardando decisão" };
  if (thread.status === "error") return { kind: "erro", label: "erro na execução" };
  if (thread.final_state) return { kind: "encerrada", label: thread.final_state };
  return { kind: "nova", label: "não iniciada" };
}

export function money(value: number | undefined | null): string {
  return value === undefined || value === null ? "—" : `US$ ${value.toFixed(value < 1 ? 4 : 2)}`;
}

export function ago(iso: string, now: number = Date.now()): string {
  const seconds = Math.max(0, Math.round((now - new Date(iso).getTime()) / 1000));
  if (seconds < 60) return "agora há pouco";
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `há ${minutes} min`;
  const hours = Math.round(minutes / 60);
  if (hours < 48) return `há ${hours} h`;
  return `há ${Math.round(hours / 24)} dias`;
}

export function clock(ms: number): string {
  return new Date(ms).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

/** Nome de nó do grafo em texto de tela: `dev_acompanhar` vira "dev acompanhar". */
export function nodeLabel(id: string): string {
  if (id === "__start__") return "início";
  if (id === "__end__") return "fim";
  return id.replace(/_/g, " ");
}

/**
 * Contagem dos ramos de cada forEach de um Run, para o nó `<tarefa>.ramo` do desenho ("3 de 4 concluídos").
 * Vem do estado da thread: `foreach` guarda os itens de cada instância e `branches` a situação de cada ramo.
 * Numa tarefa dentro de um repeatUntil, vale a instância da volta mais recente.
 */
export function branchNotes(values: Record<string, unknown> | undefined): Record<string, string> {
  const foreach = (values?.foreach ?? {}) as Record<string, { items?: unknown[] }>;
  const branches = (values?.branches ?? {}) as Record<string, Record<string, { status?: string }>>;
  const latest: Record<string, string> = {};
  for (const inst of Object.keys(foreach)) {
    const task = inst.split("@")[0];
    if (!latest[task] || inst.localeCompare(latest[task], undefined, { numeric: true }) > 0) latest[task] = inst;
  }
  const out: Record<string, string> = {};
  for (const [task, inst] of Object.entries(latest)) {
    const total = foreach[inst]?.items?.length ?? 0;
    const done = Object.values(branches[inst] ?? {}).filter((b) => b.status === "concluido").length;
    out[`${task}.ramo`] = `${done} de ${total} concluídos`;
  }
  return out;
}
