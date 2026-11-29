// Estado da tela de uma execução, reconstruído só a partir dos eventos da thread.
//
// - `tasks`: estado de cada nó do desenho;
// - `custom`: progresso da etapa (mensagens, ferramentas, tokens);
// - `input`: decisões pendentes;
// - `lifecycle`: situação da execução.
//
// Um evento com `seq` menor ou igual ao último já visto é ignorado: reconectar com `since` atrasado ou
// receber o mesmo evento duas vezes não duplica nada.

import type { Envelope, InterruptPayload } from "./types";

export type NodeState = "idle" | "running" | "done" | "failed" | "waiting";
export type RunStatus = "none" | "running" | "interrupted" | "completed" | "failed";

export interface ProgressItem {
  seq: number;
  at: number;
  etapa: string;
  tipo: "texto" | "ferramenta" | "parada" | "outro";
  texto: string;
}

export interface RunState {
  lastSeq: number;
  status: RunStatus;
  runId: string | null;
  activeNode: string | null;
  nodes: Record<string, NodeState>;
  progress: ProgressItem[];
  /** Última contagem de tokens de cada etapa. */
  tokens: Record<string, Record<string, number>>;
  pending: Record<string, InterruptPayload>;
  stopRequested: boolean;
  error: string | null;
}

export const initialRunState: RunState = {
  lastSeq: 0,
  status: "none",
  runId: null,
  activeNode: null,
  nodes: {},
  progress: [],
  tokens: {},
  pending: {},
  stopRequested: false,
  error: null,
};

const MAX_PROGRESS = 500;

export function reduce(state: RunState, event: Envelope): RunState {
  if (event.seq <= state.lastSeq) return state;
  const next: RunState = { ...state, lastSeq: event.seq };
  const data = event.params.data;
  switch (event.method) {
    case "lifecycle": {
      const kind = data.event as string;
      if (kind === "started" || kind === "running") {
        next.status = "running";
        next.runId = (data.run_id as string) ?? state.runId;
        next.error = null;
        if (kind === "started") next.stopRequested = false;
      } else if (kind === "interrupted" || kind === "completed" || kind === "failed") {
        next.status = kind;
        next.activeNode = null;
        next.stopRequested = false;
        next.error = kind === "failed" ? ((data.error as string) ?? "a execução falhou") : null;
        // Um nó que ficou "em andamento" numa execução que terminou não está mais rodando.
        next.nodes = Object.fromEntries(
          Object.entries(state.nodes).map(([name, s]) => [name, s === "running" ? (kind === "failed" ? "failed" : "done") : s]),
        );
      }
      return next;
    }
    case "tasks": {
      const name = data.name as string;
      if (!name) return next;
      if (data.event === "start") {
        next.nodes = { ...state.nodes, [name]: "running" };
        next.activeNode = name;
      } else {
        const waiting = Array.isArray(data.interrupts) && data.interrupts.length > 0;
        next.nodes = { ...state.nodes, [name]: data.error ? "failed" : waiting ? "waiting" : "done" };
        if (state.activeNode === name) next.activeNode = null;
      }
      return next;
    }
    case "custom": {
      const etapa = String(data.etapa ?? "");
      if (data.tipo === "tokens") {
        next.tokens = { ...state.tokens, [etapa]: (data.tokens as Record<string, number>) ?? {} };
        return next;
      }
      let item: ProgressItem;
      if (data.tipo === "texto") item = { seq: event.seq, at: event.params.timestamp, etapa, tipo: "texto", texto: String(data.texto ?? "") };
      else if (data.tipo === "ferramenta")
        item = { seq: event.seq, at: event.params.timestamp, etapa, tipo: "ferramenta", texto: String(data.ferramenta ?? "?") };
      else if (data.tipo === "parada_pedida") {
        next.stopRequested = true;
        item = { seq: event.seq, at: event.params.timestamp, etapa, tipo: "parada", texto: `interrupção pedida por ${data.autor ?? "?"}` };
      } else item = { seq: event.seq, at: event.params.timestamp, etapa, tipo: "outro", texto: JSON.stringify(data) };
      next.progress = [...state.progress, item].slice(-MAX_PROGRESS);
      return next;
    }
    case "input.requested": {
      next.pending = { ...state.pending, [data.interrupt_id as string]: data.payload as InterruptPayload };
      return next;
    }
    case "input.answered": {
      const ids = new Set((data.interrupt_ids as string[]) ?? []);
      next.pending = Object.fromEntries(Object.entries(state.pending).filter(([id]) => !ids.has(id)));
      // O nó que aguardava a decisão volta a rodar quando a execução seguinte começar.
      return next;
    }
    default:
      return next;
  }
}

export function reduceAll(events: Envelope[], from: RunState = initialRunState): RunState {
  return events.reduce(reduce, from);
}

/** A interrupção só faz sentido durante uma etapa do agente. */
export function canStop(state: RunState, stepNodes: string[]): boolean {
  return state.status === "running" && !!state.runId && !!state.activeNode && stepNodes.includes(state.activeNode) && !state.stopRequested;
}
