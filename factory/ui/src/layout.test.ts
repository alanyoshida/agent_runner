import { describe, expect, it } from "vitest";
import type { GraphData, Role } from "./api";
import { focusNode, isSecondaryEdge, layoutGraph, NODE_H, NODE_W, nodeClass, tabForNode } from "./layout";
import raw from "../../tests/fixtures/langgraph/graph.json";

// Grafo real da frente, gravado do langgraph dev (o mesmo dos testes do backend).
const role = (id: string): Role =>
  id.startsWith("dev_") ? "dev" : id.startsWith("revisor_") ? "revisor" : id.startsWith("produto_") ? "produto"
    : id.startsWith("humano_") ? "humano" : "sistema";
const graph: GraphData = {
  nos: raw.nodes.map((n: { id: string }) => ({ id: n.id, papel: role(n.id) })),
  arestas: raw.edges.map((e: { source: string; target: string; conditional?: boolean }) =>
    ({ origem: e.source, destino: e.target, condicional: !!e.conditional })),
};

describe("layout do grafo", () => {
  it("posiciona os 21 nós sem sobreposição", () => {
    const placed = layoutGraph(graph);
    expect(placed).toHaveLength(21);
    for (let i = 0; i < placed.length; i++)
      for (let j = i + 1; j < placed.length; j++) {
        const a = placed[i], b = placed[j];
        const overlap = a.x < b.x + NODE_W && b.x < a.x + NODE_W && a.y < b.y + NODE_H && b.y < a.y + NODE_H;
        expect(overlap, `${a.id} x ${b.id}`).toBe(false);
      }
  });

  it("começa no __start__ (de cima para baixo)", () => {
    const placed = Object.fromEntries(layoutGraph(graph).map((p) => [p.id, p]));
    expect(placed.__start__.y).toBeLessThan(placed.validar_entrada.y);
    expect(placed.validar_entrada.y).toBeLessThan(placed.provisionar.y);
  });
});

describe("arestas secundárias", () => {
  it("saídas para falha e encerramento ficam fora do fluxo principal", () => {
    expect(isSecondaryEdge({ origem: "dev_acompanhar", destino: "humano_falha" })).toBe(true);
    expect(isSecondaryEdge({ origem: "provisionar", destino: "encerrar" })).toBe(true);
    expect(isSecondaryEdge({ origem: "humano_specs", destino: "encerrar" })).toBe(false);
    expect(isSecondaryEdge({ origem: "entregar", destino: "encerrar" })).toBe(false);
    expect(isSecondaryEdge({ origem: "dev_acompanhar", destino: "commit" })).toBe(false);
  });

  it("o fluxo principal desce: propose antes do apply, revisão antes da entrega", () => {
    const y = Object.fromEntries(layoutGraph(graph).map((p) => [p.id, p.y]));
    expect(y.dev_acompanhar).toBeLessThan(y.commit);
    expect(y.revisor_acompanhar).toBeLessThan(y.entregar);
    expect(y.entregar).toBeLessThan(y.encerrar);
  });
});

describe("estado e papel dos nós", () => {
  it("cada estado tem a sua classe", () => {
    for (const s of ["nao_visitado", "visitado", "em_execucao", "em_pausa", "final", "erro"] as const)
      expect(nodeClass(s, "dev")).toContain(`no--${s}`);
    expect(nodeClass(undefined, "humano")).toBe("no no--nao_visitado papel--humano");
  });

  it("o clique abre a aba certa", () => {
    expect(tabForNode("humano", "em_pausa")).toBe("pausa");
    expect(tabForNode("dev", "em_execucao")).toBe("dev");
    expect(tabForNode("revisor", "visitado")).toBe("revisor");
    expect(tabForNode("produto", "nao_visitado")).toBe("produto");
    expect(tabForNode("sistema", "visitado")).toBeNull();
    expect(tabForNode("humano", "visitado")).toBeNull();
  });
});

describe("foco", () => {
  it("prefere o nó em pausa, depois o em execução", () => {
    expect(focusNode({ a: "visitado", b: "em_execucao", c: "em_pausa" })).toBe("c");
    expect(focusNode({ a: "visitado", b: "em_execucao" })).toBe("b");
    expect(focusNode({ a: "visitado" })).toBeNull();
  });
});
