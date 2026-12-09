"""Creates a fresh demo database for the live demonstration.

Run: python seed.py
Demo logins (password for all: Demo12345):
  demo@cud.ac.ae   (main demo student)
  sara@cud.ac.ae
  omar@cud.ac.ae
"""
import os
from datetime import date, timedelta

import database
from budget.service import BudgetService
from expense_ledger.service import ExpenseService, IncomeService
from identity.service import AccountService
from shared_expenses.service import GroupService

PASSWORD = "Demo12345"


def day(offset):
    """A date this month, `offset` days after the 1st, never in the future."""
    today = date.today()
    return min(today.replace(day=1) + timedelta(days=offset), today).isoformat()


def seed(path=database.DEFAULT_DB_PATH):
    if os.path.exists(path):
        os.remove(path)
    conn = database.init_db(path)
    accounts = AccountService(conn)
    demo = accounts.register("demo@cud.ac.ae", "Demo Student", PASSWORD)
    sara = accounts.register("sara@cud.ac.ae", "Sara Ahmed", PASSWORD)
    omar = accounts.register("omar@cud.ac.ae", "Omar Khalid", PASSWORD)

    IncomeService(conn).record_income(demo, {"amount": "3500", "income_date": day(0), "source": "Monthly allowance"})
    IncomeService(conn).record_income(demo, {"amount": "600", "income_date": day(4), "source": "Part-time job"})

    budgets = BudgetService(conn)
    budgets.create_budget(demo, {"scope": "overall", "period_type": "monthly", "limit_amount": "3000"})
    budgets.create_budget(demo, {"scope": "1", "period_type": "monthly", "limit_amount": "800",
                                 "alert_threshold": "80"})
    budgets.create_budget(demo, {"scope": "2", "period_type": "weekly", "limit_amount": "150"})

    expenses = ExpenseService(conn)
    for offset, cat, amount, currency, method, note in [
        (0, 3, "1500", "AED", "Bank transfer", "Rent share"),
        (1, 1, "45.50", "AED", "Campus card", "Cafeteria lunch"),
        (2, 2, "60", "AED", "Transport card", "Nol card top-up"),
        (3, 5, "120", "AED", "Credit card", "Software architecture textbook"),
        (4, 1, "210", "AED", "Debit card", "Groceries"),
        (5, 6, "25", "USD", "Credit card", "Online game subscription"),
        (6, 1, "300", "AED", "Mobile wallet", "Dinner with friends"),
        (7, 4, "180", "AED", "Bank transfer", "DEWA bill share"),
    ]:
        expenses.record_expense(demo, {"amount": amount, "category_id": str(cat), "expense_date": day(offset),
                                       "currency": currency, "payment_method": method, "note": note})

    groups = GroupService(conn)
    group_id = groups.create_group(demo, "Apartment 12")
    groups.add_member(demo, group_id, "sara@cud.ac.ae")
    groups.add_member(demo, group_id, "omar@cud.ac.ae")
    members = {m["student_id"]: m["id"] for m in groups.members(demo, group_id)}
    groups.add_shared_expense(demo, group_id, {
        "amount": "250", "expense_date": day(5), "description": "Internet bill",
        "category_id": "4", "payer": str(members[demo]), "split_method": "equal",
        "members": [str(m) for m in members.values()]})
    groups.add_shared_expense(sara, group_id, {
        "amount": "180", "expense_date": day(6), "description": "Group groceries",
        "category_id": "1", "payer": str(members[sara]), "split_method": "custom",
        "members": [str(members[demo]), str(members[sara]), str(members[omar])],
        f"share_{members[demo]}": "80", f"share_{members[sara]}": "50", f"share_{members[omar]}": "50"})
    conn.close()
    print(f"Demo database created at {path}")
    print("Log in with demo@cud.ac.ae / Demo12345")


if __name__ == "__main__":
    seed()
