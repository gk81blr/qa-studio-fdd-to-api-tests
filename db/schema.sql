-- Tipped occupation Job API: table structure (SQLite)

CREATE TABLE IF NOT EXISTS soc (
    soc_code   TEXT PRIMARY KEY,              -- BLS SOC code, format NN-NNNN
    title      TEXT NOT NULL,
    is_tipped  INTEGER NOT NULL DEFAULT 0     -- 1 = on the Treasury tipped occupation list
);

CREATE TABLE IF NOT EXISTS ttoc (
    ttoc_code  TEXT PRIMARY KEY,              -- Treasury Tipped Occupation Code (illustrative numbers)
    title      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS soc_ttoc (
    soc_code   TEXT PRIMARY KEY REFERENCES soc(soc_code),
    ttoc_code  TEXT NOT NULL REFERENCES ttoc(ttoc_code)
);

CREATE TABLE IF NOT EXISTS client (
    client_id  TEXT PRIMARY KEY,
    name       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS client_feature (
    client_id      TEXT NOT NULL REFERENCES client(client_id),
    feature        TEXT NOT NULL,
    enabled        INTEGER NOT NULL DEFAULT 0,
    effective_from TEXT,                      -- ISO date; feature active for jobs on/after this date
    PRIMARY KEY (client_id, feature)
);

CREATE TABLE IF NOT EXISTS job (
    job_id         INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id      TEXT NOT NULL REFERENCES client(client_id),
    emplid         TEXT NOT NULL,
    effective_date TEXT NOT NULL,
    job_code       TEXT NOT NULL,
    soc_code       TEXT REFERENCES soc(soc_code),
    ttoc_code      TEXT REFERENCES ttoc(ttoc_code),
    created_at     TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (client_id, emplid, effective_date)
);
