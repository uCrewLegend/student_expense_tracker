from functools import wraps

from flask import Blueprint, flash, redirect, render_template, request, session, url_for

from database import get_db
from identity.service import SUPPORTED_CURRENCIES, AccountService, AuthError

bp = Blueprint("identity", __name__)


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if "student_id" not in session:
            # UC-03 alt flow: keep the submitted form so it can be restored after login.
            if request.method == "POST" and request.endpoint == "expense_ledger.add_expense":
                session["pending_expense"] = request.form.to_dict()
            flash("Your session has expired. Please log in again.", "warning")
            return redirect(url_for("identity.login", next=request.path))
        return view(*args, **kwargs)
    return wrapped


def current_student_id():
    return session["student_id"]


@bp.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        try:
            student_id = AccountService(get_db()).register(
                request.form.get("email"), request.form.get("name"),
                request.form.get("password"), request.form.get("currency", "AED"),
            )
            session.clear()
            session.permanent = True
            session["student_id"] = student_id
            flash("Account created.", "success")
            return redirect(url_for("dashboard"))
        except AuthError as e:
            flash(str(e), "error")
    return render_template("register.html", currencies=SUPPORTED_CURRENCIES, form=request.form)


@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        try:
            student_id = AccountService(get_db()).login(
                request.form.get("email"), request.form.get("password")
            )
            pending = session.get("pending_expense")
            session.clear()
            session.permanent = True
            session["student_id"] = student_id
            if pending:
                session["pending_expense"] = pending
            target = request.args.get("next") or url_for("dashboard")
            if not target.startswith("/"):
                target = url_for("dashboard")
            return redirect(target)
        except AuthError as e:
            flash(str(e), "error")
    return render_template("login.html")


@bp.route("/logout")
def logout():
    session.clear()
    flash("You have logged out.", "success")
    return redirect(url_for("identity.login"))
