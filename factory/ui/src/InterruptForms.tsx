import { useEffect, useState } from "react";
import type { Interrupt } from "./api";

// Formulários das pausas da frente. Cada um monta a resposta no formato que a frente espera
// (design de add-front-graph, D9). A frente valida de novo e, se recusar, a interrupção volta com
// `resposta_recusada`: o formulário mostra o motivo e mantém o que foi preenchido.

export type Decision = { decisao: string; orientacao?: string };

export function buildDecision(decisao: string, orientacao: string, required: string[]): Decision | string {
  if (!decisao) return "escolha uma decisão";
  if (required.includes(decisao) && !orientacao.trim()) return "esta decisão precisa de uma orientação em texto";
  return orientacao.trim() ? { decisao, orientacao: orientacao.trim() } : { decisao };
}

export interface QuestionView {
  numero: number;
  pergunta: string;
  opcoes: string[];
  aceita_texto_livre: boolean;
  situacao: string;
  resposta?: string[];
  fonte?: string;
  citacao?: string;
  motivo_escalada?: string;
}

export const AWAITING = "aguardando você";

export function buildQuestionAnswer(questions: QuestionView[], chosen: Record<number, string>): { respostas: string[][] } | string {
  const respostas: string[][] = [];
  for (const q of questions.filter((q) => q.situacao === AWAITING)) {
    const v = (chosen[q.numero] ?? "").trim();
    if (!v) return `responda à pergunta ${q.numero}`;
    if (!q.aceita_texto_livre && !q.opcoes.includes(v)) return `a pergunta ${q.numero} só aceita as opções`;
    respostas.push([v]);
  }
  return { respostas };
}

function Refused({ reason }: { reason?: string }) {
  return reason ? <p className="recusada" role="alert">A frente recusou a resposta: {reason}</p> : null;
}

function Problem({ text }: { text: string | null }) {
  return text ? <p className="problema" role="alert">{text}</p> : null;
}

interface FormProps {
  interrupt: Interrupt;
  onSubmit: (value: unknown) => Promise<void>;
}

// --- pergunta -------------------------------------------------------------------------------------
export function QuestionForm({ interrupt, onSubmit }: FormProps) {
  const questions: QuestionView[] = interrupt.contexto.perguntas ?? [];
  const [chosen, setChosen] = useState<Record<number, string>>({});
  const [free, setFree] = useState<Record<number, boolean>>({});
  const [problem, setProblem] = useState<string | null>(null);

  const submit = async () => {
    const value = buildQuestionAnswer(questions, chosen);
    if (typeof value === "string") return setProblem(value);
    setProblem(null);
    await onSubmit(value);
  };

  return (
    <div className="form">
      <Refused reason={interrupt.resposta_recusada} />
      {questions.map((q) => (
        <fieldset key={q.numero} className={q.situacao === AWAITING ? "pergunta aguardando" : "pergunta respondida"}>
          <legend>{q.numero}. {q.pergunta}</legend>
          {q.situacao === AWAITING ? (
            <>
              {q.motivo_escalada && <p className="motivo">Escalada pelo Agente de Produto: {q.motivo_escalada}</p>}
              {q.opcoes.map((o) => (
                <label key={o} className="opcao">
                  <input type="radio" name={`q${q.numero}`} checked={!free[q.numero] && chosen[q.numero] === o}
                    onChange={() => { setFree({ ...free, [q.numero]: false }); setChosen({ ...chosen, [q.numero]: o }); }} />
                  {o}
                </label>
              ))}
              {q.aceita_texto_livre && (
                <label className="opcao">
                  <input type="radio" name={`q${q.numero}`} checked={!!free[q.numero]}
                    onChange={() => { setFree({ ...free, [q.numero]: true }); setChosen({ ...chosen, [q.numero]: "" }); }} />
                  Outra resposta
                </label>
              )}
              {free[q.numero] && (
                <textarea aria-label={`Resposta livre da pergunta ${q.numero}`} value={chosen[q.numero] ?? ""}
                  onChange={(e) => setChosen({ ...chosen, [q.numero]: e.target.value })} />
              )}
            </>
          ) : (
            <p className="resposta-produto">
              Respondida pelo Agente de Produto: <strong>{(q.resposta ?? []).join("; ")}</strong>
              {q.fonte && <> — fonte: {q.fonte} (“{q.citacao}”)</>}
            </p>
          )}
        </fieldset>
      ))}
      <Problem text={problem} />
      <button onClick={submit}>Enviar respostas</button>
    </div>
  );
}

// --- decisões com orientação ----------------------------------------------------------------------
function DecisionForm({ interrupt, onSubmit, options, required, children }: FormProps & {
  options: { value: string; label: string }[];
  required: string[];
  children?: React.ReactNode;
}) {
  const [decisao, setDecisao] = useState("");
  const [orientacao, setOrientacao] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const submit = async () => {
    const value = buildDecision(decisao, orientacao, required);
    if (typeof value === "string") return setProblem(value);
    setProblem(null);
    await onSubmit(value);
  };
  return (
    <div className="form">
      <Refused reason={interrupt.resposta_recusada} />
      {children}
      <fieldset className="decisao">
        <legend>Decisão</legend>
        {options.map((o) => (
          <label key={o.value} className="opcao">
            <input type="radio" name="decisao" value={o.value} checked={decisao === o.value} onChange={() => setDecisao(o.value)} />
            {o.label}
          </label>
        ))}
        <textarea aria-label="Orientação" placeholder={required.includes(decisao) ? "Orientação (obrigatória)" : "Orientação (opcional)"}
          value={orientacao} onChange={(e) => setOrientacao(e.target.value)} />
      </fieldset>
      <Problem text={problem} />
      <button onClick={submit}>Enviar decisão</button>
    </div>
  );
}

export function SpecsForm(props: FormProps) {
  const c = props.interrupt.contexto;
  const pre = c.prerevisao ?? {};
  return (
    <DecisionForm {...props} required={["ajustar"]} options={[
      { value: "aprovar", label: "Aprovar" },
      { value: "ajustar", label: "Ajustar (com orientação)" },
      { value: "rejeitar", label: "Rejeitar" },
    ]}>
      <h3>Change {c.change}</h3>
      <section className="prerevisao">
        <h4>Pré-revisão do Agente de Produto: {pre.verdict ?? "—"}</h4>
        {pre.cause && <p className="motivo">{pre.cause}</p>}
        <ul>{(pre.divergences ?? []).map((d: any, i: number) => <li key={i}><strong>{d.tipo}</strong>: {d.trecho}</li>)}</ul>
      </section>
      <details open><summary>proposal.md</summary><pre className="artefato">{c.proposal}</pre></details>
      {Object.entries(c.specs ?? {}).map(([path, text]) => (
        <details key={path}><summary>{path}</summary><pre className="artefato">{String(text)}</pre></details>
      ))}
    </DecisionForm>
  );
}

export function ReviewExhaustedForm(props: FormProps) {
  const c = props.interrupt.contexto;
  return (
    <DecisionForm {...props} required={["mais_uma_volta"]} options={[
      { value: "aceitar", label: "Aceitar como está" },
      { value: "mais_uma_volta", label: "Mais uma volta (com orientação)" },
      { value: "abandonar", label: "Abandonar" },
    ]}>
      <h3>O Revisor devolveu {c.voltas} vezes</h3>
      <ul>{(c.achados ?? []).map((f: any, i: number) => <li key={i}>[{f.severity}] {f.file}: {f.description}</li>)}</ul>
    </DecisionForm>
  );
}

export function FailureForm(props: FormProps) {
  const c = props.interrupt.contexto;
  return (
    <DecisionForm {...props} required={[]} options={[
      { value: "tentar_de_novo", label: "Tentar de novo" },
      { value: "abandonar", label: "Abandonar" },
    ]}>
      <h3>Falha na etapa {c.etapa}: {c.resultado}</h3>
      {c.orcamento_esgotado && <p className="recusada">O orçamento da chave virtual acabou.</p>}
      <pre className="artefato">{c.causa}</pre>
    </DecisionForm>
  );
}

// --- painel ---------------------------------------------------------------------------------------
const FORMS: Record<Interrupt["tipo"], (p: FormProps) => React.ReactElement> = {
  pergunta: QuestionForm,
  aprovacao_specs: SpecsForm,
  revisao_esgotada: ReviewExhaustedForm,
  falha_etapa: FailureForm,
};

export function InterruptPanel({ interrupt, send }: { interrupt: Interrupt; send: (value: unknown) => Promise<void> }) {
  const [sent, setSent] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const signature = JSON.stringify(interrupt);
  // A frente respondeu (nova interrupção ou recusa): o formulário volta a aceitar envio.
  useEffect(() => setSent(false), [signature]);
  useEffect(() => {
    if (!sent) return;
    const t = setTimeout(() => setSent(false), 8000);
    return () => clearTimeout(t);
  }, [sent]);
  const Form = FORMS[interrupt.tipo];
  const onSubmit = async (value: unknown) => {
    setError(null);
    try {
      await send(value);
      setSent(true);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };
  return (
    <div className="pausa">
      {sent && <p className="aguardando-frente">Resposta enviada. Aguardando a frente…</p>}
      {error && <p className="problema" role="alert">{error}</p>}
      <fieldset disabled={sent} className="sem-borda">
        {Form ? <Form interrupt={interrupt} onSubmit={onSubmit} /> : <pre>{JSON.stringify(interrupt, null, 2)}</pre>}
      </fieldset>
    </div>
  );
}
