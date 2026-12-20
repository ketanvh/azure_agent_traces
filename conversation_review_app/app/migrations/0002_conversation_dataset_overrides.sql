CREATE TABLE conversation_dataset_overrides (
  app_id TEXT NOT NULL,
  agent_name TEXT NOT NULL,
  conversation_id TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  source_updated_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (app_id, conversation_id)
);

CREATE INDEX ix_dataset_overrides_agent
  ON conversation_dataset_overrides (app_id, agent_name, updated_at DESC);
