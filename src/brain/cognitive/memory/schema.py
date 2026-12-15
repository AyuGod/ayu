"""
A.Y.U. Cognitive Engine v4.1 — Production SQLite + FTS5 Hardened Schema Initialization
══════════════════════════════════════════════════════════════════════════════════════
Defines the complete bi-temporal, epistemic, and 7-subsystem relational schema
with Provenance Lattice (P in {0,1,2,3}), Dual-Tier Memory (Cold Archive FTS5 + Hot Index),
First-Class Commitments Ledger with Typed Closure, Exact 168-Bin Session-Start Baselines,
and Cryptographic Erasure Cascade Rules.
"""

from __future__ import annotations

import logging
import sqlite3

logger = logging.getLogger("AYU.Cognitive.Memory.Schema")

SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA foreign_keys = ON;
PRAGMA secure_delete = ON;

-- 0. Sensor Coverage & Gap Ledger (P-05)
CREATE TABLE IF NOT EXISTS sensor_coverage (
  channel_id TEXT PRIMARY KEY,
  status TEXT NOT NULL CHECK (status IN ('ONLINE','DEGRADED','OFFLINE','MDM_BLOCKED','PLATFORM_UNSUPPORTED')),
  last_heartbeat_ts REAL,
  timeout_s REAL NOT NULL DEFAULT 120,
  detail TEXT
);

CREATE TABLE IF NOT EXISTS coverage_gaps (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  channel_id TEXT NOT NULL,
  gap_start REAL NOT NULL,
  gap_end REAL NOT NULL
);

-- 1. Episodic Memory Store (M2): Permanent Cold Archive with Explicit rid (P-17, P-20, P-38)
CREATE TABLE IF NOT EXISTS events (
  rid INTEGER PRIMARY KEY AUTOINCREMENT,
  id TEXT NOT NULL UNIQUE,
  dedupe_key TEXT NOT NULL UNIQUE,
  ts REAL NOT NULL,
  source TEXT NOT NULL,
  actor TEXT NOT NULL,
  thread_id TEXT,
  content TEXT NOT NULL,
  content_mode TEXT NOT NULL DEFAULT 'FULL' CHECK (content_mode IN ('FULL','METADATA_ONLY')),
  sensitivity REAL NOT NULL DEFAULT 0 CHECK (sensitivity BETWEEN 0 AND 1),
  provenance INTEGER NOT NULL DEFAULT 0 CHECK (provenance BETWEEN 0 AND 3),
  salience REAL NOT NULL DEFAULT 0,
  importance REAL NOT NULL DEFAULT 0.5,
  stability_s REAL NOT NULL DEFAULT 259200,
  access_count INTEGER NOT NULL DEFAULT 0,
  last_access_ts REAL NOT NULL,
  in_hot_index INTEGER NOT NULL DEFAULT 1,
  pinned INTEGER NOT NULL DEFAULT 0,
  pin_reason TEXT,
  CHECK (pinned = 0 OR pin_reason IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS idx_events_thread ON events(thread_id, ts);
CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts);
CREATE INDEX IF NOT EXISTS idx_events_actor ON events(actor, ts);
CREATE INDEX IF NOT EXISTS idx_events_importance ON events(importance);
CREATE INDEX IF NOT EXISTS idx_events_hot ON events(in_hot_index, ts) WHERE in_hot_index = 1;

-- Full-Text Search over Permanent Cold Archive via SQLite FTS5 (P-17)
CREATE VIRTUAL TABLE IF NOT EXISTS events_fts USING fts5(
  content,
  actor,
  source,
  content='events',
  content_rowid='rid',
  tokenize='unicode61 remove_diacritics 2'
);

-- FTS5 Synchronization Triggers bound to rid
CREATE TRIGGER IF NOT EXISTS events_ai AFTER INSERT ON events BEGIN
  INSERT INTO events_fts(rowid, content, actor, source) VALUES (new.rid, new.content, new.actor, new.source);
END;

CREATE TRIGGER IF NOT EXISTS events_ad AFTER DELETE ON events BEGIN
  INSERT INTO events_fts(events_fts, rowid, content, actor, source) VALUES ('delete', old.rid, old.content, old.actor, old.source);
END;

CREATE TRIGGER IF NOT EXISTS events_au AFTER UPDATE OF content, actor, source ON events BEGIN
  INSERT INTO events_fts(events_fts, rowid, content, actor, source) VALUES ('delete', old.rid, old.content, old.actor, old.source);
  INSERT INTO events_fts(rowid, content, actor, source) VALUES (new.rid, new.content, new.actor, new.source);
END;

-- Quantized INT8 Vector Store (Dimension & Model Versioned) (P-17)
CREATE TABLE IF NOT EXISTS embeddings (
  rid INTEGER PRIMARY KEY REFERENCES events(rid) ON DELETE CASCADE,
  model_version TEXT NOT NULL,
  dim INTEGER NOT NULL,
  vec_int8 BLOB NOT NULL
);

-- 2. Distilled Semantic Memory with Relational Cascade Lineage (P-03, P-21)
CREATE TABLE IF NOT EXISTS facts (
  id TEXT PRIMARY KEY,
  subject TEXT NOT NULL,
  predicate TEXT NOT NULL,
  object TEXT NOT NULL,
  confidence REAL NOT NULL,
  provenance INTEGER NOT NULL CHECK (provenance BETWEEN 0 AND 3),
  user_verified INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'PROVISIONAL' CHECK (status IN ('PROVISIONAL','ACTIVE','SUPERSEDED','NEEDS_REVERIFY')),
  first_seen_ts REAL NOT NULL,
  last_confirmed_ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_facts_subj ON facts(subject, predicate);

-- Fact Evidence Join Table: Row-level lineage so erasure cascades cleanly (P-03, P-21)
CREATE TABLE IF NOT EXISTS fact_evidence (
  fact_id TEXT NOT NULL REFERENCES facts(id) ON DELETE CASCADE,
  rid INTEGER NOT NULL REFERENCES events(rid) ON DELETE CASCADE,
  PRIMARY KEY (fact_id, rid)
);

-- 3. First-Class Commitment & Promise Ledger (P-15, P-16, P-19)
CREATE TABLE IF NOT EXISTS commitments (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  ctype TEXT NOT NULL CHECK (ctype IN ('SELF_PROMISE','INCOMING_REQUEST','WAITING_ON_OTHER')),
  counterparty TEXT,
  thread_id TEXT,
  source_sit_id TEXT,
  provenance INTEGER NOT NULL,
  user_verified INTEGER NOT NULL DEFAULT 0,
  created_ts REAL NOT NULL,
  due_ts REAL NOT NULL,
  due_conf REAL NOT NULL DEFAULT 0.3,
  effort_s REAL NOT NULL DEFAULT 1800,
  base_priority REAL NOT NULL DEFAULT 0.65,
  status TEXT NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN','SNOOZED','COMPLETED','EXPIRED')),
  snooze_count INTEGER NOT NULL DEFAULT 0,
  next_eval_ts REAL NOT NULL,
  replied_ts REAL,
  needs_renegotiation INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_commit_open ON commitments(status, due_ts) WHERE status IN ('OPEN','SNOOZED');

CREATE TABLE IF NOT EXISTS commitment_learned_prototypes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  label TEXT NOT NULL,
  text_preview TEXT NOT NULL,
  vec_blob BLOB NOT NULL,
  confidence REAL NOT NULL DEFAULT 0.85,
  hits INTEGER NOT NULL DEFAULT 1,
  updated_ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_commit_learned_label ON commitment_learned_prototypes(label, updated_ts DESC);

-- 4. Sender Interaction Statistics & Computed Trust (P-01, P-04)
CREATE TABLE IF NOT EXISTS sender_stats (
  identity_key TEXT PRIMARY KEY,
  replies INTEGER NOT NULL DEFAULT 0,
  in_contacts INTEGER NOT NULL DEFAULT 0,
  dismissals INTEGER NOT NULL DEFAULT 0,
  last_outgoing_ts REAL
);

-- 4b. Persistent AddressBook Bindings (Known Contacts, prov = EXTERNAL_CONTACT)
CREATE TABLE IF NOT EXISTS known_contacts (
  channel TEXT NOT NULL,
  identity_key TEXT NOT NULL,
  contact_id TEXT NOT NULL,
  verified INTEGER NOT NULL DEFAULT 1,
  updated_ts REAL NOT NULL,
  PRIMARY KEY (channel, identity_key)
);

-- 5. Bi-Temporal Epistemic Knowledge Graph (M4)
CREATE TABLE IF NOT EXISTS kg_nodes (
  id TEXT PRIMARY KEY,
  node_type TEXT NOT NULL DEFAULT 'Concept',
  display_name TEXT NOT NULL DEFAULT '',
  aliases_json TEXT NOT NULL DEFAULT '[]',
  type TEXT DEFAULT 'Concept',
  name TEXT DEFAULT '',
  embedding BLOB,
  importance REAL NOT NULL DEFAULT 0.5,
  degree_active INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS kg_edges (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  src_id TEXT NOT NULL REFERENCES kg_nodes(id),
  relation TEXT NOT NULL,
  dst_id TEXT NOT NULL REFERENCES kg_nodes(id),
  valid_from_ts REAL NOT NULL DEFAULT 0,
  valid_to_ts REAL,
  confidence REAL NOT NULL DEFAULT 1.0,
  weight REAL NOT NULL DEFAULT 1.0,
  provenance INTEGER NOT NULL DEFAULT 1,
  last_seen_ts REAL NOT NULL DEFAULT 0,
  valid_from REAL DEFAULT 0,
  valid_to REAL,
  last_seen REAL DEFAULT 0,
  evidence_ids TEXT DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS idx_kg_active ON kg_edges(src_id, dst_id) WHERE valid_to_ts IS NULL;
CREATE INDEX IF NOT EXISTS idx_kg_src ON kg_edges(src_id);
CREATE INDEX IF NOT EXISTS idx_kg_dst ON kg_edges(dst_id);

-- Subsystem M5 Prospective Intentions (Backward-compatibility)
CREATE TABLE IF NOT EXISTS intentions (
  id TEXT PRIMARY KEY,
  content TEXT NOT NULL,
  triggers TEXT NOT NULL,
  p0 REAL NOT NULL,
  created_ts REAL NOT NULL,
  expires_ts REAL NOT NULL,
  status TEXT NOT NULL DEFAULT 'PENDING',
  snooze_count INTEGER NOT NULL DEFAULT 0,
  confidence REAL NOT NULL DEFAULT 1.0,
  next_ts REAL NOT NULL
);



-- 6. Anchored Situations & Leaky Accumulators (M7, P-06..P-09)
CREATE TABLE IF NOT EXISTS situations (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  thread_id TEXT,
  genesis_vec BLOB NOT NULL,
  centroid_vec BLOB NOT NULL,
  entities_json TEXT NOT NULL,
  accumulator REAL NOT NULL DEFAULT 0,
  mean_salience REAL NOT NULL DEFAULT 0,
  n_events INTEGER NOT NULL DEFAULT 0,
  last_update_ts REAL NOT NULL,
  n_fire INTEGER NOT NULL DEFAULT 0,
  last_fire_ts REAL,
  refractory_until_ts REAL NOT NULL DEFAULT 0,
  state TEXT NOT NULL DEFAULT 'OPEN'
);

-- 7. Arrival Baselines with Hierarchical Shrinkage (P-37)
CREATE TABLE IF NOT EXISTS arrival_baselines (
  contact_id TEXT NOT NULL,
  day_of_week INTEGER NOT NULL CHECK (day_of_week BETWEEN 0 AND 6),
  hour_bin INTEGER NOT NULL CHECK (hour_bin BETWEEN 0 AND 23),
  session_starts REAL NOT NULL DEFAULT 0,
  exposure_hours REAL NOT NULL DEFAULT 0,
  tz TEXT NOT NULL DEFAULT 'Asia/Kolkata',
  PRIMARY KEY (contact_id, day_of_week, hour_bin)
);

-- 8. Propensity & Frozen Snapshot Decision Log (P-31)
CREATE TABLE IF NOT EXISTS decision_log (
  id TEXT PRIMARY KEY,
  proposal_id TEXT NOT NULL,
  ts REAL NOT NULL,
  frozen_features_json TEXT NOT NULL,
  salience REAL NOT NULL,
  p_cal REAL NOT NULL,
  r_soft REAL,
  action TEXT NOT NULL,
  propensity REAL NOT NULL CHECK (propensity > 0 AND propensity <= 1),
  in_band INTEGER NOT NULL DEFAULT 0,
  provenance INTEGER NOT NULL,
  feedback_type TEXT NOT NULL DEFAULT 'PENDING',
  y_rel REAL,
  y_time REAL,
  y_uplift REAL,
  why_card_json TEXT
);

-- 9. Erasure Cascade Audit & Policy Rules (P-21)
CREATE TABLE IF NOT EXISTS erase_rules (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  created_ts REAL NOT NULL,
  actor TEXT,
  thread_id TEXT,
  source TEXT,
  before_ts REAL,
  note TEXT
);

-- 10. Theory-of-Mind User Knowledge State (M6, P-22)
CREATE TABLE IF NOT EXISTS user_knowledge (
  item_id TEXT PRIMARY KEY,
  k_prob REAL NOT NULL,
  stability_hours REAL DEFAULT 48.0,
  updated_ts REAL NOT NULL,
  seen_through_ts REAL DEFAULT 0.0
);

-- 11. Explicit User Rules & System Audit Log
CREATE TABLE IF NOT EXISTS user_rules (
  id TEXT PRIMARY KEY,
  rule_type TEXT NOT NULL,
  condition_json TEXT NOT NULL,
  action_override TEXT NOT NULL,
  expires_ts REAL,
  active INTEGER DEFAULT 1
);

CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts REAL NOT NULL,
  layer TEXT NOT NULL,
  action TEXT NOT NULL,
  tainted INTEGER DEFAULT 0,
  detail TEXT
);

-- 12. Per-Person Cross-Platform Identity & Claim Ledger (MGC Contradiction & Drift)
CREATE TABLE IF NOT EXISTS persons (
  person_id TEXT PRIMARY KEY,
  display_name TEXT NOT NULL,
  importance REAL NOT NULL DEFAULT 0.5,
  reply_lat_count INTEGER NOT NULL DEFAULT 0,
  reply_lat_mean_s REAL NOT NULL DEFAULT 0.0,
  reply_lat_m2 REAL NOT NULL DEFAULT 0.0,
  last_msg_ts REAL,
  last_msg_direction TEXT
);

CREATE TABLE IF NOT EXISTS person_aliases (
  platform TEXT NOT NULL,
  handle TEXT NOT NULL,
  person_id TEXT NOT NULL REFERENCES persons(person_id) ON DELETE CASCADE,
  confidence REAL NOT NULL DEFAULT 1.0,
  PRIMARY KEY (platform, handle)
);
CREATE INDEX IF NOT EXISTS idx_person_aliases_pid ON person_aliases(person_id);

CREATE TABLE IF NOT EXISTS person_claims (
  claim_id TEXT PRIMARY KEY,
  person_id TEXT NOT NULL REFERENCES persons(person_id) ON DELETE CASCADE,
  platform TEXT NOT NULL,
  direction TEXT NOT NULL,
  text TEXT NOT NULL,
  claim_type TEXT NOT NULL DEFAULT 'FACT',
  embedding BLOB,
  valid_from REAL NOT NULL,
  valid_to REAL,
  source_msg_id TEXT DEFAULT '',
  created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_person_claims_pid_ts ON person_claims(person_id, created_at DESC);
"""


def init_database(db_path: str = ":memory:", key: str | None = None) -> sqlite3.Connection:
    """Initializes the SQLite database with the full v4.1 relational and FTS5 schema."""
    from core.sqlite_safe import open_resilient_sqlite

    conn = open_resilient_sqlite(
        db_path,
        check_same_thread=False,
        label="cognitive.db",
        sqlcipher_key=key,
        wal_mode=(db_path != ":memory:"),
    )

    if db_path != ":memory:":
        try:
            conn.execute("PRAGMA secure_delete = ON;")
        except Exception as e:
            logger.warning("[Schema] Could not set secure_delete: %s", e)

    try:
        conn.execute("PRAGMA foreign_keys = ON;")
    except Exception as e:
        logger.warning("[Schema] Could not set foreign_keys: %s", e)

    conn.executescript(SCHEMA_SQL)
    try:
        sit_cols = {row[1] for row in conn.execute("PRAGMA table_info(situations)").fetchall()}
        if "n_events" not in sit_cols:
            conn.execute("ALTER TABLE situations ADD COLUMN n_events INTEGER NOT NULL DEFAULT 0;")
    except Exception:
        pass
    conn.commit()

    logger.info("[Schema] Database initialized successfully (v4.1) at %s", db_path)
    return conn


open_db = init_database

