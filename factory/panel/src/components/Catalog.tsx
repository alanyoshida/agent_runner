// Catálogo de fluxos no painel (spec operator-panel): templates com desenho, YAML e versões; importação de YAML
// com os erros pelo caminho do campo; agentes editados por formulário, com o histórico de versões e o autor.

import { type ChangeEvent, type FormEvent, useEffect, useState } from "react";

import { ApiError, api, catalog } from "../api";
import { ago } from "../format";
import { usePolling } from "../hooks";
import type { CatalogDocument, CatalogVersion, DocumentError, GraphStructure } from "../types";
import { GraphView } from "./GraphView";

const LIST_MS = 8000;

/** O erro de uma gravação: a mensagem e, quando o servidor recusou o documento, cada erro com o caminho. */
export function DocErrors({ error }: { error: unknown }) {
  if (!error) return null;
  const details = error instanceof ApiError ? (error.details.errors as DocumentError[] | undefined) : undefined;
  return (
    <div className="error" role="alert">
      {details?.length ? <p>O documento foi recusado:</p> : <p>{(error as Error).message}</p>}
      {details?.length ? (
        <ul className="doc-errors">
          {details.map((e, i) => (
            <li key={i}>
              <code>{e.path || "(documento)"}</code>: {e.message}
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

function Versions({ versions, current, href }: { versions: CatalogVersion[]; current?: number; href: (v: number) => string }) {
  return (
    <ul className="versions" aria-label="Histórico de versões">
      {versions.map((v) => (
        <li key={v.version}>
          {v.version === current ? <strong>v{v.version}</strong> : <a href={href(v.version)}>v{v.version}</a>}
          <span>por {v.created_by}</span>
          <span className="muted small">{ago(v.created_at)}</span>
        </li>
      ))}
    </ul>
  );
}

// --- templates ---------------------------------------------------------------------------------------
export function TemplatesPage() {
  const { data, error } = usePolling(() => catalog.list("templates"), LIST_MS);
  return (
    <section className="catalog" aria-labelledby="fluxos">
      <div className="section-head">
        <h2 id="fluxos">Templates de fluxo</h2>
        <a className="button" href="#/fluxos/novo">
          Importar template
        </a>
      </div>
      {error && <p className="error">{error}</p>}
      {data && data.length === 0 && <p className="empty">Nenhum template ainda. Importe um YAML em “Importar template”.</p>}
      {data && data.length > 0 && (
        <table className="runs">
          <thead>
            <tr>
              <th>Template</th>
              <th>Versão</th>
              <th>Última gravação</th>
            </tr>
          </thead>
          <tbody>
            {data.map((t) => (
              <tr key={t.name}>
                <td>
                  <a href={`#/fluxos/${t.name}`}>{t.name}</a>
                  {t.description && <div className="muted small">{t.description}</div>}
                </td>
                <td>v{t.version}</td>
                <td className="muted">
                  {t.updated_by} · {ago(t.updated_at)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

export function TemplatePage({ name, version }: { name: string; version?: number }) {
  const [doc, setDoc] = useState<CatalogDocument | null>(null);
  const [structure, setStructure] = useState<GraphStructure | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    setDoc(null);
    setStructure(null);
    catalog.get("templates", name, version).then(
      (d) => {
        setDoc(d);
        api.graph(name, d.version).then(setStructure, () => undefined);
      },
      (e: Error) => setError(e.message),
    );
  }, [name, version]);
  if (error) return <p className="error">{error}</p>;
  if (!doc) return <p className="empty">Carregando…</p>;
  const isCurrent = doc.version === doc.current_version;
  return (
    <div className="catalog">
      <header className="run-head">
        <div>
          <a href="#/fluxos" className="back">
            ← Templates
          </a>
          <h2>
            {doc.name} <span className="muted">v{doc.version}</span>
          </h2>
          <p className="muted">
            {doc.document.metadata?.description ?? ""} {isCurrent ? "· versão atual" : `· a atual é a v${doc.current_version}`}
          </p>
        </div>
        <div className="actions">
          <a className="button" href={catalog.exportPath("templates", doc.name, doc.version)} download>
            Exportar YAML
          </a>
          {isCurrent && (
            <a className="button primary" href={`#/nova/${doc.name}`}>
              Iniciar Run
            </a>
          )}
        </div>
      </header>
      <div className="catalog-grid">
        <div className="run-graph">
          {structure ? (
            <GraphView structure={structure} states={{}} label={`Desenho das tarefas de ${doc.name} v${doc.version}`} />
          ) : (
            <p className="empty">Carregando o desenho…</p>
          )}
        </div>
        <div className="card">
          <h3>Versões</h3>
          <Versions versions={doc.versions} current={doc.version} href={(v) => `#/fluxos/${doc.name}/v/${v}`} />
          <h3>Documento</h3>
          <pre className="yaml" aria-label={`YAML de ${doc.name} v${doc.version}`}>
            {doc.yaml}
          </pre>
        </div>
      </div>
    </div>
  );
}

export function TemplateImport({ onSaved }: { onSaved: (name: string) => void }) {
  const [text, setText] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);

  async function file(event: ChangeEvent<HTMLInputElement>) {
    const chosen = event.target.files?.[0];
    if (chosen) setText(await chosen.text());
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setNote(null);
    try {
      const saved = await catalog.saveYaml("templates", text);
      if (!saved.changed) setNote(`Nada mudou: o conteúdo é igual ao da v${saved.version}.`);
      onSaved(saved.name);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="card start" onSubmit={submit} aria-labelledby="importar">
      <h2 id="importar">Importar template</h2>
      <p className="muted">Cole o YAML de um FlowTemplate ou escolha um arquivo. O servidor confere o documento inteiro antes de gravar.</p>
      <label>
        Arquivo <span className="muted">(opcional)</span>
        <input type="file" accept=".yaml,.yml,.json" onChange={file} />
      </label>
      <label>
        Documento
        <textarea value={text} onChange={(e) => setText(e.target.value)} rows={18} required spellCheck={false} className="code" />
      </label>
      <DocErrors error={error} />
      {note && <p className="hint">{note}</p>}
      <div className="actions">
        <button type="submit" className="primary" disabled={busy || !text.trim()}>
          {busy ? "Gravando…" : "Gravar"}
        </button>
        <a href="#/fluxos">Cancelar</a>
      </div>
    </form>
  );
}

// --- agentes -----------------------------------------------------------------------------------------
export function AgentsPage() {
  const { data, error } = usePolling(() => catalog.list("agents"), LIST_MS);
  return (
    <section className="catalog" aria-labelledby="agentes">
      <div className="section-head">
        <h2 id="agentes">Agentes</h2>
        <a className="button" href="#/agentes/novo">
          Novo agente
        </a>
      </div>
      {error && <p className="error">{error}</p>}
      {data && data.length === 0 && <p className="empty">Nenhum agente ainda.</p>}
      {data && data.length > 0 && (
        <table className="runs">
          <thead>
            <tr>
              <th>Agente</th>
              <th>Versão</th>
              <th>Última gravação</th>
            </tr>
          </thead>
          <tbody>
            {data.map((a) => (
              <tr key={a.name}>
                <td>
                  <a href={`#/agentes/${a.name}`}>{a.name}</a>
                  {a.description && <div className="muted small">{a.description}</div>}
                </td>
                <td>v{a.version}</td>
                <td className="muted">
                  {a.updated_by} · {ago(a.updated_at)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

const TOOLS = ["read", "edit", "glob", "grep", "list", "bash", "webfetch"] as const;
type Tool = (typeof TOOLS)[number];
const TOOL_LABEL: Record<Tool, string> = {
  read: "ler arquivos", edit: "editar arquivos", glob: "procurar arquivos", grep: "procurar texto",
  list: "listar pastas", bash: "rodar comandos (bash)", webfetch: "buscar páginas da web",
};

export interface AgentFormValues {
  name: string;
  description: string;
  model: string;
  budgetUsd: string;
  systemPrompt: string;
  tools: Record<Tool, boolean>;
  outputSchema: string;
}

const EMPTY_AGENT: AgentFormValues = {
  name: "", description: "", model: "", budgetUsd: "0.5", systemPrompt: "", outputSchema: "",
  tools: { read: true, edit: true, glob: true, grep: true, list: true, bash: true, webfetch: false },
};

export function agentValues(doc: Record<string, any>): AgentFormValues {
  const spec = doc.spec ?? {};
  const tools = Object.fromEntries(TOOLS.map((t) => [t, (spec.tools?.[t] ?? (t === "webfetch" ? "deny" : "allow")) === "allow"])) as Record<Tool, boolean>;
  return {
    name: doc.metadata?.name ?? "", description: doc.metadata?.description ?? "", model: spec.model ?? "",
    budgetUsd: String(spec.budgetUsd ?? ""), systemPrompt: spec.systemPrompt ?? "", tools,
    outputSchema: spec.output?.schema ? JSON.stringify(spec.output.schema, null, 2) : "",
  };
}

/** O documento Agent montado a partir do formulário. Um esquema de saída que não é JSON vira erro local. */
export function agentDocument(v: AgentFormValues): Record<string, unknown> {
  const spec: Record<string, unknown> = {
    model: v.model.trim(), budgetUsd: Number(v.budgetUsd), systemPrompt: v.systemPrompt,
    tools: Object.fromEntries(TOOLS.map((t) => [t, v.tools[t] ? "allow" : "deny"])),
  };
  if (v.outputSchema.trim()) {
    let schema: unknown;
    try {
      schema = JSON.parse(v.outputSchema);
    } catch {
      throw new Error("O esquema de saída precisa ser um JSON válido.");
    }
    spec.output = { schema };
  }
  return { apiVersion: "orcstrator/v1alpha1", kind: "Agent",
           metadata: { name: v.name.trim(), ...(v.description.trim() ? { description: v.description.trim() } : {}) }, spec };
}

export function AgentEditor({ name, onSaved }: { name?: string; onSaved: (name: string) => void }) {
  const [values, setValues] = useState<AgentFormValues>(EMPTY_AGENT);
  const [versions, setVersions] = useState<CatalogVersion[]>([]);
  const [current, setCurrent] = useState<number | undefined>();
  const [loading, setLoading] = useState(!!name);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);

  function load(agent: string) {
    return catalog.get("agents", agent).then((d) => {
      setValues(agentValues(d.document));
      setVersions(d.versions);
      setCurrent(d.version);
    });
  }

  useEffect(() => {
    if (!name) return;
    setLoading(true);
    load(name).then(() => setLoading(false), (e) => (setError(e), setLoading(false)));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [name]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setNote(null);
    try {
      const saved = await catalog.saveDocument("agents", agentDocument(values));
      setNote(saved.changed ? `Gravado como v${saved.version}.` : `Nada mudou: o conteúdo é igual ao da v${saved.version}.`);
      await load(saved.name);
      onSaved(saved.name);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }

  if (loading) return <p className="empty">Carregando…</p>;
  const set = <K extends keyof AgentFormValues>(key: K, value: AgentFormValues[K]) => setValues((v) => ({ ...v, [key]: value }));
  return (
    <div className="catalog-grid">
      <form className="card start" onSubmit={submit} aria-labelledby="agente">
        <a href="#/agentes" className="back">
          ← Agentes
        </a>
        <h2 id="agente">{name ? `Agente ${name}` : "Novo agente"}</h2>
        {!name && (
          <label>
            Nome <span className="muted">(kebab-case, como recon-scanner)</span>
            <input value={values.name} onChange={(e) => set("name", e.target.value)} required spellCheck={false} />
          </label>
        )}
        <label>
          Descrição <span className="muted">(opcional)</span>
          <input value={values.description} onChange={(e) => set("description", e.target.value)} />
        </label>
        <label>
          System prompt
          <textarea value={values.systemPrompt} onChange={(e) => set("systemPrompt", e.target.value)} rows={12} required />
        </label>
        <label>
          Modelo <span className="muted">(nome do modelo no gateway)</span>
          <input value={values.model} onChange={(e) => set("model", e.target.value)} required spellCheck={false} />
        </label>
        <label>
          Orçamento por Run (US$)
          <input type="number" step="0.01" min="0.01" value={values.budgetUsd} onChange={(e) => set("budgetUsd", e.target.value)} required />
        </label>
        <fieldset>
          <legend>Ferramentas permitidas</legend>
          <div className="tools-grid">
            {TOOLS.map((t) => (
              <label key={t} className="option">
                <input type="checkbox" checked={values.tools[t]} onChange={(e) => set("tools", { ...values.tools, [t]: e.target.checked })} />
                {TOOL_LABEL[t]}
              </label>
            ))}
          </div>
        </fieldset>
        <label>
          Esquema de saída padrão <span className="muted">(JSON Schema, opcional)</span>
          <textarea value={values.outputSchema} onChange={(e) => set("outputSchema", e.target.value)} rows={5} spellCheck={false} className="code" />
        </label>
        <DocErrors error={error} />
        {note && <p className="hint" role="status">{note}</p>}
        <div className="actions">
          <button type="submit" className="primary" disabled={busy}>
            {busy ? "Gravando…" : "Gravar"}
          </button>
        </div>
      </form>
      {versions.length > 0 && (
        <section className="card" aria-labelledby="historico">
          <h3 id="historico">Histórico</h3>
          <Versions versions={versions} current={current} href={() => `#/agentes/${values.name}`} />
        </section>
      )}
    </div>
  );
}
