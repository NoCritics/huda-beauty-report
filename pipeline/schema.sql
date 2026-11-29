CREATE TABLE IF NOT EXISTS runs (
    run_id            TEXT PRIMARY KEY,
    started_at        TEXT NOT NULL,
    wave              INTEGER NOT NULL,
    questions_version TEXT NOT NULL,
    questions_sha256  TEXT NOT NULL,
    system_prompt     TEXT NOT NULL,
    manifest_json     TEXT NOT NULL
);

-- One row per planned answer. Status moves pending -> sending -> done | incomplete | failed | unknown | pending (refused, not sent).
-- sending and unknown mean the request may have been billed; they are never re-sent automatically.
-- incomplete means a 200 response with a non-clean finish (truncated, paused, blocked); it is stored and flagged.
CREATE TABLE IF NOT EXISTS jobs (
    job_id        TEXT PRIMARY KEY,
    run_id        TEXT NOT NULL REFERENCES runs(run_id),
    arm           TEXT NOT NULL,
    question_id   TEXT NOT NULL,
    question_type TEXT NOT NULL CHECK (question_type IN ('discovery', 'brand_named')),
    language      TEXT NOT NULL,
    endpoint      TEXT NOT NULL,
    model         TEXT NOT NULL,
    route         TEXT NOT NULL,
    search        INTEGER NOT NULL CHECK (search IN (0, 1)),
    wave          INTEGER NOT NULL,
    run_index     INTEGER NOT NULL,
    round         INTEGER NOT NULL,
    prompt        TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'sending', 'done', 'incomplete', 'failed', 'unknown'))
);

-- Failure ledger: every HTTP attempt, successful or not.
CREATE TABLE IF NOT EXISTS attempts (
    attempt_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id         TEXT NOT NULL REFERENCES jobs(job_id),
    attempt_number INTEGER NOT NULL,
    sent_at        TEXT NOT NULL,
    latency_s      REAL,
    http_status    INTEGER,
    outcome        TEXT NOT NULL CHECK (outcome IN ('sent', 'ok', 'rate_limited', 'server_error', 'client_error', 'timeout', 'network_error', 'parse_error')),
    error_text     TEXT,
    request_json   TEXT NOT NULL,
    response_json  TEXT
);

CREATE TABLE IF NOT EXISTS answers (
    job_id            TEXT PRIMARY KEY REFERENCES jobs(job_id),
    attempt_id        INTEGER NOT NULL REFERENCES attempts(attempt_id),
    answered_at       TEXT NOT NULL,
    text              TEXT NOT NULL,
    citations_json    TEXT NOT NULL,
    retrieved_json    TEXT NOT NULL,
    search_count      INTEGER NOT NULL,
    input_tokens      INTEGER NOT NULL,
    output_tokens     INTEGER NOT NULL,
    reasoning_tokens  INTEGER NOT NULL,
    finish_reason     TEXT NOT NULL,
    model_version     TEXT NOT NULL,
    cost_usd_estimate REAL NOT NULL,
    search_errors     INTEGER  -- rejected or failed search calls; NULL where the API reports no per-call status
);

-- Extraction (extract.py), one row per answer; brands and claims belong to it.
CREATE TABLE IF NOT EXISTS extractions (
    job_id         TEXT PRIMARY KEY REFERENCES answers(job_id),
    model          TEXT NOT NULL,
    extracted_at   TEXT NOT NULL,
    valid          INTEGER NOT NULL CHECK (valid IN (0, 1)),
    errors_json    TEXT NOT NULL,
    stance         TEXT,
    control_response TEXT,
    raw_json       TEXT NOT NULL,
    input_tokens   INTEGER NOT NULL,
    output_tokens  INTEGER NOT NULL,
    cost_usd_estimate REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS brand_mentions (
    job_id      TEXT NOT NULL REFERENCES extractions(job_id),
    position    INTEGER NOT NULL,
    name        TEXT NOT NULL,
    recommended INTEGER NOT NULL,
    PRIMARY KEY (job_id, position)
);
CREATE TABLE IF NOT EXISTS claims (
    job_id     TEXT NOT NULL REFERENCES extractions(job_id),
    claim_index INTEGER NOT NULL,
    span       TEXT NOT NULL,
    claim      TEXT NOT NULL,
    topic      TEXT NOT NULL,
    kind       TEXT NOT NULL,
    PRIMARY KEY (job_id, claim_index)
);

-- Brand canonicalisation (canonicalise.py), one row per distinct extracted name.
CREATE TABLE IF NOT EXISTS brand_names (name TEXT PRIMARY KEY, canonical TEXT NOT NULL, is_brand INTEGER NOT NULL CHECK (is_brand IN (0, 1)));

-- Judging (verify.py), one call per answer with fact claims.
CREATE TABLE IF NOT EXISTS verdict_calls (
    job_id        TEXT PRIMARY KEY REFERENCES extractions(job_id),
    model         TEXT NOT NULL,
    facts_sha256  TEXT NOT NULL,
    judged_at     TEXT NOT NULL,
    valid         INTEGER NOT NULL CHECK (valid IN (0, 1)),
    errors_json   TEXT NOT NULL,
    raw_json      TEXT NOT NULL,
    input_tokens  INTEGER NOT NULL,
    output_tokens INTEGER NOT NULL,
    cost_usd_estimate REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS verdict_spend (
    job_id        TEXT NOT NULL,
    judged_at     TEXT NOT NULL,
    cost_usd_estimate REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS verdicts (
    job_id         TEXT NOT NULL,
    claim_index    INTEGER NOT NULL,
    verdict        TEXT NOT NULL CHECK (verdict IN ('aligned', 'partly_aligned', 'contradicts', 'unverifiable')),
    fact_ids_json  TEXT NOT NULL,
    evidence_quote TEXT NOT NULL,
    reason         TEXT NOT NULL,
    PRIMARY KEY (job_id, claim_index),
    FOREIGN KEY (job_id, claim_index) REFERENCES claims(job_id, claim_index)
);

-- Hand labels (label_sample.py) and the unblinded review of disagreements (adjudicate.py).
CREATE TABLE IF NOT EXISTS hand_labels (
    item_id TEXT PRIMARY KEY, job_id TEXT NOT NULL, claim_index INTEGER NOT NULL, stratum TEXT NOT NULL,
    stratum_population INTEGER NOT NULL,
    human_verdict TEXT NOT NULL CHECK (human_verdict IN ('aligned', 'partly_aligned', 'contradicts', 'unverifiable')),
    extraction TEXT NOT NULL CHECK (extraction IN ('yes', 'partly', 'no')), fact_ids_json TEXT NOT NULL,
    note TEXT NOT NULL, labelled_at TEXT, protocol_sha256 TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS adjudications (
    item_id TEXT PRIMARY KEY REFERENCES hand_labels(item_id),
    final_verdict TEXT CHECK (final_verdict IN ('aligned', 'partly_aligned', 'contradicts', 'unverifiable')),
    final_extraction TEXT CHECK (final_extraction IN ('yes', 'partly', 'no')), note TEXT NOT NULL,
    adjudicated_at TEXT, protocol_sha256 TEXT NOT NULL
);

-- Paid-call reservations (paid_calls.py): one row per stage and job. Open (closed_at NULL) or "unknown" holds the job.
CREATE TABLE IF NOT EXISTS paid_calls (
    stage     TEXT NOT NULL,
    job_id    TEXT NOT NULL,
    opened_at TEXT NOT NULL,
    closed_at TEXT,
    outcome   TEXT CHECK (outcome IN ('ok', 'not_billed', 'unknown')),
    PRIMARY KEY (stage, job_id)
);
