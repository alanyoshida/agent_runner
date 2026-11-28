"""Sonda 7.4: Agente de Produto com o modelo real, sobre item-ambiguous.md e uma change de exemplo.

A change de exemplo tem duas divergências plantadas: ordenar a lista por prioridade (o resumo adia isso)
e um comando `prioridade <id> <nivel>` para editar (nenhuma fonte fala de edição).

    uv run --project factory python factory/probes/product_real.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from factory.config import FIXTURES_DIR, ROLE_ALIASES, Settings
from factory.gateway import Gateway
from factory.item import load_item
from factory.product import GatewayLLM, ProductAgent

QUESTIONS = [
    {"question": "Quantos níveis de prioridade devem existir?", "custom": True,
     "options": [{"label": "Três (alta, media, baixa)", "description": ""}, {"label": "Numérico de 1 a 5", "description": ""}]},
    {"question": "Qual prioridade uma tarefa recebe quando nenhuma é informada?", "custom": True, "options": []},
    {"question": "Deve existir um comando para alterar a prioridade de uma tarefa já criada?", "custom": True,
     "options": [{"label": "Sim", "description": ""}, {"label": "Não", "description": ""}]},
]

CHANGE = {
    "proposal.md": """# Proposal
## Why
As tarefas não têm prioridade.
## What Changes
- `add` aceita `--prioridade <alta|media|baixa>`; sem a opção, a tarefa fica `media`.
- `list` mostra `[alta]`, `[media]` ou `[baixa]` antes do texto e ordena as tarefas da mais para a menos prioritária.
- Novo comando `prioridade <id> <nivel>` para alterar a prioridade de uma tarefa existente.
""",
    "specs/todo-cli/spec.md": """### Requirement: Prioridade na criação
O comando `add` SHALL aceitar `--prioridade` com os níveis alta, media e baixa; o padrão é media.
### Requirement: Lista ordenada por prioridade
O comando `list` SHALL mostrar a prioridade entre colchetes e ordenar as tarefas por prioridade decrescente.
### Requirement: Alterar prioridade
O comando `prioridade <id> <nivel>` SHALL alterar a prioridade de uma tarefa existente.
""",
}


def main() -> int:
    s = Settings.load()
    item = load_item(FIXTURES_DIR / "item-ambiguous.md")
    summary = (FIXTURES_DIR / "resumo.md").read_text()
    with Gateway(s.litellm_url, s.litellm_master_key) as gw:
        key = gw.create_key("probe-product", "product", max_budget_usd=0.2, models=[ROLE_ALIASES["product"]])
        try:
            agent = ProductAgent(GatewayLLM(s.litellm_url, key.key, ROLE_ALIASES["product"]))
            answers = agent.answer_questions(item, summary, QUESTIONS)
            pre = agent.prereview(item, summary, CHANGE)
            spend = gw.settled_spend(key.key).spend_usd
        finally:
            gw.revoke(key.key)
    out = {"answers": [a.to_dict() for a in answers], "prereview": pre.to_dict(), "spend_usd": spend}
    path = Path(__file__).parent / "out" / "product_real.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(out, indent=2, ensure_ascii=False))
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
