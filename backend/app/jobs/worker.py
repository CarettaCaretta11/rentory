"""Background worker process: `python -m app.jobs.worker`. Owner: Minh (Dat owns the email job).

Runs as its own container (see docker-compose.yml), never inside the web process.
Add jobs with `scheduler.add_job(fn, "interval", seconds=N)`. Every job opens its own DB session.
"""

import logging

from apscheduler.schedulers.blocking import BlockingScheduler

from app.core.db import SessionLocal
from app.core.time import utcnow
from app.loans import jobs
from app.notifications.service import send_due_emails

log = logging.getLogger("rentory.worker")


def email_job() -> None:
    with SessionLocal() as db:
        n = send_due_emails(db)
        if n:
            log.info("sent %d email(s)", n)


def loan_job() -> None:
    """M7: expiry and return reminders; M9: extension request expiry. Approval and pickup judge
    deadlines themselves too (RES-STATE-04), so a late run never makes anything usable late."""
    with SessionLocal() as db:
        expired = jobs.expire_reservations(db, utcnow())
        db.commit()
        extensions = jobs.expire_extension_requests(db, utcnow())
        db.commit()
        reminded = jobs.send_return_reminders(db, utcnow())
        db.commit()
        if expired or extensions or reminded:
            log.info(
                "expired %d reservation(s) and %d extension request(s), sent %d reminder(s)",
                expired,
                extensions,
                reminded,
            )


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    scheduler = BlockingScheduler(timezone="UTC")
    scheduler.add_job(email_job, "interval", seconds=10, id="emails", max_instances=1)
    # within 60 s of each reminder's time (MAIL-EVENT-06)
    scheduler.add_job(loan_job, "interval", seconds=30, id="loans", max_instances=1)
    log.info("worker started")
    scheduler.start()


if __name__ == "__main__":
    main()
