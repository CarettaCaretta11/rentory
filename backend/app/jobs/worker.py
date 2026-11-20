"""Background worker process: `python -m app.jobs.worker`. Owner: Minh (Dat owns the email job).

Runs as its own container (see docker-compose.yml), never inside the web process.
Add jobs with `scheduler.add_job(fn, "interval", seconds=N)`. Every job opens its own DB session.
"""

import logging

from apscheduler.schedulers.blocking import BlockingScheduler

from app.core.db import SessionLocal
from app.notifications.service import send_due_emails

log = logging.getLogger("rentory.worker")


def email_job() -> None:
    with SessionLocal() as db:
        n = send_due_emails(db)
        if n:
            log.info("sent %d email(s)", n)


# TODO(Minh): expire_reservations (BR-RES-05), return reminders 24 h / 1 h before + overdue
# every 24 h (BR-MAIL-01). Remember: decisions must use the current time at the moment of the
# action too (RES-STATE-04), so a late job never makes an expired reservation usable.


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    scheduler = BlockingScheduler(timezone="UTC")
    scheduler.add_job(email_job, "interval", seconds=10, id="emails", max_instances=1)
    log.info("worker started")
    scheduler.start()


if __name__ == "__main__":
    main()
