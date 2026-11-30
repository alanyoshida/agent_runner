// Telas dos fluxos declarados: início gerado dos parâmetros, lista e desenho de um Run, catálogo de templates e
// edição de agentes (spec operator-panel; tarefas 8.1 a 8.4).
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ReactFlowProvider } from "@xyflow/react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { ApiError, api, catalog } from "../api";
import { branchNotes } from "../format";
import type { AgentInfo, CatalogDocument, GraphStructure, Thread } from "../types";
import { AgentEditor, TemplateImport, TemplatePage } from "./Catalog";
import { layout, StageNode, toFlow } from "./GraphView";
import { RunRow } from "./RunList";
import { StartForm } from "./StartForm";

beforeAll(() => {
  // O desenho (ReactFlow) mede o próprio tamanho; o jsdom não tem ResizeObserver.
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

const RECON: AgentInfo = {
  agent_id: "network-recon", name: "network-recon", description: "Inventaria hosts dentro de um CIDR.",
  metadata: {
    protocol_version: "0.1.6", step_nodes: ["plan", "scan.ramo"], kind: "flow", version: 3,
    parameters: [
      { name: "scope", type: "cidr", required: true, default: null, description: "faixa autorizada" },
      { name: "objective", type: "string", required: false, default: "Inventory live hosts and exposed services.", description: "" },
    ],
  },
};
const FRENTE: AgentInfo = { agent_id: "frente", name: "Frente", description: "", metadata: { protocol_version: "0.1.6", step_nodes: [], kind: "code" } };

function thread(over: Partial<Thread> = {}): Thread {
  return {
    thread_id: "t-7", agent_id: "network-recon", status: "busy", created_at: new Date().toISOString(),
    updated_at: new Date().toISOString(), ended_at: null, metadata: {}, final_state: null, error: null, interrupts: [],
    summary: { titulo: "network-recon", template: "network-recon", versao: 3, etapa: "scan", escopo: "192.168.10.0/24" },
    ...over,
  };
}

// --- início (8.1) ------------------------------------------------------------------------------------
describe("início de um Run de template", () => {
  it("gera o formulário dos parâmetros e mostra quantos endereços o CIDR cobre", async () => {
    vi.spyOn(api, "agents").mockResolvedValue([FRENTE, RECON]);
    const cidr = vi.spyOn(api, "cidr").mockResolvedValue({ cidr: "192.168.10.0/24", addresses: 256, excluded_inside: [], machine: [] });
    vi.spyOn(api, "createThread").mockResolvedValue(thread({ thread_id: "t-9", status: "idle" }));
    const start = vi.spyOn(api, "startFlow").mockResolvedValue({ run_id: "r-1" });
    const onStarted = vi.fn();
    const user = userEvent.setup();
    render(<StartForm initial="network-recon" onStarted={onStarted} />);
    const scope = await screen.findByLabelText(/^scope/);
    expect(scope).toBeRequired();
    expect(screen.getByLabelText(/^objective/)).toHaveValue("Inventory live hosts and exposed services.");
    expect(screen.queryByLabelText("Item do roadmap")).not.toBeInTheDocument();
    await user.type(scope, "192.168.10.0/24");
    expect(await screen.findByText(/192\.168\.10\.0\/24: 256 endereços/)).toBeInTheDocument();
    expect(cidr).toHaveBeenLastCalledWith("192.168.10.0/24");
    await user.click(screen.getByRole("button", { name: "Iniciar Run" }));
    expect(start).toHaveBeenCalledWith("t-9", "network-recon", {
      scope: "192.168.10.0/24", objective: "Inventory live hosts and exposed services." });
    expect(onStarted).toHaveBeenCalledWith("t-9");
  });

  it("um CIDR largo aparece com a contagem e o que fica bloqueado dentro dele", async () => {
    vi.spyOn(api, "agents").mockResolvedValue([RECON]);
    vi.spyOn(api, "cidr").mockResolvedValue({ cidr: "192.168.0.0/16", addresses: 65536, excluded_inside: ["192.168.10.5/32"], machine: ["192.168.10.5"] });
    const user = userEvent.setup();
    render(<StartForm initial="network-recon" onStarted={vi.fn()} />);
    await user.type(await screen.findByLabelText(/^scope/), "192.168.0.0/16");
    expect(await screen.findByText(/65\.536 endereços · bloqueados mesmo dentro dele: 192\.168\.10\.5\/32/)).toBeInTheDocument();
  });

  it("a recusa do servidor aparece com o motivo", async () => {
    vi.spyOn(api, "agents").mockResolvedValue([RECON]);
    vi.spyOn(api, "cidr").mockRejectedValue(new ApiError("`x` não é um CIDR válido", 400, "invalid_argument"));
    vi.spyOn(api, "createThread").mockResolvedValue(thread({ thread_id: "t-9", status: "idle" }));
    vi.spyOn(api, "startFlow").mockRejectedValue(new ApiError("2 de 2 frentes ativas", 409, "invalid_argument", { active: 2, limit: 2 }));
    const user = userEvent.setup();
    render(<StartForm initial="network-recon" onStarted={vi.fn()} />);
    await user.type(await screen.findByLabelText(/^scope/), "10.0.0.0/24");
    await user.click(screen.getByRole("button", { name: "Iniciar Run" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("2 de 2 frentes ativas");
  });

  it("a escolha entre a frente e os templates mantém o formulário da frente", async () => {
    vi.spyOn(api, "agents").mockResolvedValue([FRENTE, RECON]);
    vi.spyOn(api, "repos").mockResolvedValue(["toy"]);
    const user = userEvent.setup();
    render(<StartForm onStarted={vi.fn()} />);
    await screen.findByRole("option", { name: "network-recon v3" });
    expect(screen.getByLabelText("Item do roadmap")).toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText("O que iniciar"), "network-recon");
    expect(await screen.findByRole("button", { name: "Iniciar Run" })).toBeInTheDocument();
  });
});

// --- lista e desenho (8.2) ---------------------------------------------------------------------------
describe("Run de template na lista e no desenho", () => {
  it("a linha mostra o template com a versão, a situação e a tarefa atual", () => {
    render(<table><tbody><RunRow thread={thread()} /></tbody></table>);
    const row = screen.getByRole("row");
    expect(within(row).getByRole("link")).toHaveTextContent("network-recon v3");
    expect(within(row).getByText("em andamento")).toBeInTheDocument();
    expect(within(row).getByText("scan")).toBeInTheDocument();
    expect(within(row).getByText(/escopo 192\.168\.10\.0\/24/)).toBeInTheDocument();
  });

  it("o nó do forEach mostra quantos ramos concluíram", () => {
    const values = {
      foreach: { "scan@1": { items: [1, 2, 3, 4] }, "scan@2": { items: [1, 2, 3, 4] } },
      branches: { "scan@1": { 0: { status: "concluido" } },
                  "scan@2": { 0: { status: "concluido" }, 1: { status: "concluido" }, 2: { status: "concluido" }, 3: { status: "falhou" } } },
    };
    const notes = branchNotes(values);
    expect(notes).toEqual({ "scan.ramo": "3 de 4 concluídos" });
    const structure: GraphStructure = { agent_id: "network-recon", nodes: [{ id: "scan", kind: "node" }, { id: "scan.ramo", kind: "step" }],
                                         edges: [{ source: "scan", target: "scan.ramo", conditional: true }] };
    const { nodes } = toFlow(structure, { "scan.ramo": "running" }, layout(structure), notes);
    const ramo = nodes.find((n) => n.id === "scan.ramo")!;
    render(<ReactFlowProvider><StageNode data={ramo.data} /></ReactFlowProvider>);
    expect(screen.getByText("3 de 4 concluídos")).toBeInTheDocument();
  });
});

// --- templates (8.3) ---------------------------------------------------------------------------------
function templateDoc(version: number, current: number): CatalogDocument {
  return {
    name: "network-recon", version, current_version: current, created_by: "ana", created_at: new Date().toISOString(),
    document: { metadata: { name: "network-recon", description: "recon" } },
    yaml: `apiVersion: orcstrator/v1alpha1\nkind: FlowTemplate\n# versão ${version}\n`,
    versions: [4, 3, 2, 1].map((v) => ({ version: v, created_by: v > 2 ? "bruno" : "ana", created_at: new Date().toISOString() })),
  };
}

describe("catálogo de templates", () => {
  it("colar um template com erro mostra o erro pelo caminho do campo e não grava", async () => {
    const save = vi.spyOn(catalog, "saveYaml").mockRejectedValue(new ApiError("documento recusado", 400, "invalid_argument", {
      errors: [{ path: "spec.tasks.1.dependencies.0", message: "a tarefa `planejar` não existe neste nível" }] }));
    const onSaved = vi.fn();
    const user = userEvent.setup();
    render(<TemplateImport onSaved={onSaved} />);
    await user.type(screen.getByLabelText("Documento"), "kind: FlowTemplate");
    await user.click(screen.getByRole("button", { name: "Gravar" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("spec.tasks.1.dependencies.0: a tarefa `planejar` não existe neste nível");
    expect(save).toHaveBeenCalledWith("templates", "kind: FlowTemplate");
    expect(onSaved).not.toHaveBeenCalled();
  });

  it("ver uma versão antiga mostra o desenho e o YAML daquela versão", async () => {
    const get = vi.spyOn(catalog, "get").mockResolvedValue(templateDoc(2, 4));
    const graph = vi.spyOn(api, "graph").mockResolvedValue({ agent_id: "network-recon", version: 2,
      nodes: [{ id: "plan", kind: "step", task: "plan", task_kind: "agent" }], edges: [] });
    render(<TemplatePage name="network-recon" version={2} />);
    expect(await screen.findByLabelText("YAML de network-recon v2")).toHaveTextContent("# versão 2");
    expect(get).toHaveBeenCalledWith("templates", "network-recon", 2);
    await waitFor(() => expect(graph).toHaveBeenCalledWith("network-recon", 2));
    expect(screen.getByText(/a atual é a v4/)).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Iniciar Run" })).not.toBeInTheDocument(); // só na versão atual
    expect(screen.getByRole("link", { name: "Exportar YAML" })).toHaveAttribute("href", "/api/catalog/templates/network-recon/export?version=2");
    expect(screen.getByRole("link", { name: "v4" })).toHaveAttribute("href", "#/fluxos/network-recon/v/4");
  });
});

// --- agentes (8.4) -----------------------------------------------------------------------------------
describe("edição de agentes", () => {
  it("ajustar o system prompt grava uma versão nova com o nome de quem gravou, sem YAML", async () => {
    let version = 1;
    const doc = () => ({
      name: "recon-scanner", version, current_version: version, created_by: version === 1 ? "ana" : "bruno",
      created_at: new Date().toISOString(), yaml: "",
      document: { metadata: { name: "recon-scanner" }, spec: { model: "recon-scanner", budgetUsd: 1, systemPrompt: "Varra um alvo.",
                                                                tools: { bash: "allow", webfetch: "deny" } } },
      versions: Array.from({ length: version }, (_, i) => ({ version: version - i, created_by: version - i === 1 ? "ana" : "bruno",
                                                              created_at: new Date().toISOString() })),
    } as CatalogDocument);
    vi.spyOn(catalog, "get").mockImplementation(async () => doc());
    const save = vi.spyOn(catalog, "saveDocument").mockImplementation(async () => {
      version = 2;
      return { kind: "Agent", name: "recon-scanner", version: 2, changed: true };
    });
    const user = userEvent.setup();
    render(<AgentEditor name="recon-scanner" onSaved={vi.fn()} />);
    const prompt = await screen.findByLabelText("System prompt");
    expect(screen.queryByText(/apiVersion/)).not.toBeInTheDocument();
    expect(screen.getByLabelText("rodar comandos (bash)")).toBeChecked();
    expect(screen.getByLabelText("buscar páginas da web")).not.toBeChecked();
    await user.clear(prompt);
    await user.type(prompt, "Varra um alvo. Nunca varra impressoras.");
    await user.click(screen.getByRole("button", { name: "Gravar" }));
    const sent = save.mock.calls[0][1] as { spec: Record<string, unknown>; metadata: { name: string } };
    expect(sent.metadata.name).toBe("recon-scanner");
    expect(sent.spec.systemPrompt).toBe("Varra um alvo. Nunca varra impressoras.");
    expect(sent.spec.tools).toMatchObject({ bash: "allow", webfetch: "deny" });
    expect(await screen.findByRole("status")).toHaveTextContent("Gravado como v2.");
    const history = screen.getByRole("list", { name: "Histórico de versões" });
    expect(within(history).getByText("v2")).toBeInTheDocument();
    expect(within(history).getByText("por bruno")).toBeInTheDocument();
  });

  it("um esquema de saída que não é JSON é recusado antes de enviar", async () => {
    const save = vi.spyOn(catalog, "saveDocument");
    const user = userEvent.setup();
    render(<AgentEditor onSaved={vi.fn()} />);
    await user.type(screen.getByLabelText(/^Nome/), "resumidor");
    await user.type(screen.getByLabelText("System prompt"), "Resuma.");
    await user.type(screen.getByLabelText(/^Modelo/), "factory-dev");
    await user.type(screen.getByLabelText(/^Esquema de saída/), "{{nao é json");
    await act(async () => user.click(screen.getByRole("button", { name: "Gravar" })));
    expect(await screen.findByRole("alert")).toHaveTextContent("O esquema de saída precisa ser um JSON válido.");
    expect(save).not.toHaveBeenCalled();
  });
});

// --- decisões dos fluxos -----------------------------------------------------------------------------
describe("decisões de um Run de template", () => {
  it("o portão mostra o título, o escopo de rede e as ações declaradas", async () => {
    const { DecisionForm, emptyDraft } = await import("./DecisionForm");
    const payload = {
      tipo: "portao", titulo: "Approve the reconnaissance plan",
      contexto: { plan: { targets: [{ id: "gw", address: "192.168.10.1" }] },
                  escopo_de_rede: { cidr: "192.168.10.0/24", enderecos: 256, excluidos: ["192.168.10.5/32"] } },
      acoes: [{ id: "approve", rotulo: "Approve and scan", resposta: { action: "approve" }, campos: [] },
              { id: "adjust", rotulo: "Adjust the plan", resposta: { action: "adjust" },
                campos: [{ nome: "guidance", rotulo: "What to change in the plan", tipo: "texto" as const, obrigatorio: true }] }],
    };
    render(<DecisionForm payload={payload} draft={emptyDraft} onDraft={vi.fn()} onSubmit={vi.fn()} sending={false} error={null} />);
    expect(screen.getByRole("heading", { name: /Portão — Approve the reconnaissance plan/ })).toBeInTheDocument();
    expect(screen.getByText("Escopo de rede")).toBeInTheDocument();
    expect(screen.getByText("Endereços")).toBeInTheDocument();
    expect(screen.getByText("256")).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Approve and scan" })).toBeInTheDocument();
  });
});
