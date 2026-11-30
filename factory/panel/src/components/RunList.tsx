import { api } from "../api";
import { ago, money, runPlace, runTitle, situation } from "../format";
import { usePolling } from "../hooks";
import type { Thread } from "../types";

export const LIST_REFRESH_MS = 4000;

export function RunRow({ thread }: { thread: Thread }) {
  const s = situation(thread);
  return (
    <tr>
      <td>
        <a href={`#/t/${thread.thread_id}`}>{runTitle(thread.summary)}</a>
        <div className="muted small">
          {runPlace(thread.summary)}
          {thread.summary.iniciada_por ? ` · ${thread.summary.iniciada_por}` : ""}
        </div>
      </td>
      <td>
        <span className={`badge badge-${s.kind}`}>{s.label}</span>
        {thread.status === "error" && thread.error && <div className="muted small">{thread.error.slice(0, 120)}</div>}
      </td>
      <td>{thread.final_state ? "—" : (thread.summary.etapa ?? "—")}</td>
      <td className="num">{money(thread.summary.gasto_total_usd)}</td>
      <td className="muted">{ago(thread.created_at)}</td>
    </tr>
  );
}

export function RunList() {
  const { data, error } = usePolling(() => api.threads(), LIST_REFRESH_MS);
  const started = (data ?? []).filter((t) => t.agent_id);
  return (
    <section aria-labelledby="execucoes">
      <div className="section-head">
        <h2 id="execucoes">Execuções</h2>
        <a className="button" href="#/nova">
          Nova execução
        </a>
      </div>
      {error && <p className="error">{error}</p>}
      {data && started.length === 0 && <p className="empty">Nenhuma execução ainda. Comece uma em “Nova execução”.</p>}
      {started.length > 0 && (
        <table className="runs">
          <thead>
            <tr>
              <th>Execução</th>
              <th>Situação</th>
              <th>Etapa ou tarefa</th>
              <th className="num">Gasto</th>
              <th>Começou</th>
            </tr>
          </thead>
          <tbody>
            {started.map((t) => (
              <RunRow key={t.thread_id} thread={t} />
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
