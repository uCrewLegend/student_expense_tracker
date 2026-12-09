from flask import Blueprint, Response, flash, redirect, render_template, request, url_for

from database import get_db
from expense_ledger.service import PAYMENT_METHODS, CategoryService
from identity.routes import current_student_id, login_required
from reporting.service import ExportService, SummaryError, SummaryService

bp = Blueprint("reporting", __name__)


def _summary_from_request():
    args = request.args
    return SummaryService(get_db()).summarise(
        current_student_id(), args.get("start") or None, args.get("end") or None,
        args.get("category_id", type=int), args.get("payment_method") or None)


@bp.route("/summary")
@login_required
def summary():
    student_id = current_student_id()
    try:
        result = _summary_from_request()
    except SummaryError as e:
        flash(str(e), "error")
        return redirect(url_for("reporting.summary"))
    return render_template(
        "summary.html", s=result,
        categories=CategoryService(get_db()).list_for_student(student_id),
        payment_methods=PAYMENT_METHODS + ("shared",))


@bp.route("/summary/category/<int:category_id>")
@login_required
def category_details(category_id):
    start, end = request.args.get("start"), request.args.get("end")
    rows = SummaryService(get_db()).details(current_student_id(), start, end, category_id)
    return render_template("summary_details.html", rows=rows, start=start, end=end)


@bp.route("/summary/export")
@login_required
def export():
    try:
        result = _summary_from_request()
    except SummaryError as e:
        flash(str(e), "error")
        return redirect(url_for("reporting.summary"))
    data = ExportService().export_csv(result)
    return Response(data, mimetype="text/csv", headers={
        "Content-Disposition": f"attachment; filename=summary_{result.start}_{result.end}.csv"})
