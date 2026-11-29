import { api } from "../api";
import { ago, kindLabel } from "../format";
import { usePolling } from "../hooks";
import { LIST_REFRESH_MS } from "./RunList";

/** Decisões pendentes de todas as frentes. Escolher uma leva à execução, com o formulário aberto. */
export function Inbox() {
  const { data, error } = usePolling(() => api.pending(), LIST_REFRESH_MS);
  const pending = data ?? [];
  return (
    <section aria-labelledby="pendencias" className="inbox">
      <div className="section-head">
        <h2 id="pendencias">
          Pendências {pending.length > 0 && <span className="count">{pending.length}</span>}
        </h2>
      </div>
      {error && <p className="error">{error}</p>}
      {data && pending.length === 0 && <p className="empty">Nada esperando por você.</p>}
      <ul className="pending">
        {pending.map((p) => (
          <li key={`${p.thread_id}:${p.interrupt_id}`}>
            <a href={`#/t/${p.thread_id}`}>
              <strong>{kindLabel(p.kind)}</strong>
              <span>{p.summary?.titulo ?? "(sem título)"}</span>
              <span className="muted small">espera {ago(p.created_at)}</span>
            </a>
          </li>
        ))}
      </ul>
    </section>
  );
}
