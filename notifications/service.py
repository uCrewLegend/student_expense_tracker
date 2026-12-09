"""Notifications module.

Uses the outbox approach from Section 6.5: a notification row is written in the
same transaction as the change that caused it, and the background worker sends
and retries it. Email delivery is behind its own adapter.
"""
import os

MAX_ATTEMPTS = 5


class EmailDeliveryGateway:
    """Stand-in for the external Email Delivery Service.

    Set EMAIL_SERVICE_OFFLINE=1 to simulate a delivery failure.
    """

    def deliver(self, student_id, message):
        if os.environ.get("EMAIL_SERVICE_OFFLINE") == "1":
            raise ConnectionError("Email delivery service is unavailable")
        return True


class NotificationService:
    """INotificationService (Facade of the Notifications module)."""

    def __init__(self, conn, gateway=None):
        self.conn = conn
        self.gateway = gateway or EmailDeliveryGateway()

    def send(self, student_id, message, channel="in-app"):
        """Queue a notification. Does not commit: it joins the caller's transaction."""
        status = "sent" if channel == "in-app" else "pending"
        self.conn.execute(
            "INSERT INTO notification (student_id, message, channel, status) VALUES (?, ?, ?, ?)",
            (student_id, message, channel, status),
        )

    def deliver_pending(self):
        """Called by the background worker. Returns (sent, failed)."""
        rows = self.conn.execute(
            "SELECT * FROM notification WHERE status IN ('pending', 'failed') AND attempts < ?",
            (MAX_ATTEMPTS,),
        ).fetchall()
        sent = failed = 0
        for row in rows:
            try:
                self.gateway.deliver(row["student_id"], row["message"])
                self.conn.execute(
                    "UPDATE notification SET status = 'sent', attempts = attempts + 1 WHERE id = ?",
                    (row["id"],),
                )
                sent += 1
            except ConnectionError:
                self.conn.execute(
                    "UPDATE notification SET status = 'failed', attempts = attempts + 1 WHERE id = ?",
                    (row["id"],),
                )
                failed += 1
        self.conn.commit()
        return sent, failed

    def list_for_student(self, student_id, limit=30):
        return self.conn.execute(
            "SELECT * FROM notification WHERE student_id = ? ORDER BY id DESC LIMIT ?",
            (student_id, limit),
        ).fetchall()

    def unread_count(self, student_id):
        return self.conn.execute(
            "SELECT COUNT(*) FROM notification WHERE student_id = ? AND is_read = 0",
            (student_id,),
        ).fetchone()[0]

    def mark_all_read(self, student_id):
        self.conn.execute("UPDATE notification SET is_read = 1 WHERE student_id = ?", (student_id,))
        self.conn.commit()
