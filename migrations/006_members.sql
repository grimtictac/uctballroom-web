-- Member accounts and yearly memberships (see docs/membership.md).
--
-- `users` was created in 001 for Google sign-in, which never shipped. It is rebuilt as the member
-- account: one row per person, keyed by email. The photo tables (favourites, ratings, tags, ...)
-- already reference users(id), so later members-only photo features attach here.
-- The migration runner switches foreign keys off while this runs and checks them afterwards.
CREATE TABLE users_new (
    id                INTEGER PRIMARY KEY,
    email             TEXT NOT NULL UNIQUE COLLATE NOCASE,
    email_verified_at TEXT,
    full_name         TEXT NOT NULL DEFAULT '',
    phone             TEXT NOT NULL DEFAULT '',
    student_number    TEXT UNIQUE COLLATE NOCASE,  -- NULL for non-students
    level             TEXT CHECK (level IN ('beginner', 'intermediate', 'advanced', 'pre-bronze',
                                            'bronze', 'silver', 'gold', 'novice')),
    role              TEXT CHECK (role IN ('lead', 'follow', 'both')),
    competitive       INTEGER NOT NULL DEFAULT 0,  -- set by the committee, never shown on the form
    created_at        TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at        TEXT NOT NULL DEFAULT (datetime('now'))
);
INSERT INTO users_new (id, email, full_name, created_at)
    SELECT id, email, COALESCE(name, ''), created_at FROM users;
DROP TABLE users;
ALTER TABLE users_new RENAME TO users;

-- Membership is paid every year, so each year is its own row on the same account.
CREATE TABLE memberships (
    id          INTEGER PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    year        INTEGER NOT NULL,
    kind        TEXT NOT NULL CHECK (kind IN ('student', 'non-student')),
    approved_at TEXT,
    approved_by TEXT,
    created_at  TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (user_id, year)
);

-- Proof of payment (PeopleSoft screenshot or EFT proof). Kept after approval so approvals can be
-- checked later. Stored in the database so the existing Litestream backups cover it.
CREATE TABLE proofs (
    membership_id INTEGER PRIMARY KEY REFERENCES memberships(id) ON DELETE CASCADE,
    content_type  TEXT NOT NULL,
    filename      TEXT NOT NULL,
    data          BLOB NOT NULL,
    uploaded_at   TEXT NOT NULL DEFAULT (datetime('now'))
);

-- One emailed sign-in: a link token and a 6-digit code. Only hashes are stored, so a copy of the
-- database does not contain working links or codes.
CREATE TABLE login_tokens (
    token_hash TEXT PRIMARY KEY,
    code_hash  TEXT NOT NULL,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    expires_at TEXT NOT NULL,
    used_at    TEXT,
    attempts   INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX idx_login_tokens_user ON login_tokens(user_id, created_at);

-- One row per logged-in device, so a single device can be logged out without touching the others.
CREATE TABLE sessions (
    token_hash   TEXT PRIMARY KEY,
    user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at   TEXT NOT NULL DEFAULT (datetime('now')),
    last_seen_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX idx_sessions_user ON sessions(user_id);
