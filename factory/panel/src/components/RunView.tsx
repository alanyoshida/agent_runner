import { useEffect, useMemo, useReducer, useRef, useState } from "react";

import { api, streamEvents } from "../api";
import { branchNotes, money, runPlace, runTitle, situation } from "../format";
import { usePolling } from "../hooks";
import { canStop, initialRunState, reduce } from "../reducer";
import type { AgentInfo, GraphStructure, InterruptPayload } from "../types";
import { type DecisionDraft, DecisionForm, emptyDraft } from "./DecisionForm";
import { GraphView } from "./GraphView";
import { Progress } from "./Progress";
import { StopButton } from "./StopButton";

const THREAD_REFRESH_MS = 4000;
const RECONNECT_MS = 1500;

export function RunView({ threadId }: { threadId: string }) {
  const [state, dispatch] = useReducer(reduce, initialRunState);
  const [live, setLive] = useState(false);
  const lastSeq = useRef(0);
  lastSeq.current = state.lastSeq;

  // Fluxo de eventos: abre do início e, se a conexão cair, reabre a partir do último evento recebido.
  useEffect(() => {
    const controller = new AbortController();
    let closed = false;
    (async () => {
      while (!closed) {
        try {
          setLive(true);
          await streamEvents(threadId, lastSeq.current, dispatch, controller.signal);
        } catch {
          /* queda de conexão: tenta de novo abaixo */
        }
        if (closed) return;
        setLive(false);
        await new Promise((resolve) => setTimeout(resolve, RECONNECT_MS));
      }
    })();
    return () => {
      closed = true;
      controller.abort();
    };
  }, [threadId]);

  const { data: thread, error: threadError, refresh } = usePolling(() => api.thread(threadId), THREAD_REFRESH_MS, [threadId]);
  useEffect(() => {
    refresh(); // a situação mudou nos eventos: busca o estado novo sem esperar o intervalo
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [state.status, Object.keys(state.pending).join(",")]);

  const agentId = thread?.agent_id ?? null;
  const isFlow = !!thread?.summary.template;
  const [structure, setStructure] = useState<GraphStructure | null>(null);
  const [agent, setAgent] = useState<AgentInfo | null>(null);
  useEffect(() => {
    if (!agentId) return;
    // Um Run de template mostra o desenho da versão fixada nele, não o da versão atual.
    (isFlow ? api.threadGraph(threadId) : api.graph(agentId)).then(setStructure, () => undefined);
    api.agent(agentId).then(setAgent, () => undefined);
  }, [agentId, isFlow, threadId]);
  const notes = useMemo(() => branchNotes(thread?.values), [thread?.values]);

  const [report, setReport] = useState<string | null>(null);
  const finalState = thread?.final_state ?? null;
  useEffect(() => {
    if (finalState) api.report(threadId).then(setReport, () => setReport(null));
  }, [finalState, threadId]);

  // Decisão pendente: a dos eventos chega primeiro; a da thread cobre eventos já expirados.
  const fromEvents = Object.entries(state.pending)[0];
  const fromThread = thread?.status === "interrupted" ? thread.interrupts[0] : undefined;
  const pendingId = fromEvents?.[0] ?? fromThread?.interrupt_id ?? null;
  const payload: InterruptPayload | null = fromEvents?.[1] ?? fromThread?.payload ?? null;
  const showDecision = !!pendingId && !!payload && state.status !== "running";

  const [draft, setDraft] = useState<DecisionDraft>(emptyDraft);
  const [sending, setSending] = useState(false);
  const [answerError, setAnswerError] = useState<string | null>(null);
  const refused = payload?.resposta_recusada;
  useEffect(() => {
    // Decisão nova: formulário limpo. Recusada: mantém o que foi preenchido. Entre a resposta e a volta do
    // servidor não há pendência (`pendingId` nulo); limpar nesse intervalo apagaria o rascunho da recusada.
    if (pendingId && !refused) setDraft(emptyDraft);
    setAnswerError(null);
  }, [pendingId, refused]);

  async function answer(response: Record<string, unknown>) {
    if (!pendingId) return;
    setSending(true);
    setAnswerError(null);
    try {
      await api.respond(threadId, pendingId, response);
    } catch (e) {
      setAnswerError((e as Error).message);
      refresh();
    } finally {
      setSending(false);
    }
  }

  const [retryError, setRetryError] = useState<string | null>(null);
  if (threadError && !thread) return <p className="error">{threadError}</p>;
  if (!thread) return <p className="empty">Carregando…</p>;

  const s = situation(thread);
  const summary = thread.summary;
  const spend = Object.entries(summary.gasto_usd ?? {});
  const stepNodes = agent?.metadata.step_nodes ?? [];
  return (
    <div className="run">
      <header className="run-head">
        <div>
          <a href="#/" className="back">
            ← Execuções
          </a>
          <h2>{runTitle(summary)}</h2>
          <p className="muted">
            {runPlace(summary)} · {summary.run_id ?? thread.thread_id}
            {summary.change ? ` · change ${summary.change}` : ""}
          </p>
        </div>
        <div className="run-status">
          <span className={`badge badge-${s.kind}`}>{s.label}</span>
          {!thread.final_state && summary.etapa && <span className="muted">etapa: {summary.etapa}</span>}
          <span className={live ? "live on" : "live"}>{live ? "ao vivo" : "reconectando…"}</span>
        </div>
      </header>

      <div className="run-bar">
        <div className="spend" aria-label={isFlow ? "Gasto do Run" : "Gasto da frente"}>
          <strong>{money(summary.gasto_total_usd)}</strong>
          {spend.map(([role, value]) => (
            <span key={role} className="muted">
              {role} {money(value)}
            </span>
          ))}
        </div>
        {!thread.final_state && (
          <StopButton available={canStop(state, stepNodes)} onStop={() => api.cancel(state.runId!).then(() => undefined)} />
        )}
        {state.stopRequested && <span className="muted">interrupção pedida, aguardando a etapa parar…</span>}
      </div>

      {thread.status === "error" && (
        <div className="card">
          <p className="error" role="alert">
            A execução parou por erro: {thread.error}
          </p>
          <div className="actions">
            <button
              type="button"
              className="primary"
              onClick={() => api.retry(threadId).then(refresh, (e: Error) => setRetryError(e.message))}
            >
              Tentar de novo do último ponto
            </button>
          </div>
          {retryError && <p className="error">{retryError}</p>}
        </div>
      )}

      <div className="run-grid">
        <div className="run-graph">{structure ? (
            <GraphView structure={structure} states={state.nodes} notes={notes}
                       label={isFlow ? "Desenho do fluxo com o estado de cada tarefa" : undefined} />
          ) : (
            <p className="empty">Carregando o desenho…</p>
          )}</div>
        <div className="run-side">
          {showDecision && (
            <DecisionForm payload={payload!} draft={draft} onDraft={setDraft} onSubmit={answer} sending={sending} error={answerError} />
          )}
          {thread.final_state && (
            <section className="card" aria-labelledby="relatorio">
              <h3 id="relatorio">Relatório</h3>
              {summary.causa && <p className="muted">{summary.causa}</p>}
              {report ? <pre className="report">{report}</pre> : <p className="empty">Carregando o relatório…</p>}
            </section>
          )}
          <Progress state={state} />
        </div>
      </div>
    </div>
  );
}
