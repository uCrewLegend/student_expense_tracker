"""Expense Ledger module: UC-03 Log Expense, income and categories."""
import sqlite3
from dataclasses import dataclass, field
from datetime import date

from budget.service import BudgetService
from currency.rate_provider import ExchangeRateAdapter, IRateProvider, RateUnavailable
from identity.service import SUPPORTED_CURRENCIES

PAYMENT_METHODS = ("Cash", "Debit card", "Credit card", "Mobile wallet",
                   "Transport card", "Campus card", "Bank transfer")


class ExpenseError(Exception):
    pass


class StorageError(ExpenseError):
    pass


@dataclass
class ExpenseResult:
    expense_id: int
    converted_amount: float
    currency: str
    is_estimated: bool
    budgets: list = field(default_factory=list)
    duplicate: bool = False

    @property
    def alerts(self):
        return [b for b in self.budgets if b.level in ("near", "exceeded")]


def _money(value, label):
    try:
        amount = round(float(value), 2)
    except (TypeError, ValueError):
        raise ExpenseError(f"{label} must be a number.")
    if amount <= 0:
        raise ExpenseError(f"{label} must be greater than zero.")
    return amount


class CategoryService:
    """ICategoryService."""

    def __init__(self, conn):
        self.conn = conn

    def list_for_student(self, student_id):
        return self.conn.execute(
            "SELECT id, name, owner_id FROM category WHERE owner_id IS NULL OR owner_id = ? "
            "ORDER BY owner_id IS NOT NULL, name", (student_id,)).fetchall()

    def create_category(self, student_id, name):
        name = (name or "").strip()
        if not name or len(name) > 40:
            raise ExpenseError("Category name must be 1 to 40 characters.")
        exists = self.conn.execute(
            "SELECT 1 FROM category WHERE lower(name) = lower(?) AND (owner_id IS NULL OR owner_id = ?)",
            (name, student_id)).fetchone()
        if exists:
            raise ExpenseError("You already have a category with this name.")
        cur = self.conn.execute("INSERT INTO category (name, owner_id) VALUES (?, ?)", (name, student_id))
        self.conn.commit()
        return cur.lastrowid

    def is_visible(self, student_id, category_id):
        return self.conn.execute(
            "SELECT 1 FROM category WHERE id = ? AND (owner_id IS NULL OR owner_id = ?)",
            (category_id, student_id)).fetchone() is not None


class ExpenseService:
    """IExpenseService (Facade of the Expense Ledger module)."""

    def __init__(self, conn, rate_provider: IRateProvider = None):
        self.conn = conn
        self.rates = rate_provider or ExchangeRateAdapter(conn)
        self.categories = CategoryService(conn)
        self.budgets = BudgetService(conn)

    def default_currency(self, student_id):
        row = self.conn.execute("SELECT default_currency FROM student WHERE id = ?", (student_id,)).fetchone()
        return row["default_currency"] if row else "AED"

    def validate(self, student_id, data, today=None):
        today = today or date.today()
        errors = []
        try:
            amount = _money(data.get("amount"), "Amount")
        except ExpenseError as e:
            errors.append(str(e))
            amount = None
        try:
            category_id = int(data.get("category_id", ""))
            if not self.categories.is_visible(student_id, category_id):
                raise ValueError
        except ValueError:
            errors.append("Choose a category.")
            category_id = None
        try:
            expense_date = date.fromisoformat(data.get("expense_date") or "")
            if expense_date > today:
                errors.append("The date cannot be in the future.")
        except ValueError:
            errors.append("Enter a valid date.")
            expense_date = None
        currency = data.get("currency") or self.default_currency(student_id)
        if currency not in SUPPORTED_CURRENCIES:
            errors.append("Choose a supported currency.")
        payment_method = data.get("payment_method") or "Cash"
        if payment_method not in PAYMENT_METHODS:
            errors.append("Choose a payment method.")
        note = (data.get("note") or "").strip()
        if len(note) > 200:
            errors.append("The note must be 200 characters or fewer.")
        if errors:
            raise ExpenseError(" ".join(errors))
        return amount, category_id, expense_date, currency, payment_method, note

    def record_expense(self, student_id, data, submission_token=None, today=None):
        """UC-03 steps 5-8: validate, store, evaluate budgets, in one transaction."""
        if submission_token:
            existing = self.conn.execute(
                "SELECT id, converted_amount, currency, is_estimated FROM expense "
                "WHERE submission_token = ? AND student_id = ?",
                (submission_token, student_id)).fetchone()
            if existing:
                return ExpenseResult(existing["id"], existing["converted_amount"],
                                     existing["currency"], bool(existing["is_estimated"]), duplicate=True)

        amount, category_id, expense_date, currency, payment_method, note = self.validate(student_id, data, today)
        home_currency = self.default_currency(student_id)
        try:
            rate = self.rates.get_rate(currency, home_currency, expense_date.isoformat())
        except RateUnavailable as e:
            raise ExpenseError(f"{e}. Enter the amount in {home_currency} instead.")
        converted = round(amount * rate.rate, 2)

        try:
            cur = self.conn.execute(
                "INSERT INTO expense (student_id, category_id, amount, currency, converted_amount, "
                "exchange_rate, rate_date, is_estimated, expense_date, payment_method, note, submission_token) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (student_id, category_id, amount, currency, converted, rate.rate, rate.rate_date,
                 int(rate.is_estimated), expense_date.isoformat(), payment_method, note or None,
                 submission_token),
            )
            statuses = self.budgets.evaluate_affected(student_id, category_id, expense_date.isoformat())
            self.conn.commit()
        except sqlite3.Error as e:
            self.conn.rollback()
            raise StorageError("The expense could not be saved. Nothing was stored; please try again.") from e

        return ExpenseResult(cur.lastrowid, converted, currency, rate.is_estimated, statuses)

    def delete_expense(self, student_id, expense_id):
        row = self.conn.execute(
            "SELECT category_id, expense_date FROM expense WHERE id = ? AND student_id = ?",
            (expense_id, student_id)).fetchone()
        if row is None:
            raise ExpenseError("Expense not found.")
        self.conn.execute("DELETE FROM expense WHERE id = ?", (expense_id,))
        self.budgets.evaluate_affected(student_id, row["category_id"], row["expense_date"])
        self.conn.commit()

    def list_expenses(self, student_id, start=None, end=None, category_id=None, payment_method=None):
        sql = ("SELECT e.*, c.name AS category FROM expense e JOIN category c ON c.id = e.category_id "
               "WHERE e.student_id = ?")
        args = [student_id]
        if start:
            sql += " AND e.expense_date >= ?"
            args.append(start)
        if end:
            sql += " AND e.expense_date <= ?"
            args.append(end)
        if category_id:
            sql += " AND e.category_id = ?"
            args.append(category_id)
        if payment_method:
            sql += " AND e.payment_method = ?"
            args.append(payment_method)
        sql += " ORDER BY e.expense_date DESC, e.id DESC"
        return self.conn.execute(sql, args).fetchall()


class IncomeService:
    """IIncomeService (FR-08)."""

    def __init__(self, conn):
        self.conn = conn

    def record_income(self, student_id, data, today=None):
        today = today or date.today()
        amount = _money(data.get("amount"), "Amount")
        try:
            income_date = date.fromisoformat(data.get("income_date") or "")
        except ValueError:
            raise ExpenseError("Enter a valid date.")
        if income_date > today:
            raise ExpenseError("The date cannot be in the future.")
        source = (data.get("source") or "").strip()
        if not source:
            raise ExpenseError("Enter where the money came from.")
        cur = self.conn.execute(
            "INSERT INTO income (student_id, amount, income_date, source) VALUES (?, ?, ?, ?)",
            (student_id, amount, income_date.isoformat(), source))
        self.conn.commit()
        return cur.lastrowid
