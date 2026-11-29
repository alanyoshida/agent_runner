import { useState } from "react";
import type { AgentChat, ChatMessage, ProductChat } from "./api";

export const FOLD_AT = 800;

// Textos longos (ex.: o template do opsx-propose, ~16 KB) aparecem dobrados para não enterrar a conversa.
export function LongText({ text }: { text: string }) {
  const [open, setOpen] = useState(false);
  if (text.length <= FOLD_AT || open) return <div className="msg__texto">{text}</div>;
  return (
    <div className="msg__texto">
      {text.slice(0, FOLD_AT)}…{" "}
      <button className="link" onClick={() => setOpen(true)}>mostrar tudo ({Math.round(text.length / 1000)} mil caracteres)</button>
    </div>
  );
}

const SOURCE: Record<string, string> = {
  sandbox: "ao vivo (sandbox)",
  transcricao: "transcrição gravada",
  eventos: "reconstruída dos eventos",
  estado: "estado da frente",
};

function Message({ m, agent }: { m: ChatMessage; agent: string }) {
  return (
    <div className={`msg msg--${m.papel === "user" ? "frente" : "agente"}`}>
      <div className="msg__autor">{m.papel === "user" ? "Frente" : agent}</div>
      {m.partes.map((p, i) => {
        if (p.tipo === "texto") return <LongText key={i} text={p.texto} />;
        if (p.tipo === "ferramenta")
          return (
            <div key={i} className={`msg__ferramenta estado--${p.estado}`}>
              <span className="ferramenta">{p.ferramenta}</span> <code>{p.resumo}</code>
              {p.erro && <div className="erro">{p.erro}</div>}
            </div>
          );
        return (
          <div key={i} className="msg__pergunta">
            <strong>Pergunta pela ferramenta:</strong>
            <ul>{p.perguntas.map((q, j) => <li key={j}>{q.pergunta} <em>({q.opcoes.join(" / ")})</em></li>)}</ul>
          </div>
        );
      })}
    </div>
  );
}

export function AgentChatView({ chat, agent }: { chat: AgentChat | null; agent: string }) {
  if (!chat) return <p className="vazio">Carregando…</p>;
  if (!chat.mensagens.length) return <p className="vazio">Nenhuma mensagem ainda.</p>;
  return (
    <div className="chat">
      {chat.fonte && <p className="fonte">Fonte: {SOURCE[chat.fonte] ?? chat.fonte}</p>}
      {chat.mensagens.map((m) => <Message key={m.id} m={m} agent={agent} />)}
    </div>
  );
}

export function ProductChatView({ chat }: { chat: ProductChat | null }) {
  if (!chat) return <p className="vazio">Carregando…</p>;
  const nothing = !chat.perguntas.length && !chat.em_curso.length && !chat.prerevisao;
  if (nothing) return <p className="vazio">O Agente de Produto ainda não atuou nesta frente.</p>;
  return (
    <div className="chat">
      {chat.em_curso.length > 0 && (
        <section>
          <h4>Perguntas em curso</h4>
          {chat.em_curso.map((q, i) => (
            <div key={i} className="msg msg--agente">
              <div className="msg__autor">Dev pergunta</div>
              <div className="msg__texto">{q.pergunta}</div>
              <div className="msg__texto">
                {q.acao === "responder" ? <>Produto responde: <strong>{(q.resposta ?? []).join("; ")}</strong> — {q.fonte}: “{q.citacao}”</>
                  : <>Produto escala: {q.motivo}</>}
              </div>
            </div>
          ))}
        </section>
      )}
      {chat.perguntas.length > 0 && (
        <section>
          <h4>Perguntas respondidas</h4>
          {chat.perguntas.map((q, i) => (
            <div key={i} className="msg msg--agente">
              <div className="msg__autor">{q.etapa}: {q.pergunta}</div>
              <div className="msg__texto">
                <strong>{(q.resposta ?? []).join("; ")}</strong> — {q.origem}
                {q.fonte && <> (fonte: {q.fonte}: “{q.citacao}”)</>}
              </div>
            </div>
          ))}
        </section>
      )}
      {chat.prerevisao && (
        <section>
          <h4>Pré-revisão: {chat.prerevisao.verdict}</h4>
          {chat.prerevisao.cause && <p className="motivo">{chat.prerevisao.cause}</p>}
          <ul>{chat.prerevisao.divergences.map((d, i) => <li key={i}><strong>{d.tipo}</strong>: {d.trecho}</li>)}</ul>
        </section>
      )}
    </div>
  );
}
