import { type FormEvent, useEffect, useState } from "react";

import { api } from "../api";
import { addresses } from "../format";
import type { AgentInfo, CidrSummary, FlowParameter } from "../types";

const ITEM_TEMPLATE = `---
id: item-1
title: Título do item
---

Descreva aqui o que o item pede.
`;

const FRENTE = "frente";

/**
 * Início de uma execução: a frente da fábrica (item, resumo e repositório) ou um Run de um template de fluxo,
 * com o formulário gerado a partir dos parâmetros que o template declara.
 */
export function StartForm({ onStarted, initial }: { onStarted: (threadId: string) => void; initial?: string }) {
  const [flows, setFlows] = useState<AgentInfo[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [target, setTarget] = useState(initial ?? FRENTE);

  useEffect(() => {
    api.agents().then(
      (all) => setFlows(all.filter((a) => a.metadata.kind === "flow")),
      () => setFlows([]),
    ).finally(() => setLoaded(true));
  }, []);

  const flow = flows.find((f) => f.agent_id === target);
  let content;
  if (target === FRENTE) content = <FrenteForm onStarted={onStarted} />;
  else if (!loaded) content = <p className="empty">Carregando…</p>;
  else if (!flow) content = <p className="error">O template {target} não existe no catálogo.</p>;
  else content = <FlowStartForm key={flow.agent_id} flow={flow} onStarted={onStarted} />;
  return (
    <div className="start-wrap">
      {flows.length > 0 && (
        <label className="card start-target">
          O que iniciar
          <select value={target} onChange={(e) => setTarget(e.target.value)}>
            <option value={FRENTE}>Frente de trabalho (fábrica de software)</option>
            {flows.map((f) => (
              <option key={f.agent_id} value={f.agent_id}>
                {f.agent_id} v{f.metadata.version}
              </option>
            ))}
          </select>
        </label>
      )}
      {content}
    </div>
  );
}

function FrenteForm({ onStarted }: { onStarted: (threadId: string) => void }) {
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

type Values = Record<string, string | boolean>;

function initialValues(params: FlowParameter[]): Values {
  return Object.fromEntries(
    params.map((p) => [p.name, p.type === "boolean" ? p.default === true : p.default === null || p.default === undefined ? "" : String(p.default)]),
  );
}

/** Os argumentos do Run, no tipo que o servidor confere. Campos vazios ficam de fora (o padrão vale). */
export function flowArguments(params: FlowParameter[], values: Values): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const p of params) {
    const value = values[p.name];
    if (p.type === "boolean") out[p.name] = value === true;
    else if (typeof value === "string" && value.trim() !== "") out[p.name] = p.type === "number" ? Number(value) : value.trim();
  }
  return out;
}

function CidrHint({ value }: { value: string }) {
  const [summary, setSummary] = useState<CidrSummary | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  useEffect(() => {
    setSummary(null);
    setProblem(null);
    if (!value.trim()) return;
    const timer = setTimeout(() => {
      api.cidr(value.trim()).then(setSummary, (e: Error) => setProblem(e.message));
    }, 250);
    return () => clearTimeout(timer);
  }, [value]);
  if (problem) return <span className="error small">{problem}</span>;
  if (!summary) return null;
  return (
    <span className="hint small" aria-live="polite">
      {summary.cidr}: {addresses(summary.addresses)}
      {summary.excluded_inside.length > 0 && ` · bloqueados mesmo dentro dele: ${summary.excluded_inside.join(", ")}`}
    </span>
  );
}

export function FlowStartForm({ flow, onStarted }: { flow: AgentInfo; onStarted: (threadId: string) => void }) {
  const params = flow.metadata.parameters ?? [];
  const [values, setValues] = useState<Values>(() => initialValues(params));
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const thread = await api.createThread();
      await api.startFlow(thread.thread_id, flow.agent_id, flowArguments(params, values));
      onStarted(thread.thread_id);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const set = (name: string, value: string | boolean) => setValues((v) => ({ ...v, [name]: value }));
  return (
    <form className="card start" onSubmit={submit} aria-labelledby="novo-run">
      <h2 id="novo-run">
        Novo Run: {flow.agent_id} <span className="muted">v{flow.metadata.version}</span>
      </h2>
      {flow.description && <p className="muted">{flow.description}</p>}
      {params.length === 0 && <p className="hint">Este template não recebe parâmetros.</p>}
      {params.map((p) => {
        const id = `param-${p.name}`;
        const note = p.required ? " (obrigatório)" : " (opcional)";
        if (p.type === "boolean") {
          return (
            <label key={p.name} className="option" htmlFor={id}>
              <input id={id} type="checkbox" checked={values[p.name] === true} onChange={(e) => set(p.name, e.target.checked)} />
              {p.name}
              {p.description && <span className="muted small"> — {p.description}</span>}
            </label>
          );
        }
        return (
          <label key={p.name} htmlFor={id}>
            {p.name}
            <span className="muted">{note}</span>
            {p.description && <span className="muted small"> — {p.description}</span>}
            <input
              id={id}
              type={p.type === "number" ? "number" : "text"}
              value={String(values[p.name] ?? "")}
              required={p.required && (p.default === null || p.default === undefined)}
              placeholder={p.type === "cidr" ? "192.168.10.0/24" : undefined}
              spellCheck={false}
              onChange={(e) => set(p.name, e.target.value)}
            />
            {p.type === "cidr" && <CidrHint value={String(values[p.name] ?? "")} />}
          </label>
        );
      })}
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      <div className="actions">
        <button type="submit" className="primary" disabled={busy}>
          {busy ? "Iniciando…" : "Iniciar Run"}
        </button>
        <a href="#/">Cancelar</a>
      </div>
    </form>
  );
}
