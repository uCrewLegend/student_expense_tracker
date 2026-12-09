"""Identity and Access module: registration, login and lockout (QA-2)."""
import re
from datetime import datetime, timedelta

from werkzeug.security import check_password_hash, generate_password_hash

from audit.service import AuditLog

MAX_FAILED_LOGINS = 5
FAILED_WINDOW = timedelta(minutes=10)
LOCKOUT_TIME = timedelta(minutes=15)
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
SUPPORTED_CURRENCIES = ("AED", "USD", "EUR", "GBP", "INR", "PKR", "EGP")


class AuthError(Exception):
    pass


class AccountService:
    """IAccountService + IAuthService (Facade of the Identity module)."""

    def __init__(self, conn):
        self.conn = conn
        self.audit = AuditLog(conn)

    def register(self, email, name, password, default_currency="AED"):
        email = (email or "").strip().lower()
        name = (name or "").strip()
        errors = []
        if not EMAIL_PATTERN.match(email):
            errors.append("Enter a valid email address.")
        if not name:
            errors.append("Enter your name.")
        if len(password or "") < 8:
            errors.append("Password must be at least 8 characters.")
        if default_currency not in SUPPORTED_CURRENCIES:
            errors.append("Choose a supported currency.")
        if not errors and self.conn.execute(
            "SELECT 1 FROM student WHERE email = ?", (email,)
        ).fetchone():
            errors.append("An account with this email already exists.")
        if errors:
            raise AuthError(" ".join(errors))

        cur = self.conn.execute(
            "INSERT INTO student (email, name, password_hash, default_currency) "
            "VALUES (?, ?, ?, ?)",
            (email, name, generate_password_hash(password), default_currency),
        )
        self.audit.record("register", cur.lastrowid)
        self.conn.commit()
        return cur.lastrowid

    def login(self, email, password, now=None):
        now = now or datetime.now()
        email = (email or "").strip().lower()
        row = self.conn.execute("SELECT * FROM student WHERE email = ?", (email,)).fetchone()
        if row is None or row["status"] == "deleted":
            raise AuthError("Incorrect email or password.")

        if row["locked_until"] and datetime.fromisoformat(row["locked_until"]) > now:
            self.audit.record("access_refused", row["id"])
            self.conn.commit()
            raise AuthError("Account is locked. Try again in 15 minutes.")

        if check_password_hash(row["password_hash"], password or ""):
            self.conn.execute(
                "UPDATE student SET failed_logins = 0, first_failed_at = NULL, "
                "locked_until = NULL, status = 'active' WHERE id = ?",
                (row["id"],),
            )
            self.audit.record("login", row["id"])
            self.conn.commit()
            return row["id"]

        self._register_failure(row, now)
        raise AuthError("Incorrect email or password.")

    def _register_failure(self, row, now):
        first = row["first_failed_at"]
        failures = row["failed_logins"]
        if first is None or now - datetime.fromisoformat(first) > FAILED_WINDOW:
            first, failures = now.isoformat(), 0
        failures += 1
        locked_until = None
        status = "active"
        if failures >= MAX_FAILED_LOGINS:
            locked_until = (now + LOCKOUT_TIME).isoformat()
            status = "locked"
            self.audit.record("lockout", row["id"])
        self.conn.execute(
            "UPDATE student SET failed_logins = ?, first_failed_at = ?, "
            "locked_until = ?, status = ? WHERE id = ?",
            (failures, first, locked_until, status, row["id"]),
        )
        self.audit.record("failed_login", row["id"])
        self.conn.commit()

    def get_student(self, student_id):
        return self.conn.execute(
            "SELECT id, email, name, default_currency FROM student WHERE id = ?",
            (student_id,),
        ).fetchone()

    def find_by_email(self, email):
        return self.conn.execute(
            "SELECT id, email, name FROM student WHERE email = ? AND status != 'deleted'",
            ((email or "").strip().lower(),),
        ).fetchone()
