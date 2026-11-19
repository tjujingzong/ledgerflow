"""Additive platform migrations; existing business ledgers are never reseeded."""


def initialize(conn):
    conn.executescript('''
    CREATE TABLE IF NOT EXISTS platform_versions (
      company_id TEXT NOT NULL, kind TEXT NOT NULL, object_id TEXT NOT NULL,
      revision INTEGER NOT NULL, document TEXT NOT NULL, created_by TEXT NOT NULL,
      created_at TEXT NOT NULL, PRIMARY KEY(company_id,kind,object_id,revision));
    CREATE TABLE IF NOT EXISTS platform_heads (
      company_id TEXT NOT NULL, kind TEXT NOT NULL, object_id TEXT NOT NULL,
      revision INTEGER NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
      PRIMARY KEY(company_id,kind,object_id));
    CREATE TABLE IF NOT EXISTS platform_audit (
      id INTEGER PRIMARY KEY, company_id TEXT NOT NULL, user_id TEXT NOT NULL,
      action TEXT NOT NULL, target TEXT NOT NULL, details TEXT NOT NULL, created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS documents (
      document_id TEXT PRIMARY KEY, company_id TEXT NOT NULL, owner_id TEXT NOT NULL,
      name TEXT NOT NULL, visibility TEXT NOT NULL, current_version INTEGER NOT NULL,
      enabled INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL,
      UNIQUE(company_id,owner_id,name));
    CREATE TABLE IF NOT EXISTS document_versions (
      document_id TEXT NOT NULL, version INTEGER NOT NULL, sha256 TEXT NOT NULL,
      format TEXT NOT NULL, content BLOB NOT NULL, parsed TEXT NOT NULL, created_at TEXT NOT NULL,
      PRIMARY KEY(document_id,version));
    CREATE TABLE IF NOT EXISTS durable_runs (
      run_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, user_id TEXT NOT NULL,
      company_id TEXT NOT NULL, request_key TEXT NOT NULL, fingerprint TEXT NOT NULL,
      status TEXT NOT NULL, input TEXT NOT NULL, result TEXT, agent_snapshot TEXT NOT NULL,
      created_at TEXT NOT NULL, updated_at TEXT NOT NULL, UNIQUE(user_id,request_key));
    CREATE TABLE IF NOT EXISTS review_cases (
      case_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, company_id TEXT NOT NULL,
      kind TEXT NOT NULL, status TEXT NOT NULL, title TEXT NOT NULL, reason TEXT NOT NULL,
      source TEXT NOT NULL, payload TEXT NOT NULL, suggested_action TEXT,
      created_at TEXT NOT NULL, updated_at TEXT NOT NULL, resolved_by TEXT, resolution TEXT);
    CREATE TABLE IF NOT EXISTS invoice_correction_cases (
      case_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, company_id TEXT NOT NULL,
      original_invoice_id TEXT NOT NULL, correction_invoice_id TEXT, status TEXT NOT NULL,
      reason TEXT NOT NULL, payload TEXT NOT NULL, created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL, resolved_by TEXT, resolution TEXT);
    CREATE TABLE IF NOT EXISTS invoice_correction_events (
      id INTEGER PRIMARY KEY, case_id TEXT NOT NULL, action TEXT NOT NULL,
      actor_id TEXT NOT NULL, before_state TEXT, after_state TEXT, details TEXT NOT NULL,
      created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS ocr_runs (
      ocr_id TEXT PRIMARY KEY, document_id TEXT NOT NULL, version INTEGER NOT NULL,
      provider TEXT NOT NULL, status TEXT NOT NULL, confidence REAL, pages INTEGER NOT NULL,
      conflicts TEXT NOT NULL, created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS run_metrics (
      run_id TEXT PRIMARY KEY, metrics TEXT NOT NULL DEFAULT '{}', started_at TEXT,
      completed_at TEXT);
    CREATE TABLE IF NOT EXISTS run_events (
      run_id TEXT NOT NULL, seq INTEGER NOT NULL, payload TEXT NOT NULL, created_at TEXT NOT NULL,
      PRIMARY KEY(run_id,seq));
    CREATE TABLE IF NOT EXISTS session_agents (
      session_id TEXT PRIMARY KEY, agent_id TEXT NOT NULL DEFAULT 'ledger', attachments TEXT NOT NULL DEFAULT '[]');
    CREATE TABLE IF NOT EXISTS memory_history (
      id INTEGER PRIMARY KEY, memory_id TEXT NOT NULL, user_id TEXT NOT NULL,
      company_id TEXT, action TEXT NOT NULL, old_content TEXT, new_content TEXT, at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS conversation_summaries (
      session_id TEXT PRIMARY KEY, through_id INTEGER NOT NULL, document TEXT NOT NULL, updated_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS batch_previews (
      id TEXT PRIMARY KEY, user_id TEXT NOT NULL, company_id TEXT NOT NULL, status TEXT NOT NULL, document TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS context_epochs (
      user_id TEXT NOT NULL, company_id TEXT NOT NULL, cutoff_id INTEGER NOT NULL,
      PRIMARY KEY(user_id,company_id));
    CREATE TABLE IF NOT EXISTS memory_topics (
      user_id TEXT NOT NULL, company_id TEXT NOT NULL, type TEXT NOT NULL, topic TEXT NOT NULL, memory_id TEXT NOT NULL,
      PRIMARY KEY(user_id,company_id,type,topic));
    CREATE UNIQUE INDEX IF NOT EXISTS idx_one_pending_batch ON batch_previews(user_id,company_id)
      WHERE status='waiting_confirmation';
    CREATE INDEX IF NOT EXISTS idx_docs_scope ON documents(company_id,enabled);
    CREATE INDEX IF NOT EXISTS idx_runs_scope ON durable_runs(user_id,company_id,updated_at);
    CREATE INDEX IF NOT EXISTS idx_review_scope ON review_cases(user_id,company_id,updated_at);
    CREATE INDEX IF NOT EXISTS idx_correction_scope ON invoice_correction_cases(user_id,company_id,updated_at);
    ''')
    conn.commit()
