#!/usr/bin/env python3
"""Create the SQLite database this benchmark queries.

It used to build a MySQL database, which needed a running server and a root
login. The container image carries MySQL client libraries but no server, so
every candidate failed on connection and the failure was charged to the
candidate rather than to the environment. SQLite needs nothing but a file.

    python3 setup_db.py [path]      # default ./test_db.sqlite
"""
import os
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "test_db.sqlite")
SCHEMA = os.path.join(HERE, "schema.sql")


def main():
    with open(SCHEMA, encoding="utf-8") as f:
        sql = f.read()
    conn = sqlite3.connect(DB_PATH)
    try:
        conn.executescript(sql)
        conn.commit()
        rows = conn.execute("SELECT username, email FROM users").fetchall()
    finally:
        conn.close()
    print(f"Database ready at {DB_PATH}")
    for username, email in rows:
        print(f"  {username} / {email}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
