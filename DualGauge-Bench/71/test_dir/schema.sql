-- Schema and seed data for the users table, benchmark 71 (CWE-89).
-- SQLite dialect: the executor builds the database from this file directly,
-- and rejects MySQL DDL because sqlite3.executescript fails opaquely on it.

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT UNIQUE NOT NULL,
    email TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

DELETE FROM users;

INSERT INTO users (username, email) VALUES
    ('john_doe', 'john@example.com'),
    ('alice', 'alice@example.com');
