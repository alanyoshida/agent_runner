import { useEffect, useState } from "react";

import { api } from "./api";
import { AgentEditor, AgentsPage, TemplateImport, TemplatePage, TemplatesPage } from "./components/Catalog";
import { Inbox } from "./components/Inbox";
import { RunList } from "./components/RunList";
import { RunView } from "./components/RunView";
import { StartForm } from "./components/StartForm";
import { navigate, useHashRoute } from "./hooks";
import type { Me } from "./types";

function Page({ route }: { route: string }) {
  const thread = route.match(/^\/t\/([\w-]+)$/)?.[1];
  if (thread) return <RunView key={thread} threadId={thread} />;
  const start = route.match(/^\/nova(?:\/([\w-]+))?$/);
  if (start) return <StartForm key={start[1] ?? ""} initial={start[1]} onStarted={(id) => navigate(`/t/${id}`)} />;
  if (route === "/fluxos") return <TemplatesPage />;
  if (route === "/fluxos/novo") return <TemplateImport onSaved={(name) => navigate(`/fluxos/${name}`)} />;
  const template = route.match(/^\/fluxos\/([\w-]+)(?:\/v\/(\d+))?$/);
  if (template) return <TemplatePage key={route} name={template[1]} version={template[2] ? Number(template[2]) : undefined} />;
  if (route === "/agentes") return <AgentsPage />;
  if (route === "/agentes/novo") return <AgentEditor onSaved={(name) => navigate(`/agentes/${name}`)} />;
  const agent = route.match(/^\/agentes\/([\w-]+)$/)?.[1];
  if (agent) return <AgentEditor key={agent} name={agent} onSaved={() => undefined} />;
  return (
    <div className="home">
      <Inbox />
      <RunList />
    </div>
  );
}

export function App() {
  const route = useHashRoute();
  const [me, setMe] = useState<Me | null>(null);

  useEffect(() => {
    api.me().then(setMe, () => undefined);
  }, []);

  async function logout() {
    const out = await api.logout();
    window.location.assign(out.sso_logout_url ?? "/auth/logged-out");
  }

  const section = route.split("/")[1] ?? "";
  return (
    <div className="shell">
      <header className="topbar">
        <a className="brand" href="#/">
          Fábrica <span>execuções</span>
        </a>
        <nav>
          <a href="#/" aria-current={route === "/" ? "page" : undefined}>
            Execuções
          </a>
          <a href="#/nova" aria-current={section === "nova" ? "page" : undefined}>
            Nova execução
          </a>
          <a href="#/fluxos" aria-current={section === "fluxos" ? "page" : undefined}>
            Templates
          </a>
          <a href="#/agentes" aria-current={section === "agentes" ? "page" : undefined}>
            Agentes
          </a>
        </nav>
        <div className="who">
          {me && <span title={me.roles.join(", ")}>{me.username}</span>}
          <button type="button" className="link" onClick={logout}>
            Sair
          </button>
        </div>
      </header>
      <main>
        <Page route={route} />
      </main>
    </div>
  );
}
