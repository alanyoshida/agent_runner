// Monta a resposta de uma interrupção a partir de uma ação (`acoes`) e do que a pessoa preencheu.
//
// A regra é a que o servidor documenta: a resposta é `resposta` mais os campos preenchidos, cada um sob o
// próprio nome; quando a ação tem `campos_em`, os campos vão numa lista sob essa chave, na ordem, cada
// valor como lista de textos. Nada aqui conhece o tipo da decisão.

import type { Action, Field } from "./types";

/** Valor de um campo no formulário: o texto livre e as opções marcadas. */
export interface FieldValue {
  texto: string;
  opcoes: string[];
}

export type FormValues = Record<string, FieldValue>;

export const emptyValue: FieldValue = { texto: "", opcoes: [] };

export function fieldAnswers(field: Field, value: FieldValue | undefined): string[] {
  const v = value ?? emptyValue;
  const text = v.texto.trim();
  if (field.tipo === "texto") return text ? [text] : [];
  const picked = v.opcoes.filter((o) => (field.opcoes ?? []).includes(o));
  return text && field.texto_livre !== false ? [...picked, text] : picked;
}

export function missingFields(action: Action, values: FormValues): Field[] {
  return action.campos.filter((f) => f.obrigatorio && fieldAnswers(f, values[f.nome]).length === 0);
}

export function buildResponse(action: Action, values: FormValues): Record<string, unknown> {
  if (action.campos_em) {
    return { ...action.resposta, [action.campos_em]: action.campos.map((f) => fieldAnswers(f, values[f.nome])) };
  }
  const filled: Record<string, unknown> = {};
  for (const field of action.campos) {
    const answers = fieldAnswers(field, values[field.nome]);
    if (answers.length === 0) continue;
    filled[field.nome] = field.tipo === "multipla" ? answers : answers.join("\n");
  }
  return { ...action.resposta, ...filled };
}
