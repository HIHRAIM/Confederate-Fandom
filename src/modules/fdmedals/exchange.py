"""The file dem_bot and fd_bot share about the beans of a Medals page.

The two bots run as two processes on one machine and never call each other;
they meet in this SQLite file instead. Each side writes only its own
columns, so neither overwrites the other's work:

* `page_users` and `page_reads` — fd_bot, at every pass: the page as read
  (each entry's beans and cosmetics; the revision).
* `accounts` — one row per Fandom account the bot keeps. dem_bot writes
  who it is (`user_id`, `hint_name`), its `state` (pending, managed,
  released) and what its entry should show (`beans`, `cosmetics`), and on
  taking an account in the values it took (`base_*`). fd_bot writes the
  entry's name on the page (`wiki_name`, `resolved_at`), the values it is
  saving (`pending_*`) and, once saved, the new `base_*`.
* `deltas` — fd_bot, when an entry differs from what the bot last wrote: a
  hand edit, handed over; dem_bot marks it `applied_at`.

**The schema is written twice**, here and in
dem_bot/src/economy/modules/fdmedals/exchange.py, and the two must stay the
same;
`SCHEMA_VERSION` (PRAGMA user_version) lets each side refuse a file the
other has moved on from. Cosmetics are JSON objects `{name: qty}`.
"""
import json
import sqlite3

SCHEMA_VERSION = 1

SCHEMA = """
-- The page as fd_bot last read it: one row per entry of dataUser.
CREATE TABLE IF NOT EXISTS page_users (
    name TEXT PRIMARY KEY,
    beans INTEGER NOT NULL,
    cosmetics TEXT NOT NULL,
    read_at INTEGER NOT NULL
);
-- fd_bot's last pass: the revision read and saved, and an error if any.
CREATE TABLE IF NOT EXISTS page_reads (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    revid INTEGER,
    saved_revid INTEGER,
    read_at INTEGER NOT NULL,
    error TEXT
);
-- The Fandom accounts the bot keeps beans and cosmetics for.
CREATE TABLE IF NOT EXISTS accounts (
    fandom_key TEXT PRIMARY KEY,
    user_id INTEGER,
    hint_name TEXT,
    wiki_name TEXT,
    resolved_at INTEGER,
    state TEXT NOT NULL,
    beans INTEGER,
    cosmetics TEXT,
    base_beans INTEGER,
    base_cosmetics TEXT,
    pending_beans INTEGER,
    pending_cosmetics TEXT,
    updated_at INTEGER
);
-- Hand edits of kept entries, found by fd_bot and applied by dem_bot.
CREATE TABLE IF NOT EXISTS deltas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fandom_key TEXT NOT NULL,
    beans INTEGER NOT NULL,
    cosmetics TEXT NOT NULL,
    seen_at INTEGER NOT NULL,
    applied_at INTEGER
);
"""

def connect(path):
    """An open connection to the shared file, its tables created.

    A short busy timeout: the other bot holds the file only for the moment
    of a write, and a pass that finds it busy longer is better skipped than
    left waiting. Raises RuntimeError for a file of another schema version."""
    conn = sqlite3.connect(path, timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version not in (0, SCHEMA_VERSION):
        conn.close()
        raise RuntimeError(f"{path} has schema version {version}, expected {SCHEMA_VERSION}")
    conn.executescript(SCHEMA)
    conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
    conn.commit()
    return conn

def load_items(text):
    """{name: qty} from a stored JSON object, {} for nothing."""
    if not text:
        return {}
    data = json.loads(text)
    return {str(k): int(v) for k, v in data.items() if int(v)}

def dump_items(items):
    """A stored JSON object of {name: qty}, zeros left out, sorted."""
    return json.dumps({k: int(v) for k, v in sorted(items.items()) if int(v)},
                      ensure_ascii=False, separators=(",", ":"))
