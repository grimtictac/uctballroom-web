-- Programmes and their entries: a day of medal tests now, competitions and intervarsity later (the same tables, all prefixed programme_).
--   programmes                   one per programme ("medal-test"); `kind` says what sort
--   programme_events             what happens on the day ("Beginner Ballroom", "Beginner Medal Test 5"); starts_at is optional; auto = made by the
--                                app for a couple (a medal test), and removed again with its last couple
--   programme_entries            a member signed up to a programme, at a level
--   programme_namings            one entry saying who it wants to dance with: a typed name (with an optional identifier) or another entry
--   programme_link_dismissals    a suggested match someone turned down, so it does not come back
--   programme_partnerships       a pair of entries (entry_a < entry_b) that one of them has named; not a couple: a couple is only ever an entry in an event
--   programme_event_entries      a couple entered in an event; `evaluated` says who is being tested ('both', or 'a'/'b' for entry_a/entry_b, the other
--                                supports); made_by is 'system' (both named each other at the same level) or 'organiser' (a decision made by a person)
--   programme_event_dancers      one row per dancer per event, so nobody is in one event with two partners (the database refuses it)
CREATE TABLE programmes (
    id         INTEGER PRIMARY KEY,
    slug       TEXT NOT NULL UNIQUE,
    name       TEXT NOT NULL,
    kind       TEXT NOT NULL DEFAULT 'medal-test',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE programme_events (
    id             INTEGER PRIMARY KEY,
    programme_id   INTEGER NOT NULL REFERENCES programmes(id) ON DELETE CASCADE,
    name           TEXT NOT NULL,
    level          TEXT,
    starts_at      TEXT,
    position       INTEGER NOT NULL DEFAULT 0,
    auto           INTEGER NOT NULL DEFAULT 0,
    UNIQUE (programme_id, name)
);

CREATE TABLE programme_entries (
    id             INTEGER PRIMARY KEY,
    programme_id   INTEGER NOT NULL REFERENCES programmes(id) ON DELETE CASCADE,
    user_id        INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    level          TEXT NOT NULL,
    available      INTEGER NOT NULL DEFAULT 0,
    withdrawn      INTEGER NOT NULL DEFAULT 0,
    created_at     TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (programme_id, user_id)
);

CREATE TABLE programme_namings (
    id              INTEGER PRIMARY KEY,
    entry_id        INTEGER NOT NULL REFERENCES programme_entries(id) ON DELETE CASCADE,
    text            TEXT NOT NULL DEFAULT '',
    identifier      TEXT NOT NULL DEFAULT '',
    target_entry_id INTEGER REFERENCES programme_entries(id) ON DELETE SET NULL,
    linked_by       TEXT NOT NULL DEFAULT '',   -- '' (not linked), 'chosen', 'matcher' or 'organiser'
    evidence        TEXT NOT NULL DEFAULT '',
    created_at      TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX idx_programme_namings_entry ON programme_namings(entry_id);

CREATE TABLE programme_link_dismissals (
    naming_id INTEGER NOT NULL REFERENCES programme_namings(id) ON DELETE CASCADE,
    entry_id  INTEGER NOT NULL REFERENCES programme_entries(id) ON DELETE CASCADE,
    PRIMARY KEY (naming_id, entry_id)
);

CREATE TABLE programme_partnerships (
    id             INTEGER PRIMARY KEY,
    programme_id   INTEGER NOT NULL REFERENCES programmes(id) ON DELETE CASCADE,
    entry_a        INTEGER NOT NULL REFERENCES programme_entries(id) ON DELETE CASCADE,
    entry_b        INTEGER NOT NULL REFERENCES programme_entries(id) ON DELETE CASCADE,
    created_at     TEXT NOT NULL DEFAULT (datetime('now')),
    CHECK (entry_a < entry_b),
    UNIQUE (entry_a, entry_b)
);

CREATE TABLE programme_event_entries (
    id             INTEGER PRIMARY KEY,
    event_id       INTEGER NOT NULL REFERENCES programme_events(id) ON DELETE CASCADE,
    partnership_id INTEGER NOT NULL REFERENCES programme_partnerships(id) ON DELETE CASCADE,
    evaluated      TEXT NOT NULL DEFAULT 'both' CHECK (evaluated IN ('both', 'a', 'b')),
    made_by        TEXT NOT NULL DEFAULT 'system',
    created_at     TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (event_id, partnership_id)
);

CREATE TABLE programme_event_dancers (
    event_id       INTEGER NOT NULL REFERENCES programme_events(id) ON DELETE CASCADE,
    entry_id       INTEGER NOT NULL REFERENCES programme_entries(id) ON DELETE CASCADE,
    event_entry_id INTEGER NOT NULL REFERENCES programme_event_entries(id) ON DELETE CASCADE,
    PRIMARY KEY (event_id, entry_id)
);
