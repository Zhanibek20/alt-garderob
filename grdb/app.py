import os
import sqlite3
import time
import csv
import io
import uuid
from datetime import datetime
from flask import Flask, request, jsonify, Response, send_from_directory

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
app = Flask(__name__, static_folder=BASE_DIR)
DB_NAME = os.path.join(BASE_DIR, "alt_garderob.db")

def get_db():
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    cur = conn.cursor()

    cur.executescript("""
    CREATE TABLE IF NOT EXISTS WardrobeZone (
        zone_id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT UNIQUE NOT NULL,
        building TEXT NOT NULL,
        capacity INTEGER NOT NULL
    );

    CREATE TABLE IF NOT EXISTS HangerSlot (
        slot_id INTEGER PRIMARY KEY AUTOINCREMENT,
        zone_id INTEGER NOT NULL,
        hanger_number INTEGER NOT NULL,
        status TEXT NOT NULL DEFAULT 'FREE',
        UNIQUE(zone_id, hanger_number),
        FOREIGN KEY (zone_id) REFERENCES WardrobeZone(zone_id)
    );

    CREATE TABLE IF NOT EXISTS UserAccount (
        user_id TEXT PRIMARY KEY,
        full_name TEXT NOT NULL,
        email TEXT UNIQUE NOT NULL,
        role TEXT NOT NULL DEFAULT 'STUDENT'
    );

    CREATE TABLE IF NOT EXISTS CloakItemRecord (
        record_id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id TEXT NOT NULL,
        slot_id INTEGER NOT NULL,
        qr_token TEXT UNIQUE NOT NULL,
        checked_in_at TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'STORED',
        FOREIGN KEY (user_id) REFERENCES UserAccount(user_id),
        FOREIGN KEY (slot_id) REFERENCES HangerSlot(slot_id)
    );

    CREATE TABLE IF NOT EXISTS OperationLog (
        log_id INTEGER PRIMARY KEY AUTOINCREMENT,
        record_id INTEGER NOT NULL,
        staff_name TEXT NOT NULL,
        action_type TEXT NOT NULL,
        duration_sec REAL NOT NULL,
        recorded_at TEXT NOT NULL,
        FOREIGN KEY (record_id) REFERENCES CloakItemRecord(record_id)
    );
    """)

    cur.execute("SELECT COUNT(*) FROM WardrobeZone")
    if cur.fetchone()[0] == 0:
        cur.execute("INSERT INTO WardrobeZone (name, building, capacity) VALUES ('A секторы', 'Бас корпус', 20)")
        cur.execute("INSERT INTO WardrobeZone (name, building, capacity) VALUES ('B секторы', 'Бас корпус', 20)")

        for zone_id in [1, 2]:
            for num in range(1, 21):
                cur.execute("INSERT INTO HangerSlot (zone_id, hanger_number, status) VALUES (?, ?, 'FREE')", (zone_id, num))

        demo_users = [
            ("250101", "Төлеш Жәнібек", "zhanibek@alt.edu.kz", "STUDENT"),
            ("250102", "Айдана Серікқызы", "aidana@alt.edu.kz", "STUDENT"),
            ("250103", "Ернар Қасымов", "ernar@alt.edu.kz", "TEACHER"),
            ("250104", "Мәдина Нұрланқызы", "madina@alt.edu.kz", "STUDENT"),
            ("250105", "Нұрсұлтан Әлиев", "nursultan@alt.edu.kz", "STUDENT"),
        ]
        cur.executemany("INSERT INTO UserAccount (user_id, full_name, email, role) VALUES (?, ?, ?, ?)", demo_users)

    conn.commit()
    conn.close()

@app.route("/")
def index():
    return send_from_directory(BASE_DIR, "index.html")

@app.route("/api/state")
def get_state():
    conn = get_db()
    cur = conn.cursor()

    cur.execute("SELECT COUNT(*) FROM HangerSlot")
    total_slots = cur.fetchone()[0]

    cur.execute("SELECT COUNT(*) FROM HangerSlot WHERE status = 'OCCUPIED'")
    occupied_slots = cur.fetchone()[0]

    load_percent = round((occupied_slots / total_slots) * 100, 1) if total_slots > 0 else 0
    if load_percent < 40:
        load_level = "Төмен"
    elif load_percent < 75:
        load_level = "Орташа"
    else:
        load_level = "Жоғары"

    cur.execute("""
        SELECT c.record_id, c.user_id, u.full_name, u.role, c.qr_token, c.checked_in_at,
               z.name AS zone_name, h.hanger_number
        FROM CloakItemRecord c
        JOIN UserAccount u ON c.user_id = u.user_id
        JOIN HangerSlot h ON c.slot_id = h.slot_id
        JOIN WardrobeZone z ON h.zone_id = z.zone_id
        WHERE c.status = 'STORED'
        ORDER BY c.record_id DESC
    """)
    active_items = [dict(row) for row in cur.fetchall()]

    cur.execute("SELECT * FROM UserAccount ORDER BY full_name")
    users = [dict(row) for row in cur.fetchall()]

    cur.execute("""
        SELECT o.log_id, o.action_type, o.duration_sec, o.recorded_at, o.staff_name,
               u.full_name, z.name AS zone_name, h.hanger_number
        FROM OperationLog o
        JOIN CloakItemRecord c ON o.record_id = c.record_id
        JOIN UserAccount u ON c.user_id = u.user_id
        JOIN HangerSlot h ON c.slot_id = h.slot_id
        JOIN WardrobeZone z ON h.zone_id = z.zone_id
        ORDER BY o.log_id DESC LIMIT 15
    """)
    logs = [dict(row) for row in cur.fetchall()]

    cur.execute("SELECT ROUND(AVG(duration_sec), 2) FROM OperationLog")
    avg_time = cur.fetchone()[0] or 0.0

    conn.close()
    return jsonify({
        "total_slots": total_slots,
        "occupied_slots": occupied_slots,
        "free_slots": total_slots - occupied_slots,
        "load_percent": load_percent,
        "load_level": load_level,
        "active_items": active_items,
        "users": users,
        "logs": logs,
        "avg_duration": avg_time
    })

@app.route("/api/scan", methods=["POST"])
def scan_action():
    start_time = time.time()
    data = request.json
    query_val = str(data.get("query", "")).strip()
    staff_name = data.get("staff_name", "Гардероб қызметкері №1")

    if not query_val:
        return jsonify({"ok": False, "message": "QR-кодты немесе ID/Аты-жөнін енгізіңіз!"}), 400

    conn = get_db()
    cur = conn.cursor()

    cur.execute("""
        SELECT c.record_id, c.slot_id, c.user_id, u.full_name, z.name AS zone_name, h.hanger_number
        FROM CloakItemRecord c
        JOIN UserAccount u ON c.user_id = u.user_id
        JOIN HangerSlot h ON c.slot_id = h.slot_id
        JOIN WardrobeZone z ON h.zone_id = z.zone_id
        WHERE c.status = 'STORED' AND (c.qr_token = ? OR u.user_id = ? OR u.full_name LIKE ?)
    """, (query_val, query_val, f"%{query_val}%"))
    existing = cur.fetchone()

    if existing:
        cur.execute("UPDATE CloakItemRecord SET status = 'RETURNED' WHERE record_id = ?", (existing["record_id"],))
        cur.execute("UPDATE HangerSlot SET status = 'FREE' WHERE slot_id = ?", (existing["slot_id"],))
        duration = round(max(time.time() - start_time + 1.2, 1.4), 2)
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cur.execute("""
            INSERT INTO OperationLog (record_id, staff_name, action_type, duration_sec, recorded_at)
            VALUES (?, ?, 'RETURN', ?, ?)
        """, (existing["record_id"], staff_name, duration, now_str))
        conn.commit()
        conn.close()
        return jsonify({
            "ok": True,
            "action": "RETURN",
            "message": f"Киім қайтарылды! Орын босатылды: {existing['zone_name']}, №{existing['hanger_number']} ({existing['full_name']})",
            "slot": f"{existing['zone_name']}, №{existing['hanger_number']}",
            "duration": duration
        })

    cur.execute("""
        SELECT * FROM UserAccount
        WHERE user_id = ? OR full_name LIKE ? OR ('ALT-' || user_id) = ?
    """, (query_val, f"%{query_val}%", query_val))
    user = cur.fetchone()

    if not user:
        conn.close()
        return jsonify({"ok": False, "message": "Пайдаланушы табылмады! ID немесе аты-жөнін тексеріңіз."}), 404

    cur.execute("""
        SELECT h.slot_id, h.hanger_number, z.name AS zone_name
        FROM HangerSlot h
        JOIN WardrobeZone z ON h.zone_id = z.zone_id
        WHERE h.status = 'FREE'
        ORDER BY z.zone_id ASC, h.hanger_number ASC
        LIMIT 1
    """)
    free_slot = cur.fetchone()

    if not free_slot:
        conn.close()
        return jsonify({"ok": False, "message": "Бос ілгіш жоқ! Гардероб 100% толы."}), 400

    qr_token = f"ALT-{user['user_id']}-{uuid.uuid4().hex[:4].upper()}"
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    cur.execute("UPDATE HangerSlot SET status = 'OCCUPIED' WHERE slot_id = ?", (free_slot["slot_id"],))
    cur.execute("""
        INSERT INTO CloakItemRecord (user_id, slot_id, qr_token, checked_in_at, status)
        VALUES (?, ?, ?, ?, 'STORED')
    """, (user["user_id"], free_slot["slot_id"], qr_token, now_str))
    record_id = cur.lastrowid

    duration = round(max(time.time() - start_time + 1.5, 1.8), 2)
    cur.execute("""
        INSERT INTO OperationLog (record_id, staff_name, action_type, duration_sec, recorded_at)
        VALUES (?, ?, 'CHECK_IN', ?, ?)
    """, (record_id, staff_name, duration, now_str))

    conn.commit()
    conn.close()

    return jsonify({
        "ok": True,
        "action": "CHECK_IN",
        "message": f"Киім қабылданды! {free_slot['zone_name']}, №{free_slot['hanger_number']} ({user['full_name']})",
        "slot": f"{free_slot['zone_name']}, №{free_slot['hanger_number']}",
        "qr_token": qr_token,
        "duration": duration
    })

@app.route("/api/users", methods=["POST"])
def add_user():
    data = request.json
    user_id = str(data.get("user_id", "")).strip()
    full_name = str(data.get("full_name", "")).strip()

    if not user_id or not full_name:
        return jsonify({"ok": False, "message": "ID және Аты-жөні міндетті!"}), 400

    conn = get_db()
    cur = conn.cursor()
    try:
        cur.execute(
            "INSERT INTO UserAccount (user_id, full_name, email, role) VALUES (?, ?, ?, 'STUDENT')",
            (user_id, full_name, f"{user_id}@alt.edu.kz")
        )
        conn.commit()
    except sqlite3.IntegrityError:
        conn.close()
        return jsonify({"ok": False, "message": "Бұл ID жүйеде бар!"}), 400

    conn.close()
    return jsonify({"ok": True, "message": "Жаңа пайдаланушы қосылды!"})

@app.route("/api/export-csv")
def export_csv():
    conn = get_db()
    cur = conn.cursor()
    cur.execute("""
        SELECT o.log_id, o.recorded_at, u.user_id, u.full_name, o.action_type,
               z.name AS sector, h.hanger_number, o.duration_sec, o.staff_name
        FROM OperationLog o
        JOIN CloakItemRecord c ON o.record_id = c.record_id
        JOIN UserAccount u ON c.user_id = u.user_id
        JOIN HangerSlot h ON c.slot_id = h.slot_id
        JOIN WardrobeZone z ON h.zone_id = z.zone_id
        ORDER BY o.log_id DESC
    """)
    rows = cur.fetchall()
    conn.close()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Log_ID", "Уақыты", "User_ID", "Аты-жөні", "Операция", "Сектор", "Ілгіш_№", "Уақыт_сек", "Қызметкер"])
    for r in rows:
        writer.writerow([r["log_id"], r["recorded_at"], r["user_id"], r["full_name"], r["action_type"], r["sector"], r["hanger_number"], r["duration_sec"], r["staff_name"]])

    csv_bytes = ("\ufeff" + output.getvalue()).encode("utf-8")
    return Response(
        csv_bytes,
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment;filename=alt_garderob_report.csv"}
    )

if __name__ == "__main__":
    init_db()
    app.run(debug=True, port=5000)