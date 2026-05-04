from flask import Flask, render_template, request, redirect, url_for, flash, send_file
from datetime import date
from io import BytesIO
import mysql.connector
import pandas as pd
import qrcode
import json

app = Flask(__name__)
app.secret_key = "change-this-secret-key"

# Sửa lại SERVER cho đúng máy của bạn
# Ví dụ:
# SERVER=localhost
# SERVER=localhost\\SQLEXPRESS
# SERVER=192.168.1.50
LAN_IP = "192.168.10.149"
PORT = 8000

DB_CONFIG = {
    "host": "localhost",
    "user": "root",
    "password": "dinh1806",
    "database": "SupportDB",
    "port": 3306,
    "charset": "utf8mb4"
}
# Nếu dùng user/password SQL Server thì dùng mẫu này:
# CONN_STR = (
#     "DRIVER={ODBC Driver 17 for SQL Server};"
#     "SERVER=localhost\\SQLEXPRESS;"
#     "DATABASE=SupportDB;"
#     "UID=sa;"
#     "PWD=your_password;"
#     "TrustServerCertificate=yes;"
# )



def get_conn():
    return mysql.connector.connect(**DB_CONFIG)


def rows_to_dict(cursor, rows):
    columns = [col[0] for col in cursor.description]
    return [dict(zip(columns, row)) for row in rows]


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/support", methods=["GET", "POST"])
def support():
    if request.method == "POST":
        employee_id = request.form.get("employee_id", "").strip()
        reason = request.form.get("reason", "").strip()
        description = request.form.get("description", "").strip()

        if not employee_id:
            flash("Vui lòng nhập mã nhân viên.", "danger")
            return redirect(url_for("support"))

        if not reason:
            flash("Vui lòng chọn lý do lỗi.", "danger")
            return redirect(url_for("support"))

        conn = get_conn()
        cursor = conn.cursor()

        cursor.execute(
            """
            INSERT INTO support_requests 
                (employee_id, reason, description)
            VALUES 
                (%s, %s, %s)
            """,
            (employee_id, reason, description)
        )

        conn.commit()
        conn.close()

        flash("Đã lưu yêu cầu hỗ trợ thành công.", "success")
        return redirect(url_for("support"))

    return render_template("support.html")


@app.route("/report")
def report():
    today = date.today().isoformat()
    from_date = request.args.get("from_date") or today
    to_date = request.args.get("to_date") or today

    conn = get_conn()
    cursor = conn.cursor(dictionary=True)

    # Dữ liệu chi tiết cho bảng
    cursor.execute(
        """
        SELECT
            id,
            employee_id,
            request_date,
            reason,
            description,
            completed_date,
            status,
            CASE
                WHEN completed_date IS NOT NULL
                THEN TIMESTAMPDIFF(MINUTE, request_date, completed_date)
                ELSE NULL
            END AS support_minutes
        FROM support_requests
        WHERE request_date >= %s
          AND request_date < DATE_ADD(%s, INTERVAL 1 DAY)
        ORDER BY request_date DESC
        """,
        (from_date, to_date)
    )
    rows = cursor.fetchall()

    # Tổng quan
    cursor.execute(
        """
        SELECT
            COUNT(*) AS total_requests,
            SUM(CASE WHEN status = 'New' THEN 1 ELSE 0 END) AS total_new,
            SUM(CASE WHEN status = 'Done' THEN 1 ELSE 0 END) AS total_done,
            SUM(CASE WHEN status = 'Reject' THEN 1 ELSE 0 END) AS total_reject,
            COALESCE(
                SUM(
                    CASE
                        WHEN completed_date IS NOT NULL
                        THEN TIMESTAMPDIFF(MINUTE, request_date, completed_date)
                        ELSE 0
                    END
                ), 0
            ) AS total_minutes,
            COALESCE(
                ROUND(
                    AVG(
                        CASE
                            WHEN completed_date IS NOT NULL
                            THEN TIMESTAMPDIFF(MINUTE, request_date, completed_date)
                            ELSE NULL
                        END
                    ), 1
                ), 0
            ) AS avg_minutes
        FROM support_requests
        WHERE request_date >= %s
          AND request_date < DATE_ADD(%s, INTERVAL 1 DAY)
        """,
        (from_date, to_date)
    )
    summary = cursor.fetchone()

    # Biểu đồ số lượng yêu cầu theo ngày
    cursor.execute(
        """
        SELECT
            DATE(request_date) AS label,
            COUNT(*) AS total
        FROM support_requests
        WHERE request_date >= %s
          AND request_date < DATE_ADD(%s, INTERVAL 1 DAY)
        GROUP BY DATE(request_date)
        ORDER BY DATE(request_date)
        """,
        (from_date, to_date)
    )
    chart_by_day = cursor.fetchall()

    # Biểu đồ theo lý do lỗi
    cursor.execute(
        """
        SELECT
            reason AS label,
            COUNT(*) AS total
        FROM support_requests
        WHERE request_date >= %s
          AND request_date < DATE_ADD(%s, INTERVAL 1 DAY)
        GROUP BY reason
        ORDER BY total DESC
        """,
        (from_date, to_date)
    )
    chart_by_reason = cursor.fetchall()

    # Biểu đồ theo trạng thái
    cursor.execute(
        """
        SELECT
            status AS label,
            COUNT(*) AS total
        FROM support_requests
        WHERE request_date >= %s
          AND request_date < DATE_ADD(%s, INTERVAL 1 DAY)
        GROUP BY status
        ORDER BY total DESC
        """,
        (from_date, to_date)
    )
    chart_by_status = cursor.fetchall()

    # Biểu đồ tổng số phút hỗ trợ theo ngày
    cursor.execute(
        """
        SELECT
            DATE(request_date) AS label,
            SUM(
                CASE
                    WHEN completed_date IS NOT NULL
                    THEN TIMESTAMPDIFF(MINUTE, request_date, completed_date)
                    ELSE 0
                END
            ) AS total
        FROM support_requests
        WHERE request_date >= %s
          AND request_date < DATE_ADD(%s, INTERVAL 1 DAY)
        GROUP BY DATE(request_date)
        ORDER BY DATE(request_date)
        """,
        (from_date, to_date)
    )
    chart_minutes_by_day = cursor.fetchall()

    conn.close()

    return render_template(
        "report.html",
        rows=rows,
        summary=summary,
        from_date=from_date,
        to_date=to_date,
        chart_by_day=json.dumps(chart_by_day, default=str),
        chart_by_reason=json.dumps(chart_by_reason, default=str),
        chart_by_status=json.dumps(chart_by_status, default=str),
        chart_minutes_by_day=json.dumps(chart_minutes_by_day, default=str),
    )


@app.route("/status/<int:request_id>", methods=["POST"])
def update_status(request_id):
    status = request.form.get("status")

    if status not in ["New", "Done", "Reject"]:
        flash("Trạng thái không hợp lệ.", "danger")
        return redirect(url_for("report"))

    conn = get_conn()
    cursor = conn.cursor()

    if status == "New":
        cursor.execute(
            """
            UPDATE support_requests
            SET status = %s, completed_date = NULL
            WHERE id = %s
            """,
            (status, request_id)
        )
    else:
        cursor.execute(
            """
            UPDATE support_requests
            SET status = %s, completed_date = NOW()
            WHERE id = %s
            """,
            (status, request_id)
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
            id AS `ID`,
            employee_id AS `Mã nhân viên`,
            request_date AS `Ngày yêu cầu`,
            reason AS `Lý do lỗi`,
            description AS `Mô tả lỗi`,
            completed_date AS `Ngày hoàn thành`,
            status AS `Trạng thái`,
            CASE
                WHEN completed_date IS NOT NULL
                THEN TIMESTAMPDIFF(MINUTE, request_date, completed_date)
                ELSE NULL
            END AS `Số phút hỗ trợ`
        FROM support_requests
        WHERE request_date >= %s
        AND request_date < DATE_ADD(%s, INTERVAL 1 DAY)
        ORDER BY request_date DESC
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
    support_url = f"http://{LAN_IP}:{PORT}/support"
    return render_template("qr.html", support_url=support_url)


@app.route("/qr-image")
def qr_image():
    support_url = f"http://{LAN_IP}:{PORT}/support"

    img = qrcode.make(support_url)
    buffer = BytesIO()
    img.save(buffer, format="PNG")
    buffer.seek(0)

    return send_file(buffer, mimetype="image/png")


if __name__ == "__main__":
    print(app.url_map)
    app.run(host="0.0.0.0", port=8000, debug=True)