import { useEffect, useState } from "react";
import { api, type FrontDetail, type GraphData, type NodeState, type Role } from "./api";
import { AgentChatView, ProductChatView } from "./Chat";
import { FRONT_STATE, PAUSE_LABEL } from "./FrontList";
import { GraphPanel } from "./GraphPanel";
import { InterruptPanel } from "./InterruptForms";
import { tabForNode, type Tab } from "./layout";
import { DiffView, ReportView } from "./Panels";
import { go } from "./route";
import { usePolling } from "./usePolling";

const TABS: { id: Tab; label: string }[] = [
  { id: "pausa", label: "Pausa" },
  { id: "dev", label: "Dev" },
  { id: "revisor", label: "Revisor" },
  { id: "produto", label: "Produto" },
  { id: "relatorio", label: "Relatório" },
  { id: "diff", label: "Diff" },
];

export function FrontHeader({ d }: { d: FrontDetail }) {
  const total = Object.values(d.gasto ?? {}).reduce((a, b) => a + b, 0);
  return (
    <div className="cabecalho-frente">
      <h1>{d.titulo}</h1>
      <p>
        <span className={`selo selo--${d.estado}`}>{FRONT_STATE[d.estado]}</span>
        {d.pausa && <> · {PAUSE_LABEL[d.pausa] ?? d.pausa}</>}
        {d.estado_final && <> · {d.estado_final}</>}
        {" · "}etapa {d.etapa ?? "—"} · change {d.change ?? "—"} · US$ {total.toFixed(4)}
      </p>
      {d.causa && <p className="motivo">{d.causa}</p>}
      {d.erro && <p className="problema">Erro na execução: {d.erro}</p>}
    </div>
  );
}

function Tabs({ tab, setTab, hasPause }: { tab: Tab; setTab: (t: Tab) => void; hasPause: boolean }) {
  return (
    <div className="abas" role="tablist">
      {TABS.filter((t) => t.id !== "pausa" || hasPause).map((t) => (
        <button key={t.id} role="tab" aria-selected={tab === t.id} className={tab === t.id ? "ativa" : ""}
          onClick={() => setTab(t.id)}>
          {t.label}{t.id === "pausa" && " ●"}
        </button>
      ))}
    </div>
  );
}

function SidePanel({ id, d, tab }: { id: string; d: FrontDetail; tab: Tab }) {
  const live = d.estado !== "encerrada";
  const rounds = d.sessoes.revisor;
  const [round, setRound] = useState<number | null>(null);
  const shownRound = round ?? rounds[rounds.length - 1] ?? null;
  const dev = usePolling(() => api.chat(id, "dev"), 2000, live && tab === "dev", [id, tab]);
  const rev = usePolling(() => (shownRound ? api.chat(id, `revisor-${shownRound}`) : Promise.resolve(null)),
    2000, live && tab === "revisor", [id, tab, shownRound]);
  const prod = usePolling(() => api.productChat(id), 2000, live && tab === "produto", [id, tab]);
  const report = usePolling(() => api.report(id), 5000, live && tab === "relatorio", [id, tab]);
  const diff = usePolling(() => api.diff(id), 5000, live && tab === "diff", [id, tab]);

  if (tab === "pausa" && d.interrupcao)
    return <InterruptPanel key={d.interrupcao.no} interrupt={d.interrupcao} send={async (v) => { await api.answer(id, v); }} />;
  if (tab === "dev") return <AgentChatView chat={dev.data} agent="Dev" />;
  if (tab === "revisor")
    return (
      <>
        {rounds.length > 0 ? (
          <label className="seletor">Volta{" "}
            <select value={shownRound ?? ""} onChange={(e) => setRound(Number(e.target.value))}>
              {rounds.map((r) => <option key={r} value={r}>{r}</option>)}
            </select>
          </label>
        ) : <p className="vazio">Ainda não houve revisão.</p>}
        {shownRound && <AgentChatView chat={rev.data} agent={`Revisor (volta ${shownRound})`} />}
      </>
    );
  if (tab === "produto") return <ProductChatView chat={prod.data} />;
  if (tab === "relatorio") return <ReportView report={report.data} />;
  if (tab === "diff") return <DiffView diff={diff.data} />;
  return <p className="vazio">Nada pendente.</p>;
}

export function FrontView({ id }: { id: string }) {
  const [tab, setTab] = useState<Tab>("dev");
  const graph = usePolling<GraphData>(api.graph, 60_000, false, []);
  const [ended, setEnded] = useState(false);
  const detail = usePolling(() => api.front(id), 1500, !ended, [id]);
  const d = detail.data;

  useEffect(() => {
    if (d?.estado === "encerrada") setEnded(true);
  }, [d?.estado]);
  // Uma pausa nova abre a aba dela; quando a pausa acaba, volta para o Dev.
  const pauseKey = d?.interrupcao ? `${d.interrupcao.no}:${d.interrupcao.tipo}` : null;
  useEffect(() => {
    if (pauseKey) setTab("pausa");
    else setTab((t) => (t === "pausa" ? "dev" : t));
  }, [pauseKey]);

  const onNode = (_: string, role: Role, state: NodeState | undefined) => {
    const t = tabForNode(role, state);
    if (t) setTab(t);
  };

  return (
    <main className="pagina pagina--frente">
      <p><a href="#/" onClick={(e) => { e.preventDefault(); go({ tela: "lista" }); }}>← Frentes</a></p>
      {detail.error && <p className="problema">{detail.error}</p>}
      {!d ? <p className="vazio">Carregando…</p> : (
        <>
          <FrontHeader d={d} />
          <div className="frente">
            {graph.data ? <GraphPanel graph={graph.data} states={d.nos} onNode={onNode} /> : <div className="grafo vazio">Carregando o grafo…</div>}
            <aside className="lateral">
              <Tabs tab={tab} setTab={setTab} hasPause={!!d.interrupcao} />
              <div className="conteudo-aba"><SidePanel id={id} d={d} tab={tab} /></div>
            </aside>
          </div>
        </>
      )}
    </main>
  );
}
