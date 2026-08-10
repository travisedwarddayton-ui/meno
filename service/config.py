"""Settings for the Meno waitlist and engagement service.

Everything is env-overridable so the same image runs in dev and on the box with
no code change. Defaults are the safe ones: email OFF, loopback bind, and the
existing `RealtimeData` lakehouse tenant rather than a new one.
"""

from __future__ import annotations

import os


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


class Settings:
    # Deathstar-Lakehouse, existing tenant. NOT a new tenant: waitlist signups
    # for a realtimedata.ai property belong beside the other RealtimeData leads.
    lakehouse_uri: str = os.getenv(
        "MENO_LAKEHOUSE_URI", "/mnt/projects/Deathstar-Lakehouse/lance/RealtimeData"
    )

    # Proton Bridge on loopback. Same path the disk-space alerts already use.
    smtp_host: str = os.getenv("MENO_SMTP_HOST", "127.0.0.1")
    smtp_port: int = _int("MENO_SMTP_PORT", 1025)
    smtp_user: str = os.getenv("MENO_SMTP_USER", "")
    smtp_pass: str = os.getenv("MENO_SMTP_PASS", "")
    smtp_pass_file: str = os.getenv("MENO_SMTP_PASS_FILE", "")
    mail_from: str = os.getenv("MENO_MAIL_FROM", "travis.dayton@realtimedata.ai")
    # Where a new signup lands. Comma separated; both inboxes by default.
    notify_to: str = os.getenv(
        "MENO_NOTIFY_TO",
        "travis.dayton@realtimedata.ai,travisedwarddayton@gmail.com",
    )
    email_enabled: bool = os.getenv("MENO_EMAIL", "0") == "1"

    # Browsers post from the published origin; nothing else may.
    allowed_origins: str = os.getenv(
        "MENO_ALLOWED_ORIGINS",
        "https://meno.realtimedata.ai,http://127.0.0.1:8146,http://localhost:8146",
    )

    # Per-IP ceilings. Generous for a human, useless for a scraper.
    rate_window_s: int = _int("MENO_RATE_WINDOW_S", 3600)
    max_signups_per_window: int = _int("MENO_MAX_SIGNUPS", 5)
    max_events_per_window: int = _int("MENO_MAX_EVENTS", 400)

    # Guards the read-only funnel endpoint. Empty disables the endpoint entirely
    # rather than leaving it open.
    metrics_token: str = os.getenv("MENO_METRICS_TOKEN", "")

    # Salts the stored IP hash so the table never holds a reversible address.
    ip_salt: str = os.getenv("MENO_IP_SALT", "meno-local-dev-salt")

    def smtp_password(self) -> str:
        if self.smtp_pass:
            return self.smtp_pass
        if self.smtp_pass_file and os.path.exists(self.smtp_pass_file):
            with open(self.smtp_pass_file, "r", encoding="utf-8") as fh:
                return fh.read().strip()
        return ""

    def origins(self) -> list[str]:
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]

    def notify_addrs(self) -> list[str]:
        return [a.strip() for a in self.notify_to.split(",") if a.strip()]


settings = Settings()
