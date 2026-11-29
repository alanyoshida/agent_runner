"""Estado da frente.

`FrenteEntrada` é o que o Studio pede para iniciar uma frente (três campos de texto). `FrenteEstado`
acumula o resto: tudo serializável, para o checkpoint. Credenciais nunca entram aqui: ficam em
`runs/<run_id>/sandbox.json` (permissão 600).
"""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict


class FrenteEntrada(TypedDict):
    """Entrada de uma frente.

    - item: o item de roadmap em Markdown, com front matter (`title`, opcionalmente `id`) e a descrição no corpo.
    - resumo_decisoes: o resumo de decisões do explore (pode ficar vazio; o Agente de Produto usa só o item).
    - repositorio: caminho de um repositório git local com OpenSpec inicializado (o alvo da frente).
    """

    item: str
    resumo_decisoes: str
    repositorio: str


class FrenteEstado(FrenteEntrada, total=False):
    # identificação
    run_id: str
    item_dados: dict[str, Any]  # id, title, description
    repo: str  # caminho absoluto do alvo
    run_dir: str
    workspace: str
    branch: str
    provisionado: bool  # houve tentativa de provisionar (há o que remover no fim)
    proximo: str  # destino escolhido por uma decisão humana

    # etapa do Dev em curso
    etapa: str  # propose | ajuste | apply | correcao
    envios: int  # contador de envios (chave de envio única por mensagem)
    envio: dict[str, Any]  # {"chave", "texto"}
    sessao_dev: str
    contadores: dict[str, Any]  # StepCounters da etapa em curso
    resultado_etapa: dict[str, Any]
    mudancas_base: list[str]  # changes ativas no alvo antes da frente
    change: str | None
    orientacao: str  # orientação humana para o próximo envio

    # perguntas
    pergunta: dict[str, Any] | None  # {"request_id", "questions"}
    respostas_produto: list[dict[str, Any]]
    respostas_humanas: list[list[str]]

    # pré-revisão e revisão
    prerevisao: dict[str, Any]
    volta_revisao: int
    sessao_revisor: str
    sessoes_revisor: Annotated[list[dict[str, Any]], operator.add]  # {"volta", "sessao"}, uma por volta (inclusive refeitas)
    envio_revisor: dict[str, Any]
    veredito: dict[str, Any] | None
    achados: dict[str, Any] | None  # veredito "devolvida" a ser corrigido

    # falha de etapa
    falha: dict[str, Any] | None

    # acompanhamento e fim
    gasto: dict[str, float]
    historico: Annotated[list[dict[str, Any]], operator.add]
    perguntas_registro: Annotated[list[dict[str, Any]], operator.add]
    entrega: dict[str, Any]
    estado_final: str  # "pronta para integrar" | "abandonada" | "falha"
    causa: str
    relatorio: str  # caminho do report.md
    transcricoes: dict[str, Any]  # {"gravadas": [...], "falhas": {...}} das sessões gravadas no fim
