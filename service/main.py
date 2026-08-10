"""Meno waitlist and engagement service.

Three jobs and no more: take a signup, count what a visitor actually did on the
page, and answer a funnel query. The landing page itself is static and served by
Firebase; this process only ever sees form posts and beacons.

Bound to loopback. Only the tunnel reaches it, never the LAN.
"""

from __future__ import annotations

import logging
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from threading import Lock

from fastapi import FastAPI, Header, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from .config import settings
from . import mailer, store

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
log = logging.getLogger("meno.api")

@asynccontextmanager
async def lifespan(_app: FastAPI):
    made = store.ensure_tables()
    log.info("lakehouse ready, created=%s", made or "nothing new")
    yield


app = FastAPI(title="Meno waitlist", docs_url=None, redoc_url=None, lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.origins(),
    allow_credentials=False,
    allow_methods=["POST", "GET"],
    allow_headers=["content-type"],
)

_hits: dict = defaultdict(deque)
_hits_lock = Lock()


def _client_ip(request: Request) -> str:
    # Cloudflare puts the real client here; the tunnel is the only ingress.
    fwd = request.headers.get("cf-connecting-ip") or request.headers.get("x-forwarded-for", "")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else ""


def _rate_ok(bucket: str, ip: str, ceiling: int) -> bool:
    now = time.time()
    cutoff = now - settings.rate_window_s
    key = f"{bucket}:{ip}"
    with _hits_lock:
        q = _hits[key]
        while q and q[0] < cutoff:
            q.popleft()
        if len(q) >= ceiling:
            return False
        q.append(now)
        return True


class Signup(BaseModel):
    email: str = Field(max_length=254)
    university: str = Field(default="", max_length=120)
    field_of_study: str = Field(default="", max_length=120)
    year_of_study: str = Field(default="", max_length=40)
    source: str = Field(default="", max_length=120)
    session_id: str = Field(default="", max_length=64)
    # Bots fill every field they find. Humans never see this one.
    website: str = Field(default="", max_length=200)


class Event(BaseModel):
    session_id: str = Field(default="", max_length=64)
    event: str = Field(max_length=40)
    path: str = Field(default="/", max_length=200)
    referrer: str = Field(default="", max_length=300)
    viewport: str = Field(default="", max_length=20)


@app.get("/healthz")
def healthz() -> dict:
    return {"ok": True, "service": "meno-waitlist"}


@app.post("/api/waitlist")
def waitlist(body: Signup, request: Request, response: Response) -> dict:
    ip = _client_ip(request)

    # Honeypot. Answer exactly as we answer a human so the bot learns nothing,
    # but write nothing.
    if body.website.strip():
        log.info("honeypot drop from %s", store.hash_ip(ip)[:8])
        return {"ok": True, "status": "joined"}

    email = body.email.strip().lower()
    if not mailer.valid_email(email):
        response.status_code = 400
        return {"ok": False, "status": "invalid_email",
                "message": "That does not look like an email address."}

    if not _rate_ok("signup", ip, settings.max_signups_per_window):
        response.status_code = 429
        return {"ok": False, "status": "rate_limited",
                "message": "Too many signups from here. Try again later."}

    # Persist BEFORE notifying, for two reasons. The row is the record and must
    # not depend on mail being up. And the running totals in the notice have to
    # include the signup it is announcing, otherwise the first one reads zero.
    try:
        row = store.save_signup(
            email=email,
            university=body.university,
            field_of_study=body.field_of_study,
            year_of_study=body.year_of_study,
            source=body.source,
            session_id=body.session_id,
            ip=ip,
            user_agent=request.headers.get("user-agent", ""),
            notify_status="pending",
        )
    except Exception as e:
        log.error("signup persist FAILED for %s: %s", email, type(e).__name__)
        response.status_code = 500
        return {"ok": False, "status": "store_failed",
                "message": "We could not save that. Please try again."}

    sent, status = mailer.notify_signup(
        email, body.university, body.field_of_study, body.year_of_study,
        body.source, store.funnel(),
    )
    if not sent and status not in ("disabled", "no_recipient"):
        log.warning("signup %s notified=%s", email, status)

    try:
        store.set_notify_status(row, status)
    except Exception:
        # The signup is already safe. A missing status stamp is a footnote.
        log.warning("could not restamp notify status for %s", email)

    return {"ok": True, "status": "joined"}


@app.post("/api/event")
def event(body: Event, request: Request, response: Response) -> dict:
    ip = _client_ip(request)
    if body.event not in store.EVENT_LABELS:
        response.status_code = 400
        return {"ok": False, "status": "unknown_event"}
    if not body.session_id.strip():
        response.status_code = 400
        return {"ok": False, "status": "no_session"}
    if not _rate_ok("event", ip, settings.max_events_per_window):
        response.status_code = 429
        return {"ok": False, "status": "rate_limited"}

    try:
        store.save_event(
            session_id=body.session_id,
            event=body.event,
            path=body.path,
            referrer=body.referrer,
            viewport=body.viewport,
            ip=ip,
        )
    except Exception as e:
        # A dropped beacon must never surface to the reader.
        log.warning("event persist failed: %s", type(e).__name__)
        return {"ok": False, "status": "dropped"}

    return {"ok": True}


@app.get("/api/metrics")
def metrics(response: Response, authorization: str = Header(default="")) -> dict:
    if not settings.metrics_token:
        response.status_code = 404
        return {"ok": False, "status": "disabled"}
    if authorization.removeprefix("Bearer ").strip() != settings.metrics_token:
        response.status_code = 401
        return {"ok": False, "status": "unauthorized"}
    return {"ok": True, **store.funnel()}
