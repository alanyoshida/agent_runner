import { type FormEvent, useEffect, useState } from "react";

import { api } from "../api";

const ITEM_TEMPLATE = `---
id: item-1
title: Título do item
---

Descreva aqui o que o item pede.
`;

export function StartForm({ onStarted }: { onStarted: (threadId: string) => void }) {
  const [repos, setRepos] = useState<string[] | null>(null);
  const [repo, setRepo] = useState("");
  const [item, setItem] = useState(ITEM_TEMPLATE);
  const [summary, setSummary] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api.repos().then(
      (names) => {
        setRepos(names);
        setRepo((current) => current || names[0] || "");
      },
      (e: Error) => setError(e.message),
    );
  }, []);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const thread = await api.createThread();
      await api.start(thread.thread_id, { item, resumo_decisoes: summary, repositorio: repo });
      onStarted(thread.thread_id);
    } catch (e) {
      setError((e as Error).message); // o motivo da recusa, como o servidor informou
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="card start" onSubmit={submit} aria-labelledby="nova-frente">
      <h2 id="nova-frente">Nova frente</h2>
      <label>
        Repositório
        <select value={repo} onChange={(e) => setRepo(e.target.value)} required disabled={!repos?.length}>
          {(repos ?? []).map((name) => (
            <option key={name} value={name}>
              {name}
            </option>
          ))}
        </select>
      </label>
      {repos?.length === 0 && (
        <p className="hint">
          Nenhum repositório cadastrado. Quem administra o servidor cadastra em <code>factory/repos.toml</code>.
        </p>
      )}
      <label>
        Item do roadmap
        <textarea value={item} onChange={(e) => setItem(e.target.value)} rows={10} required spellCheck={false} />
      </label>
      <label>
        Resumo de decisões <span className="muted">(opcional)</span>
        <textarea value={summary} onChange={(e) => setSummary(e.target.value)} rows={5} />
      </label>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      <div className="actions">
        <button type="submit" className="primary" disabled={busy || !repo}>
          {busy ? "Iniciando…" : "Iniciar frente"}
        </button>
        <a href="#/">Cancelar</a>
      </div>
    </form>
  );
}
