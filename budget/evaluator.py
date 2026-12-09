"""UC-10 Evaluate Budget Status (internal to the Budget module).

Follows the Budget Lifecycle state machine: Within Limit, Near Limit, Exceeded.
A notification is sent only when a level is newly reached, and one combined
notification is sent if both thresholds are crossed at once.
"""
from dataclasses import dataclass

from notifications.service import NotificationService

LEVEL_ORDER = {"within": 0, "near": 1, "exceeded": 2}


@dataclass
class BudgetStatus:
    budget_id: int
    period_id: int
    scope: str
    period_type: str
    start_date: str
    end_date: str
    limit_amount: float
    threshold: int
    used: float
    level: str

    @property
    def remaining(self):
        return round(self.limit_amount - self.used, 2)

    @property
    def percent_used(self):
        return round(self.used / self.limit_amount * 100, 1)

    @property
    def threshold_amount(self):
        return round(self.limit_amount * self.threshold / 100, 2)


def spending_level(used, limit_amount, threshold):
    threshold_amount = limit_amount * threshold / 100
    if used > limit_amount:
        return "exceeded"
    if used >= threshold_amount:
        return "near"
    return "within"


class BudgetEvaluator:
    def __init__(self, conn, notifications=None):
        self.conn = conn
        self.notifications = notifications or NotificationService(conn)

    def amount_used(self, student_id, category_id, start_date, end_date):
        sql = ("SELECT COALESCE(SUM(amount), 0) FROM spending "
               "WHERE student_id = ? AND spend_date BETWEEN ? AND ?")
        args = [student_id, start_date, end_date]
        if category_id is not None:
            sql += " AND category_id = ?"
            args.append(category_id)
        return round(self.conn.execute(sql, args).fetchone()[0], 2)

    def status_of(self, budget_row, period_row):
        used = self.amount_used(budget_row["student_id"], budget_row["category_id"],
                                period_row["start_date"], period_row["end_date"])
        return BudgetStatus(
            budget_id=budget_row["id"], period_id=period_row["id"],
            scope=budget_row["scope_name"], period_type=budget_row["period_type"],
            start_date=period_row["start_date"], end_date=period_row["end_date"],
            limit_amount=budget_row["limit_amount"], threshold=budget_row["alert_threshold"],
            used=used,
            level=spending_level(used, budget_row["limit_amount"], budget_row["alert_threshold"]),
        )

    def evaluate_affected(self, student_id, category_id, spend_date):
        """Re-evaluate every active budget that covers this category and date.

        Does not commit: it runs inside the caller's transaction (UC-03 step 7).
        """
        rows = self.conn.execute(
            "SELECT b.*, COALESCE(c.name, 'Overall') AS scope_name, "
            "       p.id AS period_id, p.start_date, p.end_date, p.last_level "
            "FROM budget b "
            "JOIN budget_period p ON p.budget_id = b.id AND p.is_closed = 0 "
            "LEFT JOIN category c ON c.id = b.category_id "
            "WHERE b.student_id = ? AND b.status = 'active' "
            "  AND (b.category_id IS NULL OR b.category_id = ?) "
            "  AND ? BETWEEN p.start_date AND p.end_date",
            (student_id, category_id, spend_date),
        ).fetchall()

        statuses = []
        for row in rows:
            period = {"id": row["period_id"], "start_date": row["start_date"],
                      "end_date": row["end_date"]}
            status = self.status_of(row, period)
            self._notify_if_newly_crossed(student_id, row["last_level"], status)
            self.conn.execute("UPDATE budget_period SET last_level = ? WHERE id = ?",
                              (status.level, status.period_id))
            statuses.append(status)
        return statuses

    def _notify_if_newly_crossed(self, student_id, previous_level, status):
        if LEVEL_ORDER[status.level] <= LEVEL_ORDER[previous_level]:
            return
        newly = [lvl for lvl in ("near", "exceeded")
                 if LEVEL_ORDER[previous_level] < LEVEL_ORDER[lvl] <= LEVEL_ORDER[status.level]]
        for lvl in newly:
            self.conn.execute("INSERT INTO budget_alert (period_id, level) VALUES (?, ?)",
                              (status.period_id, lvl))
        if newly == ["near", "exceeded"]:
            message = (f"{status.scope} budget: you passed your {status.threshold}% alert "
                       f"and exceeded the limit ({status.used:.2f} of {status.limit_amount:.2f}).")
        elif newly == ["exceeded"]:
            message = (f"{status.scope} budget exceeded: {status.used:.2f} of "
                       f"{status.limit_amount:.2f} used.")
        else:
            message = (f"{status.scope} budget: you have used {status.percent_used}% "
                       f"({status.used:.2f} of {status.limit_amount:.2f}).")
        self.notifications.send(student_id, message)
