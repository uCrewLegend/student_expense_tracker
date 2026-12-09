"""Budget Management module: UC-08 Set Budget and the budget lifecycle."""
from datetime import date

from audit.service import AuditLog
from budget.evaluator import BudgetEvaluator
from budget.periods import get_period_strategy

PERIOD_TYPES = ("weekly", "monthly", "semester", "custom")
DEFAULT_THRESHOLD = 80

BUDGET_SELECT = (
    "SELECT b.*, COALESCE(c.name, 'Overall') AS scope_name FROM budget b "
    "LEFT JOIN category c ON c.id = b.category_id "
)


class BudgetError(Exception):
    pass


class OverlappingBudget(BudgetError):
    def __init__(self, existing_budget_id):
        super().__init__("You already have an active budget with the same scope for this period.")
        self.existing_budget_id = existing_budget_id


def _parse_date(value, label):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        raise BudgetError(f"Enter a valid {label}.")


class BudgetService:
    """IBudgetService (Facade of the Budget Management module)."""

    def __init__(self, conn):
        self.conn = conn
        self.evaluator = BudgetEvaluator(conn)
        self.audit = AuditLog(conn)

    # ---------- UC-08 Set Budget ----------
    def validate(self, student_id, data):
        errors = []
        scope = data.get("scope", "overall")
        category_id = None
        if scope != "overall":
            try:
                category_id = int(scope)
            except ValueError:
                errors.append("Choose a category or Overall.")
            else:
                if not self.conn.execute(
                    "SELECT 1 FROM category WHERE id = ? AND (owner_id IS NULL OR owner_id = ?)",
                    (category_id, student_id),
                ).fetchone():
                    errors.append("Choose a valid category.")

        period_type = data.get("period_type")
        if period_type not in PERIOD_TYPES:
            errors.append("Choose a period: weekly, monthly, semester or custom.")

        try:
            limit_amount = round(float(data.get("limit_amount", "")), 2)
            if limit_amount <= 0:
                raise ValueError
        except ValueError:
            errors.append("The limit must be a number greater than zero.")
            limit_amount = None

        try:
            threshold = int(data.get("alert_threshold") or DEFAULT_THRESHOLD)
            if not 1 <= threshold <= 100:
                raise ValueError
        except ValueError:
            errors.append("The alert threshold must be between 1 and 100 percent.")
            threshold = None

        start = end = None
        if period_type == "custom":
            try:
                start = _parse_date(data.get("start_date"), "start date")
                end = _parse_date(data.get("end_date"), "end date")
                if end < start:
                    errors.append("The end date must be on or after the start date.")
            except BudgetError as e:
                errors.append(str(e))

        if errors:
            raise BudgetError(" ".join(errors))
        return category_id, period_type, limit_amount, threshold, start, end

    def create_budget(self, student_id, data, today=None):
        today = today or date.today()
        category_id, period_type, limit_amount, threshold, start, end = self.validate(student_id, data)
        strategy = get_period_strategy(period_type, start, end)
        period_start, period_end = strategy.period_containing(today)

        existing = self._find_overlap(student_id, category_id, period_start, period_end)
        if existing:
            raise OverlappingBudget(existing)

        cur = self.conn.execute(
            "INSERT INTO budget (student_id, category_id, period_type, limit_amount, alert_threshold) "
            "VALUES (?, ?, ?, ?, ?)",
            (student_id, category_id, period_type, limit_amount, threshold),
        )
        budget_id = cur.lastrowid
        self.conn.execute(
            "INSERT INTO budget_period (budget_id, start_date, end_date) VALUES (?, ?, ?)",
            (budget_id, period_start.isoformat(), period_end.isoformat()),
        )
        status = self.status(student_id, budget_id)
        self.conn.execute("UPDATE budget_period SET last_level = ? WHERE id = ?",
                          (status.level, status.period_id))
        self.audit.record("budget_created", student_id)
        self.conn.commit()
        return status

    def update_budget(self, student_id, budget_id, data):
        budget = self._owned(student_id, budget_id)
        merged = {
            "scope": str(budget["category_id"]) if budget["category_id"] else "overall",
            "period_type": budget["period_type"],
            "limit_amount": data.get("limit_amount", budget["limit_amount"]),
            "alert_threshold": data.get("alert_threshold", budget["alert_threshold"]),
            "start_date": data.get("start_date"), "end_date": data.get("end_date"),
        }
        if budget["period_type"] == "custom":
            period = self._open_period(budget_id)
            merged["start_date"] = merged["start_date"] or period["start_date"]
            merged["end_date"] = merged["end_date"] or period["end_date"]
        _, _, limit_amount, threshold, _, _ = self.validate(student_id, merged)
        self.conn.execute("UPDATE budget SET limit_amount = ?, alert_threshold = ? WHERE id = ?",
                          (limit_amount, threshold, budget_id))
        status = self.status(student_id, budget_id)
        self.conn.execute("UPDATE budget_period SET last_level = ? WHERE id = ?",
                          (status.level, status.period_id))
        self.conn.commit()
        return status

    # ---------- UC-10 Evaluate Budget Status ----------
    def evaluate_affected(self, student_id, category_id, spend_date):
        """Called by other modules after spending changes. Joins the caller's transaction."""
        return self.evaluator.evaluate_affected(student_id, category_id, spend_date)

    # ---------- Lifecycle (state machine) ----------
    def deactivate(self, student_id, budget_id):
        budget = self._owned(student_id, budget_id)
        if budget["status"] != "active":
            raise BudgetError("Only an active budget can be deactivated.")
        self.conn.execute("UPDATE budget SET status = 'deactivated' WHERE id = ?", (budget_id,))
        self.audit.record("budget_deactivated", student_id)
        self.conn.commit()

    def delete(self, student_id, budget_id):
        """Delete from any state, preserving closed periods as history."""
        self._owned(student_id, budget_id)
        self.conn.execute("DELETE FROM budget_period WHERE budget_id = ? AND is_closed = 0",
                          (budget_id,))
        self.conn.execute("UPDATE budget SET status = 'deleted' WHERE id = ?", (budget_id,))
        self.audit.record("budget_deleted", student_id)
        self.conn.commit()

    def close_ended_periods(self, today=None):
        """Background job: close ended periods and open the next one for repeating budgets."""
        today = today or date.today()
        rows = self.conn.execute(
            "SELECT p.id AS period_id, p.end_date, b.id AS budget_id, b.period_type "
            "FROM budget_period p JOIN budget b ON b.id = p.budget_id "
            "WHERE p.is_closed = 0 AND p.end_date < ? AND b.status = 'active'",
            (today.isoformat(),),
        ).fetchall()
        for row in rows:
            self.conn.execute("UPDATE budget_period SET is_closed = 1 WHERE id = ?", (row["period_id"],))
            if row["period_type"] == "custom":
                self.conn.execute("UPDATE budget SET status = 'closed' WHERE id = ?", (row["budget_id"],))
                continue
            strategy = get_period_strategy(row["period_type"])
            start, end = strategy.period_containing(today)
            self.conn.execute(
                "INSERT INTO budget_period (budget_id, start_date, end_date) VALUES (?, ?, ?)",
                (row["budget_id"], start.isoformat(), end.isoformat()),
            )
        self.conn.commit()
        return len(rows)

    # ---------- Queries ----------
    def status(self, student_id, budget_id):
        budget = self._owned(student_id, budget_id)
        period = self._open_period(budget_id) or self._latest_period(budget_id)
        return self.evaluator.status_of(budget, period)

    def list_budgets(self, student_id):
        budgets = self.conn.execute(
            BUDGET_SELECT + "WHERE b.student_id = ? AND b.status != 'deleted' ORDER BY b.status, b.id",
            (student_id,),
        ).fetchall()
        result = []
        for b in budgets:
            period = self._open_period(b["id"]) or self._latest_period(b["id"])
            result.append((b, self.evaluator.status_of(b, period) if period else None))
        return result

    def active_statuses(self, student_id):
        """budgetStatus(studentId, date) for the Reporting module."""
        return [s for b, s in self.list_budgets(student_id) if b["status"] == "active" and s]

    def closed_history(self, student_id, budget_id):
        self._owned(student_id, budget_id)
        return self.conn.execute(
            "SELECT * FROM budget_period WHERE budget_id = ? AND is_closed = 1 ORDER BY start_date DESC",
            (budget_id,),
        ).fetchall()

    def get(self, student_id, budget_id):
        return self._owned(student_id, budget_id)

    # ---------- Helpers ----------
    def _owned(self, student_id, budget_id):
        row = self.conn.execute(BUDGET_SELECT + "WHERE b.id = ? AND b.student_id = ?",
                                (budget_id, student_id)).fetchone()
        if row is None or row["status"] == "deleted":
            raise BudgetError("Budget not found.")
        return row

    def _open_period(self, budget_id):
        return self.conn.execute(
            "SELECT * FROM budget_period WHERE budget_id = ? AND is_closed = 0 "
            "ORDER BY start_date DESC LIMIT 1", (budget_id,)).fetchone()

    def _latest_period(self, budget_id):
        return self.conn.execute(
            "SELECT * FROM budget_period WHERE budget_id = ? ORDER BY start_date DESC LIMIT 1",
            (budget_id,)).fetchone()

    def _find_overlap(self, student_id, category_id, start, end):
        row = self.conn.execute(
            "SELECT b.id FROM budget b JOIN budget_period p ON p.budget_id = b.id AND p.is_closed = 0 "
            "WHERE b.student_id = ? AND b.status = 'active' AND b.category_id IS ? "
            "  AND p.start_date <= ? AND p.end_date >= ?",
            (student_id, category_id, end.isoformat(), start.isoformat()),
        ).fetchone()
        return row["id"] if row else None
