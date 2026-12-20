CREATE TABLE settings (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE conversation_notes (
  app_id TEXT NOT NULL,
  agent_name TEXT NOT NULL,
  conversation_id TEXT NOT NULL,
  notes TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (app_id, conversation_id)
);

CREATE INDEX ix_notes_agent
  ON conversation_notes (app_id, agent_name, updated_at DESC);
