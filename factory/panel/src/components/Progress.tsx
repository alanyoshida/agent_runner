import { useEffect, useRef } from "react";

import { clock } from "../format";
import type { RunState } from "../reducer";

const TOKEN_LABEL: Record<string, string> = { input: "entrada", output: "saída", reasoning: "raciocínio", cache_read: "cache" };

export function Progress({ state }: { state: RunState }) {
  const feed = useRef<HTMLOListElement | null>(null);
  const count = state.progress.length;
  useEffect(() => {
    // Acompanha o fim da lista sem rolar a página: só a própria lista rola.
    if (feed.current) feed.current.scrollTop = feed.current.scrollHeight;
  }, [count]);

  const tokens = Object.entries(state.tokens);
  return (
    <section className="card progress" aria-labelledby="progresso">
      <h3 id="progresso">Progresso</h3>
      {tokens.length > 0 && (
        <dl className="tokens">
          {tokens.map(([etapa, counts]) => (
            <div key={etapa}>
              <dt>{etapa}</dt>
              <dd>
                {Object.entries(TOKEN_LABEL)
                  .filter(([key]) => counts[key])
                  .map(([key, label]) => `${label} ${counts[key].toLocaleString("pt-BR")}`)
                  .join(" · ") || "sem tokens ainda"}
              </dd>
            </div>
          ))}
        </dl>
      )}
      {count === 0 ? (
        <p className="empty">Sem atividade do agente até agora.</p>
      ) : (
        <ol className="feed" aria-live="polite" ref={feed}>
          {state.progress.map((item) => (
            <li key={item.seq} className={`feed-${item.tipo}`}>
              <time>{clock(item.at)}</time>
              <span className="tag">{item.tipo === "ferramenta" ? "ferramenta" : item.etapa || "servidor"}</span>
              <span className="feed-text">{item.texto}</span>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
