"""UC-12 View Spending Summary, UC-14 Split Shared Expense, notification retry."""
import os
import unittest
from datetime import date

from expense_ledger.service import ExpenseService, IncomeService
from notifications.service import NotificationService
from reporting.service import ExportService, SummaryError, SummaryService
from shared_expenses.service import GroupError, GroupService
from shared_expenses.split_strategies import CustomSplit, EqualSplit, SplitError
from tests.helpers import DbTestCase

TODAY = date.today().isoformat()


class SummaryTests(DbTestCase):
    def setUp(self):
        super().setUp()
        ledger = ExpenseService(self.conn)
        for amount, cat, method in ((100, "1", "Cash"), (50, "1", "Debit card"), (30, "2", "Cash")):
            ledger.record_expense(self.student, {"amount": str(amount), "category_id": cat,
                                                 "expense_date": TODAY, "payment_method": method})
        ledger.record_expense(self.other, {"amount": "999", "category_id": "1", "expense_date": TODAY})
        IncomeService(self.conn).record_income(self.student, {"amount": "500", "income_date": TODAY,
                                                              "source": "Allowance"})

    def test_totals_categories_and_net(self):
        s = SummaryService(self.conn).summarise(self.student)
        self.assertEqual(s.total_spending, 180)                 # other student's 999 is not included
        self.assertEqual(s.total_income, 500)
        self.assertEqual(s.net_balance, 320)
        self.assertEqual(s.by_category[0]["name"], "Food")
        self.assertEqual(s.by_category[0]["total"], 150)

    def test_filters(self):
        service = SummaryService(self.conn)
        self.assertEqual(service.summarise(self.student, TODAY, TODAY, category_id=2).total_spending, 30)
        self.assertEqual(service.summarise(self.student, TODAY, TODAY, payment_method="Cash").total_spending, 130)

    def test_invalid_date_range(self):
        with self.assertRaises(SummaryError):
            SummaryService(self.conn).summarise(self.student, "2026-12-10", "2026-12-01")

    def test_empty_period(self):
        s = SummaryService(self.conn).summarise(self.student, "2020-01-01", "2020-01-31")
        self.assertFalse(s.has_expenses)

    def test_csv_export(self):
        csv_text = ExportService().export_csv(SummaryService(self.conn).summarise(self.student)).decode()
        self.assertIn("Total spending,180.00", csv_text)
        self.assertIn("Food,150.00", csv_text)


class SplitStrategyTests(unittest.TestCase):
    def test_equal_split_gives_rounding_to_payer(self):
        shares = EqualSplit().split(100, [1, 2, 3], payer_id=2)
        self.assertEqual(shares, {1: 33.33, 2: 33.34, 3: 33.33})
        self.assertAlmostEqual(sum(shares.values()), 100)

    def test_custom_split_must_sum_to_total(self):
        self.assertEqual(CustomSplit().split(90, [1, 2], 1, {1: 60, 2: 30}), {1: 60, 2: 30})
        with self.assertRaises(SplitError):
            CustomSplit().split(90, [1, 2], 1, {1: 60, 2: 20})


class GroupTests(DbTestCase):
    def setUp(self):
        super().setUp()
        self.groups = GroupService(self.conn)
        self.group = self.groups.create_group(self.student, "Flat 4")
        self.groups.add_member(self.student, self.group, "other@cud.ac.ae")
        self.m = {m["student_id"]: m["id"] for m in self.groups.members(self.student, self.group)}

    def data(self, **extra):
        base = {"amount": "90", "expense_date": TODAY, "description": "Pizza", "category_id": "1",
                "payer": str(self.m[self.student]), "split_method": "equal",
                "members": [str(v) for v in self.m.values()]}
        base.update(extra)
        return base

    def test_equal_split_balances_and_personal_share(self):
        self.groups.add_shared_expense(self.student, self.group, self.data())
        _, debts = self.groups.balances(self.student, self.group)
        self.assertEqual(debts[0]["amount"], 45)
        self.assertEqual(debts[0]["to"], "Test Student")
        # Only the member's own share appears in their summary (FR-30).
        self.assertEqual(SummaryService(self.conn).summarise(self.other).total_spending, 45)

    def test_custom_split_mismatch_is_refused(self):
        bad = self.data(split_method="custom", **{f"share_{self.m[self.student]}": "50",
                                                 f"share_{self.m[self.other]}": "30"})
        with self.assertRaises(GroupError):
            self.groups.add_shared_expense(self.student, self.group, bad)

    def test_member_who_left_cannot_be_included(self):
        self.groups.leave_group(self.other, self.group)
        with self.assertRaises(GroupError):
            self.groups.add_shared_expense(self.student, self.group, self.data())

    def test_other_members_are_notified_by_email_outbox(self):
        self.groups.add_shared_expense(self.student, self.group, self.data())
        row = self.conn.execute("SELECT * FROM notification WHERE student_id = ? AND channel = 'email'",
                                (self.other,)).fetchone()
        self.assertEqual(row["status"], "pending")

    def test_settlement_clears_balance(self):
        self.groups.add_shared_expense(self.student, self.group, self.data())
        self.groups.record_settlement(self.student, self.group, self.m[self.other], self.m[self.student], "45")
        _, debts = self.groups.balances(self.student, self.group)
        self.assertEqual(debts, [])

    def test_non_member_cannot_see_group(self):
        outsider = self.conn.execute(
            "INSERT INTO student (email, name, password_hash) VALUES ('x@cud.ac.ae', 'X', 'x')").lastrowid
        with self.assertRaises(GroupError):
            self.groups.shared_expenses(outsider, self.group)


class NotificationRetryTests(DbTestCase):
    def test_failed_email_is_retried_and_expense_stays_stored(self):
        groups = GroupService(self.conn)
        g = groups.create_group(self.student, "Trip")
        groups.add_member(self.student, g, "other@cud.ac.ae")
        m = [str(x["id"]) for x in groups.members(self.student, g)]
        os.environ["EMAIL_SERVICE_OFFLINE"] = "1"
        groups.add_shared_expense(self.student, g, {"amount": "40", "expense_date": TODAY,
                                                    "description": "Fuel", "category_id": "2",
                                                    "payer": m[0], "split_method": "equal", "members": m})
        service = NotificationService(self.conn)
        self.assertEqual(service.deliver_pending(), (0, 1))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM shared_expense").fetchone()[0], 1)
        os.environ.pop("EMAIL_SERVICE_OFFLINE")
        self.assertEqual(service.deliver_pending(), (1, 0))


if __name__ == "__main__":
    unittest.main()
