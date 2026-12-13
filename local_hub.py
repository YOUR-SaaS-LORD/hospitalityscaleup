"""HospitalityScaleUp LAN Local Hub.

Run this service on a computer connected to the business LAN. It provides a
tenant-isolated, durable local order inbox for browser clients and department
screens. HTTPS is supported through a locally trusted certificate.
"""
from __future__ import annotations

import hmac
import json
import os
import sqlite3
import time
from pathlib import Path
from uuid import uuid4

from flask import Flask, jsonify, request

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024

TENANT_ID = os.environ.get("HS_HUB_TENANT_ID", "").strip().upper()
TOKEN = os.environ.get("HS_HUB_TOKEN", "").strip()
DB_PATH = Path(os.environ.get("HS_HUB_DB", "data/hospitalityscaleup-hub.sqlite3"))
HOST = os.environ.get("HS_HUB_HOST", "0.0.0.0")
PORT = int(os.environ.get("HS_HUB_PORT", "8765"))
TLS_CERT = os.environ.get("HS_HUB_TLS_CERT", "").strip()
TLS_KEY = os.environ.get("HS_HUB_TLS_KEY", "").strip()


def db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS local_orders (
            order_id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            department TEXT NOT NULL DEFAULT '',
            payload TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Pending',
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_local_orders_department ON local_orders(tenant_id, department, status, created_at)")
    return conn


def authorized():
    supplied = request.headers.get("Authorization", "")
    expected = "Bearer " + TOKEN
    return bool(TOKEN and hmac.compare_digest(supplied, expected))


@app.before_request
def require_configuration_and_auth():
    if not TENANT_ID or not TOKEN:
        return jsonify(success=False, error="Local Hub is not configured."), 503
    if request.path == "/health":
        return None
    if not authorized():
        return jsonify(success=False, error="Unauthorized Local Hub client."), 401
    return None


@app.get("/health")
def health():
    return jsonify(success=True, service="HospitalityScaleUp Local Hub", tenant_id=TENANT_ID)


@app.post("/api/v1/orders")
def receive_order():
    data = request.get_json(silent=True) or {}
    tenant = str(data.get("tenant_id") or "").strip().upper()
    order_id = str(data.get("order_id") or "").strip()
    department = str(data.get("department") or "").strip().lower()
    if tenant != TENANT_ID:
        return jsonify(success=False, error="Business workspace mismatch."), 403
    if not order_id or len(order_id) > 120:
        return jsonify(success=False, error="A valid order ID is required."), 400
    if not isinstance(data.get("order"), dict):
        return jsonify(success=False, error="Order details are required."), 400

    now = time.time()
    payload = json.dumps(data["order"], ensure_ascii=False, separators=(",", ":"))
    conn = db()
    try:
        inserted = conn.execute(
            """INSERT INTO local_orders(order_id,tenant_id,department,payload,status,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?)
               ON CONFLICT(order_id) DO NOTHING""",
            (order_id, TENANT_ID, department, payload, "Pending", now, now),
        ).rowcount
        row = conn.execute("SELECT order_id,status FROM local_orders WHERE order_id=?", (order_id,)).fetchone()
        conn.commit()
        return jsonify(success=True, duplicate=(inserted == 0), order_id=order_id, status=row["status"]), 202
    finally:
        conn.close()


@app.get("/api/v1/orders")
def list_orders():
    department = str(request.args.get("department") or "").strip().lower()
    status = str(request.args.get("status") or "").strip()
    try:
        limit = min(max(int(request.args.get("limit", "100")), 1), 500)
    except (TypeError, ValueError):
        limit = 100
    conn = db()
    try:
        sql = "SELECT order_id,department,payload,status,created_at,updated_at FROM local_orders WHERE tenant_id=?"
        args = [TENANT_ID]
        if department:
            sql += " AND department=?"
            args.append(department)
        if status:
            sql += " AND status=?"
            args.append(status)
        sql += " ORDER BY created_at ASC LIMIT ?"
        args.append(limit)
        rows = conn.execute(sql, args).fetchall()
        return jsonify(success=True, orders=[{
            "order_id": r["order_id"], "department": r["department"],
            "order": json.loads(r["payload"]), "status": r["status"],
            "created_at": r["created_at"], "updated_at": r["updated_at"]
        } for r in rows])
    finally:
        conn.close()


@app.patch("/api/v1/orders/<order_id>/status")
def update_order_status(order_id):
    data = request.get_json(silent=True) or {}
    status = str(data.get("status") or "").strip()
    department = str(data.get("department") or "").strip().lower()
    allowed = {"Pending", "Preparing", "Ready", "Served", "Cancelled"}
    if status not in allowed or not department:
        return jsonify(success=False, error="A valid status and department are required."), 400
    conn = db()
    try:
        cur = conn.execute(
            "UPDATE local_orders SET status=?,updated_at=? WHERE order_id=? AND tenant_id=? AND department=?",
            (status, time.time(), order_id, TENANT_ID, department),
        )
        conn.commit()
        if not cur.rowcount:
            return jsonify(success=False, error="Order not found for this department."), 404
        return jsonify(success=True, order_id=order_id, status=status)
    finally:
        conn.close()


if __name__ == "__main__":
    if not TLS_CERT or not TLS_KEY:
        raise SystemExit("Configure HS_HUB_TLS_CERT and HS_HUB_TLS_KEY with a certificate trusted by the business devices.")
    app.run(host=HOST, port=PORT, threaded=True, ssl_context=(TLS_CERT, TLS_KEY))
