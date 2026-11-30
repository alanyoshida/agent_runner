import dagre from "@dagrejs/dagre";
import { Background, type Edge, Handle, MarkerType, type Node, type NodeProps, Position, ReactFlow } from "@xyflow/react";
import { useMemo } from "react";

import { nodeLabel } from "../format";
import type { NodeState } from "../reducer";
import type { GraphStructure } from "../types";

export const STATE_LABEL: Record<NodeState, string> = {
  idle: "não iniciado",
  running: "em andamento",
  done: "concluído",
  failed: "com falha",
  waiting: "aguardando decisão",
};

type StageData = { label: string; state: NodeState; kind: string; note?: string };
type StageFlowNode = Node<StageData, "stage">;

const WIDTH = 176;
const HEIGHT = 44;

/** Um nó do desenho. O estado vai no texto (para leitores de tela) e na cor; o nó em andamento pulsa. */
export function StageNode({ data }: Pick<NodeProps<StageFlowNode>, "data">) {
  return (
    <div className={`stage stage-${data.state} kind-${data.kind}`} data-state={data.state} title={STATE_LABEL[data.state]}>
      <Handle type="target" position={Position.Top} isConnectable={false} />
      <span className="stage-dot" aria-hidden="true" />
      <span className="stage-name">
        {data.label}
        {data.note && <span className="stage-note">{data.note}</span>}
      </span>
      <span className="sr-only">: {STATE_LABEL[data.state]}</span>
      <Handle type="source" position={Position.Bottom} isConnectable={false} />
    </div>
  );
}

const NODE_TYPES = { stage: StageNode };

const HUB_IN_DEGREE = 6;

export interface Layout {
  positions: Record<string, { x: number; y: number }>;
  /** Arestas que chegam a um nó para onde quase todos apontam (encerrar, falha): desenhadas apagadas. */
  faint: Set<string>;
}

const edgeId = (e: { source: string; target: string }) => `${e.source}->${e.target}`;

/**
 * Posições dos nós, de cima para baixo, calculadas uma vez por estrutura.
 *
 * Num grafo em que quase todo nó tem uma saída para "encerrar" e outra para "falha", essas arestas dominam
 * o layout e escondem o caminho principal. Um nó com muitas entradas entra no cálculo só com a aresta do
 * último nó que aponta para ele; as outras são desenhadas, mas apagadas.
 */
export function layout(structure: GraphStructure): Layout {
  const order = new Map(structure.nodes.map((n, i) => [n.id, i]));
  const incoming = new Map<string, string[]>();
  structure.edges.forEach((e) => incoming.set(e.target, [...(incoming.get(e.target) ?? []), e.source]));
  const faint = new Set<string>();
  for (const [target, sources] of incoming) {
    if (sources.length < HUB_IN_DEGREE) continue;
    const kept = sources.reduce((a, b) => ((order.get(a) ?? 0) >= (order.get(b) ?? 0) ? a : b));
    sources.filter((source) => source !== kept).forEach((source) => faint.add(edgeId({ source, target })));
  }
  const g = new dagre.graphlib.Graph();
  g.setGraph({ rankdir: "TB", nodesep: 36, ranksep: 42, marginx: 12, marginy: 12 });
  g.setDefaultEdgeLabel(() => ({}));
  structure.nodes.forEach((n) => g.setNode(n.id, { width: WIDTH, height: HEIGHT }));
  structure.edges.filter((e) => !faint.has(edgeId(e))).forEach((e) => g.setEdge(e.source, e.target));
  dagre.layout(g);
  const positions = Object.fromEntries(
    structure.nodes.map((n) => [n.id, { x: g.node(n.id).x - WIDTH / 2, y: g.node(n.id).y - HEIGHT / 2 }]),
  );
  return { positions, faint };
}

export function toFlow(
  structure: GraphStructure,
  states: Record<string, NodeState>,
  { positions, faint }: Layout,
  notes: Record<string, string> = {},
): { nodes: StageFlowNode[]; edges: Edge[] } {
  const nodes: StageFlowNode[] = structure.nodes.map((n) => ({
    id: n.id,
    type: "stage",
    position: positions[n.id] ?? { x: 0, y: 0 },
    data: { label: nodeLabel(n.id), state: states[n.id] ?? "idle", kind: n.kind, note: notes[n.id] },
    draggable: false,
    connectable: false,
    selectable: false,
    width: WIDTH,
    height: HEIGHT,
  }));
  const edges: Edge[] = structure.edges.map((e) => {
    const id = edgeId(e);
    const active = states[e.source] === "running";
    const classes = [e.conditional ? "edge-conditional" : "", faint.has(id) ? "edge-faint" : ""].filter(Boolean);
    return {
      id,
      source: e.source,
      target: e.target,
      type: "smoothstep",
      className: classes.join(" ") || undefined,
      animated: active && !faint.has(id),
      markerEnd: { type: MarkerType.ArrowClosed, width: 14, height: 14 },
      focusable: false,
    };
  });
  return { nodes, edges };
}

export function GraphView({
  structure,
  states,
  notes,
  label = "Desenho do grafo da frente com o estado de cada nó",
}: {
  structure: GraphStructure;
  states: Record<string, NodeState>;
  notes?: Record<string, string>;
  label?: string;
}) {
  const computed = useMemo(() => layout(structure), [structure]);
  const { nodes, edges } = useMemo(() => toFlow(structure, states, computed, notes), [structure, states, computed, notes]);
  return (
    <div className="graph" role="img" aria-label={label}>
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={NODE_TYPES}
        fitView
        fitViewOptions={{ padding: 0.08 }}
        minZoom={0.2}
        nodesDraggable={false}
        nodesConnectable={false}
        elementsSelectable={false}
      >
        <Background gap={24} size={1} />
      </ReactFlow>
      <ul className="legend" aria-hidden="true">
        {(Object.keys(STATE_LABEL) as NodeState[]).map((s) => (
          <li key={s} className={`stage-${s}`}>
            <span className="stage-dot" /> {STATE_LABEL[s]}
          </li>
        ))}
      </ul>
    </div>
  );
}
