"""Background worker process.

Runs separately from the web application (Section 5.4) so a worker failure does
not stop the website. Jobs: send and retry queued notifications, and close
budget periods that have ended.

Run:  python worker.py          (loops every 60 seconds)
      python worker.py --once   (runs the jobs once and exits)
"""
import sys
import time
from datetime import datetime

import database
from budget.service import BudgetService
from notifications.service import NotificationService

INTERVAL_SECONDS = 60


def run_jobs(conn):
    sent, failed = NotificationService(conn).deliver_pending()
    closed = BudgetService(conn).close_ended_periods()
    return sent, failed, closed


def main():
    conn = database.init_db()
    once = "--once" in sys.argv
    while True:
        sent, failed, closed = run_jobs(conn)
        print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] notifications sent: {sent}, "
              f"failed (will retry): {failed}, budget periods closed: {closed}")
        if once:
            break
        time.sleep(INTERVAL_SECONDS)
    conn.close()


if __name__ == "__main__":
    main()
