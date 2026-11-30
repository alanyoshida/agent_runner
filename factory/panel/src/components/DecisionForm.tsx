import { type FormEvent, useState } from "react";

import { buildResponse, emptyValue, type FieldValue, type FormValues, missingFields } from "../form";
import { kindLabel } from "../format";
import type { Action, Field, InterruptPayload } from "../types";
import { Context } from "./Context";

export interface DecisionDraft {
  actionId: string | null;
  values: FormValues;
}

export const emptyDraft: DecisionDraft = { actionId: null, values: {} };

function FieldInput({ field, value, onChange }: { field: Field; value: FieldValue; onChange: (v: FieldValue) => void }) {
  const id = `campo-${field.nome}`;
  const required = field.obrigatorio ? " (obrigatório)" : " (opcional)";
  if (field.tipo === "texto") {
    return (
      <label htmlFor={id}>
        {field.rotulo}
        <span className="muted">{required}</span>
        <textarea id={id} rows={3} value={value.texto} onChange={(e) => onChange({ ...value, texto: e.target.value })} />
      </label>
    );
  }
  const multiple = field.tipo === "multipla";
  const toggle = (option: string) =>
    onChange({
      ...value,
      opcoes: multiple
        ? value.opcoes.includes(option)
          ? value.opcoes.filter((o) => o !== option)
          : [...value.opcoes, option]
        : [option],
      // Numa escolha única, marcar uma opção troca o texto livre por ela.
      texto: multiple ? value.texto : "",
    });
  return (
    <fieldset>
      <legend>
        {field.rotulo}
        <span className="muted">{required}</span>
      </legend>
      {(field.opcoes ?? []).map((option) => (
        <label key={option} className="option">
          <input
            type={multiple ? "checkbox" : "radio"}
            name={id}
            checked={value.opcoes.includes(option)}
            onChange={() => toggle(option)}
          />
          {option}
        </label>
      ))}
      {field.texto_livre !== false && (
        <label htmlFor={`${id}-livre`} className="free">
          Outra resposta
          <input
            id={`${id}-livre`}
            type="text"
            value={value.texto}
            onChange={(e) => onChange({ texto: e.target.value, opcoes: multiple || !e.target.value ? value.opcoes : [] })}
          />
        </label>
      )}
    </fieldset>
  );
}

/**
 * Formulário de uma decisão pendente, montado só a partir de `acoes`. O rascunho fica com quem chama, para
 * sobreviver quando a resposta é recusada e a interrupção volta com outro identificador.
 */
export function DecisionForm({
  payload,
  draft,
  onDraft,
  onSubmit,
  sending,
  error,
}: {
  payload: InterruptPayload;
  draft: DecisionDraft;
  onDraft: (draft: DecisionDraft) => void;
  onSubmit: (response: Record<string, unknown>) => void;
  sending: boolean;
  error: string | null;
}) {
  const [tried, setTried] = useState(false);
  const actions = payload.acoes ?? [];
  const action: Action | undefined = actions.find((a) => a.id === draft.actionId) ?? (actions.length === 1 ? actions[0] : undefined);
  const missing = action ? missingFields(action, draft.values) : [];

  function submit(event: FormEvent) {
    event.preventDefault();
    setTried(true);
    if (!action || missing.length > 0) return;
    onSubmit(buildResponse(action, draft.values));
  }

  return (
    <section className="card decision" aria-labelledby="decisao">
      <h3 id="decisao">
        Decisão pendente: {kindLabel(payload.tipo)}
        {payload.titulo && ` — ${payload.titulo}`}
      </h3>
      {payload.resposta_recusada && (
        <p className="error" role="alert">
          A resposta anterior foi recusada: {payload.resposta_recusada}
        </p>
      )}
      <Context data={payload.contexto ?? {}} />
      <form onSubmit={submit}>
        {actions.length > 1 && (
          <fieldset className="choices">
            <legend>O que você decide?</legend>
            {actions.map((a) => (
              <label key={a.id} className="option">
                <input type="radio" name="acao" checked={action?.id === a.id} onChange={() => onDraft({ ...draft, actionId: a.id })} />
                {a.rotulo}
              </label>
            ))}
          </fieldset>
        )}
        {action?.campos.map((field) => (
          <FieldInput
            key={field.nome}
            field={field}
            value={draft.values[field.nome] ?? emptyValue}
            onChange={(value) => onDraft({ ...draft, values: { ...draft.values, [field.nome]: value } })}
          />
        ))}
        {tried && !action && (
          <p className="error" role="alert">
            Escolha uma das opções.
          </p>
        )}
        {tried && missing.length > 0 && (
          <p className="error" role="alert">
            Falta preencher: {missing.map((f) => f.rotulo).join("; ")}
          </p>
        )}
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        <div className="actions">
          <button type="submit" className="primary" disabled={sending}>
            {sending ? "Enviando…" : action ? `Enviar: ${action.rotulo}` : "Enviar"}
          </button>
        </div>
      </form>
    </section>
  );
}
