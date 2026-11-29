// Redutor de eventos com a sequência gravada de uma frente real (dependências falsas): pergunta escalada,
// aprovação recusada e aceita, apply interrompido pelo operador, nova tentativa, revisão e entrega.

import { describe, expect, it } from "vitest";

import recorded from "./fixtures/frente-completa.json";
import { canStop, initialRunState, reduce, reduceAll } from "./reducer";
import type { Envelope } from "./types";

const events = recorded as unknown as Envelope[];
const STEP_NODES = ["dev_acompanhar", "revisor_acompanhar"];

function until(predicate: (e: Envelope) => boolean, nth = 1): Envelope[] {
  let seen = 0;
  const index = events.findIndex((e) => predicate(e) && ++seen === nth);
  expect(index).toBeGreaterThanOrEqual(0);
  return events.slice(0, index + 1);
}

const isRequest = (e: Envelope) => e.method === "input.requested";
const taskStart = (name: string) => (e: Envelope) => e.method === "tasks" && e.params.data.event === "start" && e.params.data.name === name;

describe("redutor de eventos", () => {
  it("chega ao estado final da frente", () => {
    const state = reduceAll(events);
    expect(state.lastSeq).toBe(events.length);
    expect(state.status).toBe("completed");
    expect(state.pending).toEqual({});
    expect(state.activeNode).toBeNull();
    expect(state.error).toBeNull();
    const visited = new Set(events.filter((e) => e.method === "tasks").map((e) => e.params.data.name as string));
    expect(visited.has("entregar")).toBe(true);
    for (const name of visited) expect(state.nodes[name]).toBe("done");
    expect(state.nodes.humano_revisao).toBeUndefined(); // nunca percorrido: fica "não iniciado" no desenho
  });

  it("mostra o nó aguardando decisão e a pendência quando a frente pausa", () => {
    const state = reduceAll(until(isRequest));
    expect(state.status).toBe("running"); // o lifecycle "interrupted" vem logo depois do pedido
    expect(Object.values(state.pending).map((p) => p.tipo)).toEqual(["pergunta"]);
    const paused = reduceAll(events.slice(0, until(isRequest).length + 1));
    expect(paused.status).toBe("interrupted");
    expect(paused.nodes.humano_pergunta).toBe("waiting");
    expect(paused.nodes.dev_acompanhar).toBe("done");
    expect(paused.nodes.provisionar).toBe("done");
    expect(canStop(paused, STEP_NODES)).toBe(false);
    const approval = reduceAll(events.filter((e) => e.seq <= 41)); // a pausa seguinte: aprovação das specs
    expect(approval.status).toBe("interrupted");
    expect(approval.nodes.humano_specs).toBe("waiting");
    expect(approval.nodes.humano_pergunta).toBe("done");
    expect(Object.values(approval.pending).map((p) => p.tipo)).toEqual(["aprovacao_specs"]);
  });

  it("tira a pendência quando a resposta é aceita e a repõe quando a frente recusa", () => {
    const answered = reduceAll(until((e) => e.method === "input.answered", 2)); // a resposta "talvez" à aprovação
    expect(answered.pending).toEqual({});
    const again = reduceAll(until(isRequest, 3));
    const [payload] = Object.values(again.pending);
    expect(payload.tipo).toBe("aprovacao_specs");
    expect(payload.resposta_recusada).toContain("decisao");
  });

  it("marca o acompanhamento em andamento durante o apply e libera a interrupção só ali", () => {
    const inApply = until(taskStart("dev_acompanhar"), 3); // 1: propose, 2: depois da pergunta, 3: apply
    const state = reduceAll(inApply);
    expect(state.status).toBe("running");
    expect(state.activeNode).toBe("dev_acompanhar");
    expect(state.nodes.dev_acompanhar).toBe("running");
    expect(state.nodes.humano_specs).toBe("done");
    expect(state.runId).toMatch(/^run-/);
    expect(canStop(state, STEP_NODES)).toBe(true);

    const beforeStep = reduceAll(until(taskStart("dev_enviar"), 2));
    expect(beforeStep.status).toBe("running");
    expect(canStop(beforeStep, STEP_NODES)).toBe(false); // em andamento, mas fora de uma etapa do agente

    const asked = reduceAll(until((e) => e.method === "custom" && e.params.data.tipo === "parada_pedida"));
    expect(asked.stopRequested).toBe(true);
    expect(canStop(asked, STEP_NODES)).toBe(false);
    expect(asked.progress.at(-1)).toMatchObject({ tipo: "parada", texto: "interrupção pedida por ana" });

    const failure = reduceAll(until(isRequest, 4));
    expect(Object.values(failure.pending)[0].contexto.causa).toBe("interrompida pelo operador");
    expect(failure.nodes.dev_acompanhar).toBe("done");
  });

  it("guarda o progresso com etapa, ferramenta e a última contagem de tokens", () => {
    const state = reduceAll(events);
    const texts = state.progress.filter((p) => p.tipo === "texto");
    const tools = state.progress.filter((p) => p.tipo === "ferramenta");
    expect(texts[0]).toMatchObject({ etapa: "propose", texto: "Vou trabalhar na etapa propose." });
    expect(tools.every((t) => t.texto === "bash")).toBe(true);
    expect(new Set(state.progress.map((p) => p.etapa))).toEqual(new Set(["propose", "apply", "revisao", ""]));
    expect(state.tokens.apply).toMatchObject({ input: 1200, output: 340, cache_read: 800 });
    const customs = events.filter((e) => e.method === "custom" && e.params.data.tipo !== "tokens");
    expect(state.progress).toHaveLength(customs.length);
    expect(state.progress.map((p) => p.seq)).toEqual(customs.map((e) => e.seq));
  });

  it("não duplica nada com eventos repetidos nem com reconexão atrasada", () => {
    const once = reduceAll(events);
    expect(reduceAll(events, once)).toBe(once); // a mesma sequência de novo: nenhum evento muda o estado
    const doubled = events.flatMap((e) => [e, e]).reduce(reduce, initialRunState);
    expect(doubled).toEqual(once);
    // Conexão cai no evento 40 e a reabertura relê desde o 30.
    const reconnected = reduceAll(events.slice(29), reduceAll(events.slice(0, 40)));
    expect(reconnected).toEqual(once);
    expect(reconnected.progress).toHaveLength(once.progress.length);
  });

  it("marca o nó com falha e a execução como falha", () => {
    const base = reduceAll(until(taskStart("produto_prerevisao")));
    const seq = base.lastSeq;
    const failed = [
      { type: "event", event_id: `${seq + 1}`, seq: seq + 1, method: "tasks",
        params: { namespace: [], timestamp: 1, data: { event: "result", id: "x", name: "produto_prerevisao", error: "RuntimeError: caiu", interrupts: [] } } },
      { type: "event", event_id: `${seq + 2}`, seq: seq + 2, method: "lifecycle",
        params: { namespace: [], timestamp: 2, data: { event: "failed", run_id: "run-1", error: "RuntimeError: caiu" } } },
    ] as Envelope[];
    const state = reduceAll(failed, base);
    expect(state.nodes.produto_prerevisao).toBe("failed");
    expect(state.status).toBe("failed");
    expect(state.error).toBe("RuntimeError: caiu");
    expect(canStop(state, STEP_NODES)).toBe(false);
  });
});
