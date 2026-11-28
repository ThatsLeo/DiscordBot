"""Database SQLite del bot (file data/bot.db).

Tabelle:
- warn_levels: regole dei warn lette dal canale sanzioni (durate in giorni)
- warns: SOLO i warn attivi, con giorno di inizio e di scadenza, moderatore e motivo.
  I warn funzionano A GIORNI (ora italiana): quando la data di oggi raggiunge `expires_on` il warn
  viene cancellato. Non c'è storico: un warn tolto (scaduto, /unwarn, ruolo tolto a mano) sparisce.
- tickets: tutti i ticket aperti e chiusi
- permabans: membri in permaban (ruolo Permaban), con i ruoli da restituire in caso di sban e il giorno
  da cui possono chiedere lo sban (canale privato aperto dal bot)
"""
import datetime
import sqlite3
from pathlib import Path
from zoneinfo import ZoneInfo

TIMEZONE = ZoneInfo("Europe/Rome")  # i "giorni" dei warn sono giorni italiani
DB_PATH = Path(__file__).parent.parent / "data" / "bot.db"
MAX_BACKUPS = 5  # si tengono solo gli ultimi 5 backup (data/bot.db.backup-AAAAMMGG-HHMMSS)

SCHEMA = """
CREATE TABLE IF NOT EXISTS warn_levels (
    level       INTEGER PRIMARY KEY,   -- 1 = Warn 1, 2 = Warn 2, 3 = Permaban
    name        TEXT    NOT NULL,
    days_min    INTEGER,               -- durata minima (NULL = permanente)
    days_max    INTEGER,               -- durata massima (NULL = permanente)
    description TEXT
);

CREATE TABLE IF NOT EXISTS warns (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id     INTEGER NOT NULL,
    user_id      INTEGER NOT NULL,
    level        INTEGER NOT NULL REFERENCES warn_levels(level),
    moderator_id INTEGER,
    reason       TEXT    NOT NULL,
    given_on     TEXT    NOT NULL,     -- giorno in cui è stato dato (AAAA-MM-GG)
    expires_on   TEXT,                 -- giorno in cui scade e viene tolto (AAAA-MM-GG); NULL = non scade
    created_at   TEXT    NOT NULL      -- momento esatto (ISO, UTC), solo informativo
);

CREATE INDEX IF NOT EXISTS idx_warns_member  ON warns (guild_id, user_id);
CREATE INDEX IF NOT EXISTS idx_warns_expires ON warns (expires_on);

CREATE TABLE IF NOT EXISTS tickets (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id      INTEGER NOT NULL,
    channel_id    INTEGER,
    user_id       INTEGER NOT NULL,
    reason        TEXT    NOT NULL,
    status        TEXT    NOT NULL DEFAULT 'open',  -- open | closed
    created_at    TEXT    NOT NULL,
    claimed_by    INTEGER,
    closed_at     TEXT,
    closed_by     INTEGER,
    close_reason  TEXT,
    message_count INTEGER
);

CREATE INDEX IF NOT EXISTS idx_tickets_user    ON tickets (guild_id, user_id, status);
CREATE INDEX IF NOT EXISTS idx_tickets_channel ON tickets (channel_id);

CREATE TABLE IF NOT EXISTS permabans (
    guild_id          INTEGER NOT NULL,
    user_id           INTEGER NOT NULL,
    moderator_id      INTEGER,
    reason            TEXT    NOT NULL,
    given_on          TEXT    NOT NULL,   -- giorno del permaban (AAAA-MM-GG)
    appeal_on         TEXT    NOT NULL,   -- giorno da cui può chiedere lo sban
    saved_roles       TEXT    NOT NULL,   -- ID dei ruoli tolti, separati da virgola
    appeal_channel_id INTEGER,            -- canale privato per lo sban (NULL = non ancora aperto)
    PRIMARY KEY (guild_id, user_id)
);
"""

# Regole dal canale 🚫┃ꜱᴀɴᴢɪᴏɴɪ
DEFAULT_WARN_LEVELS = [
    (1, "Warn 1", 30, 30, "Primo warn: 30 giorni sotto osservazione dei moderatori."),
    (2, "Warn 2", 14, 30, "Ultimatum prima del permaban: da 14 a 30 giorni, "
                          "in aggiunta ai giorni rimanenti del Warn 1."),
    (3, "Permaban", None, None, "Ban permanente. Dopo 30 giorni si può chiedere una valutazione per lo sban; "
                                "in caso di sban si rientra con Warn 1 e Warn 2 per 30 + 30 giorni."),
]


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def to_iso(dt: datetime.datetime | None) -> str | None:
    return dt.astimezone(datetime.timezone.utc).isoformat() if dt else None


def from_iso(value: str | None) -> datetime.datetime | None:
    return datetime.datetime.fromisoformat(value) if value else None


# --- Giorni ---

def today() -> datetime.date:
    """Data di oggi in Italia."""
    return datetime.datetime.now(TIMEZONE).date()


def to_day(value: datetime.date | None) -> str | None:
    return value.isoformat() if value else None


def from_day(value: str | None) -> datetime.date | None:
    return datetime.date.fromisoformat(value) if value else None


def day_start(value: datetime.date) -> datetime.datetime:
    """Mezzanotte (ora italiana) di quel giorno: serve per mostrare le date su Discord."""
    return datetime.datetime.combine(value, datetime.time(), tzinfo=TIMEZONE)


def days_left(expires_on: str | None) -> int | None:
    day = from_day(expires_on)
    return (day - today()).days if day else None


def backup() -> Path | None:
    """Copia di sicurezza del database; poi cancella i backup più vecchi oltre MAX_BACKUPS."""
    if not DB_PATH.exists():
        return None
    target = DB_PATH.with_name(f"{DB_PATH.name}.backup-{datetime.datetime.now():%Y%m%d-%H%M%S}")
    with sqlite3.connect(DB_PATH) as source, sqlite3.connect(target) as dest:
        source.backup(dest)  # copia sicura anche mentre il bot sta usando il database
    backups = sorted(DB_PATH.parent.glob(f"{DB_PATH.name}.backup-*"))
    for old in backups[:-MAX_BACKUPS]:
        old.unlink()
    return target


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _migrate_warns_to_days(conn: sqlite3.Connection) -> None:
    """Vecchio formato (expires_at con data e ora) → giorni (given_on / expires_on)."""
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(warns)")}
    if "expires_at" not in columns:
        return
    backup()
    conn.execute("ALTER TABLE warns ADD COLUMN given_on TEXT")
    conn.execute("ALTER TABLE warns ADD COLUMN expires_on TEXT")
    for row in conn.execute("SELECT id, created_at, expires_at FROM warns").fetchall():
        given = from_iso(row["created_at"]).astimezone(TIMEZONE).date()
        expires = from_iso(row["expires_at"]).astimezone(TIMEZONE).date() if row["expires_at"] else None
        conn.execute("UPDATE warns SET given_on = ?, expires_on = ? WHERE id = ?",
                     (to_day(given), to_day(expires), row["id"]))
    conn.execute("DROP INDEX IF EXISTS idx_warns_expiry")
    conn.execute("ALTER TABLE warns DROP COLUMN expires_at")


def _migrate_remove_history(conn: sqlite3.Connection) -> None:
    """Vecchio formato con storico (colonna status) → solo warn attivi."""
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(warns)")}
    if "status" not in columns:
        return
    backup()
    conn.execute("DELETE FROM warns WHERE status != 'active' OR level = 3")
    for index in ("idx_warns_user", "idx_warns_expiry", "idx_warns_expires_on"):
        conn.execute(f"DROP INDEX IF EXISTS {index}")
    for column in ("status", "ended_at", "ended_by", "end_reason"):
        conn.execute(f"ALTER TABLE warns DROP COLUMN {column}")


def init_db() -> None:
    DB_PATH.parent.mkdir(exist_ok=True)
    with _connect() as conn:
        _migrate_warns_to_days(conn)
        _migrate_remove_history(conn)
        conn.executescript(SCHEMA)
        conn.executemany(
            "INSERT OR IGNORE INTO warn_levels (level, name, days_min, days_max, description) VALUES (?, ?, ?, ?, ?)",
            DEFAULT_WARN_LEVELS,
        )


# --- Livelli ---

def get_warn_level(level: int) -> dict:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM warn_levels WHERE level = ?", (level,)).fetchone()
    return dict(row)


# --- Warn ---

def add_warn(
    guild_id: int,
    user_id: int,
    level: int,
    moderator_id: int | None,
    reason: str,
    given_on: datetime.date,
    expires_on: datetime.date | None,
) -> int:
    with _connect() as conn:
        cur = conn.execute(
            "INSERT INTO warns (guild_id, user_id, level, moderator_id, reason, given_on, expires_on, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (guild_id, user_id, level, moderator_id, reason, to_day(given_on), to_day(expires_on), to_iso(_now())),
        )
        return cur.lastrowid


def get_warn(warn_id: int) -> dict | None:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM warns WHERE id = ?", (warn_id,)).fetchone()
    return dict(row) if row else None


def get_active_warns(guild_id: int, user_id: int) -> list[dict]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM warns WHERE guild_id = ? AND user_id = ? ORDER BY level, given_on",
            (guild_id, user_id),
        ).fetchall()
    return [dict(r) for r in rows]


def get_expired_warns(day: datetime.date | None = None) -> list[dict]:
    """Warn il cui giorno di scadenza è oggi o è già passato."""
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM warns WHERE expires_on IS NOT NULL AND expires_on <= ?", (to_day(day or today()),)
        ).fetchall()
    return [dict(r) for r in rows]


def get_all_active_warns() -> list[dict]:
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM warns ORDER BY expires_on").fetchall()
    return [dict(r) for r in rows]


def set_warn_expiry(warn_id: int, expires_on: datetime.date) -> None:
    with _connect() as conn:
        conn.execute("UPDATE warns SET expires_on = ? WHERE id = ?", (to_day(expires_on), warn_id))


def delete_warn(warn_id: int) -> None:
    with _connect() as conn:
        conn.execute("DELETE FROM warns WHERE id = ?", (warn_id,))


def delete_member_warns(guild_id: int, user_id: int) -> None:
    with _connect() as conn:
        conn.execute("DELETE FROM warns WHERE guild_id = ? AND user_id = ?", (guild_id, user_id))


def count_warns() -> int:
    with _connect() as conn:
        return conn.execute("SELECT COUNT(*) FROM warns").fetchone()[0]


# --- Ticket ---

def add_ticket(guild_id: int, user_id: int, reason: str) -> int:
    with _connect() as conn:
        cur = conn.execute(
            "INSERT INTO tickets (guild_id, user_id, reason, created_at) VALUES (?, ?, ?, ?)",
            (guild_id, user_id, reason, to_iso(_now())),
        )
        return cur.lastrowid


def set_ticket_channel(ticket_id: int, channel_id: int) -> None:
    with _connect() as conn:
        conn.execute("UPDATE tickets SET channel_id = ? WHERE id = ?", (channel_id, ticket_id))


def get_ticket_by_channel(channel_id: int) -> dict | None:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM tickets WHERE channel_id = ?", (channel_id,)).fetchone()
    return dict(row) if row else None


def get_open_ticket(guild_id: int, user_id: int) -> dict | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM tickets WHERE guild_id = ? AND user_id = ? AND status = 'open'", (guild_id, user_id)
        ).fetchone()
    return dict(row) if row else None


def claim_ticket(ticket_id: int, staff_id: int) -> None:
    with _connect() as conn:
        conn.execute("UPDATE tickets SET claimed_by = ? WHERE id = ?", (staff_id, ticket_id))


def close_ticket(ticket_id: int, closed_by: int | None, close_reason: str | None, message_count: int | None) -> None:
    with _connect() as conn:
        conn.execute(
            "UPDATE tickets SET status = 'closed', closed_at = ?, closed_by = ?, close_reason = ?, message_count = ?"
            " WHERE id = ?",
            (to_iso(_now()), closed_by, close_reason, message_count, ticket_id),
        )


def count_tickets() -> dict[str, int]:
    with _connect() as conn:
        rows = conn.execute("SELECT status, COUNT(*) AS n FROM tickets GROUP BY status").fetchall()
    return {r["status"]: r["n"] for r in rows}


# --- Permaban ---

def add_permaban(guild_id: int, user_id: int, moderator_id: int | None, reason: str,
                 given_on: datetime.date, appeal_on: datetime.date, saved_roles: list[int]) -> None:
    with _connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO permabans (guild_id, user_id, moderator_id, reason, given_on, appeal_on, saved_roles)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (guild_id, user_id, moderator_id, reason, to_day(given_on), to_day(appeal_on),
             ",".join(str(r) for r in saved_roles)),
        )


def get_permaban(guild_id: int, user_id: int) -> dict | None:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM permabans WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)).fetchone()
    return dict(row) if row else None


def get_all_permabans() -> list[dict]:
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM permabans ORDER BY appeal_on").fetchall()
    return [dict(r) for r in rows]


def get_permaban_by_channel(channel_id: int) -> dict | None:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM permabans WHERE appeal_channel_id = ?", (channel_id,)).fetchone()
    return dict(row) if row else None


def get_due_appeals(day: datetime.date | None = None) -> list[dict]:
    """Permaban arrivati al giorno dello sban che non hanno ancora il canale privato."""
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM permabans WHERE appeal_channel_id IS NULL AND appeal_on <= ?", (to_day(day or today()),)
        ).fetchall()
    return [dict(r) for r in rows]


def set_appeal_channel(guild_id: int, user_id: int, channel_id: int | None) -> None:
    with _connect() as conn:
        conn.execute("UPDATE permabans SET appeal_channel_id = ? WHERE guild_id = ? AND user_id = ?",
                     (channel_id, guild_id, user_id))


def delete_permaban(guild_id: int, user_id: int) -> None:
    with _connect() as conn:
        conn.execute("DELETE FROM permabans WHERE guild_id = ? AND user_id = ?", (guild_id, user_id))


def saved_role_ids(permaban: dict) -> list[int]:
    return [int(r) for r in permaban["saved_roles"].split(",") if r]
