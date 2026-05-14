from flask import Flask, render_template, request, redirect, url_for, flash, send_file, jsonify, session
from functools import wraps
from werkzeug.security import check_password_hash
from datetime import date
from io import BytesIO
import mysql.connector
import pandas as pd
import qrcode
import json
import re
from datetime import date, timedelta
import calendar
from pywebpush import webpush, WebPushException
import os
from flask import send_from_directory

app = Flask(__name__)
app.secret_key = "change-this-secret-key"

SERVER_IP = "10.10.10.233"
PORT = 8000

DB_CONFIG = {
    "host": "localhost",
    "user": "root",
    "password": "dinh1806",
    "database": "SupportDB",
    "port": 3306,
    "charset": "utf8mb4"
}


VAPID_PUBLIC_KEY = "MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAEdw84yVeTC/JeQ3DPX8eliaOzDNYJ6JStd+GJaVyXEM8yIqjzR6IiUOJ8YQQV504j+ByK3WWAcNoywBcGa9IDVQ=="
VAPID_PRIVATE_KEY_FILE = os.path.join(os.path.dirname(__file__), "keys", "private_key.pem")

VAPID_CLAIMS = {
    "sub": "mailto:nguyenngothanhdinh.hvt@gmail.com"
}

def get_week_options(year, month):
    """
    Tạo danh sách tuần trong tháng.
    Tuần chạy từ Chủ nhật đến Thứ bảy.
    Tuần đầu và tuần cuối sẽ cắt theo ngày đầu/cuối tháng.
    """
    last_day = calendar.monthrange(year, month)[1]

    start_date = date(year, month, 1)
    end_month = date(year, month, last_day)

    weeks = []
    current = start_date
    week_no = 1

    while current <= end_month:
        # Python weekday: Monday=0 ... Sunday=6
        # Saturday = 5
        days_until_saturday = (5 - current.weekday()) % 7
        week_end = current + timedelta(days=days_until_saturday)

        if week_end > end_month:
            week_end = end_month

        weeks.append({
            "value": str(week_no),
            "label": f"Tuần {week_no} ({current.strftime('%d/%m')} - {week_end.strftime('%d/%m')})",
            "start": current.isoformat(),
            "end": week_end.isoformat()
        })

        current = week_end + timedelta(days=1)
        week_no += 1

    return weeks


def get_chart_date_filter(args):
    today_obj = date.today()

    chart_year = args.get("chart_year") or str(today_obj.year)
    chart_month = args.get("chart_month") or "all"
    chart_week = args.get("chart_week") or "all"

    try:
        year = int(chart_year)
    except ValueError:
        year = today_obj.year
        chart_year = str(year)

    week_options = []

    if chart_month == "all":
        from_date = date(year, 1, 1)
        to_date = date(year, 12, 31)
        chart_week = "all"

    else:
        try:
            month = int(chart_month)
        except ValueError:
            month = today_obj.month
            chart_month = str(month)

        if month < 1 or month > 12:
            month = today_obj.month
            chart_month = str(month)

        last_day = calendar.monthrange(year, month)[1]
        from_date = date(year, month, 1)
        to_date = date(year, month, last_day)

        week_options = get_week_options(year, month)

        if chart_week != "all":
            selected_week = next(
                (w for w in week_options if w["value"] == str(chart_week)),
                None
            )

            if selected_week:
                from_date = date.fromisoformat(selected_week["start"])
                to_date = date.fromisoformat(selected_week["end"])
            else:
                chart_week = "all"

    return {
        "chart_year": str(chart_year),
        "chart_month": str(chart_month),
        "chart_week": str(chart_week),
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "week_options": week_options
    }


def get_conn():
    return mysql.connector.connect(**DB_CONFIG)

# ========================================== đăng nhập ================================================
def get_admin_user(username):
    conn = get_conn()
    cursor = conn.cursor(dictionary=True)

    cursor.execute(
        """
        SELECT id, username, password_hash, full_name, is_active
        FROM admin_users
        WHERE username = %s
          AND is_active = 1
        LIMIT 1
        """,
        (username,)
    )

    user = cursor.fetchone()

    cursor.close()
    conn.close()

    return user

def admin_required(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        if not session.get("is_admin"):
            next_url = request.full_path if request.query_string else request.path
            return redirect(url_for("index", next=next_url))

        return func(*args, **kwargs)

    return wrapper

# ==========================================================================================


def proc_fetch_all(conn, proc_name, args=()):
    """
    Gọi stored procedure và lấy toàn bộ dòng trả về.
    """
    cursor = conn.cursor(dictionary=True)
    cursor.callproc(proc_name, args)

    rows = []
    for result in cursor.stored_results():
        rows = result.fetchall()
        break

    cursor.close()
    return rows


def proc_fetch_one(conn, proc_name, args=()):
    """
    Gọi stored procedure và lấy 1 dòng đầu tiên.
    """
    rows = proc_fetch_all(conn, proc_name, args)
    return rows[0] if rows else None


def to_int_or_zero(value):
    """
    Convert filter từ form:
    - 'all', '', None => 0
    - số hợp lệ => int
    """
    if value in [None, "", "all"]:
        return 0

    try:
        return int(value)
    except ValueError:
        return 0

# --------------------------------------------------------------------------------------------------------------------------------------------------
def normalize_id_csv(value):
    """
    Nhận chuỗi kiểu:
    - all
    - ""
    - "1,2,3"
    Trả về:
    - "all"
    - hoặc "1,2,3" đã lọc chỉ giữ số
    """
    if value in [None, "", "all"]:
        return "all"

    ids = []

    for item in str(value).split(","):
        item = item.strip()
        if item.isdigit():
            ids.append(item)

    return ",".join(ids) if ids else "all"


def csv_to_list(value):
    if value in [None, "", "all"]:
        return []

    return [
        item.strip()
        for item in str(value).split(",")
        if item.strip().isdigit()
    ]


def normalize_category_id(value):
    if value in [None, "", "all"]:
        return "all"

    value = str(value).strip()

    if value.isdigit():
        return value

    return "all"


def get_reason_param_by_category(conn, reason_ids, category_id):
    """
    Lọc thêm theo nhóm loại lỗi.

    - category_id = all: giữ nguyên reason_ids
    - reason_ids = all + category_id cụ thể: lấy toàn bộ reason_id thuộc category đó
    - reason_ids cụ thể + category_id cụ thể: lấy phần giao giữa 2 điều kiện
    """
    reason_ids = normalize_id_csv(reason_ids)
    category_id = normalize_category_id(category_id)

    if category_id == "all":
        return reason_ids

    cursor = conn.cursor(dictionary=True)

    cursor.execute(
        """
        SELECT id
        FROM support_reasons
        WHERE category_id = %s
          AND is_active = 1
        """,
        (int(category_id),)
    )

    category_reason_ids = [
        str(row["id"])
        for row in cursor.fetchall()
    ]

    cursor.close()

    if not category_reason_ids:
        return "0"

    if reason_ids == "all":
        return ",".join(category_reason_ids)

    selected_reason_ids = csv_to_list(reason_ids)
    filtered_ids = [
        reason_id
        for reason_id in selected_reason_ids
        if reason_id in category_reason_ids
    ]

    return ",".join(filtered_ids) if filtered_ids else "0"


def get_reason_categories(conn):
    cursor = conn.cursor(dictionary=True)

    cursor.execute(
        """
        SELECT id, code, name
        FROM support_reason_categories
        WHERE is_active = 1
        ORDER BY code
        """
    )

    categories = cursor.fetchall()

    cursor.close()

    return categories
# --------------------------------------------------------------------------------------------------------------------------------------------------

@app.route("/")
def index():
    next_url = request.args.get("next") or url_for("report", tab="chart")

    if not next_url.startswith("/"):
        next_url = url_for("report", tab="chart")

    return render_template(
        "index.html",
        next_url=next_url
    )

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "GET":
        return redirect(url_for("index"))

    username = request.form.get("username", "").strip()
    password = request.form.get("password", "")
    next_url = request.form.get("next") or url_for("report", tab="chart")

    if not next_url.startswith("/"):
        next_url = url_for("report", tab="chart")

    user = get_admin_user(username)

    if not user or not check_password_hash(user["password_hash"], password):
        flash("Sai tài khoản hoặc mật khẩu admin.", "danger")
        return redirect(url_for("index", next=next_url))

    session["is_admin"] = True
    session["admin_id"] = user["id"]
    session["admin_username"] = user["username"]
    session["admin_full_name"] = user.get("full_name") or user["username"]

    flash("Đăng nhập admin thành công.", "success")
    return redirect(next_url)


@app.route("/logout")
def logout():
    session.clear()
    flash("Đã đăng xuất admin.", "success")
    return redirect(url_for("index"))


@app.route("/support", methods=["GET", "POST"])
def support():
    conn = get_conn()

    if request.method == "POST":
        employee_id = request.form.get("employee_id", "").strip()
        reason_id = request.form.get("reason_id", "").strip()
        description = request.form.get("description", "").strip()

        if not employee_id:
            conn.close()
            flash("Vui lòng nhập mã nhân viên.", "danger")
            return redirect(url_for("support"))

        if not re.fullmatch(r"\d+", employee_id):
            conn.close()
            flash("Mã nhân viên chỉ được nhập số.", "danger")
            return redirect(url_for("support"))

        if not reason_id:
            conn.close()
            flash("Vui lòng chọn lý do lỗi.", "danger")
            return redirect(url_for("support"))

        try:
            reason_id_int = int(reason_id)
        except ValueError:
            conn.close()
            flash("Lý do lỗi không hợp lệ.", "danger")
            return redirect(url_for("support"))

        proc_fetch_one(
            conn,
            "sp_create_support_request",
            (
                employee_id,
                reason_id_int,
                description
            )
        )

        conn.commit()
#         send_push_to_all(
#         title="Có yêu cầu hỗ trợ mới",
#         body=f"Mã NV: {employee_id}\nLoại hỗ trợ: {reason_id}\nMô tả: {description or 'Không có'}",
#         url="/report?tab=detail"
# )
        conn.close()

        flash("Đã lưu yêu cầu hỗ trợ thành công.", "success")
        return redirect(url_for("support"))

    server_now_row = proc_fetch_one(conn, "sp_get_server_now")
    reasons = proc_fetch_all(conn, "sp_get_support_reasons")

    conn.close()

    server_now = server_now_row["server_now"] if server_now_row else ""

    return render_template(
        "support.html",
        reasons=reasons,
        server_now=server_now
    )

@app.route("/report")
@admin_required
def report():
    today_obj = date.today()
    today = today_obj.isoformat()
    current_year_start = date(today_obj.year, 1, 1).isoformat()
    current_year_end = date(today_obj.year, 12, 31).isoformat()

    active_tab = request.args.get("tab", "chart")
    # =========================
    # Filter riêng tab Tổng quan
    # =========================
    chart_filter = get_chart_date_filter(request.args)

    chart_from_date = request.args.get("chart_from_date") or chart_filter["from_date"]
    chart_to_date = request.args.get("chart_to_date") or chart_filter["to_date"]
    chart_reason_ids = request.args.get("chart_reason_ids") or "all"
    chart_reason_ids = normalize_id_csv(chart_reason_ids)

    chart_category_id = request.args.get("chart_category_id") or "all"
    chart_category_id = normalize_category_id(chart_category_id)

    # =========================
    # Filter riêng tab Cần hỗ trợ
    # =========================
    detail_from_date = request.args.get("detail_from_date") or current_year_start
    detail_to_date = request.args.get("detail_to_date") or current_year_end

    detail_reason_ids = request.args.get("detail_reason_ids") or "all"
    detail_reason_ids = normalize_id_csv(detail_reason_ids)

    detail_category_id = request.args.get("detail_category_id") or "all"
    detail_category_id = normalize_category_id(detail_category_id)

    employee_id = request.args.get("employee_id", "").strip()

    # =========================
    # Filter riêng tab Tra cứu
    # =========================
    search_from_date = request.args.get("search_from_date") or current_year_start
    search_to_date = request.args.get("search_to_date") or current_year_end

    search_reason_ids = request.args.get("search_reason_ids") or "all"
    search_reason_ids = normalize_id_csv(search_reason_ids)

    search_category_id = request.args.get("search_category_id") or "all"
    search_category_id = normalize_category_id(search_category_id)

    search_status_id = request.args.get("search_status_id") or "all"

    search_status_param = to_int_or_zero(search_status_id)

    conn = get_conn()

    reason_categories = get_reason_categories(conn)

    chart_reason_param = get_reason_param_by_category(
        conn,
        chart_reason_ids,
        chart_category_id
    )

    detail_reason_param = get_reason_param_by_category(
        conn,
        detail_reason_ids,
        detail_category_id
    )

    search_reason_param = get_reason_param_by_category(
        conn,
        search_reason_ids,
        search_category_id
    )

    reasons = proc_fetch_all(conn, "sp_get_support_reasons")
    statuses = proc_fetch_all(conn, "sp_get_request_statuses")

    # Tab Cần hỗ trợ dùng filter detail
    rows = proc_fetch_all(
        conn,
        "sp_get_pending_support_requests_v3",
        (
            detail_from_date,
            detail_to_date,
            detail_reason_param,
            employee_id
        )
    )

    # Tab Tổng quan dùng filter chart
    summary = proc_fetch_one(
        conn,
        "sp_get_report_summary_filter_v5",
        (
            chart_from_date,
            chart_to_date,
            chart_reason_param
        )
    )

    if summary is None:
        summary = {
            "total_requests": 0,
            "total_new": 0,
            "total_in_progress": 0,
            "total_done": 0,
            "total_reject": 0,
            "total_minutes": 0,
            "avg_minutes": 0,
            "total_processing_minutes": 0,
            "avg_processing_minutes": 0,
            "total_receive_minutes": 0,
            "avg_receive_minutes": 0,
            "total_cost": 0,
            "cost_unit": "VND",

            "total_wait_time_text": "0P 0S",
            "avg_wait_time_text": "0P 0S",
            "total_processing_time_text": "0P 0S",
            "avg_processing_time_text": "0P 0S",
            "total_receive_time_text": "0P 0S",
            "avg_receive_time_text": "0P 0S",
            
        }

    chart_by_day = proc_fetch_all(
        conn,
        "sp_chart_requests_by_day_filter_v5",
        (
            chart_from_date,
            chart_to_date,
            chart_reason_param
        )
    )

    chart_by_reason = proc_fetch_all(
        conn,
        "sp_chart_by_reason_filter_v5",
        (
            chart_from_date,
            chart_to_date,
            chart_reason_param
        )
    )

    chart_by_status = proc_fetch_all(
        conn,
        "sp_chart_by_status_filter_v5",
        (
            chart_from_date,
            chart_to_date,
            chart_reason_param
        )
    )

    chart_minutes_by_day = proc_fetch_all(
        conn,
        "sp_chart_minutes_by_day_filter_v5",
        (
            chart_from_date,
            chart_to_date,
            chart_reason_param
        )
    )

    # Tab Tra cứu dùng filter search
    search_rows = proc_fetch_all(
        conn,
        "sp_search_support_requests_v3",
        (
            search_from_date,
            search_to_date,
            search_reason_param,
            search_status_param
        )
    )

    conn.close()

    return render_template(
        "report.html",
        active_tab=active_tab,

        rows=rows,
        summary=summary,
        reasons=reasons,
        statuses=statuses,
        search_rows=search_rows,

        # Chart filter
        chart_from_date=chart_from_date,
        chart_to_date=chart_to_date,
        chart_reason_ids=chart_reason_ids,
        chart_reason_selected_ids=csv_to_list(chart_reason_ids),

        # Detail filter
        detail_from_date=detail_from_date,
        detail_to_date=detail_to_date,
        detail_reason_ids=detail_reason_ids,
        detail_reason_selected_ids=csv_to_list(detail_reason_ids),
        employee_id=employee_id,

        # Search filter
        search_from_date=search_from_date,
        search_to_date=search_to_date,
        search_reason_ids=search_reason_ids,
        search_reason_selected_ids=csv_to_list(search_reason_ids),
        search_status_id=search_status_id,

        # giữ lại biến cũ để tránh chỗ nào còn dùng chưa sửa bị lỗi
        from_date=detail_from_date,
        to_date=detail_to_date,
        reason_ids=detail_reason_ids,
        reason_id=detail_reason_ids,
        search_reason_id=search_reason_ids,

        chart_year=chart_filter["chart_year"],
        chart_month=chart_filter["chart_month"],
        chart_week=chart_filter["chart_week"],
        week_options=chart_filter["week_options"],
        year_options=list(range(date.today().year - 3, date.today().year + 2)),

        chart_by_day=json.dumps(chart_by_day, default=str),
        chart_by_reason=json.dumps(chart_by_reason, default=str),
        chart_by_status=json.dumps(chart_by_status, default=str),
        chart_minutes_by_day=json.dumps(chart_minutes_by_day, default=str),

        reason_categories=reason_categories,

        chart_category_id=chart_category_id,
        detail_category_id=detail_category_id,
        search_category_id=search_category_id,
    )


@app.route("/bulk-status", methods=["POST"])
@admin_required
def bulk_update_status():
    selected_ids = request.form.getlist("selected_ids")
    action = request.form.get("action")

    from_date = request.form.get("detail_from_date") or request.form.get("from_date")
    to_date = request.form.get("detail_to_date") or request.form.get("to_date")

    detail_category_id = request.form.get("detail_category_id") or "all"
    detail_category_id = normalize_category_id(detail_category_id)

    reason_ids = (
        request.form.get("detail_reason_ids")
        or request.form.get("reason_ids")
        or request.form.get("reason_id")
        or "all"
    )
    reason_ids = normalize_id_csv(reason_ids)

    employee_id = request.form.get("employee_id") or ""

    actual_issue = request.form.get("actual_issue", "").strip()
    solution = request.form.get("solution", "").strip()

    redirect_url = url_for(
        "report",
        tab="detail",
        detail_from_date=from_date,
        detail_to_date=to_date,
        detail_category_id=detail_category_id,
        detail_reason_ids=reason_ids,
        employee_id=employee_id
    )

    if not selected_ids:
        flash("Vui lòng chọn ít nhất một dòng.", "warning")
        return redirect(redirect_url)

    clean_ids = [str(x) for x in selected_ids if str(x).isdigit()]

    if not clean_ids:
        flash("Danh sách ID không hợp lệ.", "danger")
        return redirect(redirect_url)

    if action == "complete":
        status_id = 2

        if not actual_issue:
            flash("Vui lòng nhập thực tế lỗi ghi nhận.", "danger")
            return redirect(redirect_url)

        if not solution:
            flash("Vui lòng nhập hướng xử lý.", "danger")
            return redirect(redirect_url)

    elif action == "in_progress":
        status_id = 4
        actual_issue = ""
        solution = ""

    elif action == "reject":
        status_id = 3
        actual_issue = ""
        solution = ""

    else:
        flash("Thao tác không hợp lệ.", "danger")
        return redirect(redirect_url)

    selected_ids_text = ",".join(clean_ids)

    conn = get_conn()

    try:
        result = proc_fetch_one(
            conn,
            "sp_bulk_update_support_status",
            (
                selected_ids_text,
                status_id,
                actual_issue,
                solution
            )
        )

        affected_rows = 0

        if result:
            affected_rows = result.get("affected_rows") or 0

        if affected_rows <= 0:
            conn.rollback()

            if action == "complete":
                flash("Ticket phải chuyển sang Đang thực hiện trước khi Hoàn thành.", "danger")
            elif action == "in_progress":
                flash("Chỉ ticket trạng thái Mới mới được chuyển sang Đang thực hiện.", "warning")
            else:
                flash("Không có ticket nào được cập nhật.", "warning")

            return redirect(redirect_url)

        conn.commit()

        if action == "complete":
            flash("Đã cập nhật hoàn thành các yêu cầu đã chọn.", "success")
        elif action == "in_progress":
            flash("Đã chuyển các yêu cầu đã chọn sang Đang thực hiện.", "success")
        else:
            flash("Đã hủy / từ chối các yêu cầu đã chọn.", "success")

    except Exception as e:
        conn.rollback()
        print("bulk_update_status error:", e)
        flash(f"Lỗi khi cập nhật trạng thái: {e}", "danger")

    finally:
        conn.close()

    return redirect(redirect_url)


@app.route("/status/<int:request_id>", methods=["POST"])
@admin_required
def update_status(request_id):
    status_id = request.form.get("status_id", "").strip()

    if status_id not in ["1", "2", "3", "4"]:
        flash("Trạng thái không hợp lệ.", "danger")
        return redirect(url_for("report"))

    conn = get_conn()

    proc_fetch_one(
        conn,
        "sp_update_support_status",
        (
            request_id,
            int(status_id)
        )
    )

    conn.commit()
    conn.close()

    flash("Đã cập nhật trạng thái.", "success")
    return redirect(request.referrer or url_for("report"))


@app.route("/export")
@admin_required
def export_excel():
    today = date.today().isoformat()
    from_date = request.args.get("from_date") or today
    to_date = request.args.get("to_date") or today

    conn = get_conn()

    rows = proc_fetch_all(
        conn,
        "sp_export_support_requests",
        (
            from_date,
            to_date
        )
    )

    conn.close()

    df = pd.DataFrame(rows)

    output = BytesIO()

    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Bao cao ho tro")

    output.seek(0)

    filename = f"bao_cao_ho_tro_{from_date}_den_{to_date}.xlsx"

    return send_file(
        output,
        as_attachment=True,
        download_name=filename,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )


@app.route("/qr")
@admin_required
def qr_page():
    support_url = f"http://{SERVER_IP}:{PORT}/support"
    return render_template("qr.html", support_url=support_url)


@app.route("/qr-image")
@admin_required
def qr_image():
    support_url = f"http://{SERVER_IP}:{PORT}/support"

    img = qrcode.make(support_url)
    buffer = BytesIO()
    img.save(buffer, format="PNG")
    buffer.seek(0)

    return send_file(buffer, mimetype="image/png")


def parse_number(value, default=0):
    text = str(value or "").strip()
    text = text.replace(",", "")
    text = re.sub(r"[^\d.]", "", text)

    if not text:
        return default

    try:
        return float(text)
    except ValueError:
        return default


@app.route("/workday-configs", methods=["GET", "POST"])
@admin_required
def workday_configs():
    current_year = date.today().year

    if request.method == "POST":
        year = request.form.get("year", "").strip()

        try:
            year_int = int(year)
        except ValueError:
            flash("Năm không hợp lệ.", "danger")
            return redirect(url_for("workday_configs"))

        rows_to_update = []

        for month_int in range(1, 13):
            average_salary = parse_number(
                request.form.get(f"average_salary_{month_int}"),
                24000000
            )

            standard_work_days = parse_number(
                request.form.get(f"standard_work_days_{month_int}"),
                26
            )

            working_hours_per_day = parse_number(
                request.form.get(f"working_hours_per_day_{month_int}"),
                9
            )

            if average_salary <= 0:
                flash(f"Lương trung bình tháng {month_int} phải lớn hơn 0.", "danger")
                return redirect(url_for("workday_configs", year=year_int))

            if standard_work_days <= 0:
                flash(f"Số ngày công chuẩn tháng {month_int} phải lớn hơn 0.", "danger")
                return redirect(url_for("workday_configs", year=year_int))

            if working_hours_per_day <= 0:
                flash(f"Số giờ làm việc tháng {month_int} phải lớn hơn 0.", "danger")
                return redirect(url_for("workday_configs", year=year_int))

            rows_to_update.append(
                (
                    year_int,
                    month_int,
                    average_salary,
                    standard_work_days,
                    working_hours_per_day
                )
            )

        conn = get_conn()
        cursor = conn.cursor()

        cursor.executemany(
            """
            INSERT INTO workday_configs
                (year, month, average_salary, standard_work_days, working_hours_per_day, is_active)
            VALUES
                (%s, %s, %s, %s, %s, 1)
            ON DUPLICATE KEY UPDATE
                average_salary = VALUES(average_salary),
                standard_work_days = VALUES(standard_work_days),
                working_hours_per_day = VALUES(working_hours_per_day),
                is_active = 1,
                updated_at = NOW()
            """,
            rows_to_update
        )

        conn.commit()
        cursor.close()
        conn.close()

        flash(f"Đã lưu cấu hình ngày công năm {year_int}.", "success")
        return redirect(url_for("workday_configs", year=year_int))

    selected_year = request.args.get("year") or str(current_year)

    try:
        selected_year_int = int(selected_year)
    except ValueError:
        selected_year_int = current_year

    conn = get_conn()
    cursor = conn.cursor(dictionary=True)

    # Tự tạo đủ 12 tháng nếu năm đó chưa có cấu hình
    default_rows = [
        (selected_year_int, m, 24000000, 26, 9)
        for m in range(1, 13)
    ]

    cursor.executemany(
        """
        INSERT IGNORE INTO workday_configs
            (year, month, average_salary, standard_work_days, working_hours_per_day)
        VALUES
            (%s, %s, %s, %s, %s)
        """,
        default_rows
    )

    conn.commit()

    cursor.execute(
        """
        SELECT
            id,
            year,
            month,
            average_salary,
            standard_work_days,
            working_hours_per_day,
            is_active,
            updated_at
        FROM workday_configs
        WHERE year = %s
        ORDER BY month
        """,
        (selected_year_int,)
    )

    configs = cursor.fetchall()

    cursor.close()
    conn.close()

    year_options = list(range(current_year - 3, current_year + 3))

    return render_template(
        "workday_configs.html",
        configs=configs,
        selected_year=selected_year_int,
        year_options=year_options
    )

@app.route("/support-reasons", methods=["GET", "POST"])
@admin_required
def support_reasons_manage():
    if request.method == "POST":
        action = request.form.get("action", "").strip()

        conn = get_conn()
        cursor = conn.cursor(dictionary=True)

        try:
            if action == "add":
                name = request.form.get("name", "").strip()
                category_id = request.form.get("category_id", "").strip()

                if not name:
                    flash("Vui lòng nhập tên loại hỗ trợ.", "danger")
                    return redirect(url_for("support_reasons_manage"))

                if not category_id.isdigit():
                    flash("Vui lòng chọn loại lỗi.", "danger")
                    return redirect(url_for("support_reasons_manage"))

                cursor.execute(
                    """
                    INSERT INTO support_reasons
                        (name, category_id, is_active)
                    VALUES
                        (%s, %s, 1)
                    """,
                    (name, int(category_id))
                )

                conn.commit()
                flash("Đã thêm loại hỗ trợ mới.", "success")

            elif action == "update_all":
                reason_ids = request.form.getlist("reason_ids")

                if not reason_ids:
                    flash("Không có dữ liệu để cập nhật.", "warning")
                    return redirect(url_for("support_reasons_manage"))

                rows_to_update = []

                for reason_id in reason_ids:
                    if not str(reason_id).isdigit():
                        continue

                    name = request.form.get(f"name_{reason_id}", "").strip()
                    category_id = request.form.get(f"category_id_{reason_id}", "").strip()
                    is_active = request.form.get(f"is_active_{reason_id}", "0").strip()

                    if not name:
                        flash(f"Loại hỗ trợ ID {reason_id} chưa có tên.", "danger")
                        return redirect(url_for("support_reasons_manage"))

                    if not category_id.isdigit():
                        flash(f"Loại hỗ trợ ID {reason_id} chưa chọn loại lỗi.", "danger")
                        return redirect(url_for("support_reasons_manage"))

                    is_active_int = 1 if is_active == "1" else 0

                    rows_to_update.append(
                        (
                            name,
                            int(category_id),
                            is_active_int,
                            int(reason_id)
                        )
                    )

                cursor.executemany(
                    """
                    UPDATE support_reasons
                    SET name = %s,
                        category_id = %s,
                        is_active = %s
                    WHERE id = %s
                    """,
                    rows_to_update
                )

                conn.commit()
                flash("Đã lưu tất cả loại hỗ trợ.", "success")

            else:
                flash("Thao tác không hợp lệ.", "danger")

        except mysql.connector.IntegrityError as e:
            conn.rollback()
            print("support_reasons_manage IntegrityError:", e)
            flash("Tên loại hỗ trợ bị trùng hoặc dữ liệu không hợp lệ.", "danger")

        except Exception as e:
            conn.rollback()
            print("support_reasons_manage error:", e)
            flash(f"Lỗi khi cập nhật danh mục loại hỗ trợ: {e}", "danger")

        finally:
            cursor.close()
            conn.close()

        return redirect(url_for("support_reasons_manage"))

    conn = get_conn()
    cursor = conn.cursor(dictionary=True)

    cursor.execute(
        """
        SELECT
            id,
            code,
            name,
            is_active
        FROM support_reason_categories
        WHERE is_active = 1
        ORDER BY code
        """
    )
    categories = cursor.fetchall()

    cursor.execute(
        """
        SELECT
            sr.id,
            sr.name,
            sr.category_id,
            c.code AS category_code,
            c.name AS category_name,
            sr.is_active
        FROM support_reasons sr
        LEFT JOIN support_reason_categories c ON sr.category_id = c.id
        ORDER BY sr.id
        """
    )
    reasons = cursor.fetchall()

    cursor.close()
    conn.close()

    return render_template(
        "support_reasons.html",
        reasons=reasons,
        categories=categories
    )


@app.route("/api/new-request-count")
@admin_required
def api_new_request_count():
    conn = get_conn()

    result = proc_fetch_one(conn, "sp_get_new_request_count")

    conn.close()

    total_new = 0

    if result:
        total_new = result.get("total_new") or 0

    return jsonify({
        "total_new": total_new
    })


if __name__ == "__main__":
    print(app.url_map)
    app.run(host="0.0.0.0", port=8000, debug=False)