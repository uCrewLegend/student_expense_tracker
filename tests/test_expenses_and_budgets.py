"""UC-03 Log Expense, UC-08 Set Budget, UC-10 Evaluate Budget Status, budget lifecycle."""
import os
import unittest
from datetime import date, timedelta

from budget.periods import CustomPeriod, MonthlyPeriod, SemesterPeriod, WeeklyPeriod, get_period_strategy
from budget.service import BudgetError, BudgetService, OverlappingBudget
from currency.rate_provider import ExchangeRateAdapter
from expense_ledger.service import ExpenseError, ExpenseService
from tests.helpers import DbTestCase

TODAY = date.today().isoformat()


def expense(amount, category="1", currency="AED", day=TODAY):
    return {"amount": str(amount), "category_id": category, "expense_date": day,
            "currency": currency, "payment_method": "Cash"}


class LogExpenseTests(DbTestCase):
    def test_valid_expense_is_stored(self):
        result = ExpenseService(self.conn).record_expense(self.student, expense(42.5))
        row = self.conn.execute("SELECT * FROM expense WHERE id = ?", (result.expense_id,)).fetchone()
        self.assertEqual(row["converted_amount"], 42.5)
        self.assertEqual(row["student_id"], self.student)

    def test_invalid_input_is_rejected(self):
        service = ExpenseService(self.conn)
        future = (date.today() + timedelta(days=3)).isoformat()
        for bad in (expense(0), expense("abc"), expense(10, category="999"), expense(10, day=future)):
            with self.assertRaises(ExpenseError):
                service.record_expense(self.student, bad)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM expense").fetchone()[0], 0)

    def test_retried_submission_is_saved_once(self):
        service = ExpenseService(self.conn)
        first = service.record_expense(self.student, expense(20), submission_token="abc123")
        second = service.record_expense(self.student, expense(20), submission_token="abc123")
        self.assertTrue(second.duplicate)
        self.assertEqual(first.expense_id, second.expense_id)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM expense").fetchone()[0], 1)

    def test_foreign_currency_is_converted(self):
        result = ExpenseService(self.conn).record_expense(self.student, expense(10, currency="USD"))
        self.assertAlmostEqual(result.converted_amount, 36.73, places=2)
        self.assertFalse(result.is_estimated)

    def test_rate_provider_outage_uses_last_stored_rate(self):
        service = ExpenseService(self.conn)
        service.record_expense(self.student, expense(10, currency="USD"))      # fills the cache
        os.environ["RATE_PROVIDER_OFFLINE"] = "1"
        result = service.record_expense(self.student, expense(10, currency="USD"))
        self.assertTrue(result.is_estimated)
        self.assertAlmostEqual(result.converted_amount, 36.73, places=2)

    def test_rate_provider_outage_without_cache_rejects_expense(self):
        os.environ["RATE_PROVIDER_OFFLINE"] = "1"
        with self.assertRaises(ExpenseError):
            ExpenseService(self.conn).record_expense(self.student, expense(10, currency="EUR"))

    def test_storage_failure_leaves_no_partial_record(self):
        service = ExpenseService(self.conn)
        BudgetService(self.conn).create_budget(self.student, {"scope": "1", "period_type": "monthly",
                                                              "limit_amount": "100"})
        self.conn.execute("DROP TABLE budget_alert")       # break the second half of the transaction
        with self.assertRaises(Exception):
            service.record_expense(self.student, expense(90))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM expense").fetchone()[0], 0)


class BudgetTests(DbTestCase):
    def test_overlapping_budget_is_refused(self):
        budgets = BudgetService(self.conn)
        budgets.create_budget(self.student, {"scope": "1", "period_type": "monthly", "limit_amount": "500"})
        with self.assertRaises(OverlappingBudget):
            budgets.create_budget(self.student, {"scope": "1", "period_type": "weekly", "limit_amount": "100"})
        # A different scope, or another student, is fine.
        budgets.create_budget(self.student, {"scope": "2", "period_type": "monthly", "limit_amount": "200"})
        budgets.create_budget(self.other, {"scope": "1", "period_type": "monthly", "limit_amount": "500"})

    def test_invalid_budget_is_refused(self):
        budgets = BudgetService(self.conn)
        for bad in ({"scope": "1", "period_type": "monthly", "limit_amount": "-5"},
                    {"scope": "1", "period_type": "yearly", "limit_amount": "5"},
                    {"scope": "1", "period_type": "monthly", "limit_amount": "5", "alert_threshold": "150"},
                    {"scope": "1", "period_type": "custom", "limit_amount": "5",
                     "start_date": "2026-12-10", "end_date": "2026-12-01"}):
            with self.assertRaises(BudgetError):
                budgets.create_budget(self.student, bad)

    def test_default_threshold_is_80_percent(self):
        status = BudgetService(self.conn).create_budget(
            self.student, {"scope": "overall", "period_type": "monthly", "limit_amount": "1000"})
        self.assertEqual(status.threshold, 80)

    def test_existing_spending_is_counted_when_budget_is_created(self):
        ExpenseService(self.conn).record_expense(self.student, expense(150))
        status = BudgetService(self.conn).create_budget(
            self.student, {"scope": "1", "period_type": "monthly", "limit_amount": "100"})
        self.assertEqual(status.used, 150)
        self.assertEqual(status.level, "exceeded")

    def test_levels_and_notifications(self):
        BudgetService(self.conn).create_budget(self.student, {"scope": "1", "period_type": "monthly",
                                                              "limit_amount": "100"})
        service = ExpenseService(self.conn)
        notes = lambda: self.conn.execute("SELECT message FROM notification WHERE student_id = ?",
                                          (self.student,)).fetchall()

        self.assertEqual(service.record_expense(self.student, expense(50)).budgets[0].level, "within")
        self.assertEqual(len(notes()), 0)
        self.assertEqual(service.record_expense(self.student, expense(35)).budgets[0].level, "near")
        self.assertEqual(len(notes()), 1)
        self.assertEqual(service.record_expense(self.student, expense(5)).budgets[0].level, "near")
        self.assertEqual(len(notes()), 1)                    # no repeat for the same level
        self.assertEqual(service.record_expense(self.student, expense(20)).budgets[0].level, "exceeded")
        self.assertEqual(len(notes()), 2)

    def test_both_thresholds_crossed_send_one_combined_notification(self):
        BudgetService(self.conn).create_budget(self.student, {"scope": "1", "period_type": "monthly",
                                                              "limit_amount": "100"})
        ExpenseService(self.conn).record_expense(self.student, expense(150))
        notes = self.conn.execute("SELECT message FROM notification").fetchall()
        self.assertEqual(len(notes), 1)
        self.assertIn("exceeded the limit", notes[0]["message"])
        alerts = self.conn.execute("SELECT level FROM budget_alert ORDER BY id").fetchall()
        self.assertEqual([a["level"] for a in alerts], ["near", "exceeded"])

    def test_overall_budget_counts_every_category(self):
        BudgetService(self.conn).create_budget(self.student, {"scope": "overall", "period_type": "monthly",
                                                              "limit_amount": "1000"})
        ExpenseService(self.conn).record_expense(self.student, expense(100, category="1"))
        result = ExpenseService(self.conn).record_expense(self.student, expense(50, category="2"))
        self.assertEqual(result.budgets[0].used, 150)

    def test_deleting_expense_recalculates(self):
        BudgetService(self.conn).create_budget(self.student, {"scope": "1", "period_type": "monthly",
                                                              "limit_amount": "100"})
        service = ExpenseService(self.conn)
        r = service.record_expense(self.student, expense(90))
        service.delete_expense(self.student, r.expense_id)
        level = self.conn.execute("SELECT last_level FROM budget_period").fetchone()[0]
        self.assertEqual(level, "within")

    def test_lifecycle_deactivate_delete_and_close(self):
        budgets = BudgetService(self.conn)
        s = budgets.create_budget(self.student, {"scope": "1", "period_type": "weekly", "limit_amount": "100"})
        budgets.deactivate(self.student, s.budget_id)
        with self.assertRaises(BudgetError):
            budgets.deactivate(self.student, s.budget_id)

        monthly = budgets.create_budget(self.student, {"scope": "2", "period_type": "monthly",
                                                       "limit_amount": "100"})
        closed = budgets.close_ended_periods(today=date.today() + timedelta(days=40))
        self.assertEqual(closed, 1)
        self.assertEqual(len(budgets.closed_history(self.student, monthly.budget_id)), 1)
        budgets.delete(self.student, monthly.budget_id)
        kept = self.conn.execute("SELECT COUNT(*) FROM budget_period WHERE budget_id = ? AND is_closed = 1",
                                 (monthly.budget_id,)).fetchone()[0]
        self.assertEqual(kept, 1)                               # closed periods are preserved

    def test_custom_budget_closes_when_period_ends(self):
        budgets = BudgetService(self.conn)
        start = date.today().isoformat()
        end = (date.today() + timedelta(days=5)).isoformat()
        s = budgets.create_budget(self.student, {"scope": "3", "period_type": "custom", "limit_amount": "100",
                                                 "start_date": start, "end_date": end})
        budgets.close_ended_periods(today=date.today() + timedelta(days=6))
        self.assertEqual(self.conn.execute("SELECT status FROM budget WHERE id = ?",
                                           (s.budget_id,)).fetchone()[0], "closed")

    def test_student_cannot_touch_another_students_budget(self):
        s = BudgetService(self.conn).create_budget(self.student, {"scope": "1", "period_type": "monthly",
                                                                  "limit_amount": "100"})
        with self.assertRaises(BudgetError):
            BudgetService(self.conn).delete(self.other, s.budget_id)


class PeriodStrategyTests(unittest.TestCase):
    def test_strategies(self):
        d = date(2026, 12, 9)                                    # a Wednesday
        self.assertEqual(WeeklyPeriod().period_containing(d), (date(2026, 12, 7), date(2026, 12, 13)))
        self.assertEqual(MonthlyPeriod().period_containing(d), (date(2026, 12, 1), date(2026, 12, 31)))
        self.assertEqual(SemesterPeriod().period_containing(d), (date(2026, 9, 1), date(2026, 12, 31)))
        self.assertEqual(MonthlyPeriod().next_period(date(2026, 12, 31)), (date(2027, 1, 1), date(2027, 1, 31)))
        self.assertIsNone(CustomPeriod(d, d).next_period(d))
        with self.assertRaises(ValueError):
            get_period_strategy("yearly")


class AdapterTests(DbTestCase):
    def test_same_currency_needs_no_lookup(self):
        rate = ExchangeRateAdapter(self.conn).get_rate("AED", "AED")
        self.assertEqual(rate.rate, 1.0)


if __name__ == "__main__":
    unittest.main()
