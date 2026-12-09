from flask import Blueprint, flash, redirect, render_template, request, url_for

from budget.service import DEFAULT_THRESHOLD, BudgetError, BudgetService, OverlappingBudget
from database import get_db
from expense_ledger.service import CategoryService
from identity.routes import current_student_id, login_required

bp = Blueprint("budget", __name__, url_prefix="/budgets")


@bp.route("/")
@login_required
def list_budgets():
    budgets = BudgetService(get_db()).list_budgets(current_student_id())
    return render_template("budgets.html", budgets=budgets)


@bp.route("/new", methods=["GET", "POST"])
@login_required
def new_budget():
    student_id = current_student_id()
    categories = CategoryService(get_db()).list_for_student(student_id)
    form = request.form.to_dict() if request.method == "POST" else {"alert_threshold": DEFAULT_THRESHOLD}
    if request.method == "POST":
        service = BudgetService(get_db())
        try:
            status = service.create_budget(student_id, request.form)
            flash(f"Budget saved: {status.scope}, {status.used:.2f} of "
                  f"{status.limit_amount:.2f} used, {status.remaining:.2f} remaining.", "success")
            if status.used > status.limit_amount:
                flash("Your spending in this period is already over the new limit.", "warning")
            return redirect(url_for("budget.list_budgets"))
        except OverlappingBudget as e:
            existing = service.status(student_id, e.existing_budget_id)
            return render_template("budget_overlap.html", existing=existing)
        except BudgetError as e:
            flash(str(e), "error")
    return render_template("budget_form.html", categories=categories, form=form, editing=None)


@bp.route("/<int:budget_id>/edit", methods=["GET", "POST"])
@login_required
def edit_budget(budget_id):
    service = BudgetService(get_db())
    student_id = current_student_id()
    try:
        budget = service.get(student_id, budget_id)
    except BudgetError as e:
        flash(str(e), "error")
        return redirect(url_for("budget.list_budgets"))
    if request.method == "POST":
        try:
            status = service.update_budget(student_id, budget_id, request.form)
            flash(f"Budget updated: {status.remaining:.2f} remaining.", "success")
            return redirect(url_for("budget.list_budgets"))
        except BudgetError as e:
            flash(str(e), "error")
    return render_template("budget_form.html", categories=[], form=dict(budget), editing=budget)


@bp.route("/<int:budget_id>/deactivate", methods=["POST"])
@login_required
def deactivate(budget_id):
    try:
        BudgetService(get_db()).deactivate(current_student_id(), budget_id)
        flash("Budget deactivated.", "success")
    except BudgetError as e:
        flash(str(e), "error")
    return redirect(url_for("budget.list_budgets"))


@bp.route("/<int:budget_id>/delete", methods=["POST"])
@login_required
def delete(budget_id):
    try:
        BudgetService(get_db()).delete(current_student_id(), budget_id)
        flash("Budget deleted. Closed periods are kept as history.", "success")
    except BudgetError as e:
        flash(str(e), "error")
    return redirect(url_for("budget.list_budgets"))
