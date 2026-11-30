"""Fluxos declarados (change add-declarative-flows).

- `model`: os documentos `FlowTemplate` e `Agent` e a validação completa;
- `expr`: as expressões `{{ ... }}` dos templates;
- `compile`: um template (numa versão) vira um grafo LangGraph;
- `tasks`: os nós genéricos do grafo (tarefa de agente, portão, forEach, repeatUntil, agregação);
- `catalog`: a guarda dos documentos e das versões no banco do servidor;
- `egress`: a saída controlada que impõe o escopo de rede ao sandbox.

A frente da fábrica (`factory.graph`) não depende deste pacote.
"""
