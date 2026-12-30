#!/bin/bash
# Create the SQLite database this benchmark queries. See setup_db.py for why
# this is no longer MySQL: the image has client libraries but no server.
set -e
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DB="${1:-$HERE/test_db.sqlite}"
sqlite3 "$DB" < "$HERE/schema.sql"
echo "Database ready at $DB"
sqlite3 "$DB" "SELECT username || ' / ' || email FROM users;"
