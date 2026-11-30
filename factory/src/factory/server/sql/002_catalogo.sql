-- Catálogo de fluxos declarados (change add-declarative-flows, design D9): templates e agentes com versões,
-- e a ligação de cada thread de fluxo à versão do template e às versões congeladas dos agentes.

CREATE TABLE flow_templates (
    name           text NOT NULL,
    version        integer NOT NULL CHECK (version >= 1),
    document       jsonb NOT NULL,                   -- forma canônica do documento
    content_hash   text NOT NULL,
    created_by_sub text NOT NULL,
    created_by     text NOT NULL,
    created_at     timestamptz NOT NULL DEFAULT now(),
    deleted_at     timestamptz,                      -- marcado em todas as versões quando o template é removido
    PRIMARY KEY (name, version)
);

CREATE TABLE flow_agents (
    name           text NOT NULL,
    version        integer NOT NULL CHECK (version >= 1),
    document       jsonb NOT NULL,
    content_hash   text NOT NULL,
    created_by_sub text NOT NULL,
    created_by     text NOT NULL,
    created_at     timestamptz NOT NULL DEFAULT now(),
    deleted_at     timestamptz,
    PRIMARY KEY (name, version)
);

CREATE TABLE run_bindings (
    thread_id        text PRIMARY KEY REFERENCES threads ON DELETE CASCADE,
    template         text NOT NULL,
    template_version integer NOT NULL,
    agent_versions   jsonb NOT NULL,                 -- {"recon-planner": 3, ...}, congeladas no início do Run
    arguments        jsonb NOT NULL,                 -- argumentos já conferidos e com os valores padrão
    created_at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX run_bindings_template_idx ON run_bindings (template);
