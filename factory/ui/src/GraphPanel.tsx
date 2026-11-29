import { useEffect, useMemo, useState } from "react";
import { Background, Controls, MarkerType, ReactFlow, type Edge, type Node, type ReactFlowInstance } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import type { GraphData, NodeState, Role } from "./api";
import { focusNode, isSecondaryEdge, layoutGraph, NODE_H, NODE_W, nodeClass, STATE_LABEL } from "./layout";

export function GraphPanel({ graph, states, onNode }: {
  graph: GraphData;
  states: Record<string, NodeState>;
  onNode: (id: string, role: Role, state: NodeState | undefined) => void;
}) {
  const placed = useMemo(() => layoutGraph(graph), [graph]);
  const [flow, setFlow] = useState<ReactFlowInstance | null>(null);
  // Centraliza no nó em pausa (ou em execução) quando ele muda: é para onde a pessoa precisa olhar.
  const focus = focusNode(states);
  useEffect(() => {
    if (!flow) return;
    const p = placed.find((n) => n.id === focus);
    // Espera um quadro: o React Flow só posiciona a vista depois de medir os nós.
    const t = setTimeout(() => {
      if (p) flow.setCenter(p.x + NODE_W / 2, p.y + NODE_H / 2, { zoom: 0.9, duration: 300 });
      else flow.fitView({ minZoom: 0.5 });
    }, 50);
    return () => clearTimeout(t);
  }, [flow, focus, placed]);
  const roles = useMemo(() => Object.fromEntries(graph.nos.map((n) => [n.id, n.papel])), [graph]);
  const nodes: Node[] = placed.map((p) => ({
    id: p.id,
    position: { x: p.x, y: p.y },
    data: { label: p.id },
    className: nodeClass(states[p.id], roles[p.id]),
    draggable: false,
    connectable: false,
    ariaLabel: `${p.id}: ${STATE_LABEL[states[p.id] ?? "nao_visitado"]}`,
  }));
  const edges: Edge[] = graph.arestas.map((e, i) => {
    const secondary = isSecondaryEdge(e);
    return {
      id: `${e.origem}->${e.destino}-${i}`,
      source: e.origem,
      target: e.destino,
      animated: !secondary && states[e.destino] === "em_execucao",
      className: secondary ? "aresta--secundaria" : undefined,
      style: e.condicional ? { strokeDasharray: "4 3" } : undefined,
      markerEnd: secondary ? undefined : { type: MarkerType.ArrowClosed },
    };
  });
  return (
    <div className="grafo">
      <ReactFlow nodes={nodes} edges={edges} minZoom={0.2}
        nodesConnectable={false} proOptions={{ hideAttribution: true }} onInit={setFlow}
        onNodeClick={(_, n) => onNode(n.id, roles[n.id], states[n.id])}>
        <Background />
        <Controls showInteractive={false} />
      </ReactFlow>
    </div>
  );
}
