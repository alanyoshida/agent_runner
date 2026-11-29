// A tela da execução inteira, com o fluxo de eventos e a API simulados: é nela que moram a reabertura do
// fluxo, o rascunho da decisão, a ligação do botão de interromper e o relatório.
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api, streamEvents } from "../api";
import { App } from "../App";
import recorded from "../fixtures/frente-completa.json";
import type { AgentInfo, Envelope, InterruptPayload, Thread } from "../types";
import { RunView } from "./RunView";

vi.mock("../api", async (original) => ({ ...(await original<typeof import("../api")>()), streamEvents: vi.fn() }));

const events = recorded as unknown as Envelope[];
const upTo = (first: number, last: number) => events.filter((e) => e.seq >= first && e.seq <= last);
const payloadOf = (seq: number) => (events.find((e) => e.seq === seq)!.params.data as { payload: InterruptPayload }).payload;

/** Uma abertura do fluxo de eventos: o teste entrega eventos por ela e decide quando a conexão cai. */
interface Opening {
  since: number;
  push: (list: Envelope[]) => Promise<void>;
  drop: () => Promise<void>;
}
let openings: Opening[];
let current: Thread;

function thread(over: Partial<Thread> = {}): Thread {
  return {
    thread_id: "t-1", agent_id: "frente", status: "busy", created_at: new Date().toISOString(),
    updated_at: new Date().toISOString(), ended_at: null, metadata: {}, final_state: null, error: null, interrupts: [],
    summary: { titulo: "Marcar tarefa como concluída", etapa: "apply", repositorio: "toy", run_id: "f-1" },
    ...over,
  };
}

function interrupted(id: string, seq: number): Thread {
  const payload = payloadOf(seq);
  return thread({ status: "interrupted", interrupts: [{ interrupt_id: id, thread_id: "t-1", kind: payload.tipo, payload,
                                                         created_at: new Date().toISOString() }] as Thread["interrupts"] });
}

beforeEach(() => {
  openings = [];
  current = thread();
  vi.mocked(streamEvents).mockImplementation((_id, since, onEvent, signal) =>
    new Promise<void>((resolve) => {
      signal.addEventListener("abort", () => resolve());
      openings.push({
        since,
        push: (list) => act(async () => list.forEach(onEvent)),
        drop: () => act(async () => resolve()),
      });
    }));
  vi.spyOn(api, "thread").mockImplementation(async () => current);
  vi.spyOn(api, "graph").mockRejectedValue(new Error("o desenho não entra neste teste"));
  vi.spyOn(api, "agent").mockResolvedValue({ metadata: { step_nodes: ["dev_acompanhar", "revisor_acompanhar"] } } as unknown as AgentInfo);
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  window.location.hash = "";
});

describe("tela da execução", () => {
  it("abre o fluxo do início e reconstrói o progresso de uma etapa em andamento", async () => {
    render(<RunView threadId="t-1" />);
    await screen.findByRole("heading", { name: "Marcar tarefa como concluída" });
    expect(openings).toHaveLength(1);
    expect(openings[0].since).toBe(0);
    await openings[0].push(upTo(1, 61)); // o apply está em andamento desde o evento 58
    const texts = upTo(1, 61).filter((e) => e.method === "custom" && (e.params.data as { tipo: string }).tipo === "texto");
    expect(document.querySelectorAll(".feed li.feed-texto")).toHaveLength(texts.length);
    expect(screen.getByText("ao vivo")).toBeInTheDocument();
  });

  it("quando a conexão cai, reabre do último evento recebido e não repete o progresso", async () => {
    vi.useFakeTimers();
    render(<RunView threadId="t-1" />);
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    await openings[0].push(upTo(1, 40));
    const before = document.querySelectorAll(".feed li").length;
    expect(before).toBeGreaterThan(0);

    await openings[0].drop();
    expect(screen.getByText("reconectando…")).toBeInTheDocument();
    await act(async () => { await vi.advanceTimersByTimeAsync(1500); });
    expect(openings).toHaveLength(2);
    expect(openings[1].since).toBe(40);

    await openings[1].push(upTo(36, 40)); // um servidor que repetisse o fim não duplicaria nada na tela
    expect(document.querySelectorAll(".feed li")).toHaveLength(before);
    await openings[1].push(upTo(41, 41));
    expect(screen.getByText("ao vivo")).toBeInTheDocument();
  });

  it("resposta recusada: o que foi preenchido continua no formulário depois da volta pelo servidor", async () => {
    const user = userEvent.setup();
    const respond = vi.spyOn(api, "respond").mockResolvedValue({ run_id: "run-3" });
    current = interrupted("intr-2", 40);
    render(<RunView threadId="t-1" />);
    await screen.findByRole("heading", { name: "Marcar tarefa como concluída" });
    await openings[0].push(upTo(1, 41));
    await user.click(await screen.findByRole("radio", { name: "Ajustar" }));
    await user.type(screen.getByLabelText(/O que mudar nas specs/), "troque o nome do comando");
    await user.click(screen.getByRole("button", { name: "Enviar: Ajustar" }));
    expect(respond).toHaveBeenCalledWith("t-1", "intr-2", { decisao: "ajustar", orientacao: "troque o nome do comando" });

    // O servidor aceita, a thread fica ocupada e o painel a relê antes de a interrupção nova chegar.
    current = thread();
    await openings[0].push(upTo(42, 44));
    await waitFor(() => expect(screen.queryByRole("button", { name: /Enviar/ })).not.toBeInTheDocument());
    await waitFor(() => expect(vi.mocked(api.thread).mock.results.length).toBeGreaterThan(2));
    await act(async () => { await Promise.resolve(); });

    current = interrupted("intr-3", 47);
    await openings[0].push(upTo(45, 48));
    expect(await screen.findByText(/A resposta anterior foi recusada/)).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Ajustar" })).toBeChecked();
    expect(screen.getByLabelText(/O que mudar nas specs/)).toHaveValue("troque o nome do comando");
  });

  it("uma decisão nova começa com o formulário limpo", async () => {
    const user = userEvent.setup();
    vi.spyOn(api, "respond").mockResolvedValue({ run_id: "run-3" });
    current = interrupted("intr-2", 40);
    render(<RunView threadId="t-1" />);
    await screen.findByRole("heading", { name: "Marcar tarefa como concluída" });
    await openings[0].push(upTo(1, 41));
    await user.click(await screen.findByRole("radio", { name: "Ajustar" }));
    await user.type(screen.getByLabelText(/O que mudar nas specs/), "troque o nome do comando");

    current = thread();
    await openings[0].push(upTo(42, 44)); // outra pessoa respondeu
    current = interrupted("intr-4", 66);
    await openings[0].push(upTo(49, 67));
    expect(await screen.findByRole("heading", { name: /Decisão pendente: Falha de etapa/ })).toBeInTheDocument();
    screen.getAllByRole("radio").forEach((radio) => expect(radio).not.toBeChecked());
  });

  it("interromper a etapa cancela a execução em andamento que veio dos eventos", async () => {
    const user = userEvent.setup();
    const cancel = vi.spyOn(api, "cancel").mockResolvedValue({ run_id: "run-4" });
    render(<RunView threadId="t-1" />);
    await screen.findByRole("heading", { name: "Marcar tarefa como concluída" });
    expect(screen.getByRole("button", { name: "Interromper etapa" })).toBeDisabled();
    await openings[0].push(upTo(1, 61));
    await waitFor(() => expect(screen.getByRole("button", { name: "Interromper etapa" })).toBeEnabled());
    await user.click(screen.getByRole("button", { name: "Interromper etapa" }));
    expect(cancel).not.toHaveBeenCalled(); // só depois da confirmação
    await user.click(screen.getByRole("button", { name: "Confirmar interrupção" }));
    expect(cancel).toHaveBeenCalledExactlyOnceWith("run-4");
  });

  it("com a frente pronta para integrar, mostra o estado final e o relatório, sem formulário", async () => {
    const report = vi.spyOn(api, "report").mockResolvedValue("# Relatório da frente\n\nBranch entregue: factory/marcar-tarefa\n- aprovacao_specs: aprovar — por **ana**");
    current = thread({ status: "idle", final_state: "pronta para integrar", ended_at: new Date().toISOString(),
                       summary: { titulo: "Marcar tarefa como concluída", repositorio: "toy", estado_final: "pronta para integrar" } });
    render(<RunView threadId="t-1" />);
    await screen.findByRole("heading", { name: "Marcar tarefa como concluída" });
    await openings[0].push(upTo(1, 99));
    expect(screen.getByText("pronta para integrar")).toBeInTheDocument();
    expect(await screen.findByText(/Branch entregue: factory\/marcar-tarefa/)).toBeInTheDocument();
    expect(screen.getByText(/por \*\*ana\*\*/)).toBeInTheDocument();
    expect(report).toHaveBeenCalledWith("t-1");
    expect(screen.queryByRole("button", { name: /Enviar/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Interromper etapa" })).not.toBeInTheDocument();
  });
});

describe("aplicação", () => {
  it("iniciar uma frente leva à tela da execução dela", async () => {
    const user = userEvent.setup();
    vi.spyOn(api, "me").mockResolvedValue({ sub: "u-1", username: "ana", roles: ["factory-operator"] });
    vi.spyOn(api, "repos").mockResolvedValue(["toy"]);
    vi.spyOn(api, "createThread").mockResolvedValue(thread({ thread_id: "t-9", status: "idle" }));
    const start = vi.spyOn(api, "start").mockResolvedValue({ run_id: "r-1" });
    current = thread({ thread_id: "t-9" });
    window.location.hash = "#/nova";
    render(<App />);
    await screen.findByRole("option", { name: "toy" });
    await user.click(screen.getByRole("button", { name: "Iniciar frente" }));
    await waitFor(() => expect(window.location.hash).toBe("#/t/t-9"));
    expect(start).toHaveBeenCalledWith("t-9", expect.objectContaining({ repositorio: "toy" }));
    expect(await screen.findByText("em andamento")).toBeInTheDocument(); // a tela da execução, com a frente ocupada
    expect(vi.mocked(streamEvents).mock.calls[0][0]).toBe("t-9");
  });
});
