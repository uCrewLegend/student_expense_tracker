"""Student Expense Tracker: web application process (modular monolith)."""
import os
from datetime import timedelta

from flask import Flask, redirect, render_template, session, url_for

import database
from budget.routes import bp as budget_bp
from expense_ledger.routes import bp as expense_bp
from expense_ledger.service import ExpenseService
from identity.routes import bp as identity_bp
from identity.routes import current_student_id, login_required
from identity.service import AccountService
from notifications.routes import bp as notifications_bp
from notifications.service import NotificationService
from reporting.routes import bp as reporting_bp
from reporting.service import SummaryService
from shared_expenses.routes import bp as groups_bp


def create_app(test_config=None):
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=os.environ.get("SECRET_KEY", "dev-only-change-me"),
        DATABASE=os.environ.get("DATABASE", database.DEFAULT_DB_PATH),
        PERMANENT_SESSION_LIFETIME=timedelta(minutes=30),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
    )
    if test_config:
        app.config.update(test_config)

    database.init_db(app.config["DATABASE"]).close()
    app.teardown_appcontext(database.close_db)

    for bp in (identity_bp, expense_bp, budget_bp, reporting_bp, groups_bp, notifications_bp):
        app.register_blueprint(bp)

    @app.context_processor
    def inject_user():
        if "student_id" not in session:
            return {"user": None, "unread": 0}
        db = database.get_db()
        return {"user": AccountService(db).get_student(session["student_id"]),
                "unread": NotificationService(db).unread_count(session["student_id"])}

    @app.route("/")
    def index():
        return redirect(url_for("dashboard") if "student_id" in session else url_for("identity.login"))

    @app.route("/dashboard")
    @login_required
    def dashboard():
        db = database.get_db()
        student_id = current_student_id()
        summary = SummaryService(db).summarise(student_id)
        recent = ExpenseService(db).list_expenses(student_id)[:5]
        return render_template("dashboard.html", s=summary, recent=recent)

    return app


if __name__ == "__main__":
    create_app().run(debug=True)
