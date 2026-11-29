// As respostas montadas a partir de `acoes` são as que os nós da frente aceitam (as mesmas dos testes em
// factory/tests/test_graph.py). As interrupções vêm gravadas de frentes reais.

import { describe, expect, it } from "vitest";

import recorded from "./fixtures/interrupcoes.json";
import { buildResponse, type FormValues, missingFields } from "./form";
import type { Action, InterruptPayload } from "./types";

const payloads = recorded as unknown as Record<string, InterruptPayload>;
const action = (kind: string, id: string): Action => payloads[kind].acoes.find((a) => a.id === id)!;
const text = (texto: string) => ({ texto, opcoes: [] });
const picked = (...opcoes: string[]) => ({ texto: "", opcoes });

describe("resposta montada a partir das ações", () => {
  it("aprovação das specs: aprovar, ajustar com orientação obrigatória e rejeitar", () => {
    expect(payloads.aprovacao_specs.acoes.map((a) => a.id)).toEqual(["aprovar", "ajustar", "rejeitar"]);
    expect(buildResponse(action("aprovacao_specs", "aprovar"), {})).toEqual({ decisao: "aprovar" });
    expect(buildResponse(action("aprovacao_specs", "rejeitar"), {})).toEqual({ decisao: "rejeitar" });
    const adjust = action("aprovacao_specs", "ajustar");
    expect(missingFields(adjust, {}).map((f) => f.nome)).toEqual(["orientacao"]);
    expect(missingFields(adjust, { orientacao: text("   ") }).map((f) => f.nome)).toEqual(["orientacao"]);
    const values: FormValues = { orientacao: text(" inclua o cenário de id inexistente ") };
    expect(missingFields(adjust, values)).toEqual([]);
    expect(buildResponse(adjust, values)).toEqual({ decisao: "ajustar", orientacao: "inclua o cenário de id inexistente" });
  });

  it("pergunta escalada: uma lista por pergunta, na ordem", () => {
    const respond = action("pergunta", "responder");
    expect(respond.campos.map((f) => [f.nome, f.tipo, f.texto_livre])).toEqual([
      ["pergunta_2", "escolha", false],
      ["pergunta_3", "texto", true],
    ]);
    expect(missingFields(respond, {}).map((f) => f.nome)).toEqual(["pergunta_2", "pergunta_3"]);
    const values: FormValues = { pergunta_2: picked("Não"), pergunta_3: text("T-") };
    expect(missingFields(respond, values)).toEqual([]);
    expect(buildResponse(respond, values)).toEqual({ respostas: [["Não"], ["T-"]] });
  });

  it("pergunta fechada ignora texto livre e opção que o agente não ofereceu", () => {
    const respond = action("pergunta", "responder");
    const values: FormValues = { pergunta_2: { texto: "talvez", opcoes: ["Sim", "Quem sabe"] }, pergunta_3: text("T-") };
    expect(buildResponse(respond, values)).toEqual({ respostas: [["Sim"], ["T-"]] });
  });

  it("escolha com texto livre e seleção múltipla", () => {
    const open: Action = { id: "responder", rotulo: "Responder", resposta: {}, campos_em: "respostas", campos: [
      { nome: "p1", rotulo: "Níveis?", tipo: "escolha", obrigatorio: true, opcoes: ["Três", "Cinco"], texto_livre: true },
      { nome: "p2", rotulo: "Canais?", tipo: "multipla", obrigatorio: true, opcoes: ["E-mail", "SMS"], texto_livre: true },
    ] };
    expect(buildResponse(open, { p1: text("Sete"), p2: { texto: "Push", opcoes: ["E-mail", "SMS"] } })).toEqual({
      respostas: [["Sete"], ["E-mail", "SMS", "Push"]],
    });
  });

  it("falha de etapa: tentar de novo com orientação opcional, ou abandonar", () => {
    expect(payloads.falha_etapa.contexto.causa).toBe("interrompida pelo operador");
    const retry = action("falha_etapa", "tentar_de_novo");
    expect(missingFields(retry, {})).toEqual([]);
    expect(buildResponse(retry, {})).toEqual({ decisao: "tentar_de_novo" });
    expect(buildResponse(retry, { orientacao: text("continue de onde parou") })).toEqual({
      decisao: "tentar_de_novo",
      orientacao: "continue de onde parou",
    });
    expect(buildResponse(action("falha_etapa", "abandonar"), {})).toEqual({ decisao: "abandonar" });
  });

  it("revisão esgotada: aceitar, mais uma volta com orientação obrigatória, ou abandonar", () => {
    expect(payloads.revisao_esgotada.acoes.map((a) => a.id)).toEqual(["aceitar", "mais_uma_volta", "abandonar"]);
    expect(buildResponse(action("revisao_esgotada", "aceitar"), {})).toEqual({ decisao: "aceitar" });
    const more = action("revisao_esgotada", "mais_uma_volta");
    expect(missingFields(more, {}).map((f) => f.nome)).toEqual(["orientacao"]);
    expect(buildResponse(more, { orientacao: text("só o bloqueante") })).toEqual({ decisao: "mais_uma_volta", orientacao: "só o bloqueante" });
  });
});
