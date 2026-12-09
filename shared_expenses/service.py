"""Shared Expenses module: groups, UC-14 Split Shared Expense, balances, settlements."""
import sqlite3
from datetime import date

from budget.service import BudgetService
from identity.service import AccountService
from notifications.service import NotificationService
from shared_expenses.split_strategies import SplitError, get_split_strategy


class GroupError(Exception):
    pass


def _amount(value, label="Amount"):
    try:
        amount = round(float(value), 2)
    except (TypeError, ValueError):
        raise GroupError(f"{label} must be a number.")
    if amount <= 0:
        raise GroupError(f"{label} must be greater than zero.")
    return amount


class GroupService:
    """IGroupService (Facade of the Shared Expenses module)."""

    def __init__(self, conn):
        self.conn = conn
        self.accounts = AccountService(conn)
        self.notifications = NotificationService(conn)
        self.budgets = BudgetService(conn)

    # ---------- Groups and members ----------
    def create_group(self, student_id, name):
        name = (name or "").strip()
        if not name or len(name) > 60:
            raise GroupError("Group name must be 1 to 60 characters.")
        cur = self.conn.execute("INSERT INTO expense_group (name, created_by) VALUES (?, ?)", (name, student_id))
        self.conn.execute(
            "INSERT INTO group_membership (group_id, student_id, role) VALUES (?, ?, 'owner')",
            (cur.lastrowid, student_id))
        self.conn.commit()
        return cur.lastrowid

    def add_member(self, student_id, group_id, email):
        self._membership(student_id, group_id)
        other = self.accounts.find_by_email(email)
        if other is None:
            raise GroupError("No student account uses that email address.")
        existing = self.conn.execute(
            "SELECT id, status FROM group_membership WHERE group_id = ? AND student_id = ?",
            (group_id, other["id"])).fetchone()
        if existing and existing["status"] == "active":
            raise GroupError("That student is already a member.")
        if existing:
            self.conn.execute("UPDATE group_membership SET status = 'active' WHERE id = ?", (existing["id"],))
        else:
            self.conn.execute("INSERT INTO group_membership (group_id, student_id) VALUES (?, ?)",
                              (group_id, other["id"]))
        group = self._group(group_id)
        self.notifications.send(other["id"], f"You were added to the group '{group['name']}'.")
        self.conn.commit()

    def leave_group(self, student_id, group_id):
        m = self._membership(student_id, group_id)
        self.conn.execute("UPDATE group_membership SET status = 'left' WHERE id = ?", (m["id"],))
        self.conn.commit()

    def list_groups(self, student_id):
        return self.conn.execute(
            "SELECT g.*, (SELECT COUNT(*) FROM group_membership x WHERE x.group_id = g.id "
            "AND x.status = 'active') AS member_count FROM expense_group g "
            "JOIN group_membership m ON m.group_id = g.id "
            "WHERE m.student_id = ? AND m.status = 'active' ORDER BY g.name", (student_id,)).fetchall()

    def members(self, student_id, group_id, include_left=False):
        self._membership(student_id, group_id)
        sql = ("SELECT m.id, m.student_id, m.role, m.status, s.name, s.email FROM group_membership m "
               "JOIN student s ON s.id = m.student_id WHERE m.group_id = ?")
        if not include_left:
            sql += " AND m.status = 'active'"
        return self.conn.execute(sql + " ORDER BY s.name", (group_id,)).fetchall()

    def get_group(self, student_id, group_id):
        self._membership(student_id, group_id)
        return self._group(group_id)

    # ---------- UC-14 Split Shared Expense ----------
    def add_shared_expense(self, student_id, group_id, data, today=None):
        today = today or date.today()
        self._membership(student_id, group_id)
        all_members = {m["id"]: m for m in self.members(student_id, group_id, include_left=True)}

        amount = _amount(data.get("amount"))
        try:
            expense_date = date.fromisoformat(data.get("expense_date") or "")
        except ValueError:
            raise GroupError("Enter a valid date.")
        if expense_date > today:
            raise GroupError("The date cannot be in the future.")
        description = (data.get("description") or "").strip()
        if not description:
            raise GroupError("Enter a description.")
        try:
            category_id = int(data.get("category_id", ""))
        except ValueError:
            raise GroupError("Choose a category.")
        if not self.conn.execute("SELECT 1 FROM category WHERE id = ? AND owner_id IS NULL",
                                 (category_id,)).fetchone():
            raise GroupError("Shared expenses use the predefined categories.")

        try:
            payer_mid = int(data.get("payer", ""))
            selected = [int(x) for x in data.get("members", [])]
        except ValueError:
            raise GroupError("Choose the payer and the members.")
        if payer_mid not in all_members or all_members[payer_mid]["status"] != "active":
            raise GroupError("The payer must be an active member of the group.")
        if len(selected) < 2:
            raise GroupError("Choose at least two members to share the expense.")
        left = [all_members[m]["name"] for m in selected if m in all_members and all_members[m]["status"] != "active"]
        if left or any(m not in all_members for m in selected):
            raise GroupError("Some selected members have left the group: "
                             f"{', '.join(left) or 'unknown member'}. Review the member list and submit again.")

        method = data.get("split_method", "equal")
        custom = {}
        if method == "custom":
            for m in selected:
                try:
                    custom[m] = float(data.get(f"share_{m}") or 0)
                except ValueError:
                    raise GroupError("Every share must be a number.")
        try:
            shares = get_split_strategy(method).split(amount, selected, payer_mid, custom)
        except SplitError as e:
            raise GroupError(str(e))

        try:
            cur = self.conn.execute(
                "INSERT INTO shared_expense (group_id, paid_by, category_id, amount, expense_date, "
                "description, split_method) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (group_id, all_members[payer_mid]["student_id"], category_id, amount,
                 expense_date.isoformat(), description, method))
            for mid, share in shares.items():
                self.conn.execute(
                    "INSERT INTO expense_share (shared_expense_id, membership_id, amount) VALUES (?, ?, ?)",
                    (cur.lastrowid, mid, share))
            group = self._group(group_id)
            for mid, share in shares.items():
                member_student = all_members[mid]["student_id"]
                self.budgets.evaluate_affected(member_student, category_id, expense_date.isoformat())
                if member_student != student_id:
                    self.notifications.send(
                        member_student,
                        f"New shared expense in '{group['name']}': {description}, "
                        f"{amount:.2f} total, your share {share:.2f}.",
                        channel="email")
            self.conn.commit()
        except sqlite3.Error as e:
            self.conn.rollback()
            raise GroupError("The shared expense could not be saved. Nothing was stored.") from e
        return cur.lastrowid, shares

    def shared_expenses(self, student_id, group_id):
        self._membership(student_id, group_id)
        return self.conn.execute(
            "SELECT se.*, s.name AS payer_name, c.name AS category FROM shared_expense se "
            "JOIN student s ON s.id = se.paid_by JOIN category c ON c.id = se.category_id "
            "WHERE se.group_id = ? ORDER BY se.expense_date DESC, se.id DESC", (group_id,)).fetchall()

    # ---------- Balances and settlements ----------
    def balances(self, student_id, group_id):
        """Net amount per member, then who owes whom."""
        members = {m["id"]: m for m in self.members(student_id, group_id, include_left=True)}
        net = {mid: 0.0 for mid in members}
        for row in self.conn.execute(
                "SELECT m.id AS mid, SUM(se.amount) AS paid FROM shared_expense se "
                "JOIN group_membership m ON m.group_id = se.group_id AND m.student_id = se.paid_by "
                "WHERE se.group_id = ? GROUP BY m.id", (group_id,)):
            net[row["mid"]] += row["paid"]
        for row in self.conn.execute(
                "SELECT s.membership_id AS mid, SUM(s.amount) AS owed FROM expense_share s "
                "JOIN shared_expense se ON se.id = s.shared_expense_id WHERE se.group_id = ? "
                "GROUP BY s.membership_id", (group_id,)):
            net[row["mid"]] -= row["owed"]
        for row in self.conn.execute("SELECT * FROM settlement WHERE group_id = ?", (group_id,)):
            net[row["from_membership"]] += row["amount"]
            net[row["to_membership"]] -= row["amount"]

        creditors = sorted([[m, round(v, 2)] for m, v in net.items() if v > 0.004], key=lambda x: -x[1])
        debtors = sorted([[m, round(-v, 2)] for m, v in net.items() if v < -0.004], key=lambda x: -x[1])
        debts = []
        i = j = 0
        while i < len(debtors) and j < len(creditors):
            pay = round(min(debtors[i][1], creditors[j][1]), 2)
            debts.append({"from_id": debtors[i][0], "from": members[debtors[i][0]]["name"],
                          "to_id": creditors[j][0], "to": members[creditors[j][0]]["name"], "amount": pay})
            debtors[i][1] = round(debtors[i][1] - pay, 2)
            creditors[j][1] = round(creditors[j][1] - pay, 2)
            if debtors[i][1] < 0.01:
                i += 1
            if creditors[j][1] < 0.01:
                j += 1
        net_named = [{"name": members[m]["name"], "net": round(v, 2)} for m, v in net.items()]
        return net_named, debts

    def record_settlement(self, student_id, group_id, from_mid, to_mid, amount):
        members = {m["id"] for m in self.members(student_id, group_id, include_left=True)}
        if from_mid not in members or to_mid not in members or from_mid == to_mid:
            raise GroupError("Choose two different members of this group.")
        self.conn.execute(
            "INSERT INTO settlement (group_id, from_membership, to_membership, amount, settled_on) "
            "VALUES (?, ?, ?, ?, ?)", (group_id, from_mid, to_mid, _amount(amount), date.today().isoformat()))
        self.conn.commit()

    # ---------- Helpers ----------
    def _group(self, group_id):
        return self.conn.execute("SELECT * FROM expense_group WHERE id = ?", (group_id,)).fetchone()

    def _membership(self, student_id, group_id):
        row = self.conn.execute(
            "SELECT * FROM group_membership WHERE group_id = ? AND student_id = ? AND status = 'active'",
            (group_id, student_id)).fetchone()
        if row is None:
            raise GroupError("Group not found.")
        return row
