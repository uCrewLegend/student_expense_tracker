import uuid
from datetime import date

from flask import Blueprint, flash, redirect, render_template, request, session, url_for

from database import get_db
from expense_ledger.service import (PAYMENT_METHODS, CategoryService, ExpenseError,
                                    ExpenseService, IncomeService, StorageError)
from identity.service import SUPPORTED_CURRENCIES
from identity.routes import current_student_id, login_required

bp = Blueprint("expense_ledger", __name__)


def _form_context(student_id, form):
    service = ExpenseService(get_db())
    return dict(
        categories=CategoryService(get_db()).list_for_student(student_id),
        currencies=SUPPORTED_CURRENCIES, payment_methods=PAYMENT_METHODS,
        default_currency=service.default_currency(student_id), form=form,
    )


@bp.route("/expenses/new", methods=["GET", "POST"])
@login_required
def add_expense():
    student_id = current_student_id()
    if request.method == "GET":
        restored = session.pop("pending_expense", None)
        if restored:
            flash("Your form was restored. Check it and submit again.", "warning")
            form = restored
        else:
            form = {"expense_date": date.today().isoformat()}
        form["submission_token"] = form.get("submission_token") or uuid.uuid4().hex
        return render_template("expense_form.html", **_form_context(student_id, form))

    service = ExpenseService(get_db())
    try:
        result = service.record_expense(student_id, request.form, request.form.get("submission_token"))
    except (ExpenseError, StorageError) as e:
        flash(str(e), "error")
        return render_template("expense_form.html", **_form_context(student_id, request.form.to_dict()))

    if result.duplicate:
        flash("This expense was already saved.", "warning")
        return redirect(url_for("expense_ledger.list_expenses"))
    msg = f"Expense saved: {result.converted_amount:.2f} {service.default_currency(student_id)}."
    if result.is_estimated:
        msg += " The exchange rate is estimated (last stored rate)."
    flash(msg, "success")
    for status in result.budgets:
        flash(f"{status.scope} budget: {status.remaining:.2f} remaining of {status.limit_amount:.2f}.", "info")
    for status in result.alerts:
        level = "Budget exceeded" if status.level == "exceeded" else "Budget alert"
        flash(f"{level}: {status.scope} is at {status.percent_used}% of its limit.", "warning")
    return redirect(url_for("expense_ledger.list_expenses"))


@bp.route("/expenses")
@login_required
def list_expenses():
    student_id = current_student_id()
    args = request.args
    category_id = args.get("category_id", type=int)
    expenses = ExpenseService(get_db()).list_expenses(
        student_id, args.get("start") or None, args.get("end") or None,
        category_id, args.get("payment_method") or None)
    total = round(sum(e["converted_amount"] for e in expenses), 2)
    return render_template("expenses.html", expenses=expenses, total=total, filters=args)


@bp.route("/expenses/<int:expense_id>/delete", methods=["POST"])
@login_required
def delete_expense(expense_id):
    try:
        ExpenseService(get_db()).delete_expense(current_student_id(), expense_id)
        flash("Expense deleted and budgets recalculated.", "success")
    except ExpenseError as e:
        flash(str(e), "error")
    return redirect(url_for("expense_ledger.list_expenses"))


@bp.route("/income/new", methods=["GET", "POST"])
@login_required
def add_income():
    form = request.form.to_dict() if request.method == "POST" else {"income_date": date.today().isoformat()}
    if request.method == "POST":
        try:
            IncomeService(get_db()).record_income(current_student_id(), request.form)
            flash("Income saved.", "success")
            return redirect(url_for("dashboard"))
        except ExpenseError as e:
            flash(str(e), "error")
    return render_template("income_form.html", form=form)


@bp.route("/categories", methods=["GET", "POST"])
@login_required
def categories():
    service = CategoryService(get_db())
    student_id = current_student_id()
    if request.method == "POST":
        try:
            service.create_category(student_id, request.form.get("name"))
            flash("Category added.", "success")
        except ExpenseError as e:
            flash(str(e), "error")
        return redirect(url_for("expense_ledger.categories"))
    return render_template("categories.html", categories=service.list_for_student(student_id))
