# Meno landing page, waitlist and engagement capture

Built 2026-08-10. The job is narrow and worth stating plainly: find out whether
university students actually want this, before any more of it gets built.

## The name

`Meno` is Plato's dialogue in which Socrates draws a geometric proof out of a
boy who does not know geometry, by questioning alone and without ever supplying
the answer. That is the product thesis, so the brand is the source text.

Deliberately **not** NYU branded. Three reasons: NYU is a trademark we do not
own, the app generalises to any university, and the app gallery already
describes this exhibit without NYU in the copy.

Checked before committing to it: no education-sector conflict found for `Meno`.
Rejected on real conflicts rather than taste were Whetstone (Whetstone
Education, acquired by SchoolMint), Firsthand (firsthand.co sells to
universities), Cairn (Cairn University, Cairn.info), Socratic (Google) and
Praxis (ETS). **A formal USPTO search is still owed before any spend on the
brand.** A DNS check is not a trademark search.

## Shape

    Firebase static  ──POST──▶  cloudflared  ──▶  127.0.0.1:8146  ──▶  lakehouse
    public/index.html                              service/main.py       RealtimeData
                                                        │
                                                        └──▶ Proton Bridge :1025

The page is static and carries no secrets. The service does three things and no
more: take a signup, count what a visitor did, answer a funnel query.

## Why the pieces are where they are

**Existing lakehouse tenant, not a new one.** Signups for a realtimedata.ai
property belong beside the other `RealtimeData` leads. Two tables, `meno_waitlist`
and `meno_events`.

**Every write is a merge_insert on a deterministic key.** A double submit, a
retry or a replayed beacon converges to one row. The engagement numbers are the
whole point of this exercise, so they must not inflate under retry.

**One event row per session per event type.** A student who scrolls the page
twice is one reader. The funnel has to say so.

**Persist before notify.** Learned the hard way during the first end to end run:
computing the running totals before the save meant the very first signup was
announced as `Signups 0`. The row is written first, then the totals are read,
then the notice goes out, then the send status is restamped onto the same key.

**Mail is best effort, the row is the record.** A failed send lands on the row
as `notify_status=failed:...` rather than losing a signup. Covered by
`test_send_failure_still_keeps_the_signup`.

**IP is hashed with a salt, never stored raw.** Covered by
`test_ip_is_never_stored_raw`.

**Honeypot answers exactly like success.** A bot that fills the hidden `website`
field gets `{"ok": true}` and nothing is written, so it learns nothing.

## Where the signup notice actually lands

Verified end to end 2026-08-10, not assumed. The notice is addressed to both
`travis.dayton@realtimedata.ai` and `travisedwarddayton@gmail.com`.

On the Proton side it does **not** arrive in INBOX. An existing filter routes
realtimedata.ai mail into `Folders/RealTimeData`, the same folder the disk space
alerts land in. If inbox delivery is wanted, either relax that Proton filter or
send the notice `From` an address the filter does not catch.

Proton Bridge also **rewrites `Reply-To`** in transit. The service sets it to
the student's address, proven by `test_notice_totals_include_the_signup_being_announced`,
but the delivered copy shows the sender instead. The student address is in the
body regardless.

## SEO, what is built and what is not

Built: single canonical page with title, meta description, Open Graph and
Twitter cards, JSON-LD for `Organization`, `SoftwareApplication` and a four
question `FAQPage`, semantic heading order, `robots.txt` and `sitemap.xml`,
security headers, and no render blocking beyond one font request.

The wedge is deliberate. The market is saturated with "best AI tools for
students" and "write essays faster". Meno cannot win those and should not try.
It targets the opposite intent: integrity and comprehension. The FAQ schema
answers "will this write my essay", "is this academic misconduct" and "can my
professor see my record" because those are the questions this audience actually
types.

**Not built, and deliberately so:** the programmatic content scale out. The
Apostles site proved the pattern with 334 `/colleges/*` pages. The same play
here would be one page per course or per topic. That is a lot of pages to hang
on an unvalidated product, so it waits until the waitlist says students want
this. Do not scale content before the signal.

## Measuring engagement

Depth markers are tied to real landmarks rather than arbitrary scroll
percentages, so the funnel says what a reader actually reached:

| event | meaning |
| --- | --- |
| `view` | landing page opened |
| `read_dialogue` | scrolled past the Socratic exchange |
| `read_half` | reached the capability blocks |
| `read_end` | reached the waitlist form |
| `cta_click` | clicked a join button |
| `form_start` | typed into the email field |
| `form_submit` | submitted the form |

Read the funnel with the token from `/home/deathstar/.config/meno/env`:

    curl -s -H "Authorization: Bearer $MENO_METRICS_TOKEN" \
      http://127.0.0.1:8146/api/metrics

The number that decides whether to keep building is `read_end` against
`signups`. Readers who reach the form and do not join are the ones telling you
the offer is wrong. Readers who never reach it are telling you the page is.

## Run it

    sudo cp systemd/meno-waitlist.service /etc/systemd/system/
    sudo systemctl enable --now meno-waitlist

Note this box has a documented hazard: `systemctl daemon-reload` revokes
`--gpus` from running containers. Check `infra_docker_gpu_daemon_reload` before
reloading.

Tests: `./.venv/bin/python -m pytest tests/ -q`
