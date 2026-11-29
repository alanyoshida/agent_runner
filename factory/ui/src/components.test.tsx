import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { FrontSummary, Interrupt } from "./api";
import { AgentChatView, FOLD_AT } from "./Chat";
import { FrontTable } from "./FrontList";
import { buildDecision, buildQuestionAnswer, InterruptPanel, type QuestionView } from "./InterruptForms";
import { NewFront } from "./NewFront";
import { DiffView } from "./Panels";

const front = (over: Partial<FrontSummary>): FrontSummary => ({
  thread_id: "t1", run_id: "r1", titulo: "Prioridade", item_id: "item-q3", estado: "em_andamento", pausa: null,
  estado_final: null, etapa: "apply", gasto_usd: 0.0123, atualizada_em: null, ...over,
});

describe("lista de frentes", () => {
  it("mostra estado, tipo da pausa, etapa e gasto e destaca as pausadas", () => {
    render(<FrontTable fronts={[front({}), front({ thread_id: "t2", estado: "em_pausa", pausa: "aprovacao_specs", etapa: "propose" })]} />);
    const rows = screen.getAllByRole("row").slice(1);
    expect(within(rows[0]).getByText("em andamento")).toBeInTheDocument();
    expect(within(rows[0]).getByText("US$ 0.0123")).toBeInTheDocument();
    expect(rows[1]).toHaveClass("linha--pausa");
    expect(rows[1]).toHaveTextContent("aprovação das specs");
    expect(rows[1]).toHaveTextContent("propose");
  });
});

describe("nova frente", () => {
  it("envia item, resumo e repositório e abre a frente", async () => {
    const start = vi.fn().mockResolvedValue({ thread_id: "nova1" });
    render(<NewFront start={start} />);
    const [item, resumo] = screen.getAllByRole("textbox");
    await userEvent.clear(item);
    await userEvent.type(item, "---{enter}title: X{enter}---{enter}{enter}desc");
    await userEvent.type(resumo, "decisões");
    await userEvent.type(screen.getByPlaceholderText("/caminho/do/repositorio"), "/tmp/alvo");
    await userEvent.click(screen.getByRole("button", { name: "Iniciar frente" }));
    expect(start).toHaveBeenCalledWith("---\ntitle: X\n---\n\ndesc", "decisões", "/tmp/alvo");
    expect(window.location.hash).toBe("#/frente/nova1");
  });
});

const QUESTIONS: QuestionView[] = [
  { numero: 1, pergunta: "Níveis?", opcoes: ["Três", "Cinco"], aceita_texto_livre: true, situacao: "respondida pelo Agente de Produto", resposta: ["Três"], fonte: "resumo", citacao: "três níveis" },
  { numero: 2, pergunta: "Padrão?", opcoes: ["media", "baixa"], aceita_texto_livre: true, situacao: "aguardando você", motivo_escalada: "sem fonte" },
  { numero: 3, pergunta: "Editar?", opcoes: ["Sim", "Não"], aceita_texto_livre: false, situacao: "aguardando você" },
];

const questionInterrupt = (extra: Partial<Interrupt> = {}): Interrupt => ({
  no: "humano_pergunta", tipo: "pergunta", contexto: { perguntas: QUESTIONS }, respostas_aceitas: "", exemplo: {}, ...extra,
});

describe("formulários de pausa", () => {
  it("monta as respostas só das perguntas aguardando você", () => {
    expect(buildQuestionAnswer(QUESTIONS, { 2: "media", 3: "Não" })).toEqual({ respostas: [["media"], ["Não"]] });
    expect(buildQuestionAnswer(QUESTIONS, { 2: "media" })).toBe("responda à pergunta 3");
    expect(buildQuestionAnswer(QUESTIONS, { 2: "x", 3: "Talvez" })).toBe("a pergunta 3 só aceita as opções");
  });

  it("decisão: orientação obrigatória quando exigida", () => {
    expect(buildDecision("ajustar", "  ", ["ajustar"])).toMatch(/orientação/);
    expect(buildDecision("ajustar", " mude x ", ["ajustar"])).toEqual({ decisao: "ajustar", orientacao: "mude x" });
    expect(buildDecision("aprovar", "", ["ajustar"])).toEqual({ decisao: "aprovar" });
    expect(buildDecision("", "", [])).toMatch(/escolha/);
  });

  it("pergunta: respondidas pelo Produto aparecem sem campo; envia o formato da frente", async () => {
    const send = vi.fn().mockResolvedValue(undefined);
    render(<InterruptPanel interrupt={questionInterrupt()} send={send} />);
    expect(screen.getByText(/Respondida pelo Agente de Produto/)).toHaveTextContent("Três");
    expect(screen.queryAllByRole("radio", { name: "Três" })).toHaveLength(0);
    await userEvent.click(screen.getByRole("radio", { name: "media" }));
    await userEvent.click(screen.getByRole("radio", { name: "Não" }));
    await userEvent.click(screen.getByRole("button", { name: "Enviar respostas" }));
    expect(send).toHaveBeenCalledWith({ respostas: [["media"], ["Não"]] });
    expect(screen.getByText(/Aguardando a frente/)).toBeInTheDocument();
  });

  it("resposta recusada: mostra o motivo e mantém o que foi preenchido", async () => {
    const send = vi.fn().mockResolvedValue(undefined);
    const { rerender } = render(<InterruptPanel interrupt={questionInterrupt()} send={send} />);
    await userEvent.click(screen.getByRole("radio", { name: "Outra resposta" }));
    await userEvent.type(screen.getByLabelText("Resposta livre da pergunta 2"), "alta");
    await userEvent.click(screen.getByRole("radio", { name: "Sim" }));
    await userEvent.click(screen.getByRole("button", { name: "Enviar respostas" }));
    rerender(<InterruptPanel interrupt={questionInterrupt({ resposta_recusada: "envie exatamente 2 respostas" })} send={send} />);
    expect(screen.getByRole("alert")).toHaveTextContent("envie exatamente 2 respostas");
    expect(screen.getByLabelText("Resposta livre da pergunta 2")).toHaveValue("alta");
    expect(screen.getByRole("button", { name: "Enviar respostas" })).toBeEnabled();
  });

  it("aprovação das specs: mostra proposal, specs e pré-revisão; ajustar exige orientação", async () => {
    const send = vi.fn().mockResolvedValue(undefined);
    const it: Interrupt = {
      no: "humano_specs", tipo: "aprovacao_specs", respostas_aceitas: [], exemplo: {},
      contexto: { change: "add-x", proposal: "# Proposal X", specs: { "specs/a/spec.md": "### Requirement: A" },
                  prerevisao: { verdict: "divergente", divergences: [{ tipo: "fora_do_escopo", trecho: "README" }] } },
    };
    render(<InterruptPanel interrupt={it} send={send} />);
    expect(screen.getByText("# Proposal X")).toBeInTheDocument();
    expect(screen.getByText("specs/a/spec.md")).toBeInTheDocument();
    expect(screen.getByText(/Pré-revisão do Agente de Produto: divergente/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("radio", { name: "Ajustar (com orientação)" }));
    await userEvent.click(screen.getByRole("button", { name: "Enviar decisão" }));
    expect(send).not.toHaveBeenCalled();
    expect(screen.getByRole("alert")).toHaveTextContent("orientação");
    await userEvent.type(screen.getByLabelText("Orientação"), "fixe o rótulo");
    await userEvent.click(screen.getByRole("button", { name: "Enviar decisão" }));
    expect(send).toHaveBeenCalledWith({ decisao: "ajustar", orientacao: "fixe o rótulo" });
  });

  it("revisão esgotada e falha de etapa montam as decisões da frente", async () => {
    const send = vi.fn().mockResolvedValue(undefined);
    const { unmount } = render(<InterruptPanel send={send} interrupt={{ no: "humano_revisao", tipo: "revisao_esgotada", respostas_aceitas: [], exemplo: {},
      contexto: { voltas: 3, achados: [{ severity: "bloqueante", file: "a.py", description: "falta teste" }] } }} />);
    expect(screen.getByText(/falta teste/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("radio", { name: "Aceitar como está" }));
    await userEvent.click(screen.getByRole("button", { name: "Enviar decisão" }));
    expect(send).toHaveBeenLastCalledWith({ decisao: "aceitar" });
    unmount();
    render(<InterruptPanel send={send} interrupt={{ no: "humano_falha", tipo: "falha_etapa", respostas_aceitas: [], exemplo: {},
      contexto: { etapa: "apply", resultado: "erro", causa: "Budget has been exceeded", orcamento_esgotado: true } }} />);
    expect(screen.getByText(/orçamento da chave virtual acabou/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("radio", { name: "Tentar de novo" }));
    await userEvent.click(screen.getByRole("button", { name: "Enviar decisão" }));
    expect(send).toHaveBeenLastCalledWith({ decisao: "tentar_de_novo" });
  });
});

describe("chat, relatório e diff", () => {
  it("mostra mensagens, ferramentas e perguntas do agente", () => {
    render(<AgentChatView agent="Dev" chat={{ fonte: "transcricao", mensagens: [
      { id: "m1", papel: "user", partes: [{ tipo: "texto", texto: "/opsx-propose item" }] },
      { id: "m2", papel: "assistant", partes: [
        { tipo: "ferramenta", ferramenta: "bash", estado: "completed", resumo: "pytest -q" },
        { tipo: "pergunta", perguntas: [{ pergunta: "Níveis?", opcoes: ["3", "5"] }] },
        { tipo: "texto", texto: "Pronto." }] },
    ] }} />);
    expect(screen.getByText("Frente")).toBeInTheDocument();
    expect(screen.getByText("pytest -q")).toBeInTheDocument();
    expect(screen.getByText(/Níveis\?/)).toBeInTheDocument();
    expect(screen.getByText("Pronto.")).toBeInTheDocument();
    expect(screen.getByText(/transcrição gravada/)).toBeInTheDocument();
  });

  it("dobra textos longos e mostra tudo ao clicar", async () => {
    const long = "a".repeat(FOLD_AT) + "FIM";
    render(<AgentChatView agent="Dev" chat={{ fonte: "sandbox", mensagens: [{ id: "m", papel: "user", partes: [{ tipo: "texto", texto: long }] }] }} />);
    expect(screen.queryByText(/FIM/)).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /mostrar tudo/ }));
    expect(screen.getByText(/FIM/)).toBeInTheDocument();
  });

  it("avisa quando o diff foi truncado", () => {
    render(<DiffView diff={{ disponivel: true, base: "abc", branch: "factory/r1", truncado: true, arquivos: [
      { arquivo: "a.py", adicionadas: 1, removidas: 0, patch: "+x" },
      { arquivo: "b.py", adicionadas: 900, removidas: 0, patch: null }] }} />);
    expect(screen.getByRole("alert")).toHaveTextContent("grande demais");
    expect(screen.getByText("(conteúdo omitido)")).toBeInTheDocument();
  });
});
