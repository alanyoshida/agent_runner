-- Esquema do servidor de execuções (design D5). Os checkpoints ficam nas tabelas do PostgresSaver.

CREATE TABLE threads (
    thread_id      text PRIMARY KEY,
    agent_id       text NOT NULL DEFAULT '',         -- definido no primeiro run.start
    status         text NOT NULL DEFAULT 'idle' CHECK (status IN ('idle', 'busy', 'interrupted', 'error')),
    metadata       jsonb NOT NULL DEFAULT '{}',
    summary        jsonb NOT NULL DEFAULT '{}',      -- resumo da frente para as listas (título, etapa, gasto)
    started        boolean NOT NULL DEFAULT false,   -- já teve uma execução (a frente existe)
    final_state    text,                             -- estado final da frente, quando encerrada
    error          text,
    created_by_sub text NOT NULL,
    created_by     text NOT NULL,
    created_at     timestamptz NOT NULL DEFAULT now(),
    updated_at     timestamptz NOT NULL DEFAULT now(),
    ended_at       timestamptz,
    last_seq       bigint NOT NULL DEFAULT 0         -- último número de sequência de evento emitido
);
CREATE INDEX threads_status_idx ON threads (status, updated_at DESC);

CREATE TABLE runs (
    run_id         text PRIMARY KEY,
    thread_id      text NOT NULL REFERENCES threads ON DELETE CASCADE,
    kind           text NOT NULL CHECK (kind IN ('start', 'respond', 'retry')),
    status         text NOT NULL CHECK (status IN ('running', 'completed', 'interrupted', 'error')),
    payload        jsonb NOT NULL DEFAULT '{}',      -- entrada do grafo ou {interrupt_id, response}
    error          text,
    started_by_sub text NOT NULL,
    started_by     text NOT NULL,
    created_at     timestamptz NOT NULL DEFAULT now(),
    finished_at    timestamptz
);
-- No máximo uma execução ativa por thread.
CREATE UNIQUE INDEX runs_one_active_per_thread ON runs (thread_id) WHERE status = 'running';

CREATE TABLE interrupts (
    thread_id       text NOT NULL REFERENCES threads ON DELETE CASCADE,
    interrupt_id    text NOT NULL,
    run_id          text NOT NULL,                   -- execução que parou nesta interrupção
    kind            text NOT NULL DEFAULT '',        -- campo `tipo` do conteúdo
    payload         jsonb NOT NULL,
    status          text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'answered', 'superseded')),
    created_at      timestamptz NOT NULL DEFAULT now(),
    response        jsonb,
    answered_by_sub text,
    answered_by     text,
    answered_at     timestamptz,
    PRIMARY KEY (thread_id, interrupt_id)
);
CREATE INDEX interrupts_pending_idx ON interrupts (created_at) WHERE status = 'pending';

CREATE TABLE events (
    thread_id  text NOT NULL REFERENCES threads ON DELETE CASCADE,
    seq        bigint NOT NULL,
    channel    text NOT NULL,                        -- lifecycle | tasks | custom | input
    method     text NOT NULL,
    run_id     text,
    params     jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (thread_id, seq)
);

CREATE TABLE sessions (
    session_hash text PRIMARY KEY,                   -- SHA-256 do identificador; o identificador não é guardado
    sub          text NOT NULL,
    username     text NOT NULL,
    roles        jsonb NOT NULL DEFAULT '[]',
    created_at   timestamptz NOT NULL DEFAULT now(),
    expires_at   timestamptz NOT NULL
);
CREATE INDEX sessions_expires_idx ON sessions (expires_at);
