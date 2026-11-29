import type { DiffData } from "./api";

export function ReportView({ report }: { report: { existe: boolean; markdown?: string } | null }) {
  if (!report) return <p className="vazio">Carregando…</p>;
  if (!report.existe) return <p className="vazio">O relatório é gravado quando a frente termina.</p>;
  return <pre className="artefato relatorio">{report.markdown}</pre>;
}

export function DiffView({ diff }: { diff: DiffData | null }) {
  if (!diff) return <p className="vazio">Carregando…</p>;
  if (!diff.disponivel) return <p className="vazio">Diff indisponível: {diff.motivo}</p>;
  if (!diff.arquivos.length) return <p className="vazio">A branch ainda não tem alterações.</p>;
  return (
    <div className="diff">
      <p className="sutil">{diff.branch} desde {diff.base}</p>
      {diff.truncado && <p className="recusada" role="alert">Diff grande demais: alguns arquivos aparecem sem o conteúdo.</p>}
      {diff.arquivos.map((f) => (
        <details key={f.arquivo} open={diff.arquivos.length <= 6}>
          <summary>
            {f.arquivo} <span className="add">+{f.adicionadas ?? "?"}</span> <span className="del">−{f.removidas ?? "?"}</span>
          </summary>
          {f.patch === null ? <p className="vazio">(conteúdo omitido)</p> : (
            <pre className="patch">
              {f.patch.split("\n").map((l, i) => (
                <span key={i} className={l.startsWith("+") ? "add" : l.startsWith("-") ? "del" : ""}>{l + "\n"}</span>
              ))}
            </pre>
          )}
        </details>
      ))}
    </div>
  );
}
