from datetime import date

from flask import Blueprint, flash, redirect, render_template, request, url_for

from database import get_db
from expense_ledger.service import CategoryService
from identity.routes import current_student_id, login_required
from shared_expenses.service import GroupError, GroupService

bp = Blueprint("shared_expenses", __name__, url_prefix="/groups")


@bp.route("/", methods=["GET", "POST"])
@login_required
def groups():
    service = GroupService(get_db())
    if request.method == "POST":
        try:
            group_id = service.create_group(current_student_id(), request.form.get("name"))
            flash("Group created.", "success")
            return redirect(url_for("shared_expenses.group", group_id=group_id))
        except GroupError as e:
            flash(str(e), "error")
    return render_template("groups.html", groups=service.list_groups(current_student_id()))


@bp.route("/<int:group_id>")
@login_required
def group(group_id):
    service = GroupService(get_db())
    student_id = current_student_id()
    try:
        info = service.get_group(student_id, group_id)
    except GroupError as e:
        flash(str(e), "error")
        return redirect(url_for("shared_expenses.groups"))
    net, debts = service.balances(student_id, group_id)
    return render_template("group.html", group=info, members=service.members(student_id, group_id),
                           expenses=service.shared_expenses(student_id, group_id), net=net, debts=debts)


@bp.route("/<int:group_id>/members", methods=["POST"])
@login_required
def add_member(group_id):
    try:
        GroupService(get_db()).add_member(current_student_id(), group_id, request.form.get("email"))
        flash("Member added.", "success")
    except GroupError as e:
        flash(str(e), "error")
    return redirect(url_for("shared_expenses.group", group_id=group_id))


@bp.route("/<int:group_id>/leave", methods=["POST"])
@login_required
def leave(group_id):
    try:
        GroupService(get_db()).leave_group(current_student_id(), group_id)
        flash("You left the group.", "success")
    except GroupError as e:
        flash(str(e), "error")
    return redirect(url_for("shared_expenses.groups"))


@bp.route("/<int:group_id>/expenses/new", methods=["GET", "POST"])
@login_required
def add_shared_expense(group_id):
    service = GroupService(get_db())
    student_id = current_student_id()
    try:
        info = service.get_group(student_id, group_id)
        members = service.members(student_id, group_id)
    except GroupError as e:
        flash(str(e), "error")
        return redirect(url_for("shared_expenses.groups"))
    me = next(m for m in members if m["student_id"] == student_id)
    form = {"expense_date": date.today().isoformat(), "payer": str(me["id"]),
            "split_method": "equal", "members": [str(m["id"]) for m in members]}
    if request.method == "POST":
        form = request.form.to_dict()
        form["members"] = request.form.getlist("members")
        try:
            _, shares = service.add_shared_expense(student_id, group_id, form)
            flash("Shared expense saved. " + ", ".join(
                f"{next(m['name'] for m in members if m['id'] == mid)}: {amt:.2f}"
                for mid, amt in shares.items()), "success")
            return redirect(url_for("shared_expenses.group", group_id=group_id))
        except GroupError as e:
            flash(str(e), "error")
    categories = [c for c in CategoryService(get_db()).list_for_student(student_id) if c["owner_id"] is None]
    return render_template("shared_expense_form.html", group=info, members=members,
                           categories=categories, form=form)


@bp.route("/<int:group_id>/settle", methods=["POST"])
@login_required
def settle(group_id):
    try:
        GroupService(get_db()).record_settlement(
            current_student_id(), group_id, request.form.get("from_id", type=int),
            request.form.get("to_id", type=int), request.form.get("amount"))
        flash("Settlement recorded.", "success")
    except GroupError as e:
        flash(str(e), "error")
    return redirect(url_for("shared_expenses.group", group_id=group_id))
