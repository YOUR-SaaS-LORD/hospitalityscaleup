"""Sellence Local Hub: tenant-isolated LAN order intake and cloud relay."""
from __future__ import annotations

import hmac
import json
import os
import socket
import ipaddress
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from flask import send_file

from flask import Flask, jsonify, request
from waitress import serve

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024

TENANT_ID = os.environ.get("SELLENCE_HUB_TENANT_ID", "").strip().upper()
CUSTOMER_TOKEN = os.environ.get("SELLENCE_HUB_CUSTOMER_TOKEN", "").strip()
try:
    DEPARTMENT_TOKENS = {
        str(name).strip().lower(): str(token).strip()
        for name, token in json.loads(os.environ.get("SELLENCE_HUB_DEPARTMENT_TOKENS", "{}")).items()
        if str(name).strip() and str(token).strip()
    }
except (TypeError, ValueError, json.JSONDecodeError):
    DEPARTMENT_TOKENS = {}
CLOUD_SYNC_TOKEN = os.environ.get("SELLENCE_HUB_CLOUD_SYNC_TOKEN", "").strip()
CLOUD_URL = os.environ.get("SELLENCE_HUB_CLOUD_URL", "https://sellence.onrender.com").strip().rstrip("/")
DB_PATH = Path(os.environ.get("SELLENCE_HUB_DB", "data/sellence-hub.sqlite3"))
HOST = os.environ.get("SELLENCE_HUB_HOST", "127.0.0.1")
PORT = int(os.environ.get("SELLENCE_HUB_PORT", "8765"))
LAN_HOSTNAME = os.environ.get("SELLENCE_HUB_LAN_HOSTNAME", "sellence-hub.local").strip().lower()
ROOT_CERT_PATH = Path(os.environ.get("SELLENCE_HUB_ROOT_CERT", r"C:\\ProgramData\\Caddy\\pki\\authorities\\local\\root.crt"))
ALLOWED_ORIGINS = {
    x.strip().rstrip("/")
    for x in os.environ.get(
        "SELLENCE_HUB_ALLOWED_ORIGINS",
        "https://sellence.onrender.com"
    ).split(",") if x.strip()
}
ALLOWED_STATUSES = {"Pending", "Preparing", "Ready", "Served", "Cancelled"}


def db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=20)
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
            updated_at REAL NOT NULL,
            department_statuses TEXT NOT NULL DEFAULT '{}',
            synced_at REAL,
            cloud_order_id TEXT,
            last_sync_error TEXT
        )
    """)
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(local_orders)")}
    if "department_statuses" not in columns:
        conn.execute("ALTER TABLE local_orders ADD COLUMN department_statuses TEXT NOT NULL DEFAULT '{}'")
    if "synced_at" not in columns:
        conn.execute("ALTER TABLE local_orders ADD COLUMN synced_at REAL")
    if "cloud_order_id" not in columns:
        conn.execute("ALTER TABLE local_orders ADD COLUMN cloud_order_id TEXT")
    if "last_sync_error" not in columns:
        conn.execute("ALTER TABLE local_orders ADD COLUMN last_sync_error TEXT")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS local_catalog (
            tenant_id TEXT PRIMARY KEY,
            payload TEXT NOT NULL,
            updated_at REAL NOT NULL
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_local_orders_tenant_created ON local_orders(tenant_id, created_at)")
    return conn


def authorized(role):
    supplied = request.headers.get("Authorization", "")
    if role == "customer":
        expected_token = CUSTOMER_TOKEN
    else:
        department = request.headers.get("X-HS-Department", "").strip().lower()
        expected_token = DEPARTMENT_TOKENS.get(department, "")
    expected = "Bearer " + expected_token
    return bool(expected_token and hmac.compare_digest(supplied, expected))


@app.before_request
def guard():
    if not TENANT_ID or not CUSTOMER_TOKEN or not DEPARTMENT_TOKENS or not CLOUD_SYNC_TOKEN:
        return jsonify(success=False, error="Local Hub is not fully configured or cloud-paired."), 503
    if request.method == "OPTIONS":
        return ("", 204)
    if request.path in {"/health", "/setup/root.crt", "/", "/menu", "/api/public/menu"}:
        return None
    if request.path == "/api/v1/pairing/test":
        role = request.headers.get("X-HS-Client-Role", "")
        if role not in {"customer", "department"}:
            return jsonify(success=False, error="Invalid client role."), 400
        if role == "department" and not request.headers.get("X-HS-Department", "").strip():
            return jsonify(success=False, error="Department identity is required."), 400
    elif request.path == "/api/v1/orders":
        role = "public" if request.method == "POST" else "department"
    elif request.path.startswith("/api/v1/orders/") and request.method == "PATCH":
        role = "department"
    else:
        return jsonify(success=False, error="Unknown Local Hub endpoint."), 404
    if role != "public" and not authorized(role):
        return jsonify(success=False, error="Unauthorized Local Hub client."), 401
    return None


@app.after_request
def cors(response):
    origin = request.headers.get("Origin", "").rstrip("/")
    if origin and origin in ALLOWED_ORIGINS:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Vary"] = "Origin"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, PATCH, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type, X-HS-Client-Role, X-HS-Department"
        response.headers["Access-Control-Max-Age"] = "600"
        response.headers["Access-Control-Allow-Private-Network"] = "true"
    response.headers["Cache-Control"] = "no-store"
    return response



@app.get("/")
@app.get("/menu")
def customer_menu():
    """Serve the first-visit menu directly from the business LAN hub."""
    page = Path(__file__).with_name("customer_menu.html")
    if not page.is_file():
        return "The Local Hub customer menu page is missing. Reinstall the latest hub package.", 503
    return send_file(page, mimetype="text/html", max_age=0)


@app.get("/api/public/menu")
def public_menu():
    conn = db()
    try:
        row = conn.execute("SELECT payload,updated_at FROM local_catalog WHERE tenant_id=?", (TENANT_ID,)).fetchone()
    finally:
        conn.close()
    if not row:
        return jsonify(success=False, error="The business menu has not synchronized to this Local Hub yet."), 503
    catalog = json.loads(row["payload"])
    if catalog.get("tenant_id") != TENANT_ID:
        return jsonify(success=False, error="The stored menu belongs to another business."), 403
    return jsonify(success=True, tenant_id=TENANT_ID, business_name=catalog.get("business_name") or "Business Menu", menu=catalog.get("menu", []), updated_at=row["updated_at"]), 200


@app.get("/api/v1/pairing/test")
def pairing_test():
    return jsonify(success=True, tenant_id=TENANT_ID)


@app.get("/setup/root.crt")
def download_lan_root_certificate():
    """Serve the public local CA certificate so phones can trust the hub HTTPS endpoint."""
    if not ROOT_CERT_PATH.is_file():
        return jsonify(success=False, error="The Local Hub HTTPS certificate is not ready yet."), 503
    response = send_file(ROOT_CERT_PATH, mimetype="application/x-x509-ca-cert", as_attachment=True, download_name="Sellence-Local-Hub-Root-CA.crt")
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/health")
def health():
    configured = bool(TENANT_ID and CUSTOMER_TOKEN and DEPARTMENT_TOKENS and CLOUD_SYNC_TOKEN)
    catalog_ready = False
    catalog_updated_at = None
    if configured:
        conn = db()
        row = conn.execute("SELECT updated_at FROM local_catalog WHERE tenant_id=?", (TENANT_ID,)).fetchone()
        conn.close()
        if row:
            catalog_ready = True
            catalog_updated_at = row["updated_at"]
    return jsonify(
        success=configured,
        service="Sellence Local Hub",
        tenant_id=TENANT_ID,
        cloud_sync_configured=bool(CLOUD_SYNC_TOKEN),
        catalog_ready=catalog_ready,
        catalog_updated_at=catalog_updated_at,
        lan_hostname=LAN_HOSTNAME,
        https_url="https://" + LAN_HOSTNAME,
    ), (200 if configured else 503)


@app.post("/api/v1/orders")
def receive_order():
    data = request.get_json(silent=True) or {}
    tenant = str(data.get("tenant_id") or TENANT_ID).strip().upper()
    order_id = str(data.get("order_id") or "").strip()
    entries = data.get("entries")
    if tenant != TENANT_ID:
        return jsonify(success=False, error="Business workspace mismatch."), 403
    if not order_id or len(order_id) > 120:
        return jsonify(success=False, error="A valid order ID is required."), 400
    existing_conn = db()
    existing = existing_conn.execute("SELECT order_id FROM local_orders WHERE order_id=? AND tenant_id=?", (order_id, TENANT_ID)).fetchone()
    existing_conn.close()
    if existing:
        return jsonify(success=True, duplicate=True, order_id=order_id, message="This order is already stored on the Local Hub."), 202
    if not isinstance(entries, list) or not entries or len(entries) > 100:
        return jsonify(success=False, error="Invalid offline order details."), 400

    clean_entries = []
    form_fields = {}
    for pair in entries:
        if not isinstance(pair, list) or len(pair) != 2:
            return jsonify(success=False, error="Invalid order form fields."), 400
        key, value = str(pair[0]), str(pair[1])
        if len(key) > 100 or len(value) > 20000:
            return jsonify(success=False, error="Order field is too large."), 413
        clean_entries.append([key, value])
        form_fields[key] = value

    try:
        cart = json.loads(form_fields.get("cart_data", ""))
    except (TypeError, ValueError):
        return jsonify(success=False, error="Order cart data is invalid."), 400
    if not isinstance(cart, list) or not cart:
        return jsonify(success=False, error="The order has no items."), 400
    customer_name = form_fields.get("customer_name", "").strip()
    contacts = form_fields.get("contacts", "").strip()
    order_type = form_fields.get("order_type", "").strip().lower()
    zone = form_fields.get("zone", "").strip()
    delivery_point = form_fields.get("delivery_point", "").strip()
    if not customer_name or not contacts:
        return jsonify(success=False, error="Customer name and contact are required."), 400
    if order_type not in {"on_premises", "delivery"}:
        return jsonify(success=False, error="Select on-premises or delivery."), 400
    if (order_type == "on_premises" and not zone) or (order_type == "delivery" and not delivery_point):
        return jsonify(success=False, error="The order location is incomplete."), 400

    conn = db()
    try:
        catalog_row = conn.execute("SELECT payload,updated_at FROM local_catalog WHERE tenant_id=?", (TENANT_ID,)).fetchone()
    finally:
        conn.close()
    if not catalog_row:
        return jsonify(success=False, error="The Local Hub has not downloaded this business menu yet. Connect it to the internet and retry."), 503
    if time.time() - float(catalog_row["updated_at"]) > 7 * 24 * 60 * 60:
        return jsonify(success=False, error="The Local Hub menu snapshot is too old. Reconnect the hub to refresh it."), 503
    catalog_data = json.loads(catalog_row["payload"])
    menu = {
        str(item.get("name", "")).strip().lower(): item
        for item in catalog_data.get("menu", [])
        if isinstance(item, dict) and item.get("name")
    }

    trusted_items = []
    for cart_item in cart:
        if not isinstance(cart_item, dict):
            continue
        name = str(cart_item.get("name") or "").strip()
        if not name:
            continue
        menu_item = menu.get(name.lower())
        if not menu_item:
            return jsonify(success=False, error=f"{name} is not in the last synchronized business menu.", item_name=name), 409
        try:
            qty = int(cart_item.get("qty", 1))
            price = float(menu_item.get("price", 0) or 0)
        except (TypeError, ValueError):
            return jsonify(success=False, error=f"Invalid quantity for {name}."), 400
        if qty < 1 or price < 0:
            return jsonify(success=False, error=f"Invalid quantity or price for {name}."), 400
        actual_department = str(menu_item.get("department") or "general").strip().lower() or "general"
        requested_department = str(cart_item.get("department") or actual_department).strip().lower()
        if requested_department != actual_department:
            return jsonify(success=False, error=f"Invalid department for {name}."), 400
        trusted_items.append({
            "name": str(menu_item.get("name") or name),
            "department": actual_department,
            "qty": qty,
            "price": price,
        })
    if not trusted_items:
        return jsonify(success=False, error="The order has no valid menu items."), 400

    departments = sorted({item["department"] for item in trusted_items})
    preview = {
        "customer_name": customer_name,
        "contacts": contacts,
        "order_type": order_type,
        "zone": zone if order_type == "on_premises" else "",
        "delivery_point": delivery_point if order_type == "delivery" else "",
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()),
        "items": trusted_items,
        "catalog_updated_at": catalog_row["updated_at"],
        "cloud_confirmation": "pending",
    }
    payload = {
        "entries": clean_entries,
        "preview": preview,
        "identity_token": str(data.get("identity_token") or "")[:5000],
    }
    statuses = {department: "Pending" for department in departments}
    now = time.time()
    conn = db()
    try:
        inserted = conn.execute(
            """INSERT INTO local_orders(order_id,tenant_id,department,payload,status,created_at,updated_at,department_statuses)
               VALUES(?,?,?,?,?,?,?,?)
               ON CONFLICT(order_id) DO NOTHING""",
            (order_id, TENANT_ID, ",".join(departments), json.dumps(payload, ensure_ascii=False), "Pending", now, now, json.dumps(statuses)),
        ).rowcount
        conn.commit()
        return jsonify(success=True, duplicate=(inserted == 0), order_id=order_id, message="Order is stored on the business Local Hub. Cloud confirmation is pending."), 202
    finally:
        conn.close()


@app.get("/api/v1/orders")
def list_orders():
    department = str(request.args.get("department") or "").strip().lower()
    if not department:
        return jsonify(success=False, error="Department is required."), 400
    if department != request.headers.get("X-HS-Department", "").strip().lower():
        return jsonify(success=False, error="Department access mismatch."), 403
    conn = db()
    try:
        rows = conn.execute(
            "SELECT * FROM local_orders WHERE tenant_id=? ORDER BY created_at DESC LIMIT 500",
            (TENANT_ID,),
        ).fetchall()
        result = []
        for row in rows:
            payload = json.loads(row["payload"])
            preview = payload.get("preview", {})
            items = [x for x in preview.get("items", []) if isinstance(x, dict) and str(x.get("department") or "general").strip().lower() == department]
            if not items:
                continue
            statuses = json.loads(row["department_statuses"] or "{}")
            result.append({
                "order_id": row["order_id"],
                "cloud_order_id": row["cloud_order_id"],
                "department": department,
                "order": {**preview, "items": items},
                "status": statuses.get(department, "Pending"),
                "synced": row["synced_at"] is not None,
                "sync_error": row["last_sync_error"],
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            })
        return jsonify(success=True, orders=result)
    finally:
        conn.close()


@app.patch("/api/v1/orders/<order_id>/status")
def update_order_status(order_id):
    data = request.get_json(silent=True) or {}
    department = str(data.get("department") or "").strip().lower()
    status = str(data.get("status") or "").strip()
    if status not in ALLOWED_STATUSES or not department:
        return jsonify(success=False, error="A valid status and department are required."), 400
    if department != request.headers.get("X-HS-Department", "").strip().lower():
        return jsonify(success=False, error="Department access mismatch."), 403
    conn = db()
    try:
        row = conn.execute(
            "SELECT department_statuses,department FROM local_orders WHERE order_id=? AND tenant_id=?",
            (order_id, TENANT_ID),
        ).fetchone()
        if not row or department not in [x for x in row["department"].split(",") if x]:
            return jsonify(success=False, error="Order not found for this department."), 404
        statuses = json.loads(row["department_statuses"] or "{}")
        statuses[department] = status
        conn.execute(
            "UPDATE local_orders SET department_statuses=?,updated_at=?,synced_at=NULL,last_sync_error=NULL WHERE order_id=? AND tenant_id=?",
            (json.dumps(statuses), time.time(), order_id, TENANT_ID),
        )
        conn.commit()
        return jsonify(success=True, order_id=order_id, status=status)
    finally:
        conn.close()


def refresh_catalog():
    if not CLOUD_SYNC_TOKEN:
        return False
    req = urllib.request.Request(
        f"{CLOUD_URL}/api/local-hub/catalog/{TENANT_ID}",
        headers={"Accept": "application/json", "X-HS-Local-Hub-Token": CLOUD_SYNC_TOKEN},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as response:
            catalog = json.loads(response.read().decode("utf-8"))
        if not catalog.get("success") or catalog.get("tenant_id") != TENANT_ID or not isinstance(catalog.get("menu"), list):
            return False
        conn = db()
        conn.execute(
            "INSERT INTO local_catalog(tenant_id,payload,updated_at) VALUES(?,?,?) ON CONFLICT(tenant_id) DO UPDATE SET payload=excluded.payload,updated_at=excluded.updated_at",
            (TENANT_ID, json.dumps(catalog, ensure_ascii=False), time.time()),
        )
        conn.commit()
        conn.close()
        app.logger.info("Refreshed Local Hub menu snapshot for %s", TENANT_ID)
        return True
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return False


def advertise_lan_service():
    """Publish a stable LAN HTTPS name and recover from interface/network changes."""
    zeroconf = None
    registered = None
    try:
        from zeroconf import IPVersion, ServiceInfo, Zeroconf
        zeroconf = Zeroconf(ip_version=IPVersion.V4Only)
        service_name = "Sellence Local Hub._https._tcp.local."
        server_name = LAN_HOSTNAME.rstrip(".") + "."
        while True:
            try:
                candidates = set()
                # Resolve the machine name repeatedly: DHCP renewals and Wi-Fi
                # changes can alter the active LAN address while the hub runs.
                for item in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET, socket.SOCK_STREAM):
                    address = item[4][0]
                    try:
                        parsed = ipaddress.ip_address(address)
                        if not parsed.is_loopback and not parsed.is_link_local:
                            candidates.add(parsed.packed)
                    except ValueError:
                        continue
                addresses = sorted(candidates)
                if not addresses:
                    if registered is not None:
                        try:
                            zeroconf.unregister_service(registered)
                        except Exception:
                            pass
                        registered = None
                    app.logger.warning("No active LAN IPv4 address for Local Hub mDNS; retrying.")
                else:
                    info = ServiceInfo(
                        "_https._tcp.local.", service_name, addresses=addresses,
                        port=443,
                        properties={b"path": b"/", b"tenant": TENANT_ID.encode("utf-8")},
                        server=server_name,
                    )
                    if registered is None:
                        zeroconf.register_service(info)
                        registered = info
                        app.logger.info("Advertising Local Hub at https://%s", LAN_HOSTNAME)
                    elif registered.addresses != info.addresses:
                        zeroconf.update_service(info)
                        registered = info
                        app.logger.info("Updated Local Hub LAN addresses: %s", [ipaddress.ip_address(x).compressed for x in addresses])
            except Exception:
                app.logger.exception("Local Hub mDNS update failed; retrying.")
            time.sleep(15)
    except Exception:
        app.logger.exception("Could not initialize Local Hub mDNS discovery.")
    finally:
        if zeroconf is not None:
            try:
                if registered is not None:
                    zeroconf.unregister_service(registered)
                zeroconf.close()
            except Exception:
                pass


def sync_pending_orders():
    last_catalog_refresh = 0
    while True:
        try:
            if time.time() - last_catalog_refresh >= 60:
                refresh_catalog()
                last_catalog_refresh = time.time()
            conn = db()
            rows = conn.execute(
                "SELECT order_id,payload,department_statuses FROM local_orders WHERE tenant_id=? AND synced_at IS NULL ORDER BY created_at LIMIT 20",
                (TENANT_ID,),
            ).fetchall()
            conn.close()
            for row in rows:
                body = json.dumps({
                    "order_id": row["order_id"],
                    "entries": json.loads(row["payload"]).get("entries", []),
                    "department_statuses": json.loads(row["department_statuses"] or "{}"),
                    "expected_items": json.loads(row["payload"]).get("preview", {}).get("items", []),
                    "identity_token": json.loads(row["payload"]).get("identity_token", ""),
                }).encode("utf-8")
                req = urllib.request.Request(
                    f"{CLOUD_URL}/api/local-hub/sync/{TENANT_ID}",
                    data=body,
                    headers={
                        "Content-Type": "application/json",
                        "Accept": "application/json",
                        "X-HS-Local-Hub-Token": CLOUD_SYNC_TOKEN,
                    },
                    method="POST",
                )
                try:
                    with urllib.request.urlopen(req, timeout=15) as response:
                        result = json.loads(response.read().decode("utf-8"))
                    if result.get("success"):
                        conn = db()
                        conn.execute(
                            "UPDATE local_orders SET synced_at=?,updated_at=?,cloud_order_id=?,last_sync_error=NULL WHERE order_id=? AND tenant_id=?",
                            (time.time(), time.time(), result.get("cloud_order_id"), row["order_id"], TENANT_ID),
                        )
                        conn.commit()
                        conn.close()
                except urllib.error.HTTPError as exc:
                    try:
                        detail = json.loads(exc.read().decode("utf-8")).get("error", f"Cloud returned HTTP {exc.code}.")
                    except Exception:
                        detail = f"Cloud returned HTTP {exc.code}."
                    conn = db()
                    conn.execute(
                        "UPDATE local_orders SET last_sync_error=?,updated_at=? WHERE order_id=? AND tenant_id=?",
                        (str(detail)[:500], time.time(), row["order_id"], TENANT_ID),
                    )
                    conn.commit()
                    conn.close()
                    if exc.code in (400, 409, 422):
                        continue
                    break
                except (urllib.error.URLError, TimeoutError, ValueError, OSError):
                    # Keep the order locally and retry on the next cycle.
                    break
        except Exception:
            app.logger.exception("Local Hub synchronization cycle failed")
        time.sleep(12)

if __name__ == "__main__":
    if not TENANT_ID or not CUSTOMER_TOKEN or not DEPARTMENT_TOKENS or not CLOUD_SYNC_TOKEN:
        raise SystemExit("Set SELLENCE_HUB_TENANT_ID, SELLENCE_HUB_CUSTOMER_TOKEN, SELLENCE_HUB_DEPARTMENT_TOKENS and SELLENCE_HUB_CLOUD_SYNC_TOKEN.")
    threading.Thread(target=sync_pending_orders, daemon=True, name="hs-cloud-sync").start()
    threading.Thread(target=advertise_lan_service, daemon=True, name="hs-lan-discovery").start()
    serve(app, host=HOST, port=PORT, threads=16)
