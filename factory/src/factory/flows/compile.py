"""Compilação de um `FlowTemplate` (numa versão, com os agentes congelados) num grafo LangGraph (design D4).

    START -> provisionar_sandbox -> <tarefas do nível de cima, em ordem topológica> -> encerrar_run -> END

Cada tarefa vira nós:
- `agent` e `aggregate`: um nó com o nome da tarefa (etapa do agente, que pode ser interrompida);
- `gate`: um nó com o nome da tarefa, que interrompe; a ação escolhida decide o destino;
- `forEach`: `<t>` distribui os itens por `Send`, `<t>.ramo` roda um item e `<t>.juncao` junta os ramos;
- `repeatUntil`: `<t>` abre a volta, as tarefas do bloco seguem, e `<t>.fim` decide entre outra volta e seguir.

Dentro de cada bloco as tarefas rodam uma de cada vez, na ordem topológica das dependências (a spec permite,
mas não exige, rodar ao mesmo tempo tarefas independentes); o paralelismo fica nos ramos do `forEach`.
Uma falha de tarefa vai para `falha_tarefa`, e um estado final para `encerrar_run`.
"""

from __future__ import annotations

from typing import Any

from langgraph.graph import END, START, StateGraph

from factory.flows import model
from factory.flows.catalog import Resolved
from factory.flows.tasks import END_NODE, FAILURE_NODE, PROVISION_NODE, FlowNodes, FlowState

RECURSION_LIMIT = 10_000


def topological(tasks: list[model.Task]) -> list[model.Task]:
    """Ordem de execução de um bloco: respeita as dependências e, entre as livres, a ordem do documento."""
    remaining = list(tasks)
    done: set[str] = set()
    order: list[model.Task] = []
    names = {t.name for t in tasks}
    while remaining:
        for t in remaining:
            if all(d in done or d not in names for d in t.dependencies):
                order.append(t)
                done.add(t.name)
                remaining.remove(t)
                break
        else:  # a validação recusa ciclos; isto só protege contra um documento não validado
            raise ValueError("ciclo entre tarefas: " + ", ".join(t.name for t in remaining))
    return order


def step_nodes(doc: model.FlowTemplateDoc) -> tuple[str, ...]:
    """Nós em que há uma etapa do agente em andamento (o painel oferece interromper)."""
    out = []
    for loc in doc.walk():
        kind = loc.task.kind
        if kind in ("agent", "aggregate"):
            out.append(loc.task.name)
        elif kind == "forEach":
            out.append(f"{loc.task.name}.ramo")
    return tuple(out)


def node_kinds(doc: model.FlowTemplateDoc) -> dict[str, str]:
    """Tipo de cada nó do grafo compilado, para o desenho."""
    kinds = {PROVISION_NODE: "node", END_NODE: "node", FAILURE_NODE: "human"}
    for loc in doc.walk():
        t = loc.task
        if t.kind in ("agent", "aggregate"):
            kinds[t.name] = "step"
        elif t.kind == "gate":
            kinds[t.name] = "human"
        elif t.kind == "forEach":
            kinds[t.name], kinds[f"{t.name}.ramo"], kinds[f"{t.name}.juncao"] = "node", "step", "human"
        else:
            kinds[t.name], kinds[f"{t.name}.fim"] = "node", "node"
    return kinds


def _uniq(items: list[str]) -> list[str]:
    return list(dict.fromkeys(items))


def compile_flow(resolved: Resolved, deps: Any, *, checkpointer: Any = None):
    nodes = FlowNodes(resolved, deps)
    g = StateGraph(FlowState)
    agent_tasks = [loc.task.name for loc in resolved.template.walk() if loc.task.kind in ("agent", "aggregate")]

    def add_task(t: model.Task, nxt: str) -> str:
        name = t.name
        if t.kind in ("agent", "aggregate"):
            g.add_node(name, nodes.agent(name))
            g.add_conditional_edges(name, nodes.after(nxt), _uniq([nxt, END_NODE, FAILURE_NODE]))
        elif t.kind == "gate":
            g.add_node(name, nodes.gate(name))
            reruns = [a.effect.rerun for a in t.gate.actions if isinstance(a.effect, model.Rerun)]
            g.add_conditional_edges(name, nodes.route_gate(name, nxt), _uniq([nxt, END_NODE, *reruns]))
        elif t.kind == "forEach":
            g.add_node(name, nodes.fan(name))
            g.add_node(f"{name}.ramo", nodes.branch(name))
            g.add_node(f"{name}.juncao", nodes.join(name))
            g.add_conditional_edges(name, nodes.route_fan(name), [f"{name}.ramo", f"{name}.juncao", END_NODE])
            g.add_edge(f"{name}.ramo", f"{name}.juncao")
            g.add_conditional_edges(f"{name}.juncao", nodes.route_join(name, nxt), _uniq([nxt, name, END_NODE]))
        else:  # repeatUntil
            end = f"{name}.fim"
            g.add_node(name, nodes.loop_start(name))
            g.add_node(end, nodes.loop_end(name))
            inner = block(t.repeat_until.tasks, end)
            g.add_edge(name, inner)
            g.add_conditional_edges(end, nodes.route_loop(name, nxt), _uniq([nxt, name, END_NODE]))
        return name

    def block(tasks: list[model.Task], successor: str) -> str:
        nxt = successor
        for t in reversed(topological(tasks)):
            nxt = add_task(t, nxt)
        return nxt

    g.add_node(PROVISION_NODE, nodes.provision)
    g.add_node(END_NODE, nodes.finish)
    g.add_node(FAILURE_NODE, nodes.task_failure)
    entry = block(resolved.template.spec.tasks, END_NODE)
    g.add_edge(START, PROVISION_NODE)
    g.add_conditional_edges(PROVISION_NODE, nodes.after(entry), _uniq([entry, END_NODE, FAILURE_NODE]))
    g.add_conditional_edges(FAILURE_NODE, nodes.route_failure, _uniq([*agent_tasks, END_NODE]))
    g.add_edge(END_NODE, END)
    return g.compile(checkpointer=checkpointer).with_config({"recursion_limit": RECURSION_LIMIT})
