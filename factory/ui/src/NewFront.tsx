import { useState } from "react";
import { api } from "./api";
import { go } from "./route";

const EXAMPLE = "---\nid: item-1\ntitle: Título do item\n---\n\nDescrição do que precisa ser feito.\n";

export function NewFront({ start = api.start }: { start?: typeof api.start }) {
  const [item, setItem] = useState(EXAMPLE);
  const [resumo, setResumo] = useState("");
  const [repo, setRepo] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setProblem(null);
    try {
      const { thread_id } = await start(item, resumo, repo);
      go({ tela: "frente", thread: thread_id });
    } catch (err) {
      setProblem(err instanceof Error ? err.message : String(err));
      setBusy(false);
    }
  };

  return (
    <main className="pagina">
      <h1>Nova frente</h1>
      <form className="form" onSubmit={submit}>
        <label>Item de roadmap (Markdown com front matter <code>title</code>)
          <textarea rows={10} value={item} onChange={(e) => setItem(e.target.value)} required />
        </label>
        <label>Resumo de decisões do explore (opcional)
          <textarea rows={6} value={resumo} onChange={(e) => setResumo(e.target.value)} />
        </label>
        <label>Repositório-alvo (caminho local, git com OpenSpec)
          <input value={repo} onChange={(e) => setRepo(e.target.value)} placeholder="/caminho/do/repositorio" required />
        </label>
        {problem && <p className="problema" role="alert">{problem}</p>}
        <button type="submit" disabled={busy}>Iniciar frente</button>
      </form>
    </main>
  );
}
