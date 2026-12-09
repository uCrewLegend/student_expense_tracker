"""Reporting and Sharing module: UC-12 View Spending Summary and CSV export.

Read-only: it reads spending through the shared view and budget status through
IBudgetService, and writes nothing.
"""
import calendar
import csv
import io
from dataclasses import dataclass, field
from datetime import date, timedelta

from budget.service import BudgetService


class SummaryError(Exception):
    pass


@dataclass
class SpendingSummary:
    start: str
    end: str
    category_id: int = None
    payment_method: str = None
    total_spending: float = 0.0
    total_income: float = 0.0
    by_category: list = field(default_factory=list)
    by_payment_method: list = field(default_factory=list)
    trend: list = field(default_factory=list)
    budgets: list = field(default_factory=list)
    has_estimated: bool = False

    @property
    def net_balance(self):
        return round(self.total_income - self.total_spending, 2)

    @property
    def has_expenses(self):
        return self.total_spending > 0


class SummaryService:
    """ISummaryService."""

    def __init__(self, conn):
        self.conn = conn
        self.budgets = BudgetService(conn)

    def default_period(self, student_id, today=None):
        today = today or date.today()
        overall = [s for s in self.budgets.active_statuses(student_id) if s.scope == "Overall"]
        if overall:
            return overall[0].start_date, overall[0].end_date
        last_day = calendar.monthrange(today.year, today.month)[1]
        return today.replace(day=1).isoformat(), today.replace(day=last_day).isoformat()

    def summarise(self, student_id, start=None, end=None, category_id=None, payment_method=None):
        if not start or not end:
            start, end = self.default_period(student_id)
        try:
            d_start, d_end = date.fromisoformat(start), date.fromisoformat(end)
        except ValueError:
            raise SummaryError("Enter valid dates.")
        if d_end < d_start:
            raise SummaryError("The end date must be on or after the start date.")

        where = "student_id = ? AND spend_date BETWEEN ? AND ?"
        args = [student_id, start, end]
        if category_id:
            where += " AND category_id = ?"
            args.append(category_id)
        if payment_method:
            where += " AND payment_method = ?"
            args.append(payment_method)

        summary = SpendingSummary(start=start, end=end, category_id=category_id,
                                  payment_method=payment_method)
        summary.total_spending = round(self.conn.execute(
            f"SELECT COALESCE(SUM(amount), 0) FROM spending WHERE {where}", args).fetchone()[0], 2)
        summary.total_income = round(self.conn.execute(
            "SELECT COALESCE(SUM(amount), 0) FROM income WHERE student_id = ? AND income_date BETWEEN ? AND ?",
            (student_id, start, end)).fetchone()[0], 2)

        rows = self.conn.execute(
            f"SELECT c.id, c.name, ROUND(SUM(s.amount), 2) AS total FROM spending s "
            f"JOIN category c ON c.id = s.category_id WHERE {where.replace('student_id', 's.student_id')} "
            f"GROUP BY c.id ORDER BY total DESC", args).fetchall()
        summary.by_category = [
            {"id": r["id"], "name": r["name"], "total": r["total"],
             "percent": round(r["total"] / summary.total_spending * 100, 1) if summary.total_spending else 0}
            for r in rows]

        summary.by_payment_method = [dict(r) for r in self.conn.execute(
            f"SELECT payment_method, ROUND(SUM(amount), 2) AS total FROM spending WHERE {where} "
            f"GROUP BY payment_method ORDER BY total DESC", args).fetchall()]

        summary.trend = self._weekly_trend(where, args, d_start, d_end)
        summary.budgets = self.budgets.active_statuses(student_id)
        summary.has_estimated = self.conn.execute(
            "SELECT 1 FROM expense WHERE student_id = ? AND is_estimated = 1 AND expense_date BETWEEN ? AND ?",
            (student_id, start, end)).fetchone() is not None
        return summary

    def _weekly_trend(self, where, args, d_start, d_end):
        daily = {r["spend_date"]: r["total"] for r in self.conn.execute(
            f"SELECT spend_date, SUM(amount) AS total FROM spending WHERE {where} GROUP BY spend_date",
            args).fetchall()}
        trend, cursor = [], d_start
        while cursor <= d_end:
            week_end = min(cursor + timedelta(days=6), d_end)
            total = sum(v for k, v in daily.items() if cursor.isoformat() <= k <= week_end.isoformat())
            trend.append({"label": f"{cursor:%d %b} - {week_end:%d %b}", "total": round(total, 2)})
            cursor = week_end + timedelta(days=1)
        return trend

    def details(self, student_id, start, end, category_id):
        """UC-07 drill-down: the spending behind one category figure."""
        return self.conn.execute(
            "SELECT s.spend_date, s.amount, s.payment_method, s.source, s.description, c.name AS category "
            "FROM spending s JOIN category c ON c.id = s.category_id "
            "WHERE s.student_id = ? AND s.spend_date BETWEEN ? AND ? AND s.category_id = ? "
            "ORDER BY s.spend_date DESC", (student_id, start, end, category_id)).fetchall()


class ExportService:
    """IExportService: replaceable behind its interface (QA-9)."""

    def export_csv(self, summary: SpendingSummary) -> bytes:
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(["Spending summary", summary.start, summary.end])
        w.writerow(["Total spending", f"{summary.total_spending:.2f}"])
        w.writerow(["Total income", f"{summary.total_income:.2f}"])
        w.writerow(["Net balance", f"{summary.net_balance:.2f}"])
        w.writerow([])
        w.writerow(["Category", "Total", "Percent"])
        for c in summary.by_category:
            w.writerow([c["name"], f"{c['total']:.2f}", c["percent"]])
        w.writerow([])
        w.writerow(["Budget", "Period", "Used", "Limit", "Remaining", "Status"])
        for b in summary.budgets:
            w.writerow([b.scope, f"{b.start_date} to {b.end_date}", f"{b.used:.2f}",
                        f"{b.limit_amount:.2f}", f"{b.remaining:.2f}", b.level])
        return out.getvalue().encode("utf-8")
