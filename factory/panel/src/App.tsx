import { useEffect, useState } from "react";

import { api } from "./api";
import { Inbox } from "./components/Inbox";
import { RunList } from "./components/RunList";
import { RunView } from "./components/RunView";
import { StartForm } from "./components/StartForm";
import { navigate, useHashRoute } from "./hooks";
import type { Me } from "./types";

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

  const thread = route.match(/^\/t\/([\w-]+)$/)?.[1];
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
          <a href="#/nova" aria-current={route === "/nova" ? "page" : undefined}>
            Nova frente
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
        {thread ? (
          <RunView key={thread} threadId={thread} />
        ) : route === "/nova" ? (
          <StartForm onStarted={(id) => navigate(`/t/${id}`)} />
        ) : (
          <div className="home">
            <Inbox />
            <RunList />
          </div>
        )}
      </main>
    </div>
  );
}
