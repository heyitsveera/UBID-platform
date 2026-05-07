import sqlite3, uuid, datetime, json, os
from config import DB_PATH

DB=str(DB_PATH)

def get_conn():
    c=sqlite3.connect(DB); c.row_factory=sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL"); c.execute("PRAGMA foreign_keys=ON")
    return c

def init_db():
    c=get_conn()
    c.executescript("""
CREATE TABLE IF NOT EXISTS dept_records(
  id TEXT PRIMARY KEY, dept_code TEXT, source_rec_id TEXT,
  biz_name TEXT, biz_name_norm TEXT, address_raw TEXT, address_norm TEXT,
  pincode TEXT, phone TEXT, pan TEXT, gstin TEXT,
  owner_name TEXT, sector TEXT, reg_date TEXT, ingested_at TEXT);
CREATE INDEX IF NOT EXISTS idx_dr_pan ON dept_records(pan);
CREATE INDEX IF NOT EXISTS idx_dr_dept ON dept_records(dept_code);
CREATE INDEX IF NOT EXISTS idx_dr_pin ON dept_records(pincode);

CREATE TABLE IF NOT EXISTS ubids(
  ubid TEXT PRIMARY KEY, anchor_pan TEXT, anchor_gstin TEXT,
  canonical_name TEXT, pincode TEXT, activity_status TEXT DEFAULT 'UNKNOWN',
  activity_score REAL DEFAULT 0, activity_evidence TEXT, last_event_date TEXT,
  created_at TEXT, updated_at TEXT);
CREATE INDEX IF NOT EXISTS idx_ubid_pan ON ubids(anchor_pan);
CREATE INDEX IF NOT EXISTS idx_ubid_status ON ubids(activity_status);

CREATE TABLE IF NOT EXISTS linkage_records(
  id TEXT PRIMARY KEY, dept_record_id TEXT, ubid TEXT,
  confidence REAL, status TEXT, evidence TEXT, created_at TEXT);
CREATE INDEX IF NOT EXISTS idx_lr_dr ON linkage_records(dept_record_id);
CREATE INDEX IF NOT EXISTS idx_lr_ubid ON linkage_records(ubid);

CREATE TABLE IF NOT EXISTS review_queue(
  id TEXT PRIMARY KEY, rec_id_a TEXT, rec_id_b TEXT,
  confidence REAL, evidence TEXT, status TEXT DEFAULT 'PENDING',
  reviewer_note TEXT, created_at TEXT, resolved_at TEXT);
CREATE INDEX IF NOT EXISTS idx_rq_status ON review_queue(status);

CREATE TABLE IF NOT EXISTS activity_events(
  id TEXT PRIMARY KEY, dept_code TEXT, source_rec_id TEXT,
  ubid TEXT, event_type TEXT, event_date TEXT, event_detail TEXT,
  join_status TEXT DEFAULT 'JOINED', ingested_at TEXT);
CREATE INDEX IF NOT EXISTS idx_ae_ubid ON activity_events(ubid);
CREATE INDEX IF NOT EXISTS idx_ae_join ON activity_events(join_status);

CREATE TABLE IF NOT EXISTS reviewer_feedback(
  id TEXT PRIMARY KEY, queue_item_id TEXT, decision TEXT,
  confidence_at_review REAL, evidence_at_review TEXT,
  reviewer_note TEXT, created_at TEXT);
""")
    c.commit(); c.close()
    print("✅ DB initialised at", DB)
