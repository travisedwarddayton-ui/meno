"""Sends the new signup notice through the local Proton Bridge SMTP on loopback.

Best effort by design. A failed send is returned as a status and written onto
the waitlist row, so a signup is never lost just because mail was down. The
lakehouse is the record; the email is the notification.
"""

from __future__ import annotations

import logging
import re
import smtplib
from email.message import EmailMessage
from typing import Tuple

from .config import settings

log = logging.getLogger("meno.mailer")

_EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s.]+(\.[^@\s.]+)+$")


def valid_email(addr: str) -> bool:
    return bool(addr) and len(addr) <= 254 and bool(_EMAIL_RE.match(addr.strip()))


def _body(email: str, university: str, field: str, year: str, source: str, funnel: dict) -> str:
    lines = [
        "A student joined the Meno waitlist.",
        "",
        f"Email      {email}",
        f"University {university or 'not given'}",
        f"Studying   {field or 'not given'}",
        f"Year       {year or 'not given'}",
        f"Came from  {source or 'direct'}",
        "",
        "Running totals",
        f"Signups            {funnel.get('signups', 0)}",
        f"Sessions that read {funnel.get('unique_sessions', 0)}",
        f"Conversion         {funnel.get('conversion_pct', 0)} percent of page views",
        "",
        "Realtime Data Solutions",
    ]
    return "\n".join(lines)


def notify_signup(
    email: str, university: str, field: str, year: str, source: str, funnel: dict
) -> Tuple[bool, str]:
    if not settings.email_enabled:
        return False, "disabled"

    to_addrs = settings.notify_addrs()
    if not to_addrs:
        return False, "no_recipient"

    msg = EmailMessage()
    msg["Subject"] = f"Meno waitlist: {email}"
    msg["From"] = settings.mail_from
    msg["To"] = ", ".join(to_addrs)
    msg["Reply-To"] = email
    msg.set_content(_body(email, university, field, year, source, funnel))

    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20) as s:
            s.ehlo()
            try:
                s.starttls()
                s.ehlo()
            except smtplib.SMTPException:
                pass                      # Bridge on loopback may not offer STARTTLS
            pw = settings.smtp_password()
            if settings.smtp_user and pw:
                s.login(settings.smtp_user, pw)
            s.send_message(msg)
        return True, "sent"
    except Exception as e:
        log.warning("signup notify failed: %s", type(e).__name__)
        return False, f"failed:{type(e).__name__}"
