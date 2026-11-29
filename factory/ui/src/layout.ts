import dagre from "@dagrejs/dagre";
import type { GraphData, NodeState, Role } from "./api";

export const NODE_W = 180;
export const NODE_H = 40;

export interface Placed {
  id: string;
  x: number;
  y: number;
}

// Arestas de saída "de emergência": quase todo nó pode ir para a falha de etapa ou para o encerramento.
// Elas ficam apagadas no desenho e fora do layout, para o fluxo principal ler de cima para baixo.
const EXITS = new Set(["humano_falha", "encerrar"]);

export function isSecondaryEdge(e: { origem: string; destino: string }): boolean {
  return EXITS.has(e.destino) && !e.origem.startsWith("humano_") && e.origem !== "entregar";
}

// Layout de cima para baixo (dagre), só com as arestas principais. Devolve o canto superior esquerdo de cada nó.
export function layoutGraph(graph: GraphData): Placed[] {
  const g = new dagre.graphlib.Graph();
  g.setGraph({ rankdir: "TB", nodesep: 30, ranksep: 45 });
  g.setDefaultEdgeLabel(() => ({}));
  for (const n of graph.nos) g.setNode(n.id, { width: NODE_W, height: NODE_H });
  for (const e of graph.arestas) if (!isSecondaryEdge(e)) g.setEdge(e.origem, e.destino);
  dagre.layout(g);
  return graph.nos.map((n) => {
    const p = g.node(n.id);
    return { id: n.id, x: p.x - NODE_W / 2, y: p.y - NODE_H / 2 };
  });
}

export const STATE_LABEL: Record<NodeState, string> = {
  nao_visitado: "não visitado",
  visitado: "visitado",
  em_execucao: "em execução",
  em_pausa: "em pausa",
  final: "final",
  erro: "erro",
};

export function nodeClass(state: NodeState | undefined, role: Role): string {
  return `no no--${state ?? "nao_visitado"} papel--${role}`;
}

// Aba aberta ao clicar num nó: o nó em pausa abre a pausa; um nó de agente abre o chat dele.
export type Tab = "pausa" | "dev" | "revisor" | "produto" | "relatorio" | "diff";

export function tabForNode(role: Role, state: NodeState | undefined): Tab | null {
  if (state === "em_pausa") return "pausa";
  if (role === "dev" || role === "revisor" || role === "produto") return role;
  return null;
}

// Nó que merece o foco da tela: o pausado, senão o em execução, senão nenhum.
export function focusNode(states: Record<string, NodeState>): string | null {
  const entries = Object.entries(states);
  return entries.find(([, s]) => s === "em_pausa")?.[0] ?? entries.find(([, s]) => s === "em_execucao")?.[0] ?? null;
}
