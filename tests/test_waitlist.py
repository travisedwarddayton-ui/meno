"""Behaviour tests for the waitlist and engagement endpoints.

Every test runs against a throwaway lakehouse directory so the real
`RealtimeData` tenant is never touched by a test run.
"""

from __future__ import annotations

import os
import tempfile

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(monkeypatch):
    tmp = tempfile.mkdtemp(prefix="meno-test-")
    os.environ["MENO_LAKEHOUSE_URI"] = tmp
    os.environ["MENO_EMAIL"] = "0"            # never send from a test
    os.environ["MENO_METRICS_TOKEN"] = "test-token"

    import importlib
    from service import config as cfg
    importlib.reload(cfg)
    from service import store as st
    importlib.reload(st)
    from service import main as m
    importlib.reload(m)

    with TestClient(m.app) as c:
        yield c


def test_healthz(client):
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json()["ok"] is True


def test_signup_accepted_and_persisted(client):
    r = client.post("/api/waitlist", json={
        "email": "Ada@Uni.edu", "university": "Somewhere", "session_id": "s1",
    })
    assert r.status_code == 200
    assert r.json() == {"ok": True, "status": "joined"}

    from service import store as st
    rows = st.db().open_table(st.WAITLIST).to_pandas()
    assert len(rows) == 1
    # Stored lowercased so the same person cannot appear twice by casing.
    assert rows.iloc[0]["email"] == "ada@uni.edu"


def test_signup_is_idempotent(client):
    for _ in range(3):
        client.post("/api/waitlist", json={"email": "same@uni.edu", "session_id": "s2"})
    from service import store as st
    assert st.db().open_table(st.WAITLIST).count_rows() == 1


def test_bad_email_rejected(client):
    r = client.post("/api/waitlist", json={"email": "not-an-email"})
    assert r.status_code == 400
    assert r.json()["status"] == "invalid_email"


def test_honeypot_is_silently_dropped(client):
    r = client.post("/api/waitlist", json={
        "email": "bot@spam.com", "website": "http://spam.example",
    })
    # Looks identical to success so the bot learns nothing.
    assert r.status_code == 200 and r.json()["ok"] is True
    from service import store as st
    rows = st.db().open_table(st.WAITLIST).to_pandas()
    assert "bot@spam.com" not in list(rows["email"])


def test_rate_limit_blocks_a_flood(client):
    codes = []
    for i in range(8):
        r = client.post("/api/waitlist", json={"email": f"u{i}@uni.edu"})
        codes.append(r.status_code)
    assert 429 in codes, "a flood from one address must be stopped"


def test_event_recorded_once_per_session(client):
    for _ in range(4):
        client.post("/api/event", json={"session_id": "s9", "event": "view"})
    from service import store as st
    assert st.db().open_table(st.EVENTS).count_rows() == 1


def test_unknown_event_rejected(client):
    r = client.post("/api/event", json={"session_id": "s9", "event": "made_up"})
    assert r.status_code == 400


def test_ip_is_never_stored_raw(client):
    client.post("/api/waitlist", json={"email": "priv@uni.edu"},
                headers={"cf-connecting-ip": "203.0.113.9"})
    from service import store as st
    rows = st.db().open_table(st.WAITLIST).to_pandas()
    assert "203.0.113.9" not in list(rows["ip_hash"])


def test_metrics_needs_the_token(client):
    assert client.get("/api/metrics").status_code == 401
    r = client.get("/api/metrics", headers={"Authorization": "Bearer test-token"})
    assert r.status_code == 200 and r.json()["ok"] is True


def test_notice_totals_include_the_signup_being_announced(client, monkeypatch):
    """The first signup must not be announced as 'Signups 0'."""
    import smtplib
    captured = {}

    class FakeSMTP:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def ehlo(self): pass
        def starttls(self): raise smtplib.SMTPException("no tls on loopback")
        def login(self, *a): pass
        def send_message(self, msg): captured["msg"] = msg

    from service import config as cfg, mailer as ml
    monkeypatch.setattr(cfg.settings, "email_enabled", True)
    monkeypatch.setattr(ml.settings, "email_enabled", True)
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)

    client.post("/api/waitlist", json={"email": "first@uni.edu"})

    msg = captured["msg"]
    body = msg.get_payload(decode=True).decode()
    assert "Signups            1" in body, f"totals excluded the new signup:\n{body}"
    # Replying to the notice should reach the student, not bounce back to us.
    assert msg["Reply-To"] == "first@uni.edu"


def test_send_failure_still_keeps_the_signup(client, monkeypatch):
    import smtplib
    from service import config as cfg, mailer as ml, store as st

    def boom(*a, **k):
        raise OSError("bridge down")

    monkeypatch.setattr(cfg.settings, "email_enabled", True)
    monkeypatch.setattr(ml.settings, "email_enabled", True)
    monkeypatch.setattr(smtplib, "SMTP", boom)

    r = client.post("/api/waitlist", json={"email": "kept@uni.edu"})
    assert r.status_code == 200 and r.json()["ok"] is True

    rows = st.db().open_table(st.WAITLIST).to_pandas()
    row = rows[rows["email"] == "kept@uni.edu"].iloc[0]
    assert row["notify_status"].startswith("failed:"), row["notify_status"]


def test_funnel_counts_conversion(client):
    client.post("/api/event", json={"session_id": "a", "event": "view"})
    client.post("/api/event", json={"session_id": "b", "event": "view"})
    client.post("/api/waitlist", json={"email": "one@uni.edu"})
    r = client.get("/api/metrics", headers={"Authorization": "Bearer test-token"})
    body = r.json()
    assert body["signups"] == 1
    assert body["events"]["view"] == 2
    assert body["conversion_pct"] == 50.0
