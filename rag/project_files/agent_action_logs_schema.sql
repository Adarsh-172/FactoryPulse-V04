-- FactoryPulse V0.5 agent action log schema (SQLite)
-- One row per agent workflow step or tool invocation.
--
-- This table lives in its own SQLite database by default
-- (data/processed/agent_action_logs.sqlite) so that rebuilding the V0.4
-- metadata database (metadata_store.build_database deletes and recreates
-- rag_metadata.sqlite) can never destroy audit history.

CREATE TABLE IF NOT EXISTS agent_action_logs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id    TEXT NOT NULL,
    task_id       TEXT,
    timestamp     TEXT NOT NULL,
    agent_step    TEXT NOT NULL,
    tool_name     TEXT,
    tool_input    TEXT,
    tool_output   TEXT,
    status        TEXT NOT NULL CHECK (status IN ('success', 'error')),
    error_message TEXT,
    CHECK (length(trim(session_id)) > 0),
    CHECK (length(trim(agent_step)) > 0)
);

-- Fast retrieval by session, task, workflow step and time.
CREATE INDEX IF NOT EXISTS idx_agent_action_logs_session_id
    ON agent_action_logs(session_id);

CREATE INDEX IF NOT EXISTS idx_agent_action_logs_task_id
    ON agent_action_logs(task_id);

CREATE INDEX IF NOT EXISTS idx_agent_action_logs_timestamp
    ON agent_action_logs(timestamp);

CREATE INDEX IF NOT EXISTS idx_agent_action_logs_step
    ON agent_action_logs(agent_step);
