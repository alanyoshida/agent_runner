import { api, type FrontSummary } from "./api";
import { go } from "./route";
import { usePolling } from "./usePolling";

export const FRONT_STATE: Record<string, string> = {
  em_andamento: "em andamento",
  em_pausa: "em pausa",
  encerrada: "encerrada",
  erro: "erro",
};

export const PAUSE_LABEL: Record<string, string> = {
  pergunta: "pergunta",
  aprovacao_specs: "aprovação das specs",
  revisao_esgotada: "revisão esgotada",
  falha_etapa: "falha de etapa",
};

export function FrontTable({ fronts }: { fronts: FrontSummary[] }) {
  if (!fronts.length) return <p className="vazio">Nenhuma frente ainda.</p>;
  return (
    <table className="frentes">
      <thead><tr><th>Item</th><th>Estado</th><th>Etapa</th><th>Gasto</th></tr></thead>
      <tbody>
        {fronts.map((f) => (
          <tr key={f.thread_id} className={f.estado === "em_pausa" ? "linha--pausa" : ""}
            onClick={() => go({ tela: "frente", thread: f.thread_id })}>
            <td><strong>{f.titulo}</strong> <span className="sutil">{f.item_id} · {f.run_id}</span></td>
            <td>
              <span className={`selo selo--${f.estado}`}>{FRONT_STATE[f.estado]}</span>
              {f.pausa && <> · {PAUSE_LABEL[f.pausa] ?? f.pausa}</>}
              {f.estado_final && <> · {f.estado_final}</>}
            </td>
            <td>{f.etapa ?? "—"}</td>
            <td>US$ {f.gasto_usd.toFixed(4)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function FrontList() {
  const { data, error } = usePolling(api.fronts, 3000, true);
  return (
    <main className="pagina">
      <div className="cabecalho">
        <h1>Frentes</h1>
        <button onClick={() => go({ tela: "nova" })}>Nova frente</button>
      </div>
      {error && <p className="problema">{error}</p>}
      {data ? <FrontTable fronts={data} /> : !error && <p className="vazio">Carregando…</p>}
    </main>
  );
}
