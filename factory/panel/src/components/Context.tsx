// Mostra o `contexto` de uma interrupção sem conhecer o tipo dela: textos longos viram blocos
// recolhíveis, listas e objetos são percorridos. O conteúdo é sempre tratado como texto, nunca como HTML.

const LABEL: Record<string, string> = {
  change: "Change",
  pasta: "Pasta",
  artefatos: "Artefatos",
  proposal: "Proposal",
  specs: "Specs",
  prerevisao: "Pré-revisão do Agente de Produto",
  verdict: "Veredito",
  cause: "Motivo da indisponibilidade",
  divergences: "Divergências",
  tipo: "Tipo",
  trecho: "Trecho",
  referencia: "Referência",
  etapa: "Etapa",
  perguntas: "Perguntas",
  resultado: "Resultado",
  causa: "Causa",
  orcamento_esgotado: "Orçamento esgotado",
  workspace: "Workspace",
  voltas: "Voltas de revisão",
  achados: "Achados",
  situacao: "Situação",
  resposta: "Resposta",
  fonte: "Fonte",
  citacao: "Citação",
  motivo_escalada: "Motivo da escalada",
  pergunta: "Pergunta",
  opcoes: "Opções",
  aceita_texto_livre: "Aceita texto livre",
  numero: "Número",
  tarefa: "Tarefa",
  resumo: "Resumo",
  falhas: "Falhas",
  item: "Item",
  escopo_de_rede: "Escopo de rede",
  cidr: "CIDR",
  enderecos: "Endereços",
  excluidos: "Bloqueados mesmo dentro do escopo",
};

function label(key: string): string {
  return LABEL[key] ?? key.replace(/_/g, " ");
}

function isLong(text: string): boolean {
  return text.length > 160 || text.includes("\n");
}

function Value({ name, value, open }: { name: string; value: unknown; open: boolean }) {
  if (value === null || value === undefined || value === "") return <span className="muted">—</span>;
  if (typeof value === "boolean") return <>{value ? "sim" : "não"}</>;
  if (typeof value === "number") return <>{value}</>;
  if (typeof value === "string") {
    if (!isLong(value)) return <>{value}</>;
    return (
      <details open={open}>
        <summary>{label(name)}</summary>
        <pre>{value}</pre>
      </details>
    );
  }
  if (Array.isArray(value)) {
    if (value.length === 0) return <span className="muted">nenhum</span>;
    if (value.every((v) => typeof v === "string" && !isLong(v))) return <>{value.join(", ")}</>;
    return (
      <ol className="ctx-list">
        {value.map((v, i) => (
          <li key={i}>
            <Value name={name} value={v} open={open} />
          </li>
        ))}
      </ol>
    );
  }
  return <Fields data={value as Record<string, unknown>} open={false} />;
}

function Fields({ data, open }: { data: Record<string, unknown>; open: boolean }) {
  return (
    <dl className="ctx">
      {Object.entries(data).map(([key, value]) => {
        const collapsible = typeof value === "string" && isLong(value);
        return (
          <div key={key} className={collapsible ? "ctx-block" : undefined}>
            {!collapsible && <dt>{label(key)}</dt>}
            <dd>
              <Value name={key} value={value} open={open && key === "proposal"} />
            </dd>
          </div>
        );
      })}
    </dl>
  );
}

export function Context({ data }: { data: Record<string, unknown> }) {
  return <Fields data={data} open />;
}
