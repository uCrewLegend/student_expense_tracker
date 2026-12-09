"""Audit Log module: records security events without any expense content (FR-34)."""

ALLOWED_EVENTS = {
    "register", "login", "failed_login", "lockout", "logout",
    "access_refused", "budget_created", "budget_deactivated", "budget_deleted",
}


class AuditLog:
    """IAuditLog: write-only for other modules."""

    def __init__(self, conn):
        self.conn = conn

    def record(self, event_type, student_id=None):
        if event_type not in ALLOWED_EVENTS:
            raise ValueError(f"Unknown audit event: {event_type}")
        self.conn.execute(
            "INSERT INTO audit_event (student_id, event_type) VALUES (?, ?)",
            (student_id, event_type),
        )

    def query(self, student_id=None, limit=50):
        sql = "SELECT * FROM audit_event"
        args = []
        if student_id is not None:
            sql += " WHERE student_id = ?"
            args.append(student_id)
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        return self.conn.execute(sql, args).fetchall()
