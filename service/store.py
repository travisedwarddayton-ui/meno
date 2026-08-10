"""Persistence into Deathstar-Lakehouse, tenant `RealtimeData`.

Two tables, both written with merge_insert on a deterministic key so a double
submit, a retry, or a replayed beacon converges to the same row instead of
inflating the numbers we are trying to measure.

Readable columns sit beside coded ones (`event_label` next to `event`,
`created_iso` next to `created`) so the funnel is answerable in plain SQL
without this module in hand.
"""

from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
from typing import Optional

import lancedb
import pyarrow as pa

from .config import settings

log = logging.getLogger("meno.store")

_lock = threading.Lock()
_db = None

WAITLIST = "meno_waitlist"
EVENTS = "meno_events"

# What each engagement event means, kept next to the code so the stored
# event_label is never guesswork for whoever reads the table later.
EVENT_LABELS = {
    "view": "landing page opened",
    "read_dialogue": "scrolled past the Socratic exchange",
    "read_half": "reached halfway down the page",
    "read_end": "reached the waitlist form",
    "cta_click": "clicked a join button",
    "form_start": "typed into the email field",
    "form_submit": "submitted the waitlist form",
}

SCHEMAS = {
    WAITLIST: pa.schema([
        ("email", pa.string()),
        ("university", pa.string()),
        ("field_of_study", pa.string()),
        ("year_of_study", pa.string()),
        ("source", pa.string()),
        ("session_id", pa.string()),
        ("ip_hash", pa.string()),
        ("user_agent", pa.string()),
        ("created", pa.float64()),
        ("created_iso", pa.string()),
        ("notify_status", pa.string()),
    ]),
    EVENTS: pa.schema([
        ("key", pa.string()),
        ("session_id", pa.string()),
        ("event", pa.string()),
        ("event_label", pa.string()),
        ("path", pa.string()),
        ("referrer", pa.string()),
        ("viewport", pa.string()),
        ("ip_hash", pa.string()),
        ("ts", pa.float64()),
        ("ts_iso", pa.string()),
    ]),
}

KEYS = {WAITLIST: "email", EVENTS: "key"}


def _iso(ts: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def hash_ip(ip: str) -> str:
    """One way. The table must never hold a reversible address."""
    return hashlib.sha256((settings.ip_salt + "|" + (ip or "")).encode()).hexdigest()[:32]


def db():
    global _db
    with _lock:
        if _db is None:
            os.makedirs(settings.lakehouse_uri, exist_ok=True)
            _db = lancedb.connect(settings.lakehouse_uri)
        return _db


def _table_names(conn) -> list:
    names = conn.list_tables()
    # lancedb 0.34 returns a response object; older versions return a plain list.
    return list(getattr(names, "tables", names))


def ensure_tables() -> list:
    """Idempotent. Creating an already-created table is a no-op."""
    conn = db()
    have = set(_table_names(conn))
    made = []
    for name, schema in SCHEMAS.items():
        if name not in have:
            conn.create_table(name, schema=schema)
            made.append(name)
    return made


def _open(name: str):
    conn = db()
    if name not in set(_table_names(conn)):
        ensure_tables()
    return conn.open_table(name)


def _merge(name: str, row: dict) -> None:
    tbl = _open(name)
    key = KEYS[name]
    tbl.merge_insert(key).when_matched_update_all().when_not_matched_insert_all().execute([row])


def save_signup(
    email: str,
    university: str,
    field_of_study: str,
    year_of_study: str,
    source: str,
    session_id: str,
    ip: str,
    user_agent: str,
    notify_status: str,
) -> dict:
    """Writes the row and hands it back so the caller can restamp the send
    status without inventing a second, drifting copy of the same record."""
    now = time.time()
    row = {
        "email": email.strip().lower(),
        "university": university[:120],
        "field_of_study": field_of_study[:120],
        "year_of_study": year_of_study[:40],
        "source": source[:120],
        "session_id": session_id[:64],
        "ip_hash": hash_ip(ip),
        "user_agent": (user_agent or "")[:300],
        "created": now,
        "created_iso": _iso(now),
        "notify_status": notify_status[:60],
    }
    _merge(WAITLIST, row)
    return row


def set_notify_status(row: dict, status: str) -> None:
    """Restamps only the send status. Same key, so `created` never drifts."""
    row = dict(row, notify_status=status[:60])
    _merge(WAITLIST, row)


def save_event(
    session_id: str,
    event: str,
    path: str,
    referrer: str,
    viewport: str,
    ip: str,
) -> None:
    now = time.time()
    # One row per session per event type. A student who scrolls the page twice
    # is one reader, not two, and the funnel has to say so.
    key = f"{session_id[:64]}:{event}"
    _merge(EVENTS, {
        "key": key,
        "session_id": session_id[:64],
        "event": event,
        "event_label": EVENT_LABELS.get(event, event),
        "path": (path or "/")[:200],
        "referrer": (referrer or "")[:300],
        "viewport": (viewport or "")[:20],
        "ip_hash": hash_ip(ip),
        "ts": now,
        "ts_iso": _iso(now),
    })


def funnel() -> dict:
    """Read-only engagement summary. Plain counts, no modelling."""
    conn = db()
    have = set(_table_names(conn))
    out = {"signups": 0, "events": {}, "unique_sessions": 0, "conversion_pct": 0.0}

    if WAITLIST in have:
        out["signups"] = conn.open_table(WAITLIST).count_rows()

    if EVENTS in have:
        tbl = conn.open_table(EVENTS)
        if tbl.count_rows():
            df = tbl.to_pandas()
            out["events"] = df.groupby("event").size().to_dict()
            out["unique_sessions"] = int(df["session_id"].nunique())

    views = int(out["events"].get("view", 0))
    if views:
        out["conversion_pct"] = round(100.0 * out["signups"] / views, 2)
    return out
