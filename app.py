from flask import Flask, render_template, request, redirect, url_for, flash, send_file
from datetime import date
from io import BytesIO
import mysql.connector
import pandas as pd
import qrcode
import json

app = Flask(__name__)
app.secret_key = "change-this-secret-key"

# Nếu chạy trên server thì dùng IP server
SERVER_IP = "192.168.10.149"
PORT = 8000

DB_CONFIG = {
    "host": "localhost",
    "user": "root",
    "password": "dinh1806",
    "database": "SupportDB",
    "port": 3306,
    "charset": "utf8mb4"
}


def get_conn():
    return mysql.connector.connect(**DB_CONFIG)


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/support", methods=["GET", "POST"])
def support():
    conn = get_conn()
    cursor = conn.cursor(dictionary=True)

    if request.method == "POST":
        employee_id = request.form.get("employee_id", "").strip()
        reason_id = request.form.get("reason_id", "").strip()
        description = request.form.get("description", "").strip()

        if not employee_id:
            conn.close()
            flash("Vui lòng nhập mã nhân viên.", "danger")
            return redirect(url_for("support"))

        if not reason_id:
            conn.close()
            flash("Vui lòng chọn lý do lỗi.", "danger")
            return redirect(url_for("support"))

        cursor.execute(
            """
            INSERT INTO support_requests 
                (employee_id, reason_id, description)
            VALUES 
                (%s, %s, %s)
            """,
            (employee_id, reason_id, description)
        )

        conn.commit()
        conn.close()

        flash("Đã lưu yêu cầu hỗ trợ thành công.", "success")
        return redirect(url_for("support"))

    # Lấy giờ hiện tại từ MySQL server
    cursor.execute(
        """
        SELECT DATE_FORMAT(NOW(), '%d/%m/%Y %H:%i') AS server_now
        """
    )
    server_now = cursor.fetchone()["server_now"]

    # Lấy danh sách lý do lỗi
    cursor.execute(
        """
        SELECT id, name
        FROM support_reasons
        ORDER BY id
        """
    )
    reasons = cursor.fetchall()

    conn.close()

    return render_template(
        "support.html",
        reasons=reasons,
        server_now=server_now
    )

@app.route("/report")
def report():
    today = date.today().isoformat()

    from_date = request.args.get("from_date") or today
    to_date = request.args.get("to_date") or today
    reason_id = request.args.get("reason_id") or "all"
    employee_id = request.args.get("employee_id", "").strip()

    conn = get_conn()
    cursor = conn.cursor(dictionary=True)

    # Lấy danh sách loại hỗ trợ cho dropdown filter
    cursor.execute(
        """
        SELECT id, name
        FROM support_reasons
        ORDER BY id
        """
    )
    reasons = cursor.fetchall()

    # Lấy danh sách trạng thái
    cursor.execute(
        """
        SELECT id, name
        FROM request_statuses
        ORDER BY id
        """
    )
    statuses = cursor.fetchall()

    # Điều kiện cho bảng dữ liệu chi tiết
    # Lưu ý: chỉ lấy trạng thái Mới status_id = 1
    detail_where = """
        sr.request_date >= %s
        AND sr.request_date < DATE_ADD(%s, INTERVAL 1 DAY)
        AND sr.status_id = 1
    """

    detail_params = [from_date, to_date]

    if reason_id != "all":
        detail_where += " AND sr.reason_id = %s"
        detail_params.append(reason_id)

    if employee_id:
        detail_where += " AND sr.employee_id LIKE %s"
        detail_params.append(f"%{employee_id}%")

    # Dữ liệu chi tiết cho tab xử lý
    cursor.execute(
        f"""
        SELECT
            sr.id,
            sr.employee_id,
            sr.request_date,
            sr.completed_date,
            sr.description,
            sr.support_staff_id,
            sr.reason_id,
            r.name AS reason_name,
            sr.status_id,
            s.name AS status_name,
            CASE
                WHEN sr.completed_date IS NOT NULL
                THEN TIMESTAMPDIFF(MINUTE, sr.request_date, sr.completed_date)
                ELSE NULL
            END AS support_minutes
        FROM support_requests sr
        JOIN support_reasons r ON sr.reason_id = r.id
        JOIN request_statuses s ON sr.status_id = s.id
        WHERE {detail_where}
        ORDER BY sr.request_date DESC
        """,
        detail_params
    )
    rows = cursor.fetchall()

    # Tổng quan
    cursor.execute(
        """
        SELECT
            COUNT(*) AS total_requests,
            SUM(CASE WHEN sr.status_id = 1 THEN 1 ELSE 0 END) AS total_new,
            SUM(CASE WHEN sr.status_id = 2 THEN 1 ELSE 0 END) AS total_done,
            SUM(CASE WHEN sr.status_id = 3 THEN 1 ELSE 0 END) AS total_reject,
            COALESCE(
                SUM(
                    CASE
                        WHEN sr.completed_date IS NOT NULL
                        THEN TIMESTAMPDIFF(MINUTE, sr.request_date, sr.completed_date)
                        ELSE 0
                    END
                ), 0
            ) AS total_minutes,
            COALESCE(
                ROUND(
                    AVG(
                        CASE
                            WHEN sr.completed_date IS NOT NULL
                            THEN TIMESTAMPDIFF(MINUTE, sr.request_date, sr.completed_date)
                            ELSE NULL
                        END
                    ), 1
                ), 0
            ) AS avg_minutes
        FROM support_requests sr
        WHERE sr.request_date >= %s
          AND sr.request_date < DATE_ADD(%s, INTERVAL 1 DAY)
        """,
        (from_date, to_date)
    )
    summary = cursor.fetchone()

    # Biểu đồ số lượng yêu cầu theo ngày
    cursor.execute(
        """
        SELECT
            DATE(sr.request_date) AS label,
            COUNT(*) AS total
        FROM support_requests sr
        WHERE sr.request_date >= %s
          AND sr.request_date < DATE_ADD(%s, INTERVAL 1 DAY)
        GROUP BY DATE(sr.request_date)
        ORDER BY DATE(sr.request_date)
        """,
        (from_date, to_date)
    )
    chart_by_day = cursor.fetchall()

    # Biểu đồ theo lý do lỗi
    cursor.execute(
        """
        SELECT
            r.name AS label,
            COUNT(*) AS total
        FROM support_requests sr
        JOIN support_reasons r ON sr.reason_id = r.id
        WHERE sr.request_date >= %s
          AND sr.request_date < DATE_ADD(%s, INTERVAL 1 DAY)
        GROUP BY r.name
        ORDER BY total DESC
        """,
        (from_date, to_date)
    )
    chart_by_reason = cursor.fetchall()

    # Biểu đồ theo trạng thái
    cursor.execute(
        """
        SELECT
            s.name AS label,
            COUNT(*) AS total
        FROM support_requests sr
        JOIN request_statuses s ON sr.status_id = s.id
        WHERE sr.request_date >= %s
          AND sr.request_date < DATE_ADD(%s, INTERVAL 1 DAY)
        GROUP BY s.name
        ORDER BY total DESC
        """,
        (from_date, to_date)
    )
    chart_by_status = cursor.fetchall()

    # Biểu đồ tổng số phút hỗ trợ theo ngày
    cursor.execute(
        """
        SELECT
            DATE(sr.request_date) AS label,
            SUM(
                CASE
                    WHEN sr.completed_date IS NOT NULL
                    THEN TIMESTAMPDIFF(MINUTE, sr.request_date, sr.completed_date)
                    ELSE 0
                END
            ) AS total
        FROM support_requests sr
        WHERE sr.request_date >= %s
          AND sr.request_date < DATE_ADD(%s, INTERVAL 1 DAY)
        GROUP BY DATE(sr.request_date)
        ORDER BY DATE(sr.request_date)
        """,
        (from_date, to_date)
    )
    chart_minutes_by_day = cursor.fetchall()


    # Tra cứu hỗ trợ
    # Filter cho tab Tra cứu hỗ trợ
    search_from_date = request.args.get("search_from_date") or from_date
    search_to_date = request.args.get("search_to_date") or to_date
    search_reason_id = request.args.get("search_reason_id") or "all"
    search_status_id = request.args.get("search_status_id") or "all"

    search_where = """
        sr.request_date >= %s
        AND sr.request_date < DATE_ADD(%s, INTERVAL 1 DAY)
    """

    search_params = [search_from_date, search_to_date]

    if search_reason_id != "all":
        search_where += " AND sr.reason_id = %s"
        search_params.append(search_reason_id)

    if search_status_id != "all":
        search_where += " AND sr.status_id = %s"
        search_params.append(search_status_id)

    cursor.execute(
        f"""
        SELECT
            sr.id,
            sr.employee_id,
            sr.request_date,
            sr.completed_date,
            sr.description,
            sr.reason_id,
            r.name AS reason_name,
            sr.status_id,
            s.name AS status_name,
            CASE
                WHEN sr.completed_date IS NOT NULL
                THEN TIMESTAMPDIFF(MINUTE, sr.request_date, sr.completed_date)
                ELSE 0
            END AS support_minutes
        FROM support_requests sr
        JOIN support_reasons r ON sr.reason_id = r.id
        JOIN request_statuses s ON sr.status_id = s.id
        WHERE {search_where}
        ORDER BY sr.request_date DESC
        """,
        search_params
    )

    search_rows = cursor.fetchall()


    conn.close()

    return render_template(
        "report.html",
        rows=rows,
        summary=summary,
        reasons=reasons,
        statuses=statuses,
        search_rows=search_rows,
        from_date=from_date,
        to_date=to_date,
        reason_id=reason_id,
        employee_id=employee_id,
        search_from_date=search_from_date,
        search_to_date=search_to_date,
        search_reason_id=search_reason_id,
        search_status_id=search_status_id,
        chart_by_day=json.dumps(chart_by_day, default=str),
        chart_by_reason=json.dumps(chart_by_reason, default=str),
        chart_by_status=json.dumps(chart_by_status, default=str),
        chart_minutes_by_day=json.dumps(chart_minutes_by_day, default=str),
    )


@app.route("/bulk-status", methods=["POST"])
def bulk_update_status():
    selected_ids = request.form.getlist("selected_ids")
    action = request.form.get("action")

    from_date = request.form.get("from_date")
    to_date = request.form.get("to_date")
    reason_id = request.form.get("reason_id") or "all"
    employee_id = request.form.get("employee_id") or ""

    if not selected_ids:
        flash("Vui lòng chọn ít nhất một dòng.", "warning")
        return redirect(url_for(
            "report",
            tab="detail",
            from_date=from_date,
            to_date=to_date,
            reason_id=reason_id,
            employee_id=employee_id
        ))

    if action == "complete":
        status_id = 2
    elif action == "reject":
        status_id = 3
    else:
        flash("Thao tác không hợp lệ.", "danger")
        return redirect(url_for(
            "report",
            tab="detail",
            from_date=from_date,
            to_date=to_date,
            reason_id=reason_id,
            employee_id=employee_id
        ))

    placeholders = ",".join(["%s"] * len(selected_ids))

    conn = get_conn()
    cursor = conn.cursor()

    cursor.execute(
        f"""
        UPDATE support_requests
        SET status_id = %s,
            completed_date = NOW()
        WHERE id IN ({placeholders})
          AND status_id = 1
        """,
        [status_id] + selected_ids
    )

    conn.commit()
    conn.close()

    if action == "complete":
        flash("Đã cập nhật hoàn thành các yêu cầu đã chọn.", "success")
    else:
        flash("Đã hủy / từ chối các yêu cầu đã chọn.", "success")

    return redirect(url_for(
        "report",
        tab="detail",
        from_date=from_date,
        to_date=to_date,
        reason_id=reason_id,
        employee_id=employee_id
    ))


@app.route("/status/<int:request_id>", methods=["POST"])
def update_status(request_id):
    status_id = request.form.get("status_id", "").strip()

    if status_id not in ["1", "2", "3"]:
        flash("Trạng thái không hợp lệ.", "danger")
        return redirect(url_for("report"))

    conn = get_conn()
    cursor = conn.cursor()

    # 1 = Mới
    # 2 = Đã hoàn thành
    # 3 = Reject
    if status_id == "1":
        cursor.execute(
            """
            UPDATE support_requests
            SET status_id = %s,
                completed_date = NULL
            WHERE id = %s
            """,
            (status_id, request_id)
        )
    else:
        cursor.execute(
            """
            UPDATE support_requests
            SET status_id = %s,
                completed_date = NOW()
            WHERE id = %s
            """,
            (status_id, request_id)
        )

    conn.commit()
    conn.close()

    flash("Đã cập nhật trạng thái.", "success")
    return redirect(request.referrer or url_for("report"))


@app.route("/export")
def export_excel():
    today = date.today().isoformat()
    from_date = request.args.get("from_date") or today
    to_date = request.args.get("to_date") or today

    query = """
        SELECT
            sr.id AS `ID`,
            sr.employee_id AS `Mã nhân viên`,
            sr.request_date AS `Ngày yêu cầu`,
            r.name AS `Lý do lỗi`,
            sr.description AS `Mô tả lỗi`,
            sr.completed_date AS `Ngày hoàn thành`,
            s.name AS `Trạng thái`,
            sr.support_staff_id AS `Mã NVSP`,
            CASE
                WHEN sr.completed_date IS NOT NULL
                THEN TIMESTAMPDIFF(MINUTE, sr.request_date, sr.completed_date)
                ELSE NULL
            END AS `Số phút hỗ trợ`
        FROM support_requests sr
        JOIN support_reasons r ON sr.reason_id = r.id
        JOIN request_statuses s ON sr.status_id = s.id
        WHERE sr.request_date >= %s
          AND sr.request_date < DATE_ADD(%s, INTERVAL 1 DAY)
        ORDER BY sr.request_date DESC
    """

    conn = get_conn()
    df = pd.read_sql_query(query, conn, params=(from_date, to_date))
    conn.close()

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
def qr_page():
    support_url = f"http://{SERVER_IP}:{PORT}/support"
    return render_template("qr.html", support_url=support_url)


@app.route("/qr-image")
def qr_image():
    support_url = f"http://{SERVER_IP}:{PORT}/support"

    img = qrcode.make(support_url)
    buffer = BytesIO()
    img.save(buffer, format="PNG")
    buffer.seek(0)

    return send_file(buffer, mimetype="image/png")


if __name__ == "__main__":
    print(app.url_map)
    app.run(host="0.0.0.0", port=8000, debug=True)