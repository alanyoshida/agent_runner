import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ReactFlowProvider } from "@xyflow/react";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api, ApiError, parseSse } from "../api";
import recorded from "../fixtures/interrupcoes.json";
import graphEvents from "../fixtures/frente-completa.json";
import { reduceAll } from "../reducer";
import type { Envelope, GraphStructure, InterruptPayload, PendingInterrupt, Thread } from "../types";
import { type DecisionDraft, DecisionForm, emptyDraft } from "./DecisionForm";
import { layout, StageNode, STATE_LABEL, toFlow } from "./GraphView";
import { Inbox } from "./Inbox";
import { Progress } from "./Progress";
import { LIST_REFRESH_MS, RunList } from "./RunList";
import { StartForm } from "./StartForm";
import { StopButton } from "./StopButton";

const payloads = recorded as unknown as Record<string, InterruptPayload>;

function thread(over: Partial<Thread> = {}): Thread {
  return {
    thread_id: "t-1", agent_id: "frente", status: "busy", created_at: new Date().toISOString(),
    updated_at: new Date().toISOString(), ended_at: null, metadata: {}, final_state: null, error: null, interrupts: [],
    summary: { titulo: "Marcar tarefa como concluída", etapa: "propose", repositorio: "toy", gasto_total_usd: 0.013 },
    ...over,
  };
}

function pending(over: Partial<PendingInterrupt> = {}): PendingInterrupt {
  return { interrupt_id: "i-1", thread_id: "t-1", kind: "aprovacao_specs", payload: null,
           created_at: new Date(Date.now() - 5 * 60_000).toISOString(), summary: { titulo: "Marcar tarefa como concluída" }, ...over };
}

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

async function tick(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

describe("lista de execuções", () => {
  beforeEach(() => vi.useFakeTimers());

  it("mostra título, situação, etapa e gasto, e muda a situação sem recarregar", async () => {
    const threads = vi.spyOn(api, "threads").mockResolvedValue([thread()]);
    render(<RunList />);
    await tick(0);
    const row = screen.getByRole("row", { name: /Marcar tarefa como concluída/ });
    expect(within(row).getByText("em andamento")).toBeInTheDocument();
    expect(within(row).getByText("propose")).toBeInTheDocument();
    expect(within(row).getByText("US$ 0.0130")).toBeInTheDocument();
    expect(within(row).getByRole("link")).toHaveAttribute("href", "#/t/t-1");

    threads.mockResolvedValue([thread({ status: "interrupted" })]);
    await tick(LIST_REFRESH_MS);
    expect(screen.getByText("aguardando decisão")).toBeInTheDocument();
    expect(screen.queryByText("em andamento")).not.toBeInTheDocument();

    threads.mockResolvedValue([thread({ status: "idle", final_state: "abandonada", ended_at: new Date().toISOString() })]);
    await tick(LIST_REFRESH_MS);
    expect(screen.getByText("abandonada")).toBeInTheDocument();
    expect(threads).toHaveBeenCalledTimes(3);
  });

  it("mostra o erro da execução e esconde threads ainda não iniciadas", async () => {
    vi.spyOn(api, "threads").mockResolvedValue([
      thread({ status: "error", error: "RuntimeError: o gateway caiu" }),
      thread({ thread_id: "t-2", agent_id: null, status: "idle", summary: {} }),
    ]);
    render(<RunList />);
    await tick(0);
    expect(screen.getByText("erro na execução")).toBeInTheDocument();
    expect(screen.getByText("RuntimeError: o gateway caiu")).toBeInTheDocument();
    expect(screen.getAllByRole("row")).toHaveLength(2); // cabeçalho + uma frente
  });
});

describe("caixa de pendências", () => {
  beforeEach(() => vi.useFakeTimers());

  it("mostra uma entrada por frente em pausa, com o tipo e a espera, e leva à execução", async () => {
    vi.spyOn(api, "pending").mockResolvedValue([
      pending(),
      pending({ interrupt_id: "i-2", thread_id: "t-2", kind: "falha_etapa", summary: { titulo: "Exportar CSV" } }),
    ]);
    render(<Inbox />);
    await tick(0);
    const items = screen.getAllByRole("listitem");
    expect(items).toHaveLength(2);
    expect(within(items[0]).getByText("Aprovação das specs")).toBeInTheDocument();
    expect(within(items[0]).getByText("espera há 5 min")).toBeInTheDocument();
    expect(within(items[1]).getByText("Falha de etapa")).toBeInTheDocument();
    expect(within(items[1]).getByText("Exportar CSV")).toBeInTheDocument();
    expect(within(items[1]).getByRole("link")).toHaveAttribute("href", "#/t/t-2");
  });

  it("tira da caixa a pendência respondida por outra pessoa, sem recarregar", async () => {
    const load = vi.spyOn(api, "pending").mockResolvedValue([pending(), pending({ interrupt_id: "i-2", thread_id: "t-2" })]);
    render(<Inbox />);
    await tick(0);
    expect(screen.getAllByRole("listitem")).toHaveLength(2);
    load.mockResolvedValue([pending({ interrupt_id: "i-2", thread_id: "t-2" })]);
    await tick(LIST_REFRESH_MS);
    expect(screen.getAllByRole("listitem")).toHaveLength(1);
    load.mockResolvedValue([]);
    await tick(LIST_REFRESH_MS);
    expect(screen.getByText("Nada esperando por você.")).toBeInTheDocument();
  });
});

describe("início de uma frente", () => {
  it("inicia com o repositório escolhido entre os cadastrados e abre a execução", async () => {
    vi.spyOn(api, "repos").mockResolvedValue(["segundo", "toy"]);
    const create = vi.spyOn(api, "createThread").mockResolvedValue(thread({ thread_id: "t-9", status: "idle" }));
    const start = vi.spyOn(api, "start").mockResolvedValue({ run_id: "r-1" });
    const onStarted = vi.fn();
    const user = userEvent.setup();
    render(<StartForm onStarted={onStarted} />);
    await screen.findByRole("option", { name: "toy" }); // a lista de repositórios chega depois da primeira pintura
    await user.selectOptions(screen.getByLabelText("Repositório"), "toy");
    await user.clear(screen.getByLabelText("Item do roadmap"));
    await user.type(screen.getByLabelText("Item do roadmap"), "---\ntitle: Exportar CSV\n---\n\nExportar a lista.");
    await user.click(screen.getByRole("button", { name: "Iniciar frente" }));
    expect(create).toHaveBeenCalledOnce();
    expect(start).toHaveBeenCalledWith("t-9", {
      item: "---\ntitle: Exportar CSV\n---\n\nExportar a lista.", resumo_decisoes: "", repositorio: "toy" });
    expect(onStarted).toHaveBeenCalledWith("t-9");
  });

  it("mostra a contagem e o limite quando o servidor recusa por limite de frentes", async () => {
    vi.spyOn(api, "repos").mockResolvedValue(["toy"]);
    vi.spyOn(api, "createThread").mockResolvedValue(thread({ thread_id: "t-9", status: "idle" }));
    vi.spyOn(api, "start").mockRejectedValue(new ApiError("2 de 2 frentes ativas", 409, "invalid_argument", { active: 2, limit: 2 }));
    const onStarted = vi.fn();
    const user = userEvent.setup();
    render(<StartForm onStarted={onStarted} />);
    await screen.findByRole("option", { name: "toy" });
    await user.click(screen.getByRole("button", { name: "Iniciar frente" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("2 de 2 frentes ativas");
    expect(onStarted).not.toHaveBeenCalled();
    expect((screen.getByLabelText("Item do roadmap") as HTMLTextAreaElement).value).toContain("title:"); // o preenchido fica
  });

  it("avisa quando não há repositório cadastrado", async () => {
    vi.spyOn(api, "repos").mockResolvedValue([]);
    render(<StartForm onStarted={vi.fn()} />);
    expect(await screen.findByText(/Nenhum repositório cadastrado/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Iniciar frente" })).toBeDisabled();
  });
});

describe("desenho do grafo", () => {
  it("marca cada nó com um dos cinco estados", () => {
    for (const state of ["idle", "running", "done", "failed", "waiting"] as const) {
      const { container, unmount } = render(
        <ReactFlowProvider>
          <StageNode data={{ label: "dev acompanhar", state, kind: "step" }} />
        </ReactFlowProvider>,
      );
      const node = container.querySelector(".stage")!;
      expect(node).toHaveAttribute("data-state", state);
      expect(node).toHaveClass(`stage-${state}`);
      expect(node).toHaveTextContent(`dev acompanhar: ${STATE_LABEL[state]}`);
      unmount();
    }
    expect(new Set(Object.values(STATE_LABEL)).size).toBe(5);
  });

  it("monta o desenho com o estado vindo dos eventos gravados", () => {
    const events = graphEvents as unknown as Envelope[];
    const names = [...new Set(events.filter((e) => e.method === "tasks").map((e) => e.params.data.name as string))];
    const structure: GraphStructure = {
      agent_id: "frente",
      nodes: [{ id: "__start__", kind: "start" }, ...names.map((id) => ({ id, kind: "node" as const })), { id: "humano_revisao", kind: "human" }],
      edges: names.slice(1).map((target, i) => ({ source: names[i], target, conditional: i % 2 === 0 })),
    };
    const applyStart = events.findIndex((e, i) => e.method === "tasks" && e.params.data.name === "dev_acompanhar"
      && e.params.data.event === "start" && events.slice(0, i).some((p) => p.params.data.name === "humano_specs"));
    const state = reduceAll(events.slice(0, applyStart + 1));
    const flow = toFlow(structure, state.nodes, layout(structure));
    const byId = Object.fromEntries(flow.nodes.map((n) => [n.id, n.data.state]));
    expect(byId.dev_acompanhar).toBe("running"); // o apply em andamento
    expect(byId.humano_specs).toBe("done"); // já percorrido
    expect(byId.provisionar).toBe("done");
    expect(byId.humano_revisao).toBe("idle");
    expect(byId.entregar).toBe("idle");
    expect(flow.edges.find((e) => e.source === "dev_acompanhar")?.animated).toBe(true);
    const positions = flow.nodes.map((n) => `${n.position.x},${n.position.y}`);
    expect(new Set(positions).size).toBe(flow.nodes.length); // nenhum nó sobre outro
  });

  it("apaga as arestas que chegam a um nó para onde quase todos apontam", () => {
    const names = ["a", "b", "c", "d", "e", "f", "g"];
    const structure: GraphStructure = {
      agent_id: "x",
      nodes: [...names.map((id) => ({ id, kind: "node" as const })), { id: "encerrar", kind: "node" }],
      edges: [
        ...names.slice(1).map((target, i) => ({ source: names[i], target, conditional: false })),
        ...names.map((source) => ({ source, target: "encerrar", conditional: true })),
      ],
    };
    const computed = layout(structure);
    expect(computed.faint.size).toBe(6); // todas menos a do último nó, que posiciona "encerrar" no fim
    expect(computed.faint.has("g->encerrar")).toBe(false);
    const ys = Object.fromEntries(Object.entries(computed.positions).map(([id, p]) => [id, p.y]));
    expect(names.map((n) => ys[n])).toEqual([...names.map((n) => ys[n])].sort((a, b) => a - b)); // caminho principal em ordem
    expect(ys.encerrar).toBeGreaterThan(ys.g);
    const flow = toFlow(structure, { a: "running" }, computed);
    expect(flow.edges.find((e) => e.id === "a->encerrar")).toMatchObject({ className: "edge-conditional edge-faint", animated: false });
    expect(flow.edges.find((e) => e.id === "a->b")).toMatchObject({ animated: true });
  });
});

describe("interromper etapa", () => {
  it("fica indisponível fora de uma etapa do agente", () => {
    const onStop = vi.fn();
    render(<StopButton available={false} onStop={onStop} />);
    expect(screen.getByRole("button", { name: "Interromper etapa" })).toBeDisabled();
  });

  it("pede confirmação antes de interromper", async () => {
    const onStop = vi.fn().mockResolvedValue(undefined);
    const user = userEvent.setup();
    render(<StopButton available onStop={onStop} />);
    await user.click(screen.getByRole("button", { name: "Interromper etapa" }));
    expect(onStop).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Voltar" }));
    expect(onStop).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Interromper etapa" }));
    await user.click(screen.getByRole("button", { name: "Confirmar interrupção" }));
    expect(onStop).toHaveBeenCalledOnce();
  });

  it("mostra o motivo quando o servidor recusa", async () => {
    const onStop = vi.fn().mockRejectedValue(new ApiError("não há etapa em andamento para interromper", 409, "invalid_argument"));
    const user = userEvent.setup();
    render(<StopButton available onStop={onStop} />);
    await user.click(screen.getByRole("button", { name: "Interromper etapa" }));
    await user.click(screen.getByRole("button", { name: "Confirmar interrupção" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("não há etapa em andamento");
  });
});

function Harness({ payload, onSubmit, error = null }: { payload: InterruptPayload; onSubmit: (r: Record<string, unknown>) => void; error?: string | null }) {
  const [draft, setDraft] = useState<DecisionDraft>(emptyDraft);
  return <DecisionForm payload={payload} draft={draft} onDraft={setDraft} onSubmit={onSubmit} sending={false} error={error} />;
}

describe("formulário da decisão", () => {
  it("aprovação das specs: mostra a proposal, as specs e a pré-revisão, e exige a orientação do ajuste", async () => {
    const onSubmit = vi.fn();
    const user = userEvent.setup();
    render(<Harness payload={payloads.aprovacao_specs} onSubmit={onSubmit} />);
    expect(screen.getByRole("heading", { name: "Decisão pendente: Aprovação das specs" })).toBeInTheDocument();
    expect(screen.getByText("Proposal")).toBeInTheDocument();
    expect(screen.getAllByText(/specs\/todo-cli\/spec.md/).length).toBeGreaterThan(0);
    expect(screen.getByText(/### Requirement:/)).toBeInTheDocument(); // o texto da spec está na tela
    expect(screen.getByText("Pré-revisão do Agente de Produto")).toBeInTheDocument();
    expect(screen.getByText("alinhada")).toBeInTheDocument();
    expect(screen.getAllByRole("radio").map((r) => r.closest("label")!.textContent)).toEqual(["Aprovar", "Ajustar", "Rejeitar"]);

    await user.click(screen.getByRole("button", { name: "Enviar" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Escolha uma das opções.");
    await user.click(screen.getByRole("radio", { name: "Ajustar" }));
    await user.click(screen.getByRole("button", { name: "Enviar: Ajustar" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Falta preencher: O que mudar nas specs");
    expect(onSubmit).not.toHaveBeenCalled();
    await user.type(screen.getByLabelText(/O que mudar nas specs/), "inclua o cenário de id inexistente");
    await user.click(screen.getByRole("button", { name: "Enviar: Ajustar" }));
    expect(onSubmit).toHaveBeenCalledWith({ decisao: "ajustar", orientacao: "inclua o cenário de id inexistente" });

    await user.click(screen.getByRole("radio", { name: "Aprovar" }));
    await user.click(screen.getByRole("button", { name: "Enviar: Aprovar" }));
    expect(onSubmit).toHaveBeenLastCalledWith({ decisao: "aprovar" });
  });

  it("pergunta escalada: mostra o que o Produto respondeu, com a fonte, e um campo por pergunta escalada", async () => {
    const onSubmit = vi.fn();
    const user = userEvent.setup();
    render(<Harness payload={payloads.pergunta} onSubmit={onSubmit} />);
    expect(screen.getByText("respondida pelo Agente de Produto")).toBeInTheDocument();
    expect(screen.getByText("o item fala em três níveis")).toBeInTheDocument();
    expect(screen.getAllByText("aguardando você")).toHaveLength(2);
    const closed = screen.getByRole("group", { name: /Pode editar uma tarefa concluída\?/ });
    expect(within(closed).getAllByRole("radio")).toHaveLength(2);
    expect(within(closed).queryByLabelText("Outra resposta")).not.toBeInTheDocument(); // pergunta fechada
    await user.click(screen.getByRole("button", { name: "Enviar: Responder" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Falta preencher");
    await user.click(within(closed).getByRole("radio", { name: "Não" }));
    await user.type(screen.getByLabelText(/Qual o prefixo do identificador\?/), "T-");
    await user.click(screen.getByRole("button", { name: "Enviar: Responder" }));
    expect(onSubmit).toHaveBeenCalledWith({ respostas: [["Não"], ["T-"]] });
  });

  it("falha de etapa: mostra a causa e aceita tentar de novo sem orientação", async () => {
    const onSubmit = vi.fn();
    const user = userEvent.setup();
    render(<Harness payload={payloads.falha_etapa} onSubmit={onSubmit} />);
    expect(screen.getByText("interrompida pelo operador")).toBeInTheDocument();
    await user.click(screen.getByRole("radio", { name: "Tentar de novo" }));
    await user.click(screen.getByRole("button", { name: "Enviar: Tentar de novo" }));
    expect(onSubmit).toHaveBeenCalledWith({ decisao: "tentar_de_novo" });
    await user.click(screen.getByRole("radio", { name: "Abandonar" }));
    await user.click(screen.getByRole("button", { name: "Enviar: Abandonar" }));
    expect(onSubmit).toHaveBeenLastCalledWith({ decisao: "abandonar" });
  });

  it("revisão esgotada: lista os achados e exige a orientação de mais uma volta", async () => {
    const onSubmit = vi.fn();
    const user = userEvent.setup();
    render(<Harness payload={payloads.revisao_esgotada} onSubmit={onSubmit} />);
    expect(screen.getByText("Achados")).toBeInTheDocument();
    await user.click(screen.getByRole("radio", { name: "Mais uma volta" }));
    await user.click(screen.getByRole("button", { name: "Enviar: Mais uma volta" }));
    expect(onSubmit).not.toHaveBeenCalled();
    await user.type(screen.getByLabelText(/O que priorizar na correção/), "só o bloqueante");
    await user.click(screen.getByRole("button", { name: "Enviar: Mais uma volta" }));
    expect(onSubmit).toHaveBeenCalledWith({ decisao: "mais_uma_volta", orientacao: "só o bloqueante" });
  });

  it("aprovação das specs: mostra cada divergência da pré-revisão", () => {
    const base = payloads.aprovacao_specs;
    const payload = { ...base, contexto: { ...base.contexto, prerevisao: { verdict: "divergente", cause: "", divergences: [
      { tipo: "sem_fonte", trecho: "o comando aceita vários identificadores" },
      { tipo: "contradiz_item", trecho: "a tarefa concluída some da lista" }] } } } as InterruptPayload;
    render(<Harness payload={payload} onSubmit={vi.fn()} />);
    expect(screen.getByText("divergente")).toBeInTheDocument();
    expect(screen.getByText("o comando aceita vários identificadores")).toBeInTheDocument();
    expect(screen.getByText("a tarefa concluída some da lista")).toBeInTheDocument();
    expect(screen.getByText("contradiz_item")).toBeInTheDocument();
    // Os campos de cada divergência e o motivo da indisponibilidade aparecem com rótulo, não com a chave crua.
    expect(screen.getAllByText("Trecho")).toHaveLength(2);
    expect(screen.getAllByText("Tipo")).toHaveLength(2);
    expect(screen.getByText("Motivo da indisponibilidade")).toBeInTheDocument();
    expect(screen.queryByText("cause")).not.toBeInTheDocument();
    expect(screen.queryByText("trecho")).not.toBeInTheDocument();
  });

  it("pergunta escalada: mostra de onde veio a resposta do Produto e aceita outra resposta ao lado das opções", async () => {
    const base = payloads.pergunta;
    const acoes = [{ ...base.acoes[0], campos: [{ nome: "pergunta_2", tipo: "escolha", opcoes: ["Sim", "Não"], obrigatorio: true,
                                                  rotulo: "Pode editar uma tarefa concluída?", texto_livre: true }] }];
    const onSubmit = vi.fn();
    const user = userEvent.setup();
    render(<Harness payload={{ ...base, acoes } as InterruptPayload} onSubmit={onSubmit} />);
    const answered = screen.getByText("o item fala em três níveis").closest("li")!;
    expect(within(answered).getByText("item")).toBeInTheDocument(); // a fonte da resposta do Produto
    const group = screen.getByRole("group", { name: /Pode editar uma tarefa concluída\?/ });
    await user.type(within(group).getByLabelText("Outra resposta"), "só o título");
    await user.click(screen.getByRole("button", { name: "Enviar: Responder" }));
    expect(onSubmit).toHaveBeenCalledWith({ respostas: [["só o título"]] });
  });

  it("resposta recusada: mostra o motivo e mantém o que foi preenchido", async () => {
    const user = userEvent.setup();
    function Flow() {
      const [draft, setDraft] = useState<DecisionDraft>(emptyDraft);
      const [payload, setPayload] = useState(payloads.aprovacao_specs);
      return <DecisionForm payload={payload} draft={draft} onDraft={setDraft} sending={false} error={null}
                           onSubmit={() => setPayload(payloads.aprovacao_specs_recusada)} />;
    }
    render(<Flow />);
    await user.click(screen.getByRole("radio", { name: "Ajustar" }));
    await user.type(screen.getByLabelText(/O que mudar nas specs/), "troque o nome do comando");
    await user.click(screen.getByRole("button", { name: "Enviar: Ajustar" }));
    expect(screen.getByRole("alert")).toHaveTextContent(/A resposta anterior foi recusada: .*decisao/);
    expect(screen.getByRole("radio", { name: "Ajustar" })).toBeChecked();
    expect(screen.getByLabelText(/O que mudar nas specs/)).toHaveValue("troque o nome do comando");
  });

  it("mostra a recusa do servidor ao enviar (pendência já respondida por outra pessoa)", () => {
    render(<Harness payload={payloads.falha_etapa} onSubmit={vi.fn()} error="a interrupção não está mais pendente (respondida por bruno)" />);
    expect(screen.getByRole("alert")).toHaveTextContent("respondida por bruno");
  });
});

describe("progresso e fluxo de eventos", () => {
  it("mostra as mensagens, as ferramentas e os tokens da etapa", () => {
    const state = reduceAll(graphEvents as unknown as Envelope[]);
    render(<Progress state={state} />);
    expect(screen.getAllByText("Vou trabalhar na etapa apply.").length).toBeGreaterThan(0);
    expect(screen.getAllByText("bash").length).toBeGreaterThan(0);
    expect(screen.getByText("interrupção pedida por ana")).toBeInTheDocument();
    expect(screen.getAllByText(/entrada 1\.200 · saída 340 · cache 800/).length).toBeGreaterThan(0);
  });

  it("lê blocos SSE completos e guarda o resto para a próxima leitura", () => {
    const one = { type: "event", event_id: "1", seq: 1, method: "custom", params: { namespace: [], timestamp: 1, data: { tipo: "texto" } } };
    const two = { ...one, event_id: "2", seq: 2 };
    const raw = `: aberto\n\nid: 1\nevent: custom\ndata: ${JSON.stringify(one)}\n\n: ping\n\nid: 2\nevent: custom\ndata: ${JSON.stringify(two)}`;
    const first = parseSse(raw);
    expect(first.events).toEqual([one]);
    const second = parseSse(first.rest + "\n\n");
    expect(second.events).toEqual([two]);
    expect(second.rest).toBe("");
    // O aviso de fluxo encerrado pelo servidor (sessão terminada) não é um evento da frente.
    expect(parseSse('event: closed\ndata: {"reason": "unauthenticated"}\n\n').events).toEqual([]);
  });
});
