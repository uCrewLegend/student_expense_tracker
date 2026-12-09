from flask import Blueprint, render_template

from database import get_db
from identity.routes import current_student_id, login_required
from notifications.service import NotificationService

bp = Blueprint("notifications", __name__)


@bp.route("/notifications")
@login_required
def inbox():
    service = NotificationService(get_db())
    student_id = current_student_id()
    items = service.list_for_student(student_id)
    service.mark_all_read(student_id)
    return render_template("notifications.html", items=items)
