"""Transcrição gravada no fim de uma frente real (Docker + gateway, mock-model)."""

import json
from dataclasses import replace

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from factory.cli import main as cli_main
from factory.config import FIXTURES_DIR
from factory.graph.build import build_graph
from factory.graph.deps import RealDeps

pytestmark = [pytest.mark.docker, pytest.mark.litellm]


def test_abandoned_front_keeps_dev_transcript(tmp_path, settings, gateway, agent_image):
    repo = tmp_path / "alvo"
    assert cli_main(["toy-repo", str(repo)]) == 0
    graph = build_graph(RealDeps(replace(settings, max_resumes=0, propose_timeout_s=120)), checkpointer=InMemorySaver())
    config = {"configurable": {"thread_id": "transcricao1"}}

    out = graph.invoke({"item": (FIXTURES_DIR / "item.md").read_text(), "resumo_decisoes": "",
                        "repositorio": str(repo)}, config)
    assert out["__interrupt__"][0].value["tipo"] == "falha_etapa"  # mock-model: propose incompleto
    out = graph.invoke(Command(resume={"decisao": "abandonar"}), config)

    assert out["estado_final"] == "falha"
    data = json.loads((settings.runs_dir / out["run_id"] / "sessoes" / "dev.json").read_text())
    msgs = data["mensagens"]
    user_text = "".join(p.get("text", "") for m in msgs if m["info"]["role"] == "user" for p in m["parts"])
    assistant_text = "".join(p.get("text", "") for m in msgs if m["info"]["role"] == "assistant" for p in m["parts"])
    assert "Marcar tarefa como concluída" in user_text  # a mensagem enviada pela frente (propose)
    assert "pong" in assistant_text
    assert out["transcricoes"] == {"gravadas": ["dev"], "falhas": {}}
