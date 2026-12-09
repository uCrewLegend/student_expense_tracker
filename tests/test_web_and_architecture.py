"""End-to-end web flows, login lockout, and architecture rules (Section 6)."""
import ast
import os
import pathlib
import tempfile
import unittest
from datetime import date

from app import create_app

ROOT = pathlib.Path(__file__).resolve().parent.parent
MODULES = {"audit", "identity", "expense_ledger", "budget", "reporting",
           "shared_expenses", "notifications", "currency"}
# Files another module may import. Everything else inside a module is private.
PUBLIC = {"service", "routes", "rate_provider"}


class WebFlowTests(unittest.TestCase):
    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.app = create_app({"DATABASE": self.db_path, "TESTING": True})
        self.client = self.app.test_client()
        self.client.post("/register", data={"email": "web@cud.ac.ae", "name": "Web Student",
                                            "password": "Password1", "currency": "AED"})

    def tearDown(self):
        os.remove(self.db_path)

    def test_log_expense_end_to_end(self):
        page = self.client.get("/expenses/new").data.decode()
        self.assertIn("submission_token", page)
        r = self.client.post("/expenses/new", data={
            "amount": "25", "currency": "AED", "expense_date": date.today().isoformat(),
            "category_id": "1", "payment_method": "Cash", "note": "Lunch", "submission_token": "t1"},
            follow_redirects=True)
        self.assertIn("Expense saved: 25.00 AED", r.data.decode())
        self.assertIn("Lunch", self.client.get("/expenses").data.decode())

    def test_validation_errors_keep_form_values(self):
        r = self.client.post("/expenses/new", data={"amount": "-3", "category_id": "1",
                                                    "expense_date": date.today().isoformat(),
                                                    "note": "keep me"})
        page = r.data.decode()
        self.assertIn("greater than zero", page)
        self.assertIn("keep me", page)

    def test_expired_session_restores_form_after_login(self):
        self.client.get("/logout")
        r = self.client.post("/expenses/new", data={"amount": "77", "category_id": "2",
                                                    "expense_date": date.today().isoformat()})
        self.assertIn("/login", r.location)
        self.client.post("/login?next=/expenses/new", data={"email": "web@cud.ac.ae", "password": "Password1"})
        page = self.client.get("/expenses/new").data.decode()
        self.assertIn('value="77"', page)
        self.assertIn("Your form was restored", page)

    def test_set_budget_and_view_summary(self):
        self.client.post("/budgets/new", data={"scope": "overall", "period_type": "monthly",
                                               "limit_amount": "1000", "alert_threshold": "80"})
        r = self.client.post("/budgets/new", data={"scope": "overall", "period_type": "monthly",
                                                   "limit_amount": "500"})
        self.assertIn("A budget already exists", r.data.decode())
        summary = self.client.get("/summary").data.decode()
        self.assertIn("Overall", summary)
        self.assertEqual(self.client.get("/summary?start=2026-12-10&end=2026-12-01").status_code, 302)
        self.assertEqual(self.client.get("/summary/export").mimetype, "text/csv")

    def test_pages_need_login(self):
        self.client.get("/logout")
        for url in ("/dashboard", "/expenses", "/budgets/", "/summary", "/groups/", "/notifications"):
            self.assertEqual(self.client.get(url).status_code, 302, url)

    def test_lockout_after_five_failed_logins(self):
        self.client.get("/logout")
        for _ in range(5):
            self.client.post("/login", data={"email": "web@cud.ac.ae", "password": "wrong"})
        r = self.client.post("/login", data={"email": "web@cud.ac.ae", "password": "Password1"})
        self.assertIn("locked", r.data.decode())


class ArchitectureTests(unittest.TestCase):
    """Modules may use each other only through their public files (Section 5.2, 6.4)."""

    def imports_of(self, path):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                yield node.module
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    yield alias.name

    def test_no_module_reaches_into_another_modules_internals(self):
        problems = []
        for module in MODULES:
            for path in (ROOT / module).glob("*.py"):
                for imported in self.imports_of(path):
                    parts = imported.split(".")
                    if parts[0] in MODULES and parts[0] != module:
                        if len(parts) < 2 or parts[1] not in PUBLIC:
                            problems.append(f"{module}/{path.name} imports {imported}")
        self.assertEqual(problems, [])

    def test_reporting_and_audit_do_not_write_through_other_modules(self):
        for imported in self.imports_of(ROOT / "reporting" / "service.py"):
            self.assertNotIn("shared_expenses", imported)
        for imported in self.imports_of(ROOT / "audit" / "service.py"):
            self.assertFalse(imported.split(".")[0] in MODULES - {"audit"})


if __name__ == "__main__":
    unittest.main()
