from flask import (
    Flask, 
    render_template, 
    request, 
    redirect, 
    url_for, 
    session, 
    flash, 
    jsonify, 
    send_from_directory,
    send_file,
    Response,
    g,
    has_request_context,
)
import os
import json
import urllib.parse
import re
import random
import numpy as np
import time
import hashlib
import hmac
import secrets
import threading
import io
import zipfile
import base64
import urllib.request
import urllib.error
from werkzeug.utils import secure_filename
from werkzeug.security import generate_password_hash, check_password_hash
from itsdangerous import URLSafeTimedSerializer
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from flask_socketio import SocketIO
from psycopg.conninfo import make_conninfo
from psycopg_pool import ConnectionPool
from datetime import datetime, date, timedelta
from difflib import get_close_matches
from collections import defaultdict
from uuid import uuid4




# --- Tenant admin helpers ---
def get_stock_status(item):

    remaining = item.get("remaining_qty", 0)
    initial = item.get("initial_quantity", 0)

    if remaining <= 0:
        return "OUT OF STOCK"

    if remaining <= initial * 0.2:
        return "LOW STOCK"

    return "IN STOCK"




def _same_stock_batch_number(left, right):
    """Compare persisted batch identifiers consistently across JSON type changes."""
    if left is None or right is None:
        return left is right
    return str(left).strip().casefold() == str(right).strip().casefold()


def deduct_stock(stock, item_name, qty_sold, unit_price):

    batches = [
        b for b in stock
        if (
            b.get("name", "").strip().lower()
            == item_name.strip().lower()
            and not b.get("deleted", False)
        )
    ]

    batches.sort(
        key=lambda x: x.get("batch", 1)
    )

    remaining = qty_sold
    batch_usage = []

    for batch in batches:

        if remaining <= 0:
            break

        available = batch.get(
            "remaining_qty",
            0
        )

        try:
            available = float(
                available
            )
        except (
            ValueError,
            TypeError
        ):
            available = 0

        take = min(
            available,
            remaining
        )

        if take <= 0:
            continue

        batch["remaining_qty"] = (
            available - take
        )

        revenue = 0

        batch_usage.append({

            "batch":
                batch.get(
                    "batch",
                    1
                ),

            "qty":
                take,

            "revenue":
                revenue

        })

        remaining -= take

    return (
        stock,
        batch_usage,
        remaining
    )



def get_user_color(user_id):
    if not user_id:
        return "#000000"

    hash_object = hashlib.md5(user_id.encode())
    hex_digest = hash_object.hexdigest()

    return f"#{hex_digest[:6]}"


def get_users_file(tenant_id):
    return "business_assistants.json"



def load_users(tenant_id):
    data = load_json(get_users_file(tenant_id), tenant_id, {})

    # Convert old list format automatically
    if isinstance(data, list):
        return {
            user: {
                "access": "department",
                "departments": ["all"]
            }
            for user in data
        }

    return data




def save_users(tenant_id, users):
    save_json(users, get_users_file(tenant_id), tenant_id)




def get_admin_file(tenant_id):
    return "admin_credentials.json"




def normalize_dept(value):
    if not value:
        return "general"
    return str(value).strip().lower()




def load_admin_credentials(tenant_id):
    # Never provision a public tenant with a built-in default password.
    return load_json(get_admin_file(tenant_id), tenant_id, {})



def save_admin_credentials(tenant_id, username, password):
    creds = load_admin_credentials(tenant_id)
    creds[username] = generate_password_hash(password)
    save_json(creds, get_admin_file(tenant_id), tenant_id)



app = Flask(__name__)
socketio = SocketIO(app, async_mode="threading")
app.secret_key = os.environ.get("SECRET_KEY") or os.urandom(32).hex()
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "1").lower() in {"1", "true", "yes"},
)

_DB_POOLS = {}
_DB_LOCK = threading.RLock()
_DB_READY = set()
DB_CONNECT_TIMEOUT_SECONDS = 10


class WebsiteWorkspaceError(RuntimeError):
    """The Website could not authorize or configure this business workspace."""


def valid_workspace_setup_claim(tenant_id, expires, signature):
    api_key = (os.environ.get("SELLENCE_WORKSPACE_API_KEY") or os.environ.get("TRADESCALEUP_WORKSPACE_API_KEY", "")).strip()
    if not api_key or not tenant_id or not expires or not signature:
        return False
    try:
        expiry = int(expires)
    except (TypeError, ValueError):
        return False
    now = int(time.time())
    if expiry < now or expiry > now + 7 * 24 * 60 * 60:
        return False
    payload = f"{str(tenant_id).strip().upper()}:{expiry}".encode()
    expected = hmac.new(api_key.encode(), payload, digestmod="sha256").hexdigest()
    return hmac.compare_digest(expected, str(signature))


def website_workspace_config(tenant_id):
    tenant = _validate_tenant_id(tenant_id)
    cache = getattr(g, "sellence_workspace_configs", {}) if has_request_context() else {}
    if tenant in cache:
        return cache[tenant]
    api_base = (os.environ.get("SELLENCE_WEBSITE_API_URL") or os.environ.get("TRADESCALEUP_WEBSITE_API_URL") or "https://yoursaaslord.onrender.com").strip().rstrip("/")
    api_key = (os.environ.get("SELLENCE_WORKSPACE_API_KEY") or os.environ.get("TRADESCALEUP_WORKSPACE_API_KEY", "")).strip()
    if not api_base or not api_key:
        raise WebsiteWorkspaceError("This app is not connected to YourSaaSLord Website. Configure the Website API URL and workspace API key in the Sellence service settings.")
    parsed = urllib.parse.urlsplit(api_base)
    if parsed.scheme != "https" and not (parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost", "website", "host.docker.internal"}):
        raise WebsiteWorkspaceError("The Website API must use HTTPS outside local development.")
    product_slug = (os.environ.get("SELLENCE_PRODUCT_SLUG") or os.environ.get("TRADESCALEUP_PRODUCT_SLUG") or "sellence").strip().lower()
    endpoint = (api_base + "/api/platform/products/" + urllib.parse.quote(product_slug, safe="")
                + "/workspaces/" + urllib.parse.quote(tenant, safe="") + "/connection")
    req = urllib.request.Request(endpoint, headers={"Authorization": "Bearer " + api_key, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=DB_CONNECT_TIMEOUT_SECONDS) as response:
            config = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise WebsiteWorkspaceError("That Business ID has no workspace for Sellence in YourSaaSLord Website.") from exc
        if exc.code == 401:
            raise WebsiteWorkspaceError("Sellence could not authenticate with YourSaaSLord. The Website API key in Sellence must match the Website workspace API key.") from exc
        if exc.code == 403:
            raise WebsiteWorkspaceError("YourSaaSLord denied access to this workspace. Confirm it is active and its database is verified for Sellence.") from exc
        raise WebsiteWorkspaceError("YourSaaSLord could not provide this workspace connection.") from exc
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        raise WebsiteWorkspaceError("The YourSaaSLord workspace connection service is unavailable. Check the Website API URL and try again.") from exc
    if any(not config.get(key) for key in ("db_host", "db_name", "db_user", "db_password")):
        raise WebsiteWorkspaceError("YourSaaSLord returned an incomplete database connection for this workspace.")
    if has_request_context():
        cache[tenant] = config
        g.sellence_workspace_configs = cache
    return config


def _normalize_feature_code(value):
    """Normalize a feature identifier the same way the website plan editor does."""
    return re.sub(r"^_+|_+$", "", re.sub(r"[^a-z0-9]+", "_", str(value or "").strip().lower()))[:60]


def workspace_feature_enabled(tenant_id, feature_code):
    """All Sellence modules are enabled; retain tenant connection checks."""
    website_workspace_config(tenant_id)  # Verify this tenant and its database connection.
    return True


def workspace_desktop_install_enabled(tenant_id):
    """PWA installation is a standard app capability, never a plan entitlement.

    Keep this helper for compatibility with existing route/template wiring,
    but do not couple installation, tenant manifests, or service-worker setup
    to a subscription flag. Optional offline and other premium modules remain
    independently gated by their own feature entitlements.
    """
    return True


def workspace_feature_flags(tenant_id):
    """One request-scoped feature snapshot for dashboard rendering and scripts."""
    return {
        "advanced_reports": workspace_feature_enabled(tenant_id, "advanced_reports"),
        "offline_mode": workspace_feature_enabled(tenant_id, "offline_mode"),
        "backup_and_restore": workspace_feature_enabled(tenant_id, "backup_and_restore"),
        "desktop_install": workspace_desktop_install_enabled(tenant_id),
    }


PLAN_GATED_ENDPOINTS = {
    "local_hub_pairing": "offline_mode",
    "local_hub_catalog": "offline_mode",
    "local_hub_cloud_sync": "offline_mode",
    "hospitality_offline_scope": "offline_mode",
    "backup_download": "backup_and_restore",
    "backup_restore": "backup_and_restore",
}


@app.before_request
def enforce_workspace_plan_features():
    required_feature = PLAN_GATED_ENDPOINTS.get(request.endpoint)
    if not required_feature:
        return None
    tenant_id = (
        (request.view_args or {}).get("tenant_id")
        or session.get("tenant_id")
        or request.args.get("tenant_id")
    )
    if not tenant_id:
        return "Business workspace unavailable.", 403
    try:
        if request.endpoint == "hospitality_service_worker":
            allowed = (
                workspace_feature_enabled(tenant_id, "offline_mode")
                or workspace_desktop_install_enabled(tenant_id)
            )
        else:
            allowed = workspace_feature_enabled(tenant_id, required_feature)
    except (WebsiteWorkspaceError, ValueError, TypeError):
        allowed = False
    if not allowed:
        message = "This feature is not included in your current Sellence plan. Contact YOUR SaaS LORD to change your plan."
        if request.path.startswith("/api/") or request.path == "/offline/scope":
            return jsonify(success=False, error=message), 403
        return message, 403
    return None


def _database_pool(tenant_id):
    tenant = _validate_tenant_id(tenant_id)
    config = website_workspace_config(tenant)
    conninfo = make_conninfo(
        host=config["db_host"], port=int(config.get("db_port") or 5432),
        dbname=config["db_name"], user=config["db_user"], password=config["db_password"],
        sslmode="require" if config.get("db_connection_type") == "tls_vps" else "prefer",
        connect_timeout=DB_CONNECT_TIMEOUT_SECONDS,
    )
    signature = hashlib.sha256(conninfo.encode()).hexdigest()
    with _DB_LOCK:
        current = _DB_POOLS.get(tenant)
        if current and current[0] == signature:
            return current[1]
        if current:
            try:
                current[1].close(timeout=1)
            except Exception:
                pass
        pool = ConnectionPool(
                conninfo,
                min_size=0,
                max_size=8,
                max_idle=30,
                max_lifetime=300,
                open=False,
            )
        pool.open(wait=True, timeout=15)
        _DB_POOLS[tenant] = (signature, pool)
        return pool


def init_database(tenant_id):
    """Create the application-owned PostgreSQL tables once per worker."""
    tenant = _validate_tenant_id(tenant_id)
    config = website_workspace_config(tenant)
    conninfo = make_conninfo(host=config["db_host"], port=int(config.get("db_port") or 5432),
                             dbname=config["db_name"], user=config["db_user"], password=config["db_password"],
                             sslmode="require" if config.get("db_connection_type") == "tls_vps" else "prefer",
                             connect_timeout=DB_CONNECT_TIMEOUT_SECONDS)
    ready_key = (tenant, hashlib.sha256(conninfo.encode()).hexdigest())
    if ready_key in _DB_READY:
        return
    with _DB_LOCK:
        if ready_key in _DB_READY:
            return
        pool = _database_pool(tenant)
        with pool.connection() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS tradescaleup_json_store (
                    tenant_id TEXT NOT NULL,
                    store_key TEXT NOT NULL,
                    data JSONB NOT NULL,
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    PRIMARY KEY (tenant_id, store_key)
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS tradescaleup_assets (
                    tenant_id TEXT NOT NULL,
                    asset_key TEXT NOT NULL,
                    content_type TEXT NOT NULL,
                    data BYTEA NOT NULL,
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    PRIMARY KEY (tenant_id, asset_key)
                )
            """)
        _DB_READY.add(ready_key)


def verify_stored_password(stored, supplied):
    if not isinstance(stored, str) or not supplied:
        return False
    if stored.startswith(("scrypt:", "pbkdf2:")):
        try:
            return check_password_hash(stored, supplied)
        except (ValueError, TypeError):
            return False
    return False


def _normalize_asset_key(asset_key):
    key = str(asset_key or "").replace("\\", "/").strip("/")
    parts = key.split("/")
    if not key or any(part in {"", ".", ".."} for part in parts):
        raise ValueError("Invalid asset path")
    if any(not re.fullmatch(r"[A-Za-z0-9_. -]{1,180}", part) for part in parts):
        raise ValueError("Invalid asset path")
    return "/".join(parts)


def save_asset(tenant_id, asset_key, uploaded_file):
    tenant = _validate_tenant_id(tenant_id)
    key = _normalize_asset_key(asset_key)
    payload = uploaded_file.read()
    if not payload or len(payload) > 8 * 1024 * 1024:
        raise ValueError("Images must be smaller than 8 MB.")
    content_type = uploaded_file.mimetype or "application/octet-stream"
    init_database(tenant)
    with _database_pool(tenant).connection() as conn:
        conn.execute(
            "INSERT INTO tradescaleup_assets (tenant_id, asset_key, content_type, data, updated_at) VALUES (%s, %s, %s, %s, NOW()) ON CONFLICT (tenant_id, asset_key) DO UPDATE SET content_type = EXCLUDED.content_type, data = EXCLUDED.data, updated_at = NOW()",
            (tenant, key, content_type, payload),
        )


def delete_asset(tenant_id, asset_key):
    tenant = _validate_tenant_id(tenant_id)
    key = _normalize_asset_key(asset_key)
    init_database(tenant)
    with _database_pool(tenant).connection() as conn:
        conn.execute(
            "DELETE FROM tradescaleup_assets WHERE tenant_id = %s AND asset_key = %s",
            (tenant, key),
        )


def asset_exists(tenant_id, asset_key):
    tenant = _validate_tenant_id(tenant_id)
    key = _normalize_asset_key(asset_key)
    init_database(tenant)
    with _database_pool(tenant).connection() as conn:
        return conn.execute(
            "SELECT 1 FROM tradescaleup_assets WHERE tenant_id = %s AND asset_key = %s",
            (tenant, key),
        ).fetchone() is not None


def send_stored_asset(tenant_id, asset_key):
    tenant = _validate_tenant_id(tenant_id)
    key = _normalize_asset_key(asset_key)
    init_database(tenant)
    with _database_pool(tenant).connection() as conn:
        row = conn.execute(
            "SELECT content_type, data FROM tradescaleup_assets WHERE tenant_id = %s AND asset_key = %s",
            (tenant, key),
        ).fetchone()
    if row is None:
        return "Asset not found", 404
    response = send_file(io.BytesIO(bytes(row[1])), mimetype=row[0], download_name=key.rsplit("/", 1)[-1])
    response.headers["Cache-Control"] = "private, max-age=3600"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.after_request
def improve_embedded_page_layout(response):
    """Progressive enhancement for templates supplied alongside app.py."""
    if response.status_code != 200 or not response.mimetype or response.mimetype != "text/html":
        return response
    try:
        body = response.get_data(as_text=True)
        tenant_for_manifest = (request.view_args or {}).get("tenant_id") or session.get("tenant_id")
        try:
            can_install_business_app = bool(
                request.endpoint == "admin_dashboard"
                and tenant_for_manifest
                and session.get(f"admin_{tenant_for_manifest}")
                and workspace_desktop_install_enabled(tenant_for_manifest)
            )
        except (WebsiteWorkspaceError, ValueError, TypeError):
            can_install_business_app = False
        manifest_href = (
            f"/pwa/{urllib.parse.quote(str(tenant_for_manifest), safe='')}/manifest.json"
            if can_install_business_app else ""
        )
        enhancement = r'''__PWA_MANIFEST_TAG__<meta name="theme-color" content="#071947"><meta name="mobile-web-app-capable" content="yes"><meta name="apple-mobile-web-app-capable" content="yes"><meta name="apple-mobile-web-app-title" content="Sellence"><style id="app-fit-enhancements">
html,body{max-width:100%;overflow-x:hidden}.table-wrapper,.table-responsive,.table-wrap,.table-container,.table-scroll{width:100%;max-width:100%;overflow-x:auto;-webkit-overflow-scrolling:touch}table{width:100%;max-width:100%;border-collapse:collapse;table-layout:auto}th,td{box-sizing:border-box;overflow-wrap:anywhere;word-break:normal;white-space:normal;vertical-align:top;line-height:1.35;padding:8px 10px}#ai_output table,.ai-report-content table,.ai-table{width:100%!important;border-collapse:collapse!important;background:#fff!important;color:#243247!important}#ai_output table th,#ai_output table thead th,.ai-report-content table th,.ai-table th{background:#1a73e8!important;color:#fff!important;border:1px solid #b7cbe5!important;font-weight:700}#ai_output table td,.ai-report-content table td,.ai-table td{background:#fff!important;color:#243247!important;border:1px solid #d5dfeb!important}#ai_output table tbody tr:nth-child(even) td,.ai-report-content table tbody tr:nth-child(even) td,.ai-table tbody tr:nth-child(even) td{background:#eef5ff!important}#stock-overview table{min-width:900px}#stock-overview th:last-child,#stock-overview td:last-child{text-align:center;min-width:90px}.app-cancel-order{border:0;border-radius:6px;padding:8px 12px;background:#b42318;color:#fff;cursor:pointer;font-weight:600}.app-cancel-order:hover{filter:brightness(.92)}@media(max-width:900px){table{font-size:13px}th,td{padding:6px}}
</style><script id="app-ui-enhancements">(function(){
function enhanceTabs(){document.querySelectorAll('[role="tab"],[data-tab],.tab-button,.tab-btn,.subtab,.sub-tab,.nav-tabs button,.tabs button').forEach(function(btn){if(btn.dataset.appTabBound)return;var target=btn.getAttribute('data-tab')||btn.getAttribute('aria-controls')||btn.getAttribute('href');if(!target)return;var panel=document.getElementById(target.replace(/^#/,''));if(!panel)return;btn.dataset.appTabBound='1';btn.addEventListener('click',function(e){e.preventDefault();var group=btn.closest('.tabs,.steps,.nav-tabs,.tab-buttons')||btn.parentElement;if(group)group.querySelectorAll('[role="tab"],[data-tab],.tab-button,.tab-btn,.subtab,.sub-tab,.step').forEach(function(b){b.classList.remove('active');b.setAttribute('aria-selected','false')});btn.classList.add('active');btn.setAttribute('aria-selected','true');var root=btn.closest('.tab-container,.tabs-container,.tab-content-wrapper')||document;root.querySelectorAll('.tab-pane,.tab-panel,[role="tabpanel"],.subtab-content,.tab-content').forEach(function(p){if(p!==panel){p.hidden=true;p.style.display='none'}});panel.hidden=false;panel.style.display='block';});});}
function run(){enhanceTabs()}if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',run);else run();new MutationObserver(run).observe(document.documentElement,{childList:true,subtree:true});})();</script>''' 
        enhancement = enhancement.replace("__PWA_MANIFEST_TAG__", f'<link rel="manifest" href="{manifest_href}">' if manifest_href else "")
        if '</body>' in body.lower():
            idx=body.lower().rfind('</body>')
            body=body[:idx]+enhancement+body[idx:]
        elif '</html>' in body.lower():
            idx=body.lower().rfind('</html>')
            body=body[:idx]+enhancement+body[idx:]
        else:
            body += enhancement
        response.set_data(body)
    except Exception:
        pass
    return response

# ============================================================
# GLOBAL RETURN-TO-CURRENT-PAGE SYSTEM
# ============================================================

GLOBAL_RETURN_EXCLUDED_ENDPOINTS = {
    "gateway",
    "login",
    "logout",
    "admin_login",
    "department_login",
}

@app.after_request
def global_return_to_previous_page(response):

    # ONLY PROCESS POST REQUESTS
    if request.method != "POST":
        return response

    # DO NOT INTERFERE WITH LOGIN / LOGOUT / GATEWAY
    if request.endpoint in GLOBAL_RETURN_EXCLUDED_ENDPOINTS:
        return response

    # ONLY PROCESS REDIRECT RESPONSES
    if response.status_code not in (
        301,
        302,
        303,
        307,
        308
    ):
        return response

    referrer = request.referrer

    if not referrer:
        return response

    try:

        parsed = urllib.parse.urlparse(
            referrer
        )

        # SECURITY CHECK
        if parsed.netloc:

            if parsed.netloc != request.host:
                return response

        return_url = parsed.path

        if parsed.query:

            return_url += (
                "?"
                + parsed.query
            )

        if not return_url.startswith("/"):
            return response

        response.headers["Location"] = return_url

    except Exception:

        return response

    return response


@app.route("/debug_paths")
def debug_paths():
    if not session.get("admin_" + str(session.get("tenant_id", ""))):
        return jsonify(status="forbidden"), 403
    return jsonify(status="ok", storage="postgresql")


@app.route("/healthz")
def healthz():
    # Render health checks run without a business code. Tenant databases are
    # verified by YourSaaSLord when a workspace is opened.
    return jsonify(status="ok", database="website-managed"), 200


@app.route("/pwa/<tenant_id>/manifest.json")
def tenant_pwa_manifest(tenant_id):
    """Give every business a distinct install identity that opens its own menu."""
    try:
        tenant_id = _validate_tenant_id(tenant_id)
    except (ValueError, TypeError):
        return jsonify(error="Invalid Business ID"), 400

    if not workspace_desktop_install_enabled(tenant_id):
        return jsonify(error="Desktop installation is not included in this workspace plan."), 403

    tenant_config = load_tenant_config(tenant_id) or {}
    business_name = str(tenant_config.get("name") or "Sellence").strip()
    if not business_name:
        business_name = "Sellence"

    business_path = urllib.parse.quote(tenant_id, safe="")
    business_url = request.url_root.rstrip("/") + "/" + business_path
    manifest = {
        "id": "/" + business_path,
        "name": business_name,
        "short_name": business_name[:18],
        "description": f"Business management, client service and operations for {business_name}.",
        "start_url": business_url,
        "scope": business_url,
        "display": "standalone",
        "background_color": "#071947",
        "theme_color": "#071947",
        "icons": [{
            "src": "/static/icons/sellence-icon.svg",
            "sizes": "any",
            "type": "image/svg+xml",
            "purpose": "any"
        }]
    }
    response = jsonify(manifest)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.route("/sw.js")
def hospitality_service_worker():
    response = send_from_directory(
        os.path.join(app.root_path, "static", "js"),
        "sw.js",
        mimetype="application/javascript",
    )
    response.headers["Service-Worker-Allowed"] = "/"
    response.headers["Cache-Control"] = "no-cache"
    return response


@app.route("/admin/<tenant_id>/local-hub", methods=["GET", "POST"])
def local_hub_pairing(tenant_id):
    try:
        tenant_id = _validate_tenant_id(tenant_id)
    except (ValueError, TypeError):
        return "Invalid Business ID", 400
    if not session.get(f"admin_{tenant_id}"):
        return redirect(url_for("admin_login", tenant_id=tenant_id))
    config = load_json("local_hub_config.json", tenant_id, {})
    if not isinstance(config, dict):
        config = {}
    if request.method == "POST":
        config["sync_token"] = secrets.token_urlsafe(48)
        config["updated_at"] = datetime.utcnow().isoformat() + "Z"
        save_json(config, "local_hub_config.json", tenant_id)
        flash("A new Local Hub cloud-sync key has been generated. Update the hub computer's configuration.", "success")
        return redirect(url_for("local_hub_pairing", tenant_id=tenant_id))
    departments = load_departments(tenant_id)
    department_names = sorted({str(name).strip().lower() for name in departments} if isinstance(departments, dict) else []) or ["general"]
    return render_template("local_hub_pairing.html", tenant_id=tenant_id, sync_token=config.get("sync_token", ""), department_names=department_names)


@app.route("/admin/<tenant_id>/local-hub/installer", methods=["GET"])
def local_hub_installer_bundle(tenant_id):
    """Build a private, tenant-specific Windows setup bundle for the signed-in admin."""
    try:
        tenant_id = _validate_tenant_id(tenant_id)
    except (ValueError, TypeError):
        return "Invalid Business ID", 400
    if not session.get(f"admin_{tenant_id}"):
        return redirect(url_for("admin_login", tenant_id=tenant_id))
    config = load_json("local_hub_config.json", tenant_id, {})
    if not isinstance(config, dict): config = {}
    departments = load_departments(tenant_id)
    if not isinstance(departments, dict): departments = {}
    names = sorted({str(name).strip().lower() for name in departments if str(name).strip()}) or ["general"]
    if not config.get("sync_token"):
        config["sync_token"] = secrets.token_urlsafe(48)
    if not config.get("customer_token"):
        config["customer_token"] = secrets.token_urlsafe(40)
    old_tokens = config.get("department_tokens", {})
    if not isinstance(old_tokens, dict): old_tokens = {}
    department_tokens = {name: str(old_tokens.get(name) or secrets.token_urlsafe(40)) for name in names}
    config["department_tokens"] = department_tokens
    config["updated_at"] = datetime.utcnow().isoformat() + "Z"
    save_json(config, "local_hub_config.json", tenant_id)
    env_lines = [
        "SELLENCE_HUB_TENANT_ID=" + tenant_id,
        "SELLENCE_HUB_CUSTOMER_TOKEN=" + config["customer_token"],
        "SELLENCE_HUB_DEPARTMENT_TOKENS=" + json.dumps(department_tokens, separators=(",", ":")),
        "SELLENCE_HUB_CLOUD_SYNC_TOKEN=" + config["sync_token"],
        "SELLENCE_HUB_CLOUD_URL=https://sellence.onrender.com",
        "SELLENCE_HUB_HOST=0.0.0.0",
        "SELLENCE_HUB_PORT=8765",
        "SELLENCE_HUB_ALLOWED_ORIGINS=https://sellence.onrender.com",
        "SELLENCE_HUB_DB=data/sellence-hub.sqlite3",
        "",
    ]
    bundle = io.BytesIO()
    with zipfile.ZipFile(bundle, "w", zipfile.ZIP_DEFLATED) as archive:
        for filename in ("local_hub.py", "customer_menu.html", "local_hub_requirements.txt", "install_local_hub_windows.ps1", "Install-Local-Hub.bat"):
            file_path = os.path.join(app.root_path, filename)
            if not os.path.isfile(file_path): return "The Local Hub installer package is not available yet.", 503
            archive.write(file_path, filename)
        archive.writestr("local_hub.env", "\r\n".join(env_lines))
        archive.writestr("README-INSTALL.txt", "Extract this ZIP and double-click Install-Local-Hub.bat. Windows will ask for administrator approval. Keep this ZIP private because it contains business-specific credentials.\n")
    bundle.seek(0)
    response = send_file(bundle, mimetype="application/zip", as_attachment=True, download_name="Sellence-Local-Hub-" + tenant_id + ".zip")
    response.headers["Cache-Control"] = "no-store, private"
    response.headers["Pragma"] = "no-cache"
    return response

@app.route("/api/<tenant_id>/local-hub/device-config", methods=["GET"])
def local_hub_device_config(tenant_id):
    """Return a tenant-scoped Local Hub credential for this browser session."""
    try:
        tenant_id = _validate_tenant_id(tenant_id)
    except (ValueError, TypeError):
        return jsonify(success=False, error="Invalid Business ID"), 400
    try:
        flags = workspace_feature_flags(tenant_id)
        if not flags.get("offline_mode"):
            return jsonify(success=False, error="Offline Mode is not enabled for this business."), 403
    except (WebsiteWorkspaceError, ValueError, TypeError):
        return jsonify(success=False, error="Could not verify Offline Mode entitlement."), 403
    session_tenant = str(session.get("tenant_id") or "")
    is_admin = bool(session.get("admin_" + tenant_id))
    is_department = bool(session.get("department_logged_in_" + tenant_id))
    if session_tenant and session_tenant != tenant_id and not (is_admin or is_department):
        return jsonify(success=False, error="This session belongs to another business."), 403
    role = "department" if is_department else "customer"
    department = str(session.get("department_name_" + tenant_id, "")).strip().lower() if is_department else ""
    if role == "department" and not department:
        return jsonify(success=False, error="The signed-in department could not be identified."), 403
    config = load_json("local_hub_config.json", tenant_id, {})
    if not isinstance(config, dict): config = {}
    if not config.get("customer_token"): config["customer_token"] = secrets.token_urlsafe(40)
    if not config.get("sync_token"): config["sync_token"] = secrets.token_urlsafe(48)
    tokens = config.get("department_tokens", {})
    if not isinstance(tokens, dict): tokens = {}
    if role == "department":
        if department not in tokens: tokens[department] = secrets.token_urlsafe(40)
        config["department_tokens"] = tokens
        token = tokens[department]
    else:
        token = config["customer_token"]
    config["updated_at"] = datetime.utcnow().isoformat() + "Z"
    save_json(config, "local_hub_config.json", tenant_id)
    return jsonify(success=True, tenant_id=tenant_id, role=role, department=department,
                   hub_url="https://sellence-hub.local", token=token)

@app.route("/admin/<tenant_id>/local-hub/pair/customer", methods=["GET"])
@app.route("/admin/<tenant_id>/local-hub/pair/department/<path:department>", methods=["GET"])
def local_hub_pairing_link(tenant_id, department=None):
    """Open a one-click pairing link on this same desktop or browser."""
    try:
        tenant_id = _validate_tenant_id(tenant_id)
    except (ValueError, TypeError):
        return "Invalid Business ID", 400
    if not session.get(f"admin_{tenant_id}"):
        return redirect(url_for("admin_login", tenant_id=tenant_id))
    config = load_json("local_hub_config.json", tenant_id, {})
    if not isinstance(config, dict): config = {}
    if not config.get("sync_token"): config["sync_token"] = secrets.token_urlsafe(48)
    if not config.get("customer_token"): config["customer_token"] = secrets.token_urlsafe(40)
    departments = load_departments(tenant_id)
    if not isinstance(departments, dict): departments = {}
    known = {str(name).strip().lower() for name in departments if str(name).strip()} or {"general"}
    tokens = config.get("department_tokens", {})
    if not isinstance(tokens, dict): tokens = {}
    for name in known: tokens.setdefault(name, secrets.token_urlsafe(40))
    config["department_tokens"] = tokens
    save_json(config, "local_hub_config.json", tenant_id)
    if department is None:
        role, dept, token = "customer", "", config["customer_token"]
    else:
        role, dept = "department", str(department).strip().lower()
        if dept not in known: return "Unknown department", 404
        token = tokens[dept]
    params = urllib.parse.urlencode({"hs_hub_tenant": tenant_id, "hs_hub_role": role, "hs_hub_department": dept})
    secret_fragment = urllib.parse.urlencode({"hs_hub_url": "https://sellence-hub.local", "hs_hub_token": token})
    pairing_url = request.url_root.rstrip("/") + "/" + urllib.parse.quote(tenant_id, safe="") + "?" + params + "#" + secret_fragment
    response = redirect(pairing_url, code=302)
    response.headers["Cache-Control"] = "no-store, private"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response

@app.route("/admin/<tenant_id>/local-hub/qr/customer", methods=["GET"])
@app.route("/admin/<tenant_id>/local-hub/qr/department/<path:department>", methods=["GET"])
def local_hub_pairing_qr(tenant_id, department=None):
    """Return a private QR that pairs one customer device or one department device."""
    try:
        tenant_id = _validate_tenant_id(tenant_id)
    except (ValueError, TypeError):
        return "Invalid Business ID", 400
    if not session.get(f"admin_{tenant_id}"):
        return redirect(url_for("admin_login", tenant_id=tenant_id))
    config = load_json("local_hub_config.json", tenant_id, {})
    if not isinstance(config, dict): config = {}
    if not config.get("sync_token"):
        config["sync_token"] = secrets.token_urlsafe(48)
    if not config.get("customer_token"):
        config["customer_token"] = secrets.token_urlsafe(40)
    departments = load_departments(tenant_id)
    if not isinstance(departments, dict): departments = {}
    known = {str(name).strip().lower() for name in departments if str(name).strip()} or {"general"}
    tokens = config.get("department_tokens", {})
    if not isinstance(tokens, dict): tokens = {}
    for name in known: tokens.setdefault(name, secrets.token_urlsafe(40))
    config["department_tokens"] = tokens
    save_json(config, "local_hub_config.json", tenant_id)
    if department is None:
        role, token, dept = "customer", config["customer_token"], ""
    else:
        role, dept = "department", str(department).strip().lower()
        if dept not in known: return "Unknown department", 404
        token = tokens[dept]
    params = urllib.parse.urlencode({"hs_hub_tenant": tenant_id, "hs_hub_role": role, "hs_hub_department": dept})
    secret_fragment = urllib.parse.urlencode({"hs_hub_url": "https://sellence-hub.local", "hs_hub_token": token})
    pairing_url = request.url_root.rstrip("/") + "/" + urllib.parse.quote(tenant_id, safe="") + "?" + params + "#" + secret_fragment
    try:
        import qrcode
        image = qrcode.make(pairing_url)
        output = io.BytesIO()
        image.save(output, format="PNG")
        output.seek(0)
        response = send_file(output, mimetype="image/png", max_age=0)
        response.headers["Cache-Control"] = "no-store, private"
        response.headers["Pragma"] = "no-cache"
        return response
    except Exception:
        app.logger.exception("Could not generate Local Hub pairing QR for %s", tenant_id)
        return "QR generation is temporarily unavailable.", 503

@app.route("/admin/<tenant_id>/local-hub/qr/menu", methods=["GET"])
def local_hub_customer_menu_qr(tenant_id):
    """Generate a public QR for first-visit customer ordering on the business LAN."""
    try:
        tenant_id = _validate_tenant_id(tenant_id)
    except (ValueError, TypeError):
        return "Invalid Business ID", 400
    if not session.get(f"admin_{tenant_id}"):
        return redirect(url_for("admin_login", tenant_id=tenant_id))
    try:
        import qrcode
        output = io.BytesIO()
        qrcode.make("http://sellence-hub.local/menu").save(output, format="PNG")
        output.seek(0)
        response = send_file(output, mimetype="image/png", max_age=0)
        response.headers["Cache-Control"] = "no-store, private"
        return response
    except Exception:
        app.logger.exception("Could not generate customer menu QR for %s", tenant_id)
        return "Customer menu QR generation is temporarily unavailable.", 503


@app.route("/admin/<tenant_id>/local-hub/qr/certificate", methods=["GET"])
def local_hub_certificate_qr(tenant_id):
    try:
        tenant_id = _validate_tenant_id(tenant_id)
    except (ValueError, TypeError):
        return "Invalid Business ID", 400
    if not session.get(f"admin_{tenant_id}"):
        return redirect(url_for("admin_login", tenant_id=tenant_id))
    try:
        import qrcode
        output = io.BytesIO()
        qrcode.make("http://sellence-hub.local/setup/root.crt").save(output, format="PNG")
        output.seek(0)
        response = send_file(output, mimetype="image/png", max_age=0)
        response.headers["Cache-Control"] = "no-store, private"
        return response
    except Exception:
        app.logger.exception("Could not generate Local Hub certificate QR for %s", tenant_id)
        return "QR generation is temporarily unavailable.", 503

@app.route("/api/local-hub/catalog/<tenant_id>", methods=["GET"])
def local_hub_catalog(tenant_id):
    try:
        tenant_id = _validate_tenant_id(tenant_id)
    except (ValueError, TypeError):
        return jsonify(success=False, error="Invalid Business ID."), 400
    config = load_json("local_hub_config.json", tenant_id, {})
    expected = str(config.get("sync_token", "")) if isinstance(config, dict) else ""
    supplied = request.headers.get("X-HS-Local-Hub-Token", "")
    if not expected or not supplied or not hmac.compare_digest(expected, supplied):
        return jsonify(success=False, error="Local Hub authentication failed."), 401
    menu = normalize_menu(load_menu_items(tenant_id))
    if not isinstance(menu, dict):
        return jsonify(success=False, error="Business menu is unavailable."), 503
    catalog = []
    for name, item in menu.items():
        if not isinstance(item, dict):
            continue
        try:
            price = float(item.get("price", 0) or 0)
        except (ValueError, TypeError):
            price = 0.0
        catalog.append({
            "name": str(name),
            "price": price,
            "department": str(item.get("department") or "general").strip().lower() or "general",
        })
    return jsonify(success=True, tenant_id=tenant_id, menu=catalog, updated_at=datetime.utcnow().isoformat() + "Z"), 200


@app.route("/api/local-hub/sync/<tenant_id>", methods=["POST"])
def local_hub_cloud_sync(tenant_id):
    try:
        tenant_id = _validate_tenant_id(tenant_id)
    except (ValueError, TypeError):
        return jsonify(success=False, error="Invalid Business ID."), 400
    config = load_json("local_hub_config.json", tenant_id, {})
    expected = str(config.get("sync_token", "")) if isinstance(config, dict) else ""
    supplied = request.headers.get("X-HS-Local-Hub-Token", "")
    if not expected or not supplied or not hmac.compare_digest(expected, supplied):
        return jsonify(success=False, error="Local Hub authentication failed."), 401
    data = request.get_json(silent=True) or {}
    entries = data.get("entries")
    event_id = str(data.get("order_id") or "").strip()
    if not isinstance(entries, list) or not event_id or len(entries) > 100:
        return jsonify(success=False, error="Invalid queued order payload."), 400
    form_data = {}
    for pair in entries:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            return jsonify(success=False, error="Invalid order form fields."), 400
        key, value = str(pair[0]), str(pair[1])
        if len(key) > 100 or len(value) > 20000:
            return jsonify(success=False, error="Order field is too large."), 413
        form_data[key] = value
    form_data["tenant_id"] = tenant_id
    form_data["_offline_event_id"] = event_id

    # Refuse silent price or department changes between the hub's cached
    # catalog and the current cloud catalog. Stock is checked by place_order.
    expected_items = data.get("expected_items")
    existing_orders = load_orders(tenant_id)
    already_synced = isinstance(existing_orders, list) and any(
        isinstance(existing, dict) and existing.get("_offline_event_id") == event_id
        for existing in existing_orders
    )
    if isinstance(expected_items, list) and not already_synced:
        current_menu = normalize_menu(load_menu_items(tenant_id))
        current_menu_lookup = {
            str(name).strip().lower(): item
            for name, item in current_menu.items()
        } if isinstance(current_menu, dict) else {}
        for expected_item in expected_items:
            if not isinstance(expected_item, dict):
                continue
            item_name = str(expected_item.get("name") or "").strip()
            current_item = current_menu_lookup.get(item_name.lower())
            if not current_item:
                return jsonify(success=False, error=f"{item_name or 'An item'} is no longer on the current menu. This offline order needs review."), 409
            current_department = str(current_item.get("department") or "general").strip().lower()
            expected_department = str(expected_item.get("department") or "general").strip().lower()
            try:
                current_price = float(current_item.get("price", 0) or 0)
                expected_price = float(expected_item.get("price", 0) or 0)
            except (TypeError, ValueError):
                return jsonify(success=False, error=f"The price for {item_name} could not be verified. This offline order needs review."), 409
            if current_department != expected_department or abs(current_price - expected_price) > 0.0001:
                return jsonify(success=False, error=f"The menu or price for {item_name} changed while this order was offline. This order needs business review."), 409

    try:
        with app.test_request_context(
            path=f"/place_order/{tenant_id}",
            method="POST",
            data=form_data,
            headers={"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"},
        ):
            identity_token = str(data.get("identity_token") or "")
            if identity_token:
                try:
                    identity = URLSafeTimedSerializer(app.secret_key, salt="hs-local-hub-identity-v1").loads(identity_token, max_age=30 * 24 * 60 * 60)
                except Exception:
                    identity = {}
            else:
                identity = {}
            if identity.get("tenant_id") == tenant_id and identity.get("role") == "customer" and identity.get("user_id"):
                session["user_id"] = str(identity["user_id"])
            else:
                session["user_id"] = "local-hub"
            result = place_order(tenant_id)
            response = result[0] if isinstance(result, tuple) else result
            status_code = result[1] if isinstance(result, tuple) and len(result) > 1 else getattr(response, "status_code", 200)
            response_data = response.get_json(silent=True) if hasattr(response, "get_json") else None
    except Exception:
        app.logger.exception("Local Hub cloud synchronization failed for tenant %s", tenant_id)
        return jsonify(success=False, error="Cloud could not process this order. It remains queued on the Local Hub."), 503
    if status_code >= 400 or not isinstance(response_data, dict) or not response_data.get("success"):
        return jsonify(success=False, error=(response_data or {}).get("error", "Cloud rejected the queued order.")), max(400, status_code)
    local_statuses = data.get("department_statuses", {})
    if isinstance(local_statuses, dict) and local_statuses:
        orders = load_orders(tenant_id)
        changed = False
        for order in orders if isinstance(orders, list) else []:
            if isinstance(order, dict) and order.get("_offline_event_id") == event_id:
                statuses = order.get("department_statuses")
                if not isinstance(statuses, dict):
                    statuses = {}
                for department, status in local_statuses.items():
                    department = str(department).strip().lower()
                    if department in statuses and status in {"Pending", "Preparing", "Ready", "Served", "Cancelled"}:
                        statuses[department] = status
                        changed = True
                order["department_statuses"] = statuses
        if changed:
            save_orders(tenant_id, orders)
    return jsonify(success=True, order_id=event_id, cloud_order_id=response_data.get("order_id"), duplicate=bool(response_data.get("duplicate"))), 200



def _hs_offline_signing_key():
    """Derive a stable P-256 signing key from the server-only Flask secret."""
    secret = app.secret_key
    if isinstance(secret, str):
        secret = secret.encode("utf-8")
    digest = hashlib.sha256(b"Sellence offline lease signing v1:" + secret).digest()
    curve_order = int("FFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551", 16)
    scalar = (int.from_bytes(digest, "big") % (curve_order - 1)) + 1
    return ec.derive_private_key(scalar, ec.SECP256R1())


def _hs_offline_b64(data):
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


@app.route("/offline/management/lease", methods=["POST"])
def hospitality_management_offline_lease():
    tenant_id = session.get("tenant_id")
    username = str(session.get("user_id") or "")
    role = str(session.get("role") or "").lower()
    if not tenant_id or not username or role not in {"admin", "department"}:
        return jsonify(success=False, error="Sign in to management before preparing offline access."), 401
    try:
        tenant_id = _validate_tenant_id(tenant_id)
        flags = workspace_feature_flags(tenant_id)
        if not bool(flags.get("offline_mode")):
            return jsonify(success=False, error="Offline Mode is not included in this workspace plan."), 403
    except (WebsiteWorkspaceError, ValueError, TypeError):
        return jsonify(success=False, error="Offline Mode could not be verified for this workspace."), 403

    payload = request.get_json(silent=True) or {}
    salt = str(payload.get("salt") or "")
    verifier = str(payload.get("verifier") or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{20,64}", salt) or not re.fullmatch(r"[A-Za-z0-9_-]{40,128}", verifier):
        return jsonify(success=False, error="Offline credential setup was incomplete. Sign in again while online."), 400

    now = int(time.time())
    lease = {
        "v": 1,
        "tenant_id": tenant_id,
        "username": username,
        "role": role,
        "department": str(session.get("current_department") or "").strip().lower() if role == "department" else "",
        "salt": salt,
        "verifier": verifier,
        "issued_at": now,
        "expires_at": None,  # Device enrollment remains valid until explicitly replaced/revoked.
        "nonce": secrets.token_urlsafe(18),
    }
    canonical = json.dumps(lease, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    private_key = _hs_offline_signing_key()
    der_signature = private_key.sign(canonical, ec.ECDSA(hashes.SHA256()))
    r_value, s_value = decode_dss_signature(der_signature)
    signature = r_value.to_bytes(32, "big") + s_value.to_bytes(32, "big")
    public_key = private_key.public_key().public_bytes(
        serialization.Encoding.X962,
        serialization.PublicFormat.UncompressedPoint,
    )
    return jsonify(
        success=True,
        lease=lease,
        signature=_hs_offline_b64(signature),
        public_key=_hs_offline_b64(public_key),
    )


@app.route("/offline/scope")
def hospitality_offline_scope():
    tenant_id = session.get("tenant_id") or request.args.get("tenant_id")
    if not tenant_id:
        tenant_id = (request.view_args or {}).get("tenant_id")
    try:
        tenant_id = _validate_tenant_id(tenant_id)
    except (ValueError, TypeError):
        return jsonify(success=False, error="Business workspace unavailable."), 401
    guest_id = session.get("hs_offline_guest_id")
    if not guest_id:
        guest_id = str(uuid4())
        session["hs_offline_guest_id"] = guest_id
    identity = session.get("user_id") or guest_id
    scope = ":".join((
        tenant_id,
        str(identity),
        str(session.get("role") or "customer"),
        str(session.get("current_department") or ""),
    ))
    return jsonify(success=True, scope=scope, tenant_id=tenant_id)


@app.after_request
def add_hospitality_offline_support(response):
    if request.path == "/logout" and response.status_code < 400:
        response.headers["Clear-Site-Data"] = '"cache"'
    if response.mimetype != "text/html" or response.direct_passthrough:
        return response
    try:
        tenant_id = (session.get("tenant_id") or (request.view_args or {}).get("tenant_id") or request.args.get("tenant_id") or request.values.get("tenant_id"))
        tenant_id = _validate_tenant_id(tenant_id) if tenant_id else None
    except (ValueError, TypeError):
        tenant_id = None
    offline_enabled = False
    desktop_enabled = False
    if tenant_id:
        try:
            flags = workspace_feature_flags(tenant_id)
            offline_enabled = bool(flags["offline_mode"])
            desktop_enabled = bool(flags["desktop_install"])
        except (WebsiteWorkspaceError, ValueError, TypeError):
            flags = {"offline_mode": False, "desktop_install": False}
    else:
        flags = {"offline_mode": False, "desktop_install": False}
    if tenant_id and offline_enabled:
        guest_id = session.get("hs_offline_guest_id")
        if not guest_id:
            guest_id = str(uuid4())
            session["hs_offline_guest_id"] = guest_id
        identity = session.get("user_id") or guest_id
        scope = ":".join((
            tenant_id,
            str(identity),
            str(session.get("role") or "customer"),
            str(session.get("current_department") or ""),
        ))
        response.headers["X-HS-Offline-Cache"] = "private"
        response.headers["X-HS-Offline-Scope"] = scope
        response.headers["Vary"] = "Cookie"
    else:
        scope = ""
    html = response.get_data(as_text=True)
    role = "department" if tenant_id and session.get(f"department_logged_in_{tenant_id}") else "customer"
    department = str(session.get(f"department_name_{tenant_id}", "")).strip().lower() if role == "department" else ""
    identity_token = ""
    if tenant_id:
        identity_token = URLSafeTimedSerializer(app.secret_key, salt="hs-local-hub-identity-v1").dumps({
            "tenant_id": tenant_id,
            "user_id": session.get("user_id"),
            "role": str(session.get("role") or "customer"),
        })
    context = {"tenant_id": tenant_id or "", "role": role, "department": department, "identity_token": identity_token}
    can_install_business_app = bool(
        request.endpoint == "admin_dashboard"
        and tenant_id
        and session.get(f"admin_{tenant_id}")
        and desktop_enabled
    )
    manifest_link = (
        '<link rel="manifest" href="/pwa/' + urllib.parse.quote(str(tenant_id), safe="") + '/manifest.json">'
        if can_install_business_app else ""
    )
    plan_context = {"offline_mode": offline_enabled, "desktop_install": desktop_enabled}
    script_tags = ""
    if offline_enabled:
        script_tags += '<script defer src="/static/js/local-hub-client.js?v=3"></script>'
    if offline_enabled or desktop_enabled or request.endpoint == "admin_dashboard":
        script_tags += '<script defer src="/static/js/offline.js?v=36"></script>'
    # Do not unregister service workers for workspaces without the Offline Mode
    # add-on. The gateway installs a lightweight worker for the offline verifier,
    # and PWA installation is available independently of the offline entitlement.
    # Entitlement checks remain enforced by the worker and server endpoints.
    injection = (
        manifest_link
        + '<script>window.HS_OFFLINE_SCOPE=' + json.dumps(scope) + ';window.HS_LOCAL_HUB_CONTEXT=' + json.dumps(context) + ';window.HS_PLAN_FEATURES=' + json.dumps(plan_context) + ';</script>'
        + script_tags
    )
    if "</head>" in html:
        html = html.replace("</head>", injection + "</head>", 1)
    elif "</body>" in html:
        html = html.replace("</body>", injection + "</body>", 1)
    else:
        return response
    response.set_data(html)
    return response


# ============================================================
# TENANT FILES
# ============================================================

@app.route(
    "/tenant-files/<tenant_id>/<path:filename>"
)
def tenant_files(tenant_id, filename):

    # --------------------------------------------------------
    # If a full tenant-relative path was accidentally supplied
    # such as:
    #
    # tenants/me/logo.png
    #
    # reduce it to:
    #
    # logo.png
    # --------------------------------------------------------

    prefix = os.path.join(
        "tenants",
        tenant_id
    ).replace("\\", "/")

    filename_normalized = filename.replace("\\", "/")

    if filename_normalized.startswith(prefix + "/"):

        filename_normalized = filename_normalized[
            len(prefix) + 1:
        ]

    return send_stored_asset(tenant_id, filename_normalized)


@app.route("/static/tenants/<tenant_id>/<path:filename>")
def static_tenant_asset(tenant_id, filename):
    """Serve uploaded tenant images from PostgreSQL rather than the ephemeral disk."""
    return send_stored_asset(tenant_id, filename)

@app.template_filter('basename')
def basename_filter(value):
    import os
    return os.path.basename(value)



# --- Folders ---
# --- Dummy loaders (replace with your actual storage logic) ---
def load_stock_items(tenant_id):
    return load_json("stock.json", tenant_id, [])


def load_orders(tenant_id):
    return load_json("orders.json", tenant_id, [])


    
def save_orders(tenant_id, orders):
    save_json(orders, "orders.json", tenant_id)



# ============================================================
# DEPARTMENT DATA
# ============================================================

def load_departments(tenant_id):
    """
    Load departments for a specific tenant.

    Returns:
        dict: Department data.
    """

    default_departments = {}

    if not tenant_id:
        return default_departments

    try:
        departments = load_json(
            "departments.json",
            tenant_id,
            default_departments
        )

        # Safety: always return a dictionary
        if not isinstance(departments, dict):
            return default_departments

        return departments

    except Exception as e:

        print(
            f"ERROR loading departments "
            f"for tenant {tenant_id}: {e}"
        )

        return default_departments

def save_departments(data, tenant_id):
    """
    Save departments for a specific tenant.
    """

    if not tenant_id:
        raise ValueError(
            "Tenant ID missing"
        )

    # Safety: departments must be stored as a dictionary
    if not isinstance(data, dict):
        raise ValueError(
            "Departments data must be a dictionary"
        )

    try:

        save_json(
            data,
            "departments.json",
            tenant_id
        )

        return True

    except Exception as e:

        print(
            f"ERROR saving departments "
            f"for tenant {tenant_id}: {e}"
        )

        return False



def authenticate_user(username,password):
    # dummy auth, replace with real logic
    return True







def save_departments(tenant_id, data):
    # safety: ensure correct structure
    if not isinstance(data, dict):
        data = {}
    save_json(data, "departments.json", tenant_id)



# ============================================================
# PLACE ORDER
# ============================================================

@app.route("/place_order", defaults={"tenant_id": None}, methods=["POST"])
@app.route("/place_order/<tenant_id>", methods=["POST"])
def place_order(tenant_id):

    # ============================================================
    # TENANT
    # ============================================================

    tenant_id = tenant_id or request.form.get("tenant_id") or session.get("tenant_id")

    if not tenant_id:

        return jsonify({
            "success": False,
            "error": "Tenant missing."
        }), 400

    try:
        tenant_id = _validate_tenant_id(tenant_id)
    except ValueError:
        return jsonify({
            "success": False,
            "error": "Invalid Business ID."
        }), 400

    offline_event_id = request.form.get("_offline_event_id", "").strip()
    if offline_event_id:
        existing_orders = load_orders(tenant_id)
        existing_order = next((
            existing for existing in existing_orders
            if isinstance(existing, dict)
            and existing.get("_offline_event_id") == offline_event_id
        ), None) if isinstance(existing_orders, list) else None
        if existing_order:
            return jsonify({
                "success": True,
                "duplicate": True,
                "order_id": existing_order.get("order_id"),
                "message": "This offline order was already synchronized.",
            }), 200

    # ============================================================
    # USER
    # ============================================================

    user_id = session.get(
        "user_id",
        "unknown"
    )

    # ============================================================
    # CUSTOMER NAME
    # ============================================================

    customer_name = request.form.get(
        "customer_name",
        ""
    ).strip()

    # ============================================================
    # CUSTOMER CONTACTS
    #
    # This is saved at ORDER level so every department receiving
    # part of the order can see the customer's contact.
    # ============================================================

    contacts = request.form.get(
        "contacts",
        ""
    ).strip()

    # ============================================================
    # ORDER TYPE
    #
    # on_premises = customer is at the business
    # delivery     = customer requires delivery
    # ============================================================

    order_type = request.form.get(
        "order_type",
        ""
    ).strip().lower()

    # ============================================================
    # NORMALIZE OLD ORDER TYPE VALUES
    # ============================================================

    if order_type in (
        "on-premises",
        "on premises",
        "onpremises",
        "onsite",
        "on site",
        "on_site"
    ):

        order_type = "on_premises"

    elif order_type in (
        "not_on_premises",
        "not-on-premises",
        "not on premises",
        "delivery",
        "deliver"
    ):

        order_type = "delivery"

    # ============================================================
    # ZONE
    # ============================================================

    zone = request.form.get(
        "zone",
        ""
    ).strip()

    # ============================================================
    # DELIVERY POINT
    # ============================================================

    delivery_point = request.form.get(
        "delivery_point",
        ""
    ).strip()

    # ============================================================
    # CUSTOMER NAME VALIDATION
    # ============================================================

    if not customer_name:

        return jsonify({

            "success": False,

            "error":
                "Customer name is required."

        }), 400

    # ============================================================
    # CUSTOMER CONTACT VALIDATION
    # ============================================================

    if not contacts:

        return jsonify({

            "success": False,

            "error":
                "Customer contacts are required."

        }), 400

    # ============================================================
    # ORDER TYPE VALIDATION
    # ============================================================

    if order_type not in (
        "on_premises",
        "delivery"
    ):

        return jsonify({

            "success": False,

            "error":
                (
                    "Please select whether "
                    "you are on the premises "
                    "or require delivery."
                )

        }), 400

    # ============================================================
    # LOCATION VALIDATION
    # ============================================================

    if order_type == "on_premises":

        # --------------------------------------------------------
        # ZONE REQUIRED
        # --------------------------------------------------------

        if not zone:

            return jsonify({

                "success": False,

                "error":
                    "Please select your zone."

            }), 400

        # --------------------------------------------------------
        # DELIVERY POINT IS NOT USED
        # --------------------------------------------------------

        delivery_point = ""

    else:

        # --------------------------------------------------------
        # DELIVERY POINT REQUIRED
        # --------------------------------------------------------

        if not delivery_point:

            return jsonify({

                "success": False,

                "error":
                    "Please enter your delivery point."

            }), 400

        # --------------------------------------------------------
        # ZONE IS NOT USED FOR DELIVERY
        # --------------------------------------------------------

        zone = ""

    # ============================================================
    # LOAD CART
    # ============================================================

    cart_data = request.form.get(
        "cart_data",
        ""
    ).strip()

    if not cart_data:

        return jsonify({

            "success": False,

            "error":
                "Your cart is empty."

        }), 400

    # ============================================================
    # PARSE CART
    # ============================================================

    try:

        cart = json.loads(
            cart_data
        )

    except (
        json.JSONDecodeError,
        TypeError
    ):

        return jsonify({

            "success": False,

            "error":
                "Invalid cart data."

        }), 400

    # ============================================================
    # CART MUST BE LIST
    # ============================================================

    if not isinstance(
        cart,
        list
    ):

        return jsonify({

            "success": False,

            "error":
                "Invalid cart format."

        }), 400

    if not cart:

        return jsonify({

            "success": False,

            "error":
                "Your cart is empty."

        }), 400

    # ============================================================
    # LOAD SERVER MENU
    #
    # NEVER TRUST VALUES COMING FROM THE BROWSER:
    #
    # - price
    # - department
    # - valuation method
    #
    # The server menu remains authoritative.
    # ============================================================

    menu = normalize_menu(
        load_menu_items(
            tenant_id
        )
    )

    if not isinstance(
        menu,
        dict
    ):

        return jsonify({

            "success": False,

            "error":
                "Menu could not be loaded."

        }), 500

    # ============================================================
    # BUILD SERVER-VALIDATED ITEMS
    # ============================================================

    items = []

    for cart_item in cart:

        if not isinstance(
            cart_item,
            dict
        ):

            continue

        # ========================================================
        # ITEM NAME
        # ========================================================

        item_name = str(
            cart_item.get(
                "name",
                ""
            )
        ).strip()

        if not item_name:

            continue

        # ========================================================
        # REQUESTED DEPARTMENT
        # ========================================================

        requested_department = str(
            cart_item.get(
                "department",
                "general"
            )
        ).strip().lower()

        if not requested_department:

            requested_department = "general"

        # ========================================================
        # FIND SERVER ITEM
        # ========================================================

        item_data = menu.get(
            item_name
        )

        if not item_data:

            return jsonify({

                "success": False,

                "error":
                    (
                        f"Item '{item_name}' "
                        f"is no longer available."
                    ),

                "item_name":
                    item_name,

                "department":
                    requested_department

            }), 409

        # ========================================================
        # SERVER DEPARTMENT
        # ========================================================

        actual_department = str(
            item_data.get(
                "department",
                "general"
            )
        ).strip().lower()

        if not actual_department:

            actual_department = "general"

        # ========================================================
        # VERIFY DEPARTMENT
        # ========================================================

        if (
            requested_department
            != actual_department
        ):

            return jsonify({

                "success": False,

                "error":
                    (
                        f"Invalid department "
                        f"for '{item_name}'."
                    ),

                "item_name":
                    item_name,

                "department":
                    requested_department,

                "actual_department":
                    actual_department

            }), 400

        # ========================================================
        # QUANTITY
        # ========================================================

        try:

            qty = int(
                cart_item.get(
                    "qty",
                    1
                )
            )

        except (
            ValueError,
            TypeError
        ):

            return jsonify({

                "success": False,

                "error":
                    (
                        f"Invalid quantity "
                        f"for '{item_name}'."
                    ),

                "item_name":
                    item_name,

                "department":
                    actual_department

            }), 400

        if qty < 1:

            return jsonify({

                "success": False,

                "error":
                    (
                        f"Invalid quantity "
                        f"for '{item_name}'."
                    ),

                "item_name":
                    item_name,

                "department":
                    actual_department

            }), 400

        # ========================================================
        # SERVER PRICE
        # ========================================================

        try:

            price = float(
                item_data.get(
                    "price",
                    0
                )
            )

        except (
            ValueError,
            TypeError
        ):

            price = 0.0

        # ========================================================
        # PRICE SAFETY
        # ========================================================

        if price < 0:

            return jsonify({

                "success": False,

                "error":
                    (
                        f"Invalid price "
                        f"for '{item_name}'."
                    ),

                "item_name":
                    item_name,

                "department":
                    actual_department

            }), 400

        # ========================================================
        # VALUATION METHOD
        # ========================================================

        valuation_method = str(
            item_data.get(
                "valuation_method",
                ""
            )
        ).strip()

        # ========================================================
        # LINE TOTAL
        # ========================================================

        line_total = (
            qty * price
        )

        # ========================================================
        # CREATE ORDER ITEM
        # ========================================================

        items.append({

            # ----------------------------------------------------
            # UNIQUE ITEM ID
            # ----------------------------------------------------

            "item_id":
                str(uuid4()),

            # ----------------------------------------------------
            # ITEM
            # ----------------------------------------------------

            "name":
                item_name,

            # ----------------------------------------------------
            # DEPARTMENT
            # ----------------------------------------------------

            "department":
                actual_department,

            # ----------------------------------------------------
            # VALUATION
            # ----------------------------------------------------

            "valuation_method":
                valuation_method,

            # ----------------------------------------------------
            # QUANTITY
            # ----------------------------------------------------

            "qty":
                qty,

            # ----------------------------------------------------
            # SERVER PRICE
            # ----------------------------------------------------

            "price":
                price,

            # ----------------------------------------------------
            # INITIAL PAYMENT
            # ----------------------------------------------------

            "paid":
                0.0,

            # ----------------------------------------------------
            # LINE TOTAL
            # ----------------------------------------------------

            "line_total":
                line_total,

            # ----------------------------------------------------
            # STOCK BATCH INFORMATION
            # ----------------------------------------------------

            "batch_usage":
                []

        })

    # ============================================================
    # VALID ITEMS CHECK
    # ============================================================

    if not items:

        return jsonify({

            "success": False,

            "error":
                "Your cart contains no valid items."

        }), 400

    # ============================================================
    # LOAD STOCK
    # ============================================================

    stock = load_stock_items(
        tenant_id
    )

    if not isinstance(
        stock,
        list
    ):

        stock = []

    # ============================================================
    # STOCK CHECK — ENTIRE CART
    #
    # Nothing is deducted yet.
    # ============================================================

    for item in items:

        item_name_lower = (
            item["name"]
            .strip()
            .lower()
        )

        available = 0

        for stock_item in stock:

            if stock_item.get(
                "deleted",
                False
            ):

                continue

            stock_name = str(
                stock_item.get(
                    "name",
                    ""
                )
            ).strip().lower()

            if (
                stock_name
                != item_name_lower
            ):

                continue

            try:

                remaining_qty = float(
                    stock_item.get(
                        "remaining_qty",
                        0
                    )
                )

            except (
                ValueError,
                TypeError
            ):

                remaining_qty = 0

            if remaining_qty > 0:

                available += (
                    remaining_qty
                )

        # ========================================================
        # NOT ENOUGH STOCK
        # ========================================================

        if available < item["qty"]:

            if available <= 0:

                message = (
                    f"{item['name']} "
                    f"is out of stock."
                )

            else:

                message = (
                    f"Only {int(available)} "
                    f"of {item['name']} "
                    f"are available."
                )

            return jsonify({

                "success": False,

                "error":
                    "OUT_OF_STOCK",

                "message":
                    message,

                "item_name":
                    item["name"],

                "department":
                    item["department"],

                "available":
                    int(available),

                "requested":
                    item["qty"]

            }), 409

    # ============================================================
    # KEEP ORIGINAL STOCK
    #
    # This allows us to restore stock if an unexpected shortage
    # happens while deducting multiple items.
    # ============================================================

    original_stock = json.loads(
        json.dumps(stock)
    )

    # ============================================================
    # DEDUCT STOCK
    # ============================================================

    for item in items:

        stock, batch_usage, shortage = (
            deduct_stock(
                stock,
                item["name"],
                item["qty"],
                item["price"]
            )
        )

        # ========================================================
        # SAFETY CHECK
        # ========================================================

        if shortage > 0:

            # ----------------------------------------------------
            # RESTORE ORIGINAL STOCK
            # ----------------------------------------------------

            stock = original_stock

            return jsonify({

                "success": False,

                "error":
                    "OUT_OF_STOCK",

                "message":
                    (
                        "Stock changed while "
                        "your order was being "
                        "processed. "
                        f"{item['name']} is "
                        f"no longer available."
                    ),

                "item_name":
                    item["name"],

                "department":
                    item["department"],

                "available":
                    max(
                        0,
                        item["qty"] - shortage
                    ),

                "requested":
                    item["qty"]

            }), 409

        # ========================================================
        # SAVE BATCH USAGE
        # ========================================================

        item["batch_usage"] = (
            batch_usage
        )

    # ============================================================
    # SAVE UPDATED STOCK
    # ============================================================

    save_json(
        stock,
        "stock.json",
        tenant_id
    )

    # ============================================================
    # DETERMINE DEPARTMENTS
    #
    # Important for multi-department orders.
    #
    # Example:
    #
    # Food
    # Drinks
    # Accounts
    #
    # Each department gets its own status.
    # ============================================================

    departments_in_order = []

    for item in items:

        department_name = str(
            item.get(
                "department",
                "general"
            )
        ).strip().lower()

        if not department_name:

            department_name = "general"

        if (
            department_name
            not in departments_in_order
        ):

            departments_in_order.append(
                department_name
            )

    # ============================================================
    # ORDER LEVEL DEPARTMENT
    # ============================================================

    if len(
        departments_in_order
    ) == 1:

        order_department = (
            departments_in_order[0]
        )

    else:

        order_department = "multiple"

    # ============================================================
    # INITIAL DEPARTMENT STATUSES
    # ============================================================

    department_statuses = {}

    for department_name in (
        departments_in_order
    ):

        department_statuses[
            department_name
        ] = "Pending"

    # ============================================================
    # CREATE ORDER
    # ============================================================

    order = {

        # ========================================================
        # ORDER ID
        # ========================================================

        "order_id":
            str(uuid4()),

        "_offline_event_id":
            offline_event_id or None,

        # ========================================================
        # CUSTOMER / USER
        # ========================================================

        "user_id":
            user_id,

        "customer_name":
            customer_name,

        "contacts":
            contacts,

        # ========================================================
        # ORDER TYPE
        # ========================================================

        "order_type":
            order_type,

        # ========================================================
        # LOCATION
        # ========================================================

        "zone":
            zone,

        "delivery_point":
            delivery_point,

        # ========================================================
        # DEPARTMENT INFORMATION
        # ========================================================

        "department":
            order_department,

        "departments":
            departments_in_order,

        "department_statuses":
            department_statuses,

        "department_served_at":
            {},

        # ========================================================
        # ITEMS
        # ========================================================

        "items":
            items,

        # ========================================================
        # TIME
        # ========================================================

        "timestamp":
            datetime.now().isoformat(),

        # ========================================================
        # OVERALL STATUS
        # ========================================================

        "status":
            "Pending"

    }

    # ============================================================
    # LOAD EXISTING ORDERS
    # ============================================================

    orders = load_orders(
        tenant_id
    )

    if not isinstance(
        orders,
        list
    ):

        orders = []

    # ============================================================
    # ADD ORDER
    # ============================================================

    orders.append(
        order
    )

    # ============================================================
    # SAVE ORDER
    # ============================================================

    save_orders(
        tenant_id,
        orders
    )

    # ============================================================
    # HUMAN-READABLE LOCATION
    # ============================================================

    if order_type == "on_premises":

        location_text = (
            f"Zone: {zone}"
        )

    else:

        location_text = (
            f"Delivery: "
            f"{delivery_point}"
        )

    # ============================================================
    # DEBUG
    # ============================================================

    print(
        "ORDER SAVED:",
        {

            "tenant":
                tenant_id,

            "order_id":
                order["order_id"],

            "customer":
                customer_name,

            "contacts":
                contacts,

            "order_type":
                order_type,

            "zone":
                zone,

            "delivery_point":
                delivery_point,

            "location":
                location_text,

            "department":
                order_department,

            "departments":
                departments_in_order,

            "items_count":
                len(items),

            "status":
                "Pending",

            "department_statuses":
                department_statuses

        }
    )

    # ============================================================
    # SEND DEPARTMENT ALERTS
    #
    # Each department receives ONLY its own items.
    #
    # BUT customer details are included so the department can
    # identify/contact the customer.
    # ============================================================

    for department_name in (
        departments_in_order
    ):

        # --------------------------------------------------------
        # ITEMS BELONGING TO THIS DEPARTMENT
        # --------------------------------------------------------

        department_items = [

            item

            for item in items

            if item.get(
                "department"
            ) == department_name

        ]

        # --------------------------------------------------------
        # SOCKET.IO DEPARTMENT ALERT
        # --------------------------------------------------------

        socketio.emit(

            "department_order_alert",

            {

                # =================================================
                # TENANT
                # =================================================

                "tenant_id":
                    tenant_id,

                # =================================================
                # ORDER
                # =================================================

                "order_id":
                    order["order_id"],

                # =================================================
                # DEPARTMENT
                # =================================================

                "department":
                    department_name,

                # =================================================
                # MESSAGE
                # =================================================

                "message":
                    (
                        "New order assigned "
                        "to your department!"
                    ),

                # =================================================
                # CUSTOMER INFORMATION
                # =================================================

                "customer_name":
                    customer_name,

                "contacts":
                    contacts,

                # =================================================
                # ORDER TYPE
                # =================================================

                "order_type":
                    order_type,

                # =================================================
                # LOCATION
                # =================================================

                "zone":
                    zone,

                "delivery_point":
                    delivery_point,

                "location":
                    location_text,

                # =================================================
                # DEPARTMENT ITEMS ONLY
                # =================================================

                "items":
                    department_items,

                # =================================================
                # DEPARTMENT STATUS
                # =================================================

                "department_status":
                    department_statuses.get(
                        department_name,
                        "Pending"
                    )

            }

        )

    # ============================================================
    # SUCCESS RESPONSE
    #
    # This response gives the frontend everything it needs to
    # show the customer confirmation.
    # ============================================================

    return jsonify({

        "success":
            True,

        "message":
            (
                "Your order has been "
                "submitted successfully."
            ),

        # ========================================================
        # ORDER
        # ========================================================

        "order_id":
            order["order_id"],

        # ========================================================
        # CUSTOMER
        # ========================================================

        "customer_name":
            customer_name,

        "contacts":
            contacts,

        # ========================================================
        # ORDER TYPE
        # ========================================================

        "order_type":
            order_type,

        # ========================================================
        # LOCATION
        # ========================================================

        "zone":
            zone,

        "delivery_point":
            delivery_point,

        "location":
            location_text,

        # ========================================================
        # DEPARTMENT
        # ========================================================

        "department":
            order_department,

        "departments":
            departments_in_order,

        "department_statuses":
            department_statuses,

        # ========================================================
        # STATUS
        # ========================================================

        "status":
            order["status"]

    }), 200



# ------------------- PostgreSQL JSON storage -------------------
def _validate_store_key(filename):
    key = str(filename or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
    if not key or key in {".", ".."} or len(key) > 200:
        raise ValueError("Invalid Sellence data key")
    return key


def _validate_tenant_id(tenant_id):
    tenant = str(tenant_id or "").strip().upper()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9-]{2,31}", tenant):
        raise ValueError("Invalid Business ID")
    return tenant



def load_json(filename, tenant_id, default):
    if not tenant_id:
        return default
    tenant = _validate_tenant_id(tenant_id)
    key = _validate_store_key(filename)
    init_database(tenant)
    with _database_pool(tenant).connection() as conn:
        row = conn.execute(
            "SELECT data FROM tradescaleup_json_store WHERE tenant_id = %s AND store_key = %s",
            (tenant, key),
        ).fetchone()
        if row is not None:
            return row[0] if row[0] is not None else default
        conn.execute(
            "INSERT INTO tradescaleup_json_store (tenant_id, store_key, data) VALUES (%s, %s, %s::jsonb) ON CONFLICT (tenant_id, store_key) DO NOTHING",
            (tenant, key, json.dumps(default, ensure_ascii=False)),
        )
    return default





def save_json(data, filename, tenant_id):
    if not tenant_id:
        raise ValueError("Tenant ID missing")
    tenant = _validate_tenant_id(tenant_id)
    key = _validate_store_key(filename)
    init_database(tenant)
    serialized = json.dumps(data, ensure_ascii=False)
    with _database_pool(tenant).connection() as conn:
        conn.execute(
            "INSERT INTO tradescaleup_json_store (tenant_id, store_key, data, updated_at) VALUES (%s, %s, %s::jsonb, NOW()) ON CONFLICT (tenant_id, store_key) DO UPDATE SET data = EXCLUDED.data, updated_at = NOW()",
            (tenant, key, serialized),
        )



def load_zones(tenant_id):
    return load_json("zones.json", tenant_id, [])



def save_zones(data, tenant_id):
    save_json(data, "zones.json", tenant_id)



def get_menu_file(tenant_id):
    return "menu.json"




def load_menu_items(tenant_id):
    data = load_json(get_menu_file(tenant_id), tenant_id, {})

    # convert old list format
    if isinstance(data, list):
        fixed = {}
        for item in data:
            name = item.get("name")
            if name:
                fixed[name] = {
                    "price": item.get("price"),
                    "type": item.get("type"),
                    "image": item.get("image")
                }
        return fixed

    if isinstance(data, dict):
        return data

    return {}




def save_menu_items(tenant_id, data):
    save_json(data, get_menu_file(tenant_id), tenant_id)




def get_tenant_logo(tenant_id):
    for ext in ["png", "jpg", "jpeg", "webp"]:
        filename = f"logo.{ext}"
        if asset_exists(tenant_id, filename):
            return f"tenants/{tenant_id}/{filename}", int(time.time())

    return None, None



def load_tenant_config(tenant_id):
    default_config = {
        "name": f"Tenant {tenant_id}",
        "primary_color": "#4CAF50",
        "primary_hover": "#45a049",
        "bg_color": "#f9f9f9",
        "logo": None
    }

    if not tenant_id:
        return default_config.copy()

    try:
        config = load_json(
            "config.json",
            tenant_id,
            default_config
        )
    except Exception as e:
        print(
            f"ERROR loading tenant config "
            f"for {tenant_id}: {e}"
        )
        return default_config.copy()

    if not isinstance(config, dict):
        return default_config.copy()

    # Ensure all required branding keys exist
    config.setdefault(
        "name",
        f"Tenant {tenant_id}"
    )

    config.setdefault(
        "primary_color",
        "#4CAF50"
    )

    config.setdefault(
        "primary_hover",
        "#45a049"
    )

    config.setdefault(
        "bg_color",
        "#f9f9f9"
    )

    config.setdefault(
        "logo",
        None
    )

    return config
 


def save_stock_items(tenant_id, data):
    save_json(data, "stock.json", tenant_id)


def get_accounts_progress_data(tenant_id):

    stock = load_stock_items(tenant_id)

    data = {}

    for batch in stock:

        name = batch.get(
            "display_name",
            f"{batch['name']} Batch {batch.get('batch',1)}"
        )

        data[name] = {
            "start_qty": batch.get("initial_quantity", 0),
            "remaining_qty": batch.get("remaining_qty", 0),
            "expected": batch.get("expected_revenue", 0),
            "actual": batch.get("actual", 0)
        }

    return data


def normalize_menu(raw_menu):
    if not raw_menu:
        return {}

    if isinstance(raw_menu, dict):
        return raw_menu

    if isinstance(raw_menu, list):
        fixed = {}
        for item in raw_menu:
            name = item.get("name")
            if name:
                fixed[name] = item
                    
        return fixed

    return {}





# ============================================================
# DOCUMENTATION STORE
# ============================================================

def load_documentation_store(tenant_id):
    """
    Load all stored documentation documents
    for a specific tenant.

    Returns:
        list: Stored documents.
    """

    return load_json(
        "documentation_store.json",
        tenant_id,
        []
    )

def save_documentation_store(data, tenant_id):
    """
    Save all documentation documents
    for a specific tenant.
    """

    if not tenant_id:
        raise ValueError(
            "Tenant ID missing"
        )

    if not isinstance(data, list):
        raise ValueError(
            "Documentation store must be a list"
        )

    save_json(
        data,
        "documentation_store.json",
        tenant_id
    )

    return True

# ============================================================
# DEPARTMENT — STORE PRINTED RECEIPT
# ============================================================

@app.route(
    "/department/<tenant_id>/receipt/store",
    methods=["POST"]
)
def store_department_receipt(tenant_id):

    # ========================================================
    # TENANT
    # ========================================================

    if not tenant_id:
        return jsonify({
            "success": False,
            "error": "Tenant ID missing"
        }), 400

    # ========================================================
    # DEPARTMENT SESSION
    # ========================================================

    if not session.get(
        f"department_logged_in_{tenant_id}"
    ):
        return jsonify({
            "success": False,
            "error": "Department session expired"
        }), 401

    # ========================================================
    # REQUEST DATA
    # ========================================================

    data = request.get_json(
        silent=True
    ) or {}

    order_id = str(
        data.get("order_id") or ""
    ).strip()

    receipt_html = (
        data.get("receipt_html") or ""
    )

    department = (
        data.get("department")
        or session.get(
            f"department_name_{tenant_id}",
            ""
        )
    )

    department = str(
        department
    ).strip()

    customer = str(
        data.get("customer") or ""
    ).strip()

    customer_contact = str(
        data.get("customer_contact") or ""
    ).strip()

    order_type = str(
        data.get("order_type") or ""
    ).strip()

    location = str(
        data.get("location") or ""
    ).strip()

    timestamp = str(
        data.get("timestamp") or ""
    ).strip()

    # ========================================================
    # VALIDATION
    # ========================================================

    if not order_id:
        return jsonify({
            "success": False,
            "error": "Order ID missing"
        }), 400

    if not receipt_html:
        return jsonify({
            "success": False,
            "error": "Receipt content missing"
        }), 400

    # ========================================================
    # VERIFY ORDER EXISTS
    # ========================================================

    orders = load_orders(
        tenant_id
    ) or []

    order = next(
        (
            item
            for item in orders
            if isinstance(item, dict)
            and str(
                item.get("id")
                or item.get("order_id")
                or ""
            ).strip()
            == order_id
        ),
        None
    )

    if not order:

        return jsonify({
            "success": False,
            "error": "Order not found"
        }), 404

    # ========================================================
    # LOAD DOCUMENTATION STORE
    # ========================================================

    documents = load_documentation_store(
        tenant_id
    )

    if not isinstance(
        documents,
        list
    ):
        documents = []

    documents = [
        document
        for document in documents
        if isinstance(
            document,
            dict
        )
    ]

    # ========================================================
    # RECEIPT IDENTIFICATION
    #
    # One receipt per:
    #     ORDER + DEPARTMENT
    #
    # Re-printing updates the existing receipt instead
    # of creating duplicates.
    # ========================================================

    existing_index = None

    for index, document in enumerate(
        documents
    ):

        if (
            str(
                document.get(
                    "document_type",
                    ""
                )
            ).upper()
            == "RECEIPT"
            and str(
                document.get(
                    "reference",
                    ""
                )
            ).strip()
            == order_id
            and str(
                document.get(
                    "department",
                    ""
                )
            ).strip().lower()
            == department.lower()
        ):
            existing_index = index
            break

    # ========================================================
    # DOCUMENT ID
    # ========================================================

    if existing_index is not None:

        document_id = str(
            documents[
                existing_index
            ].get(
                "document_id"
            )
            or uuid4()
        )

    else:

        document_id = str(
            uuid4()
        )

    # ========================================================
    # RECEIPT DOCUMENT
    #
    # receipt_html is the ACTUAL HTML that was printed.
    # We keep it untouched.
    # ========================================================

    receipt_document = {

        "document_id":
            document_id,

        "document_type":
            "RECEIPT",

        "document_type_display":
            "Receipt",

        "document_number":
            order_id,

        "party_name":
            customer,

        "party_contact":
            customer_contact,

        "department":
            department,

        "document_date":
            datetime.now().strftime(
                "%Y-%m-%d"
            ),

        "reference":
            order_id,

        "currency":
            "",

        "items":
            [],

        "subtotal":
            0,

        "tax":
            0,

        "discount":
            0,

        "grand_total":
            0,

        "direct_amount":
            0,

        "direct_amount_field":
            "Amount Paid",

        "source":
            "Department",

        "status":
            "Stored",

        "prepared_by":
            department,

        "approved_by":
            "",

        "received_by":
            "",

        "accepted_by":
            "",

        "authorized_by":
            "",

        "notes":
            "Printed department receipt",

        "terms_conditions":
            "",

        "form_data": {

            "order_id":
                order_id,

            "customer":
                customer,

            "customer_contact":
                customer_contact,

            "department":
                department,

            "order_type":
                order_type,

            "location":
                location,

            "timestamp":
                timestamp,

            "receipt_html":
                receipt_html
        },

        # ====================================================
        # IMPORTANT:
        # This is the exact receipt sent to the printer.
        # ====================================================

        "receipt_html":
            receipt_html,

        "created_at":
            datetime.now().isoformat(),

        "updated_at":
            datetime.now().isoformat()
    }

    # ========================================================
    # INSERT / UPDATE
    # ========================================================

    if existing_index is not None:

        documents[
            existing_index
        ] = receipt_document

    else:

        documents.append(
            receipt_document
        )

    # ========================================================
    # SAVE
    # ========================================================

    save_documentation_store(
        documents,
        tenant_id
    )

    # ========================================================
    # RESPONSE
    # ========================================================

    return jsonify({
        "success": True,
        "document_id": document_id,
        "message":
            "Printed receipt stored successfully"
    })


# ============================================================
# DOCUMENTATION — CREATE / SAVE
# ============================================================

@app.route(
    "/admin/<tenant_id>/documentation/create",
    methods=["POST"]
)
def create_documentation(tenant_id):

    # ========================================================
    # TENANT VALIDATION
    # ========================================================

    if not tenant_id:
        return "Tenant missing", 400

    # ========================================================
    # ADMIN SESSION
    # ========================================================

    if not session.get(
        f"admin_{tenant_id}"
    ):
        return redirect(
            url_for(
                "admin_login",
                tenant_id=tenant_id
            )
        )

    # ========================================================
    # HELPERS
    # ========================================================

    def clean(value):

        if value is None:
            return ""

        return str(value).strip()

    def safe_float(
        value,
        default=0.0
    ):

        try:

            value = clean(
                value
            )

            if not value:
                return default

            return float(value)

        except (
            ValueError,
            TypeError
        ):

            return default

    def first_value(*names):

        for name in names:

            value = clean(
                request.form.get(
                    name,
                    ""
                )
            )

            if value:
                return value

        return ""

    def get_list(*names):

        for name in names:

            values = request.form.getlist(
                name
            )

            if values:
                return values

        return []

    # ========================================================
    # DOCUMENT TYPE
    # ========================================================

    document_type_raw = clean(
        request.form.get(
            "document_type",
            ""
        )
    )

    if not document_type_raw:
        return (
            "Document type is required",
            400
        )

    document_type = (
        document_type_raw
        .upper()
        .replace("-", "_")
        .replace(" ", "_")
        .replace("/", "_")
    )

    # ========================================================
    # DOCUMENT IDENTIFICATION
    # ========================================================

    document_id = str(
        uuid4()
    )

    document_number = clean(
        request.form.get(
            "document_number",
            ""
        )
    )

    if not document_number:

        document_number = (
            f"{document_type}-"
            f"{datetime.now().strftime('%Y%m%d%H%M%S')}"
        )

    document_date = (
        clean(
            request.form.get(
                "document_date",
                ""
            )
        )
        or datetime.now().strftime(
            "%Y-%m-%d"
        )
    )

    issue_date = clean(
        request.form.get(
            "issue_date",
            ""
        )
    )

    due_date = clean(
        request.form.get(
            "due_date",
            ""
        )
    )

    # ========================================================
    # COMMON PARTIES
    # ========================================================

    party_name = clean(
        request.form.get(
            "party_name",
            ""
        )
    )

    party_contact = clean(
        request.form.get(
            "party_contact",
            ""
        )
    )

    party_email = clean(
        request.form.get(
            "party_email",
            ""
        )
    )

    party_address = clean(
        request.form.get(
            "party_address",
            ""
        )
    )

    party_country = clean(
        request.form.get(
            "party_country",
            ""
        )
    )

    party_tax_number = clean(
        request.form.get(
            "party_tax_number",
            ""
        )
    )

    party_registration_number = clean(
        request.form.get(
            "party_registration_number",
            ""
        )
    )

    supplier_name = clean(
        request.form.get(
            "supplier_name",
            ""
        )
    )

    supplier_contact = clean(
        request.form.get(
            "supplier_contact",
            ""
        )
    )

    supplier_email = clean(
        request.form.get(
            "supplier_email",
            ""
        )
    )

    supplier_address = clean(
        request.form.get(
            "supplier_address",
            ""
        )
    )

    supplier_country = clean(
        request.form.get(
            "supplier_country",
            ""
        )
    )

    supplier_tax_number = clean(
        request.form.get(
            "supplier_tax_number",
            ""
        )
    )

    supplier_registration_number = clean(
        request.form.get(
            "supplier_registration_number",
            ""
        )
    )

    buyer_name = clean(
        request.form.get(
            "buyer_name",
            ""
        )
    )

    buyer_contact = clean(
        request.form.get(
            "buyer_contact",
            ""
        )
    )

    buyer_email = clean(
        request.form.get(
            "buyer_email",
            ""
        )
    )

    buyer_address = clean(
        request.form.get(
            "buyer_address",
            ""
        )
    )

    buyer_country = clean(
        request.form.get(
            "buyer_country",
            ""
        )
    )

    buyer_tax_number = clean(
        request.form.get(
            "buyer_tax_number",
            ""
        )
    )

    buyer_registration_number = clean(
        request.form.get(
            "buyer_registration_number",
            ""
        )
    )

    seller_name = clean(
        request.form.get(
            "seller_name",
            ""
        )
    )

    seller_contact = clean(
        request.form.get(
            "seller_contact",
            ""
        )
    )

    seller_email = clean(
        request.form.get(
            "seller_email",
            ""
        )
    )

    seller_address = clean(
        request.form.get(
            "seller_address",
            ""
        )
    )

    seller_country = clean(
        request.form.get(
            "seller_country",
            ""
        )
    )

    seller_tax_number = clean(
        request.form.get(
            "seller_tax_number",
            ""
        )
    )

    seller_registration_number = clean(
        request.form.get(
            "seller_registration_number",
            ""
        )
    )

    # ========================================================
    # COMMERCIAL INFORMATION
    # ========================================================

    department = clean(
        request.form.get(
            "department",
            ""
        )
    )

    reference = clean(
        request.form.get(
            "reference",
            ""
        )
    )

    customer_reference = clean(
        request.form.get(
            "customer_reference",
            ""
        )
    )

    supplier_reference = clean(
        request.form.get(
            "supplier_reference",
            ""
        )
    )

    purchase_order_number = clean(
        request.form.get(
            "purchase_order_number",
            ""
        )
    )

    quotation_number = clean(
        request.form.get(
            "quotation_number",
            ""
        )
    )

    invoice_number = clean(
        request.form.get(
            "invoice_number",
            ""
        )
    )

    contract_number = clean(
        request.form.get(
            "contract_number",
            ""
        )
    )

    delivery_note_number = clean(
        request.form.get(
            "delivery_note_number",
            ""
        )
    )

    grn_number = clean(
        request.form.get(
            "grn_number",
            ""
        )
    )

    currency = (
        clean(
            request.form.get(
                "currency",
                "UGX"
            )
        )
        or "UGX"
    )

    payment_terms = clean(
        request.form.get(
            "payment_terms",
            ""
        )
    )

    payment_method = clean(
        request.form.get(
            "payment_method",
            ""
        )
    )

    bank_details = clean(
        request.form.get(
            "bank_details",
            ""
        )
    )

    # ========================================================
    # LOGISTICS
    # ========================================================

    delivery_date = clean(
        request.form.get(
            "delivery_date",
            ""
        )
    )

    expected_delivery_date = clean(
        request.form.get(
            "expected_delivery_date",
            ""
        )
    )

    delivery_address = clean(
        request.form.get(
            "delivery_address",
            ""
        )
    )

    delivery_location = clean(
        request.form.get(
            "delivery_location",
            ""
        )
    )

    carrier_name = clean(
        request.form.get(
            "carrier_name",
            ""
        )
    )

    carrier_contact = clean(
        request.form.get(
            "carrier_contact",
            ""
        )
    )

    vehicle_number = clean(
        request.form.get(
            "vehicle_number",
            ""
        )
    )

    driver_name = clean(
        request.form.get(
            "driver_name",
            ""
        )
    )

    driver_contact = clean(
        request.form.get(
            "driver_contact",
            ""
        )
    )

    waybill_number = clean(
        request.form.get(
            "waybill_number",
            ""
        )
    )

    tracking_number = clean(
        request.form.get(
            "tracking_number",
            ""
        )
    )

    transport_mode = clean(
        request.form.get(
            "transport_mode",
            ""
        )
    )

    place_of_loading = clean(
        request.form.get(
            "place_of_loading",
            ""
        )
    )

    place_of_delivery = clean(
        request.form.get(
            "place_of_delivery",
            ""
        )
    )

    # ========================================================
    # INTERNATIONAL TRADE
    # ========================================================

    country_of_origin = clean(
        request.form.get(
            "country_of_origin",
            ""
        )
    )

    country_of_destination = clean(
        request.form.get(
            "country_of_destination",
            ""
        )
    )

    port_of_loading = clean(
        request.form.get(
            "port_of_loading",
            ""
        )
    )

    port_of_discharge = clean(
        request.form.get(
            "port_of_discharge",
            ""
        )
    )

    customs_entry_number = clean(
        request.form.get(
            "customs_entry_number",
            ""
        )
    )

    customs_declaration_number = clean(
        request.form.get(
            "customs_declaration_number",
            ""
        )
    )

    importer_of_record = clean(
        request.form.get(
            "importer_of_record",
            ""
        )
    )

    exporter_of_record = clean(
        request.form.get(
            "exporter_of_record",
            ""
        )
    )

    incoterm = clean(
        request.form.get(
            "incoterm",
            ""
        )
    )

    incoterm_location = clean(
        request.form.get(
            "incoterm_location",
            ""
        )
    )

    currency_of_declaration = clean(
        request.form.get(
            "currency_of_declaration",
            ""
        )
    )

    total_gross_weight = clean(
        request.form.get(
            "total_gross_weight",
            ""
        )
    )

    total_net_weight = clean(
        request.form.get(
            "total_net_weight",
            ""
        )
    )

    number_of_packages = clean(
        request.form.get(
            "number_of_packages",
            ""
        )
    )

    # ========================================================
    # PAYMENT
    # ========================================================

    payment_amount = safe_float(
        first_value(
            "payment_amount",
            "amount_paid",
            "paid_amount",
            "amount",
            "payment_value",
            "proof_amount"
        )
    )

    payment_date = clean(
        request.form.get(
            "payment_date",
            ""
        )
    )

    payment_reference = clean(
        request.form.get(
            "payment_reference",
            ""
        )
    )

    transaction_reference = clean(
        request.form.get(
            "transaction_reference",
            ""
        )
    )

    receipt_number = clean(
        request.form.get(
            "receipt_number",
            ""
        )
    )

    payer_name = clean(
        request.form.get(
            "payer_name",
            ""
        )
    )

    payer_account = clean(
        request.form.get(
            "payer_account",
            ""
        )
    )

    payee_name = clean(
        request.form.get(
            "payee_name",
            ""
        )
    )

    payment_status = clean(
        request.form.get(
            "payment_status",
            ""
        )
    )

    # ========================================================
    # TAX
    # ========================================================

    tax_rate = safe_float(
        request.form.get(
            "tax_rate",
            0
        )
    )

    tax_registration_number = clean(
        request.form.get(
            "tax_registration_number",
            ""
        )
    )

    tax_point_date = clean(
        request.form.get(
            "tax_point_date",
            ""
        )
    )

    # ========================================================
    # CONTRACT
    # ========================================================

    contract_start_date = clean(
        request.form.get(
            "contract_start_date",
            ""
        )
    )

    contract_end_date = clean(
        request.form.get(
            "contract_end_date",
            ""
        )
    )

    contract_value = safe_float(
        first_value(
            "contract_value",
            "contract_amount",
            "agreement_value",
            "total_contract_value"
        )
    )

    governing_law = clean(
        request.form.get(
            "governing_law",
            ""
        )
    )

    jurisdiction = clean(
        request.form.get(
            "jurisdiction",
            ""
        )
    )

    termination_terms = clean(
        request.form.get(
            "termination_terms",
            ""
        )
    )

    scope_of_work = clean(
        request.form.get(
            "scope_of_work",
            ""
        )
    )

    # ========================================================
    # CREDIT / DEBIT NOTE
    # ========================================================

    original_document_number = clean(
        request.form.get(
            "original_document_number",
            ""
        )
    )

    original_document_date = clean(
        request.form.get(
            "original_document_date",
            ""
        )
    )

    adjustment_reason = clean(
        request.form.get(
            "adjustment_reason",
            ""
        )
    )

    adjustment_amount = safe_float(
        request.form.get(
            "adjustment_amount",
            0
        )
    )

    # ========================================================
    # WARRANTY / SERVICE
    # ========================================================

    product_name = clean(
        request.form.get(
            "product_name",
            ""
        )
    )

    serial_number = clean(
        request.form.get(
            "serial_number",
            ""
        )
    )

    model_number = clean(
        request.form.get(
            "model_number",
            ""
        )
    )

    purchase_date = clean(
        request.form.get(
            "purchase_date",
            ""
        )
    )

    warranty_start_date = clean(
        request.form.get(
            "warranty_start_date",
            ""
        )
    )

    warranty_expiry = clean(
        request.form.get(
            "warranty_expiry",
            ""
        )
    )

    service_date = clean(
        request.form.get(
            "service_date",
            ""
        )
    )

    technician = clean(
        request.form.get(
            "technician",
            ""
        )
    )

    complaint = clean(
        request.form.get(
            "complaint",
            ""
        )
    )

    diagnosis = clean(
        request.form.get(
            "diagnosis",
            ""
        )
    )

    work_performed = clean(
        request.form.get(
            "work_performed",
            ""
        )
    )

    parts_replaced = clean(
        request.form.get(
            "parts_replaced",
            ""
        )
    )

    # ========================================================
    # AUTHORIZATION
    # ========================================================

    prepared_by = clean(
        request.form.get(
            "prepared_by",
            ""
        )
    )

    approved_by = clean(
        request.form.get(
            "approved_by",
            ""
        )
    )

    received_by = clean(
        request.form.get(
            "received_by",
            ""
        )
    )

    accepted_by = clean(
        request.form.get(
            "accepted_by",
            ""
        )
    )

    authorized_by = clean(
        request.form.get(
            "authorized_by",
            ""
        )
    )

    # ========================================================
    # NOTES
    # ========================================================

    notes = clean(
        request.form.get(
            "notes",
            ""
        )
    )

    terms_conditions = clean(
        request.form.get(
            "terms_conditions",
            ""
        )
    )

    # ========================================================
    # PRICED DOCUMENTS
    # ========================================================

    priced_document_types = {
        "QUOTATION",
        "PURCHASE_ORDER",
        "SALES_ORDER",
        "CONTRACT",
        "INVOICE",
        "PAYMENT_PROOF",
        "CREDIT_NOTE",
        "DEBIT_NOTE",
        "TAX_INVOICE"
    }

    # ========================================================
    # REPEATING ITEM FIELDS
    # ========================================================

    descriptions = get_list(
        "item_description[]",
        "description[]"
    )

    quantities = get_list(
        "item_quantity[]",
        "quantity[]"
    )

    units = get_list(
        "item_unit[]",
        "unit[]"
    )

    prices = get_list(
        "item_price[]",
        "price[]"
    )

    taxes = get_list(
        "item_tax[]",
        "tax[]"
    )

    specifications = get_list(
        "item_specification[]",
        "specification[]"
    )

    conditions = get_list(
        "item_condition[]",
        "condition[]"
    )

    weights = get_list(
        "item_weight[]",
        "weight[]"
    )

    ordered_quantities = get_list(
        "ordered_quantity[]"
    )

    reasons = get_list(
        "item_reason[]"
    )

    hs_codes = get_list(
        "item_hs_code[]"
    )

    values = get_list(
        "item_value[]"
    )

    # ========================================================
    # BUILD ITEMS
    # ========================================================

    items = []

    max_items = max(
        len(descriptions),
        len(quantities),
        len(units),
        len(prices),
        len(taxes),
        len(specifications),
        len(conditions),
        len(weights),
        len(ordered_quantities),
        len(reasons),
        len(hs_codes),
        len(values),
        0
    )

    calculated_subtotal = 0.0
    calculated_tax = 0.0

    for index in range(
        max_items
    ):

        description = (
            clean(
                descriptions[index]
            )
            if index < len(descriptions)
            else ""
        )

        quantity = safe_float(
            quantities[index]
            if index < len(quantities)
            else 0
        )

        unit = (
            clean(
                units[index]
            )
            if index < len(units)
            else ""
        )

        price = safe_float(
            prices[index]
            if index < len(prices)
            else 0
        )

        item_tax_rate = safe_float(
            taxes[index]
            if index < len(taxes)
            else 0
        )

        specification = (
            clean(
                specifications[index]
            )
            if index < len(specifications)
            else ""
        )

        condition = (
            clean(
                conditions[index]
            )
            if index < len(conditions)
            else ""
        )

        weight = (
            clean(
                weights[index]
            )
            if index < len(weights)
            else ""
        )

        ordered_quantity = (
            clean(
                ordered_quantities[index]
            )
            if index < len(ordered_quantities)
            else ""
        )

        reason = (
            clean(
                reasons[index]
            )
            if index < len(reasons)
            else ""
        )

        hs_code = (
            clean(
                hs_codes[index]
            )
            if index < len(hs_codes)
            else ""
        )

        item_value = (
            clean(
                values[index]
            )
            if index < len(values)
            else ""
        )

        item_subtotal = (
            quantity * price
        )

        item_tax_amount = (
            item_subtotal
            * item_tax_rate
            / 100
        )

        item_total = (
            item_subtotal
            + item_tax_amount
        )

        item = {

            "description": description,

            "quantity": (
                quantity
                if quantity
                else ""
            ),

            "unit": unit,

            "specification":
                specification,

            "price": (
                round(
                    price,
                    2
                )
                if document_type
                in priced_document_types
                else ""
            ),

            "tax": (
                round(
                    item_tax_rate,
                    2
                )
                if document_type
                in priced_document_types
                else ""
            ),

            "tax_amount": (
                round(
                    item_tax_amount,
                    2
                )
                if document_type
                in priced_document_types
                else ""
            ),

            "total": (
                round(
                    item_total,
                    2
                )
                if (
                    document_type
                    in priced_document_types
                    and (
                        quantity
                        or price
                        or item_tax_rate
                    )
                )
                else ""
            ),

            "condition": condition,

            "weight": weight,

            "ordered_quantity":
                ordered_quantity,

            "reason": reason,

            "hs_code": hs_code,

            "value": item_value
        }

        has_data = any(
            str(value).strip()
            for value in item.values()
            if value is not None
        )

        if has_data:
            items.append(
                item
            )

        if (
            document_type
            in priced_document_types
        ):

            calculated_subtotal += (
                item_subtotal
            )

            calculated_tax += (
                item_tax_amount
            )

    # ========================================================
    # TOTALS
    # ========================================================

    discount = max(
        safe_float(
            request.form.get(
                "discount",
                0
            )
        ),
        0
    )

    subtotal = round(
        calculated_subtotal,
        2
    )

    tax = round(
        calculated_tax,
        2
    )

    grand_total = round(
        max(
            0,
            subtotal
            + tax
            - discount
        ),
        2
    )

    # ========================================================
    # DIRECT AMOUNT
    # ========================================================

    direct_amount = 0.0
    direct_amount_field = ""

    direct_candidates = {

        "PAYMENT_PROOF": [
            "payment_amount",
            "amount_paid",
            "paid_amount",
            "amount",
            "payment_value",
            "proof_amount"
        ],

        "CONTRACT": [
            "contract_value",
            "contract_amount",
            "agreement_value",
            "total_contract_value",
            "amount"
        ]
    }

    for field_name in direct_candidates.get(
        document_type,
        []
    ):

        raw_value = clean(
            request.form.get(
                field_name,
                ""
            )
        )

        if raw_value:

            amount = safe_float(
                raw_value
            )

            if amount > 0:

                direct_amount = amount

                direct_amount_field = (
                    field_name
                )

                break

    if (
        direct_amount > 0
        and grand_total <= 0
    ):

        subtotal = round(
            direct_amount,
            2
        )

        tax = 0.0

        grand_total = round(
            direct_amount,
            2
        )

    # ========================================================
    # DOCUMENT-SPECIFIC DATA
    # ========================================================

    document_specific = {

        "commercial": {

            "customer_reference":
                customer_reference,

            "supplier_reference":
                supplier_reference,

            "purchase_order_number":
                purchase_order_number,

            "quotation_number":
                quotation_number,

            "invoice_number":
                invoice_number,

            "contract_number":
                contract_number,

            "delivery_note_number":
                delivery_note_number,

            "grn_number":
                grn_number,

            "payment_terms":
                payment_terms,

            "payment_method":
                payment_method,

            "bank_details":
                bank_details
        },

        "logistics": {

            "delivery_date":
                delivery_date,

            "expected_delivery_date":
                expected_delivery_date,

            "delivery_address":
                delivery_address,

            "delivery_location":
                delivery_location,

            "carrier_name":
                carrier_name,

            "carrier_contact":
                carrier_contact,

            "vehicle_number":
                vehicle_number,

            "driver_name":
                driver_name,

            "driver_contact":
                driver_contact,

            "waybill_number":
                waybill_number,

            "tracking_number":
                tracking_number,

            "transport_mode":
                transport_mode,

            "place_of_loading":
                place_of_loading,

            "place_of_delivery":
                place_of_delivery
        },

        "trade": {

            "country_of_origin":
                country_of_origin,

            "country_of_destination":
                country_of_destination,

            "port_of_loading":
                port_of_loading,

            "port_of_discharge":
                port_of_discharge,

            "customs_entry_number":
                customs_entry_number,

            "customs_declaration_number":
                customs_declaration_number,

            "importer_of_record":
                importer_of_record,

            "exporter_of_record":
                exporter_of_record,

            "incoterm":
                incoterm,

            "incoterm_location":
                incoterm_location,

            "currency_of_declaration":
                currency_of_declaration,

            "total_gross_weight":
                total_gross_weight,

            "total_net_weight":
                total_net_weight,

            "number_of_packages":
                number_of_packages
        },

        "payment": {

            "payment_amount": (
                round(
                    payment_amount,
                    2
                )
                if payment_amount
                else ""
            ),

            "payment_date":
                payment_date,

            "payment_reference":
                payment_reference,

            "transaction_reference":
                transaction_reference,

            "receipt_number":
                receipt_number,

            "payer_name":
                payer_name,

            "payer_account":
                payer_account,

            "payee_name":
                payee_name,

            "payment_method":
                payment_method,

            "payment_status":
                payment_status
        },

        "tax": {

            "tax_rate": (
                round(
                    tax_rate,
                    2
                )
                if tax_rate
                else ""
            ),

            "tax_registration_number":
                tax_registration_number,

            "tax_point_date":
                tax_point_date
        },

        "contract": {

            "contract_start_date":
                contract_start_date,

            "contract_end_date":
                contract_end_date,

            "contract_value": (
                round(
                    contract_value,
                    2
                )
                if contract_value
                else ""
            ),

            "governing_law":
                governing_law,

            "jurisdiction":
                jurisdiction,

            "termination_terms":
                termination_terms,

            "scope_of_work":
                scope_of_work
        },

        "adjustment": {

            "original_document_number":
                original_document_number,

            "original_document_date":
                original_document_date,

            "adjustment_reason":
                adjustment_reason,

            "adjustment_amount": (
                round(
                    adjustment_amount,
                    2
                )
                if adjustment_amount
                else ""
            )
        },

        "warranty_service": {

            "product_name":
                product_name,

            "serial_number":
                serial_number,

            "model_number":
                model_number,

            "purchase_date":
                purchase_date,

            "warranty_start_date":
                warranty_start_date,

            "warranty_expiry":
                warranty_expiry,

            "service_date":
                service_date,

            "technician":
                technician,

            "complaint":
                complaint,

            "diagnosis":
                diagnosis,

            "work_performed":
                work_performed,

            "parts_replaced":
                parts_replaced
        }
    }

    # ========================================================
    # CAPTURE OTHER FORM FIELDS
    # ========================================================

    excluded_fields = {
        "document_type",
        "document_number",
        "document_date",
        "issue_date",
        "due_date",
        "department",
        "currency",

        "party_name",
        "party_contact",
        "party_email",
        "party_address",
        "party_country",
        "party_tax_number",
        "party_registration_number",

        "supplier_name",
        "supplier_contact",
        "supplier_email",
        "supplier_address",
        "supplier_country",
        "supplier_tax_number",
        "supplier_registration_number",

        "buyer_name",
        "buyer_contact",
        "buyer_email",
        "buyer_address",
        "buyer_country",
        "buyer_tax_number",
        "buyer_registration_number",

        "seller_name",
        "seller_contact",
        "seller_email",
        "seller_address",
        "seller_country",
        "seller_tax_number",
        "seller_registration_number",

        "reference",
        "customer_reference",
        "supplier_reference",
        "purchase_order_number",
        "quotation_number",
        "invoice_number",
        "contract_number",
        "delivery_note_number",
        "grn_number",
        "payment_terms",
        "payment_method",
        "bank_details",

        "delivery_date",
        "expected_delivery_date",
        "delivery_address",
        "delivery_location",
        "carrier_name",
        "carrier_contact",
        "vehicle_number",
        "driver_name",
        "driver_contact",
        "waybill_number",
        "tracking_number",
        "transport_mode",
        "place_of_loading",
        "place_of_delivery",

        "country_of_origin",
        "country_of_destination",
        "port_of_loading",
        "port_of_discharge",
        "customs_entry_number",
        "customs_declaration_number",
        "importer_of_record",
        "exporter_of_record",
        "incoterm",
        "incoterm_location",
        "currency_of_declaration",
        "total_gross_weight",
        "total_net_weight",
        "number_of_packages",

        "payment_amount",
        "amount_paid",
        "paid_amount",
        "amount",
        "payment_value",
        "proof_amount",
        "payment_date",
        "payment_reference",
        "transaction_reference",
        "receipt_number",
        "payer_name",
        "payer_account",
        "payee_name",
        "payment_status",

        "tax_rate",
        "tax_registration_number",
        "tax_point_date",

        "contract_start_date",
        "contract_end_date",
        "contract_value",
        "contract_amount",
        "agreement_value",
        "total_contract_value",
        "governing_law",
        "jurisdiction",
        "termination_terms",
        "scope_of_work",

        "original_document_number",
        "original_document_date",
        "adjustment_reason",
        "adjustment_amount",

        "product_name",
        "serial_number",
        "model_number",
        "purchase_date",
        "warranty_start_date",
        "warranty_expiry",
        "service_date",
        "technician",
        "complaint",
        "diagnosis",
        "work_performed",
        "parts_replaced",

        "prepared_by",
        "approved_by",
        "received_by",
        "accepted_by",
        "authorized_by",

        "notes",
        "terms_conditions",

        "subtotal",
        "tax",
        "discount",
        "grand_total",

        "item_description[]",
        "description[]",
        "item_quantity[]",
        "quantity[]",
        "item_unit[]",
        "unit[]",
        "item_price[]",
        "price[]",
        "item_tax[]",
        "tax[]",
        "item_total[]",
        "item_specification[]",
        "specification[]",
        "item_condition[]",
        "condition[]",
        "item_weight[]",
        "weight[]",
        "ordered_quantity[]",
        "item_reason[]",
        "item_hs_code[]",
        "item_value[]"
    }

    form_data = {}

    for field_name in request.form.keys():

        if field_name in excluded_fields:
            continue

        values_for_field = (
            request.form.getlist(
                field_name
            )
        )

        if len(
            values_for_field
        ) == 1:

            form_data[field_name] = clean(
                values_for_field[0]
            )

        else:

            form_data[field_name] = [
                clean(value)
                for value in values_for_field
            ]

    # ========================================================
    # DOCUMENT OBJECT
    # ========================================================

    document = {

        "document_id":
            document_id,

        "document_number":
            document_number,

        "document_type":
            document_type,

        "document_type_display":
            document_type_raw,

        "document_date":
            document_date,

        "issue_date":
            issue_date,

        "due_date":
            due_date,

        "party": {

            "name":
                party_name,

            "contact":
                party_contact,

            "email":
                party_email,

            "address":
                party_address,

            "country":
                party_country,

            "tax_number":
                party_tax_number,

            "registration_number":
                party_registration_number
        },

        "supplier": {

            "name":
                supplier_name,

            "contact":
                supplier_contact,

            "email":
                supplier_email,

            "address":
                supplier_address,

            "country":
                supplier_country,

            "tax_number":
                supplier_tax_number,

            "registration_number":
                supplier_registration_number
        },

        "buyer": {

            "name":
                buyer_name,

            "contact":
                buyer_contact,

            "email":
                buyer_email,

            "address":
                buyer_address,

            "country":
                buyer_country,

            "tax_number":
                buyer_tax_number,

            "registration_number":
                buyer_registration_number
        },

        "seller": {

            "name":
                seller_name,

            "contact":
                seller_contact,

            "email":
                seller_email,

            "address":
                seller_address,

            "country":
                seller_country,

            "tax_number":
                seller_tax_number,

            "registration_number":
                seller_registration_number
        },

        # ----------------------------------------------------
        # Backward-compatible fields
        # ----------------------------------------------------

        "party_name":
            party_name,

        "party_contact":
            party_contact,

        "party_address":
            party_address,

        "party_tax_number":
            party_tax_number,

        "department":
            department,

        "reference":
            reference,

        "currency":
            currency,

        "items":
            items,

        "subtotal":
            subtotal,

        "tax":
            tax,

        "discount":
            round(
                discount,
                2
            ),

        "grand_total":
            grand_total,

        "direct_amount": (
            round(
                direct_amount,
                2
            )
            if direct_amount > 0
            else ""
        ),

        "direct_amount_field":
            direct_amount_field,

        "document_specific":
            document_specific,

        "notes":
            notes,

        "terms_conditions":
            terms_conditions,

        "prepared_by":
            prepared_by,

        "approved_by":
            approved_by,

        "received_by":
            received_by,

        "accepted_by":
            accepted_by,

        "authorized_by":
            authorized_by,

        "form_data":
            form_data,

        "source":
            "Admin",

        "status":
            "Stored",

        "created_at":
            datetime.now().isoformat()
    }

    # ========================================================
    # LOAD EXISTING STORE
    # ========================================================

    try:

        documents = load_documentation_store(
            tenant_id
        )

    except Exception:

        documents = []

    # ========================================================
    # NORMALIZE EXISTING STORE
    # ========================================================

    if isinstance(
        documents,
        dict
    ):

        documents = documents.get(
            "documents",
            []
        )

    if not isinstance(
        documents,
        list
    ):

        documents = []

    documents = [
        existing_document
        for existing_document in documents
        if isinstance(
            existing_document,
            dict
        )
    ]

    # ========================================================
    # APPEND NEW DOCUMENT
    # ========================================================

    documents.append(
        document
    )

    # ========================================================
    # SAVE STORE
    # ========================================================

    save_documentation_store(
        documents,
        tenant_id
    )

    # ========================================================
    # RETURN TO DOCUMENT STORE
    # ========================================================

    return redirect(
        url_for(
            "admin_dashboard",
            tenant_id=tenant_id
        )
        + "#documentation-store"
    )

# ============================================================
# DOCUMENTATION — VIEW
# ============================================================

@app.route(
    "/admin/<tenant_id>/documentation/<document_id>"
)
def view_documentation(
    tenant_id,
    document_id
):

    # ========================================================
    # TENANT
    # ========================================================

    if not tenant_id:
        return "Tenant missing", 400

    # ========================================================
    # ADMIN SESSION
    # ========================================================

    if not session.get(
        f"admin_{tenant_id}"
    ):

        return redirect(
            url_for(
                "admin_login",
                tenant_id=tenant_id
            )
        )

    # ========================================================
    # LOAD DOCUMENTS
    # ========================================================

    try:

        documents = load_documentation_store(
            tenant_id
        )

    except Exception:

        documents = []

    # ========================================================
    # NORMALIZE STORE
    # ========================================================

    if isinstance(
        documents,
        dict
    ):

        documents = documents.get(
            "documents",
            []
        )

    if not isinstance(
        documents,
        list
    ):

        documents = []

    # ========================================================
    # FIND DOCUMENT
    # ========================================================

    document = next(
        (
            item
            for item in documents
            if (
                isinstance(
                    item,
                    dict
                )
                and str(
                    item.get(
                        "document_id",
                        ""
                    )
                )
                ==
                str(
                    document_id
                )
            )
        ),
        None
    )

    if not document:
        return "Document not found", 404

    
    # ========================================================
    # TENANT CONFIG
    # ========================================================

    tenant_config = (
        load_tenant_config(
            tenant_id
        )
        or {}
    )
    
    # ========================================================
    # LOGO
    # ========================================================

    try:

        logo_file, logo_version = (
            get_tenant_logo(
                tenant_id
            )
        )

    except Exception:

        logo_file = None
        logo_version = ""

    # ========================================================
    # NAVIGATION URLS
    # ========================================================

    documentation_store_url = (
        url_for(
            "admin_dashboard",
            tenant_id=tenant_id
        )
        + "#documentation-store"
    )

    print_url = url_for(
        "print_documentation",
        tenant_id=tenant_id,
        document_id=document_id
    )

    dashboard_url = url_for(
        "admin_dashboard",
        tenant_id=tenant_id
    )

    # ========================================================
    # RENDER
    # ========================================================

    return render_template(

        "document_view.html",

        tenant_id=tenant_id,

        tenant_name=tenant_config.get(
            "name",
            f"Tenant {tenant_id}"
        ),

        current_logo=logo_file,

        version=logo_version,

        document=document,

        # ----------------------------------------------------
        # Navigation
        # ----------------------------------------------------

        documentation_store_url=(
            documentation_store_url
        ),

        dashboard_url=(
            dashboard_url
        ),

        print_url=(
            print_url
        )
    )

# ============================================================
# DOCUMENTATION — PRINT
# ============================================================

@app.route(
    "/admin/<tenant_id>/documentation/<document_id>/print"
)
def print_documentation(
    tenant_id,
    document_id
):

    # ========================================================
    # TENANT
    # ========================================================

    if not tenant_id:
        return "Tenant missing", 400

    # ========================================================
    # ADMIN SESSION
    # ========================================================

    if not session.get(
        f"admin_{tenant_id}"
    ):

        return redirect(
            url_for(
                "admin_login",
                tenant_id=tenant_id
            )
        )

    # ========================================================
    # LOAD DOCUMENTS
    # ========================================================

    try:

        documents = load_documentation_store(
            tenant_id
        )

    except Exception:

        documents = []

    # ========================================================
    # NORMALIZE STORE
    # ========================================================

    if isinstance(
        documents,
        dict
    ):

        documents = documents.get(
            "documents",
            []
        )

    if not isinstance(
        documents,
        list
    ):

        documents = []

    # ========================================================
    # FIND DOCUMENT
    # ========================================================

    document = next(
        (
            item
            for item in documents
            if (
                isinstance(
                    item,
                    dict
                )
                and str(
                    item.get(
                        "document_id",
                        ""
                    )
                )
                == str(
                    document_id
                )
            )
        ),
        None
    )

    if not document:
        return "Document not found", 404

    # ========================================================
    # TENANT CONFIG
    # ========================================================

    tenant_config = (
        load_tenant_config(
            tenant_id
        )
        or {}
    )

    if not isinstance(
        tenant_config,
        dict
    ):
        tenant_config = {}

    # ========================================================
    # LOGO
    # ========================================================

    try:

        logo_file, logo_version = (
            get_tenant_logo(
                tenant_id
            )
        )

    except Exception:

        logo_file = None
        logo_version = ""

    # ========================================================
    # NAVIGATION
    # ========================================================

    documentation_store_url = (
        url_for(
            "admin_dashboard",
            tenant_id=tenant_id
        )
        + "#documentation-store"
    )

    dashboard_url = url_for(
        "admin_dashboard",
        tenant_id=tenant_id
    )

    document_view_url = url_for(
        "view_documentation",
        tenant_id=tenant_id,
        document_id=document_id
    )

    # ========================================================
    # RENDER PRINT PAGE
    # ========================================================

    return render_template(

        "document_print.html",

        tenant_id=tenant_id,

        tenant_name=tenant_config.get(
            "name",
            f"Tenant {tenant_id}"
        ),

        current_logo=logo_file,

        version=logo_version,

        document=document,

        # ----------------------------------------------------
        # Navigation
        # ----------------------------------------------------

        documentation_store_url=(
            documentation_store_url
        ),

        dashboard_url=(
            dashboard_url
        ),

        document_view_url=(
            document_view_url
        )
    )


     
# ============================================================
# AI BUSINESS REPORT
# ============================================================

@app.route("/ai_report")
def ai_report():

    try:

        # ========================================================
        # TENANT
        # ========================================================

        tenant_id = session.get("tenant_id")

        if not tenant_id:
            return "<h2>No tenant in session</h2>"

        # ========================================================
        # PERIOD
        # ========================================================

        period = request.args.get(
            "period",
            "today"
        )

        period = (
            period or ""
        ).strip().lower()

        # Normalize natural-language possessives commonly used in questions.
        # Examples: "this month's", "last week's", "this year's",
        # "last month's", and "this week's".
        period = re.sub(r"\b(this|last|current|previous)\s+(week|month|year)'s\b", r"\1 \2", period)
        period = re.sub(r"\b(this|last|current|previous)\s+(week|month|year)\s+period\b", r"\1 \2", period)
        period = re.sub(r"\bthis month(?:'s)?\b", "this month", period)
        period = re.sub(r"\blast month(?:'s)?\b", "last month", period)
        period = re.sub(r"\bthis week(?:'s)?\b", "this week", period)
        period = re.sub(r"\blast week(?:'s)?\b", "last week", period)
        period = re.sub(r"\bthis year(?:'s)?\b", "this year", period)
        period = re.sub(r"\blast year(?:'s)?\b", "last year", period)
        # A bare possessive such as "month's report" or "year's report"
        # means the current month/year. Explicit "last month's" etc. above
        # remain anchored to their requested period.
        period = re.sub(r"\b(?!(?:this|last|current|previous)\s)(month|week|year)'s\b", r"this \1", period)
        # Ignore a trailing report noun so phrases like "month's report",
        # "last week's report", and "year's report" resolve to their period.
        period = re.sub(r"\s+(?:report|reports|summary)\b.*$", "", period).strip()

        period = re.sub(
            r"[_\-]+",
            " ",
            period
        )

        period = " ".join(
            period.split()
        )

        # ========================================================
        # MONTH MAP
        # ========================================================

        month_map = {
            "january": 1,
            "february": 2,
            "march": 3,
            "april": 4,
            "may": 5,
            "june": 6,
            "july": 7,
            "august": 8,
            "september": 9,
            "october": 10,
            "november": 11,
            "december": 12
        }

        # ========================================================
        # BASIC PERIOD DETECTION
        # ========================================================

        if period == "today":

            period = "today"

        elif period == "yesterday":

            period = "yesterday"

        elif period in [
            "this week",
            "current week"
        ]:

            period = "this week"

        elif period == "last week":

            period = "last week"

        elif period in [
            "this month",
            "current month"
        ]:

            period = "this month"

        elif period == "last month":

            period = "last month"

        elif period in [
            "this year",
            "current year"
        ]:

            period = "this year"

        elif period == "last year":

            period = "last year"

        elif period in [
            "all",
            "all time",
            "alltime"
        ]:

            period = "all"

        # ========================================================
        # WEEKDAYS
        # ========================================================

        elif period in [
            "monday",
            "tuesday",
            "wednesday",
            "thursday",
            "friday",
            "saturday",
            "sunday"
        ]:

            period = period

        # ========================================================
        # WEEKDAY / WEEKEND
        # ========================================================

        elif period == "weekday":

            period = "weekdays"

        elif period == "weekend":

            period = "weekends"

        # ========================================================
        # FULL DATE / YEAR / ISO WEEK NORMALIZATION
        # ========================================================

        else:
            normalized_date = None
            # Accept ordinal day suffixes ("12th April") and flexible commas/spaces.
            # Numeric slash dates use day/month/year, matching the app's Uganda locale.
            raw_period = period.strip().lower()
            raw_period = re.sub(r"\\b(\\d{1,2})(st|nd|rd|th)\\b", r"\\1", raw_period)
            raw_period = re.sub(r"\\s*,\\s*", ", ", raw_period)
            raw_period = re.sub(r"\\s+", " ", raw_period).strip(" ,")
            date_formats = (
                "%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y",
                "%d.%m.%Y", "%d %B %Y", "%d %b %Y", "%d %B, %Y", "%d %b, %Y",
                "%B %d, %Y", "%b %d, %Y", "%B %d %Y", "%b %d %Y"
            )
            for date_format in date_formats:
                try:
                    normalized_date = datetime.strptime(raw_period, date_format).date()
                    break
                except ValueError:
                    continue
            if normalized_date:
                period = f"date:{normalized_date.isoformat()}"
            elif re.fullmatch(r"20\d{2}", period):
                period = f"year:{period}"
            else:
                week_match = re.fullmatch(r"(?:week|wk)\s*(\d{1,2})(?:\s+(20\d{2}))?", period)
                if week_match:
                    week_number = int(week_match.group(1))
                    week_year = int(week_match.group(2) or datetime.now().year)
                    if 1 <= week_number <= 53:
                        period = f"week:{week_year}:{week_number}"

            detected_month = None

            for month_name, month_number in month_map.items():

                if (
                    period == month_name
                    or
                    period == f"this {month_name}"
                    or
                    period == f"current {month_name}"
                    or
                    re.search(
                        rf"\b{month_name}\b",
                        period
                    )
                ):

                    detected_month = month_number

                    break

            if detected_month is not None:

                year_match = re.search(
                    r"\b(20\d{2})\b",
                    period
                )

                if year_match:

                    year = int(
                        year_match.group(1)
                    )

                else:

                    year = datetime.now().year

                period = (
                    f"month:"
                    f"{detected_month}:"
                    f"{year}"
                )

        # ========================================================
        # LOAD DATA
        # ========================================================

        orders = load_orders(
            tenant_id
        ) or []

        expenses = load_json(
            "expenses.json",
            tenant_id,
            []
        ) or []

        # ========================================================
        # SAFE NUMBER
        # ========================================================

        def f(value):

            try:

                return float(
                    value
                )

            except (
                ValueError,
                TypeError
            ):

                return 0.0

        # ========================================================
        # DATE PARSER
        # ========================================================

        def parse_date(ts):

            if not ts:
                return None

            # ----------------------------------------------------
            # ISO FORMAT
            # ----------------------------------------------------

            try:

                return datetime.fromisoformat(
                    str(ts)
                ).date()

            except (
                ValueError,
                TypeError
            ):

                pass

            # ----------------------------------------------------
            # STANDARD DATETIME
            # ----------------------------------------------------

            try:

                return datetime.strptime(
                    str(ts)[:19],
                    "%Y-%m-%d %H:%M:%S"
                ).date()

            except (
                ValueError,
                TypeError
            ):

                pass

            # ----------------------------------------------------
            # UNIX TIMESTAMP
            # ----------------------------------------------------

            try:

                return datetime.fromtimestamp(
                    float(ts)
                ).date()

            except (
                ValueError,
                TypeError,
                OSError
            ):

                return None

        # ========================================================
        # PERIOD FILTER
        # ========================================================

        def matches_period(
            date_obj,
            selected_period
        ):

            if date_obj is None:

                return False

            today = datetime.now().date()

            # ====================================================
            # EXPLICIT DATE / YEAR / ISO WEEK
            # ====================================================
            if selected_period.startswith("date:"):
                try:
                    return date_obj == date.fromisoformat(selected_period.split(":", 1)[1])
                except (ValueError, TypeError):
                    return False

            if selected_period.startswith("year:"):
                try:
                    return date_obj.year == int(selected_period.split(":", 1)[1])
                except (ValueError, TypeError):
                    return False

            if selected_period.startswith("week:"):
                try:
                    _, week_year, week_number = selected_period.split(":")
                    iso = date_obj.isocalendar()
                    return iso.year == int(week_year) and iso.week == int(week_number)
                except (ValueError, TypeError):
                    return False

            # ====================================================
            # ALL TIME
            # ====================================================

            if selected_period in [
                "all",
                "all time",
                "alltime"
            ]:

                return True

            # ====================================================
            # TODAY
            # ====================================================

            if selected_period == "today":

                return (
                    date_obj == today
                )

            # ====================================================
            # YESTERDAY
            # ====================================================

            if selected_period == "yesterday":

                return (
                    date_obj
                    ==
                    today - timedelta(
                        days=1
                    )
                )

            # ====================================================
            # THIS WEEK
            # ====================================================

            if selected_period == "this week":

                start = (
                    today
                    -
                    timedelta(
                        days=today.weekday()
                    )
                )

                return (
                    start
                    <= date_obj
                    <= today
                )

            # ====================================================
            # LAST WEEK
            # ====================================================

            if selected_period == "last week":

                start_this_week = (
                    today
                    -
                    timedelta(
                        days=today.weekday()
                    )
                )

                start_last_week = (
                    start_this_week
                    -
                    timedelta(days=7)
                )

                end_last_week = (
                    start_this_week
                    -
                    timedelta(days=1)
                )

                return (
                    start_last_week
                    <= date_obj
                    <= end_last_week
                )

            # ====================================================
            # THIS MONTH
            # ====================================================

            if selected_period == "this month":

                return (
                    date_obj.month
                    ==
                    today.month
                    and
                    date_obj.year
                    ==
                    today.year
                )

            # ====================================================
            # LAST MONTH
            # ====================================================

            if selected_period == "last month":

                month = today.month - 1

                year = today.year

                if month == 0:

                    month = 12

                    year -= 1

                return (
                    date_obj.month
                    ==
                    month
                    and
                    date_obj.year
                    ==
                    year
                )

            # ====================================================
            # THIS YEAR
            # ====================================================

            if selected_period == "this year":

                return (
                    date_obj.year
                    ==
                    today.year
                )

            # ====================================================
            # LAST YEAR
            # ====================================================

            if selected_period == "last year":

                return (
                    date_obj.year
                    ==
                    today.year - 1
                )

            # ====================================================
            # SPECIFIC MONTH
            # ====================================================

            if selected_period.startswith(
                "month:"
            ):

                try:

                    parts = (
                        selected_period.split(":")
                    )

                    month = int(
                        parts[1]
                    )

                    year = int(
                        parts[2]
                    )

                    return (
                        date_obj.month
                        ==
                        month
                        and
                        date_obj.year
                        ==
                        year
                    )

                except (
                    ValueError,
                    TypeError,
                    IndexError
                ):

                    return False

            # ====================================================
            # LAST N DAYS
            # ====================================================

            m = re.match(
                r"last (\d+) days?",
                selected_period
            )

            if m:

                days = int(
                    m.group(1)
                )

                return (
                    date_obj
                    >=
                    today
                    -
                    timedelta(
                        days=days
                    )
                )

            # ====================================================
            # LAST N WEEKS
            # ====================================================

            m = re.match(
                r"last (\d+) weeks?",
                selected_period
            )

            if m:

                weeks = int(
                    m.group(1)
                )

                return (
                    date_obj
                    >=
                    today
                    -
                    timedelta(
                        weeks=weeks
                    )
                )

            # ====================================================
            # LAST N MONTHS
            # ====================================================

            m = re.match(
                r"last (\d+) months?",
                selected_period
            )

            if m:

                months = int(
                    m.group(1)
                )

                return (
                    date_obj
                    >=
                    today
                    -
                    timedelta(
                        days=months * 30
                    )
                )

            # ====================================================
            # LAST N YEARS
            # ====================================================

            m = re.match(
                r"last (\d+) years?",
                selected_period
            )

            if m:

                years = int(
                    m.group(1)
                )

                return (
                    date_obj
                    >=
                    today
                    -
                    timedelta(
                        days=years * 365
                    )
                )

            # ====================================================
            # CURRENT WEEKDAY
            # ====================================================

            weekday_map = {

                "monday": 0,

                "tuesday": 1,

                "wednesday": 2,

                "thursday": 3,

                "friday": 4,

                "saturday": 5,

                "sunday": 6
            }

            if selected_period in weekday_map:

                start_of_current_week = (
                    today
                    -
                    timedelta(
                        days=today.weekday()
                    )
                )

                target_date = (
                    start_of_current_week
                    +
                    timedelta(
                        days=weekday_map[
                            selected_period
                        ]
                    )
                )

                return (
                    date_obj
                    ==
                    target_date
                )

            # ====================================================
            # WEEKDAYS
            # ====================================================

            if selected_period == "weekdays":

                return (
                    date_obj.weekday()
                    <
                    5
                )

            # ====================================================
            # WEEKENDS
            # ====================================================

            if selected_period == "weekends":

                return (
                    date_obj.weekday()
                    >=
                    5
                )

            return False

        # ========================================================
        # FILTER ORDERS
        # ========================================================

        filtered_orders = []

        for order in orders:

            d = parse_date(
                order.get(
                    "timestamp"
                )
            )

            if (
                d
                and
                matches_period(
                    d,
                    period
                )
            ):

                filtered_orders.append(
                    order
                )

        # ========================================================
        # FILTER EXPENSES
        # ========================================================

        filtered_expenses = []

        for expense in expenses:

            d = parse_date(
                expense.get(
                    "timestamp"
                )
            )

            if (
                d
                and
                matches_period(
                    d,
                    period
                )
            ):

                filtered_expenses.append(
                    expense
                )

        # ========================================================
        # CALCULATIONS
        # ========================================================

        total_revenue = 0.0

        total_expenses = 0.0

        dept_revenue = defaultdict(
            float
        )

        dept_expenses = defaultdict(
            float
        )

        dept_orders = defaultdict(
            list
        )

        dept_expense_rows = defaultdict(
            list
        )

        users_set = set()

        # ========================================================
        # ORDERS
        # ========================================================

        for order in filtered_orders:

            # ----------------------------------------------------
            # USER
            # ----------------------------------------------------

            user = order.get(
                "user_id",
                "unknown"
            )

            users_set.add(
                user
            )

            user_color = get_user_color(
                user
            )

            # ----------------------------------------------------
            # ITEMS
            # ----------------------------------------------------

            items = order.get(
                "items",
                []
            )

            if not isinstance(
                items,
                list
            ):

                items = []

            # ----------------------------------------------------
            # DEPARTMENT ROW TRACKING
            # ----------------------------------------------------

            first_row_by_department = {}

            # ----------------------------------------------------
            # DEPARTMENT STATUSES
            #
            # NEW SYSTEM:
            #
            # {
            #     "kitchen": "Served",
            #     "bar": "Pending"
            # }
            #
            # ----------------------------------------------------

            department_statuses = order.get(
                "department_statuses",
                {}
            )

            if not isinstance(
                department_statuses,
                dict
            ):

                department_statuses = {}

            # ====================================================
            # EACH ITEM
            # ====================================================

            for item in items:

                if not isinstance(
                    item,
                    dict
                ):

                    continue

                # ------------------------------------------------
                # ITEM NAME
                # ------------------------------------------------

                name = item.get(
                    "name",
                    "unknown"
                )

                # ------------------------------------------------
                # QUANTITY
                # ------------------------------------------------

                qty = f(
                    item.get(
                        "qty",
                        0
                    )
                )

                # ------------------------------------------------
                # PRICE
                # ------------------------------------------------

                price = f(
                    item.get(
                        "price",
                        0
                    )
                )

                # ------------------------------------------------
                # VALUATION METHOD
                # ------------------------------------------------

                valuation_method = item.get(
                    "valuation_method",
                    ""
                )

                # ------------------------------------------------
                # LINE TOTAL
                # ------------------------------------------------

                line_total = (
                    qty * price
                )

                # ------------------------------------------------
                # PAID
                # ------------------------------------------------

                paid = f(
                    item.get(
                        "paid",
                        0
                    )
                )

                # ------------------------------------------------
                # BALANCE
                # ------------------------------------------------

                balance = max(
                    line_total - paid,
                    0
                )

                # =================================================
                # ITEM DEPARTMENT
                # =================================================

                dept = normalize_dept(
                    item.get(
                        "department"
                    )
                    or
                    order.get(
                        "department"
                    )
                    or
                    "general"
                )

                # =================================================
                # DEPARTMENT-SPECIFIC STATUS
                #
                # THIS IS THE IMPORTANT FIX.
                #
                # The AI report now checks:
                #
                # order["department_statuses"][dept]
                #
                # instead of blindly using:
                #
                # order["status"]
                #
                # =================================================

                department_status = (
                    department_statuses.get(
                        dept
                    )
                )

                # -------------------------------------------------
                # Compatibility with older orders
                # -------------------------------------------------

                if department_status is None:

                    department_status = order.get(
                        "status",
                        "Pending"
                    )

                department_status = str(
                    department_status
                    or
                    "Pending"
                ).strip().lower()

                # =================================================
                # STATUS HTML
                # =================================================

                if department_status == "served":

                    status_html = (
                        "<span "
                        "style='background:#4CAF50;"
                        "color:white;"
                        "padding:4px 10px;"
                        "border-radius:12px;"
                        "font-weight:bold;'>"
                        "Served"
                        "</span>"
                    )

                else:

                    status_html = (
                        "<span "
                        "style='background:#ff9800;"
                        "color:white;"
                        "padding:4px 10px;"
                        "border-radius:12px;"
                        "font-weight:bold;'>"
                        "Pending"
                        "</span>"
                    )

                # =================================================
                # REVENUE
                # =================================================

                total_revenue += paid

                dept_revenue[
                    dept
                ] += paid

                # =================================================
                # FIRST ROW FOR DEPARTMENT
                # =================================================

                first_row = not (
                    first_row_by_department.get(
                        dept,
                        False
                    )
                )

                first_row_by_department[
                    dept
                ] = True

                # =================================================
                # STATUS CELL
                # =================================================

                status_cell = (

                    f"<td>{status_html}</td>"

                    if first_row

                    else

                    "<td></td>"
                )

                # =================================================
                # SALESMAN CELL
                # =================================================

                salesman_cell = (

                    f"<td class='ai-salesman' style='font-weight:bold;"
                    f"color:{user_color};background-color:{user_color}18;"
                    f"border-left:5px solid {user_color};padding:6px 9px;"
                    f"white-space:nowrap'>"
                    f"{user}"
                    f"</td>"

                    if first_row

                    else

                    "<td></td>"
                )

                # =================================================
                # CUSTOMER
                # =================================================

                customer = order.get(
                    "customer_name",
                    "Unknown"
                )

                customer_cell = (

                    f"<td style='font-weight:bold'>"
                    f"{customer}"
                    f"</td>"

                    if first_row

                    else

                    "<td></td>"
                )

                # =================================================
                # ADD ORDER ROW
                # =================================================

                dept_orders[
                    dept
                ].append(

                    f"""
                    <tr
                        style="
                            border-left:
                            6px solid
                            {user_color}
                        "
                    >

                        {status_cell}

                        {salesman_cell}

                        {customer_cell}

                        <td>
                            {name}
                        </td>

                        <td>
                            {valuation_method}
                        </td>

                        <td>
                            {qty}
                        </td>

                        <td>
                            {price:.2f}
                        </td>

                        <td
                            style="
                                color:green;
                                font-weight:bold
                            "
                        >
                            {line_total:.2f}
                        </td>

                        <td class="ai-paid-amount"
                            style="color:#16803c;font-weight:bold">
                            {paid:.2f}
                        </td>

                        <td class="ai-balance-amount"
                            style="color:#c62828;font-weight:bold">
                            {balance:.2f}
                        </td>

                    </tr>
                    """
                )

        # ========================================================
        # EXPENSES
        # ========================================================

        for exp in filtered_expenses:

            if not isinstance(
                exp,
                dict
            ):

                continue

            dept = normalize_dept(
                exp.get(
                    "department"
                )
            )

            cost = f(
                exp.get(
                    "cost",
                    0
                )
            )

            total_expenses += cost

            dept_expenses[
                dept
            ] += cost

            dept_expense_rows[
                dept
            ].append(

                f"""
                <tr>

                    <td>
                        {exp.get(
                            'item',
                            ''
                        )}
                    </td>

                    <td>
                        {cost:.2f}
                    </td>

                </tr>
                """
            )

        # ========================================================
        # NET REVENUE
        # ========================================================

        net_revenue = (
            total_revenue
            -
            total_expenses
        )

        # ========================================================
        # REPORT STYLE
        # ========================================================

        style = """

        <style>

            body {

                font-family:
                    Arial,
                    sans-serif;

                padding:
                    20px;

                background:
                    #f4f6f9;

                color:
                    #222;
            }

            h1 {

                margin-bottom:
                    25px;
            }

            table {

                width:
                    100%;

                border-collapse:
                    collapse;

                background:
                    white;

                margin-bottom:
                    20px;
            }

            /* AI report data tables stay readable instead of squeezing
               ten columns into the visible panel. The report panel scrolls. */
            #ai_output table.ai-orders-table,
            .ai-report-content table.ai-orders-table {
                width: 1180px !important;
                min-width: 1180px !important;
                max-width: none !important;
                table-layout: fixed !important;
            }

            .ai-orders-table th,
            .ai-orders-table td {
                box-sizing: border-box;
                padding: 9px 10px;
                line-height: 1.4;
                vertical-align: top;
                white-space: normal;
                overflow-wrap: break-word;
                word-break: normal;
            }

            .ai-orders-table th:nth-child(1) { width: 100px; }
            .ai-orders-table th:nth-child(2) { width: 115px; }
            .ai-orders-table th:nth-child(3) { width: 135px; }
            .ai-orders-table th:nth-child(4) { width: 125px; }
            .ai-orders-table th:nth-child(5) { width: 145px; }
            .ai-orders-table th:nth-child(6) { width: 80px; }
            .ai-orders-table th:nth-child(7) { width: 105px; }
            .ai-orders-table th:nth-child(8) { width: 115px; }
            .ai-orders-table th:nth-child(9) { width: 115px; }
            .ai-orders-table th:nth-child(10) { width: 105px; }

            .ai-orders-table td:nth-child(1),
            .ai-orders-table td:nth-child(6),
            .ai-orders-table td:nth-child(7),
            .ai-orders-table td:nth-child(8),
            .ai-orders-table td:nth-child(9),
            .ai-orders-table td:nth-child(10) {
                white-space: nowrap;
            }

            .ai-orders-table td.ai-paid-amount {
                color: #16803c !important;
                font-weight: 700;
                white-space: nowrap;
            }

            .ai-orders-table td.ai-balance-amount {
                color: #c62828 !important;
                font-weight: 700;
                white-space: nowrap;
            }

            .ai-orders-table td.ai-salesman {
                font-weight: 700;
                white-space: nowrap;
            }

            th {

                background:
                    #1a73e8;

                color:
                    white;

                padding:
                    10px;

                text-align:
                    left;
            }

            td {

                padding:
                    10px;

                border-bottom:
                    1px solid #eee;
            }

            tr:hover {

                background:
                    #f8f9fa;
            }

            hr {

                margin:
                    35px 0;

                border:
                    0;

                border-top:
                    2px solid #ddd;
            }

        </style>

        """

        # ========================================================
        # REPORT HEADER
        # ========================================================

        html = f"""

        {style}

        <h1>
            AI BUSINESS REPORT
            ({period.upper()})
        </h1>

        <h2>
            Summary
        </h2>

        <table>

            <tr>

                <th>
                    Revenue
                </th>

                <th>
                    Expenses
                </th>

                <th>
                    Net Revenue
                </th>

            </tr>

            <tr>

                <td>
                    {total_revenue:.2f}
                </td>

                <td>
                    {total_expenses:.2f}
                </td>

                <td>
                    {net_revenue:.2f}
                </td>

            </tr>

        </table>

        """

        # ========================================================
        # DEPARTMENT REPORTS
        # ========================================================

        departments = (
            set(
                dept_revenue.keys()
            )
            |
            set(
                dept_expenses.keys()
            )
        )

        for dept in sorted(
            departments
        ):

            dept_net_revenue = (
                dept_revenue[dept]
                -
                dept_expenses[dept]
            )

            html += f"""

            <hr>

            <h2>
                {dept}
            </h2>

            <h3>
                Orders
            </h3>

            <table class="ai-orders-table">

                <tr>

                    <th>
                        Status
                    </th>

                    <th>
                        Salesman
                    </th>

                    <th>
                        Customer
                    </th>

                    <th>
                        Item
                    </th>

                    <th>
                        Valuation Method
                    </th>

                    <th>
                        Quantity
                    </th>

                    <th>
                        Unit Price
                    </th>

                    <th>
                        Total Cost
                    </th>

                    <th>
                        Amount Paid
                    </th>

                    <th>
                        Balance
                    </th>

                </tr>

                {
                    ''.join(
                        dept_orders[dept]
                    )
                    or
                    "<tr>"
                    "<td colspan='10'>"
                    "No orders"
                    "</td>"
                    "</tr>"
                }

            </table>

            <h3>
                Expenses
            </h3>

            <table>

                <tr>

                    <th>
                        Item
                    </th>

                    <th>
                        Total Cost
                    </th>

                </tr>

                {
                    ''.join(
                        dept_expense_rows[dept]
                    )
                    or
                    "<tr>"
                    "<td colspan='2'>"
                    "No expenses"
                    "</td>"
                    "</tr>"
                }

            </table>

            <h3>
                Actual Revenue:
                {dept_revenue[dept]:.2f}
            </h3>

            <h3>
                Net Revenue:
                {dept_net_revenue:.2f}
            </h3>

            """

        # ========================================================
        # SALESMEN
        # ========================================================

        html += """

        <hr>

        <h3>
            Salesmen
        </h3>

        <table>

            <tr>

                <th>
                    User
                </th>

                <th>
                    Color
                </th>

            </tr>

        """

        for user in sorted(
            users_set
        ):

            color = get_user_color(
                user
            )

            html += (

                f"<tr>"

                f"<td "
                f"style='color:{color}'>"
                f"{user}"
                f"</td>"

                f"<td style='text-align:center;vertical-align:middle'>"
                f"<span title='User color {color}' aria-label='User color' "
                f"style='display:inline-block;width:42px;height:22px;"
                f"background-color:{color};border:1px solid #64748b;"
                f"border-radius:5px;vertical-align:middle;'></span>"
                f"</td>"

                f"</tr>"
            )

        html += """

        </table>

        """

        # ========================================================
        # RETURN REPORT
        # ========================================================

        return html

    except Exception:

        import traceback

        return (
            "<pre>"
            f"{traceback.format_exc()}"
            "</pre>"
        )





@app.route("/<tenant_id>")
def home(tenant_id):

    tenant_config = load_tenant_config(tenant_id)

    # ============================================================
    # MENU
    # ============================================================

    raw_menu = load_menu_items(tenant_id)

    menu_items = normalize_menu(
        raw_menu
    )

    # ============================================================
    # STOCK
    # ============================================================

    stock = load_stock_items(
        tenant_id
    )

    if not isinstance(stock, list):
        stock = []

    # ============================================================
    # BUILD STOCK LOOKUP
    #
    # We calculate total remaining stock for each item
    # across all batches.
    # ============================================================

    stock_lookup = {}

    for stock_item in stock:

        if stock_item.get(
            "deleted",
            False
        ):
            continue

        stock_name = str(
            stock_item.get(
                "name",
                ""
            )
        ).strip().lower()

        if not stock_name:
            continue

        remaining_qty = stock_item.get(
            "remaining_qty",
            0
        )

        initial_quantity = stock_item.get(
            "initial_quantity",
            0
        )

        try:
            remaining_qty = float(
                remaining_qty
            )
        except (
            ValueError,
            TypeError
        ):
            remaining_qty = 0

        try:
            initial_quantity = float(
                initial_quantity
            )
        except (
            ValueError,
            TypeError
        ):
            initial_quantity = 0

        if stock_name not in stock_lookup:

            stock_lookup[stock_name] = {
                "remaining_qty": 0,
                "initial_quantity": 0
            }

        stock_lookup[stock_name][
            "remaining_qty"
        ] += remaining_qty

        stock_lookup[stock_name][
            "initial_quantity"
        ] += initial_quantity

    # ============================================================
    # ADD STOCK INFORMATION TO MENU ITEMS
    # ============================================================

    for name, item in menu_items.items():

        stock_name = str(
            name
        ).strip().lower()

        stock_info = stock_lookup.get(
            stock_name,
            {
                "remaining_qty": 0,
                "initial_quantity": 0
            }
        )

        item[
            "remaining_qty"
        ] = stock_info[
            "remaining_qty"
        ]

        item[
            "initial_quantity"
        ] = stock_info[
            "initial_quantity"
        ]

        item[
            "stock_status"
        ] = get_stock_status(
            item
        )

    # ============================================================
    # DEPARTMENTS
    # ============================================================

    departments = load_departments(
        tenant_id
    ) or {}

    department_list = list(
        departments.keys()
    )

    # ============================================================
    # ZONES
    # ============================================================

    zones = load_zones(
        tenant_id
    )

    # ============================================================
    # LOGO
    # ============================================================

    logo_file, logo_version = get_tenant_logo(
        tenant_id
    )

    print(
        "CURRENT LOGO:",
        logo_file
    )

    # ============================================================
    # BUILD DEPARTMENT MAP
    # ============================================================

    dept_menu_map = {}

    for name, item in menu_items.items():

        dept = (
            item.get(
                "department"
            )
            or "general"
        ).lower()

        if dept not in dept_menu_map:

            dept_menu_map[
                dept
            ] = {}

        dept_menu_map[
            dept
        ][name] = item

    # ============================================================
    # STOCK WARNING FROM PREVIOUS ORDER ATTEMPT
    # ============================================================

    stock_warning = session.pop(
        "stock_warning",
        None
    )

    # ============================================================
    # RENDER MENU
    # ============================================================

    return render_template(

        "menu.html",

        tenant_name=tenant_config.get(
            "name",
            "Tenant"
        ),

        tenant_primary_color=
            tenant_config.get(
                "primary_color"
            ),

        tenant_primary_hover=
            tenant_config.get(
                "primary_hover"
            ),

        tenant_bg_color=
            tenant_config.get(
                "bg_color"
            ),

        current_logo=logo_file,

        logo_version=logo_version,

        departments=departments,

        department_list=department_list,

        zones=zones,

        dept_menu_map=dept_menu_map,

        stock_warning=stock_warning,

        tenant_id=tenant_id,

        can_switch_workspace=session.get("multi_access", False)

    )





@app.route("/get_menu/<tenant_id>/<department>")
def get_menu_by_department(tenant_id, department):

    menu = normalize_menu(load_menu_items(tenant_id))

    # OPTIONAL: if you later tag items by department
    filtered = {
        name: item for name, item in menu.items()
        if item.get("department", "").lower() == department.lower()
    } if any("department" in i for i in menu.values()) else menu

    return jsonify(filtered)



@app.route("/workspace/<tenant_id>")
def workspace(tenant_id):
    """Let authenticated multi-area users choose an allowed workspace."""
    if session.get("tenant_id") != tenant_id:
        return redirect(url_for("gateway", tenant_id=tenant_id))

    users = load_users(tenant_id)
    user = users.get(session.get("user_id", "")) if isinstance(users, dict) else None
    if not isinstance(user, dict):
        return redirect(url_for("gateway", tenant_id=tenant_id))

    all_departments = load_departments(tenant_id)
    if not isinstance(all_departments, dict):
        all_departments = {}
    allowed_departments = user.get("departments", [])
    if not isinstance(allowed_departments, list):
        allowed_departments = []
    department_lookup = {
        str(name).strip().lower(): str(name).strip().lower()
        for name in all_departments
    }
    department_names = list(department_lookup.values()) if "all" in allowed_departments else list(dict.fromkeys(
        department_lookup[name.strip().lower()]
        for name in allowed_departments
        if isinstance(name, str) and name.strip().lower() in department_lookup
    ))

    selected_area = request.args.get("area", "")
    selected_department = request.args.get("department", "").strip().lower()
    if selected_area == "department" and selected_department in department_names:
        session["role"] = "department"
        session[f"department_logged_in_{tenant_id}"] = True
        session[f"department_name_{tenant_id}"] = selected_department
        session["current_department"] = selected_department
        return redirect(url_for("department_dashboard", tenant_id=tenant_id))

    config = load_tenant_config(tenant_id)
    return render_template(
        "workspace.html",
        tenant_id=tenant_id,
        tenant_name=config.get("name", "Business"),
        access="department",
        departments=department_names,
        current_logo=get_tenant_logo(tenant_id)[0],
    )


@app.route("/")
def root_redirect():
    return redirect(url_for("gateway"))


@app.after_request
def add_operation_feedback(response):
    redirect_path = urllib.parse.urlsplit(response.location or "").path.lower()
    if (
        request.method == "POST"
        and response.status_code in (301, 302, 303, 307, 308)
        and not session.get("_flashes")
        and request.endpoint != "gateway"
        and not any(
            path_part in redirect_path
            for path_part in ("/gateway", "/login", "admin_login")
        )
    ):
        flash("Operation completed successfully.", "success")
    return response


@app.route("/gateway", methods=["GET", "POST"])
def gateway():

    # A single sign-in form resolves the destination from the credentials.
    # Existing role-specific URLs redirect here, so users never choose a role.
    requested_tenant_id = (request.values.get("tenant_id") or request.values.get("workspace_code") or "").strip().upper()
    requested_destination = (request.values.get("destination") or "").strip().lower()
    management_login = requested_destination == "management"
    setup_expires = request.values.get("setup_expires", "")
    setup_signature = request.values.get("setup_signature", "")
    setup_mode = valid_workspace_setup_claim(requested_tenant_id, setup_expires, setup_signature)

    def render_unified_login(error=None):
        config = {}
        logo_file = None
        if requested_tenant_id:
            try:
                init_database(requested_tenant_id)
                config = load_tenant_config(requested_tenant_id)
                logo_file, _ = get_tenant_logo(requested_tenant_id)
            except WebsiteWorkspaceError as exc:
                error = error or str(exc)
            except Exception:
                app.logger.exception("Sellence could not connect to the Website-managed workspace database.")
                error = error or "The workspace database could not be reached. Check its connection settings in YourSaaSLord Website."
        return render_template(
            "gateway.html",
            error=error,
            tenant_id=requested_tenant_id,
            tenant_name=config.get("name", "") if isinstance(config, dict) else "",
            tenant_logo=logo_file,
            tenant_logo_url=(url_for("static", filename=logo_file) if logo_file else None),
            tenant_bg_color=config.get("bg_color", "#f9f9f9") if isinstance(config, dict) else "#f9f9f9",
            tenant_primary_color=config.get("primary_color", "#4CAF50") if isinstance(config, dict) else "#4CAF50",
            tenant_primary_hover=config.get("primary_hover", "#45a049") if isinstance(config, dict) else "#45a049",
            setup_mode=setup_mode,
            setup_expires=setup_expires if setup_mode else "",
            setup_signature=setup_signature if setup_mode else "",
            destination="management" if management_login else "",
        )

    if request.method == "GET":
        return render_unified_login()

    tenant_id = requested_tenant_id
    username = (request.form.get("username") or "").strip()
    password = request.form.get("password") or ""
    if not tenant_id or not username or not password:
        return render_unified_login("Business ID, username, and password are required.")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{2,31}", tenant_id):
        return render_unified_login("Invalid Business ID.")

    tenant_id = _validate_tenant_id(tenant_id)
    setup_expires = request.form.get("setup_expires", "")
    setup_signature = request.form.get("setup_signature", "")
    setup_mode = valid_workspace_setup_claim(tenant_id, setup_expires, setup_signature)
    try:
        init_database(tenant_id)
        admin_users = load_json("users.json", tenant_id, {})
    except WebsiteWorkspaceError as exc:
        return render_unified_login(str(exc))
    except Exception:
        app.logger.exception("Sellence could not initialize the Website-managed workspace database.")
        return render_unified_login("The workspace database could not be reached. Check its connection settings in YourSaaSLord Website.")

    # Only a signed launch from the Website can create the first administrator.
    if not admin_users and not load_users(tenant_id) and not load_departments(tenant_id):
        if not setup_mode:
            return render_unified_login("Open this workspace from YourSaaSLord Website to complete its first-time setup.")
        if len(password) < 12:
            return render_unified_login("Choose an initial administrator password with at least 12 characters.")
        if not username:
            return render_unified_login("Enter a username for the initial administrator.")
        admin_users = {username: {"password": generate_password_hash(password), "role": "admin"}}
        save_json(admin_users, "users.json", tenant_id)

    admin = admin_users.get(username) if isinstance(admin_users, dict) else None
    admin_password_hash = admin.get("password") if isinstance(admin, dict) and admin.get("role", "admin") == "admin" else None

    # Compatibility: older administrator provisioning stored username -> password
    # hash in admin_credentials.json, while the unified gateway uses users.json.
    # Check that legacy store only when the newer users.json record did not match.
    if not verify_stored_password(admin_password_hash, password):
        legacy_admins = load_admin_credentials(tenant_id)
        legacy_hash = legacy_admins.get(username) if isinstance(legacy_admins, dict) else None
        if verify_stored_password(legacy_hash, password):
            admin_password_hash = legacy_hash

    if verify_stored_password(admin_password_hash, password):
        session.update({"tenant_id": tenant_id, "role": "admin", "user_id": username})
        session[f"admin_{tenant_id}"] = True
        session[f"admin_user_{tenant_id}"] = username
        return redirect(url_for("admin_dashboard", tenant_id=tenant_id))

    assistants = load_users(tenant_id)
    assistant = assistants.get(username) if isinstance(assistants, dict) else None
    if isinstance(assistant, dict) and verify_stored_password(assistant.get("password"), password):
        allowed_departments = assistant.get("departments", [])
        if not isinstance(allowed_departments, list):
            allowed_departments = []
        if not allowed_departments:
            return render_unified_login("This account has no department access. Contact your administrator.")
        available_departments = load_departments(tenant_id)
        if not isinstance(available_departments, dict):
            available_departments = {}
        department_lookup = {
            str(name).strip().lower(): str(name).strip().lower()
            for name in available_departments
        }
        if "all" in allowed_departments:
            allowed_departments = list(department_lookup.values())
        else:
            allowed_departments = list(dict.fromkeys(
                department_lookup[name.strip().lower()]
                for name in allowed_departments
                if isinstance(name, str) and name.strip().lower() in department_lookup
            ))
        if not allowed_departments:
            return render_unified_login("This account has no active department access. Contact your administrator.")
        session.update({"tenant_id": tenant_id, "role": "department", "user_id": username})
        session["multi_access"] = False
        session["user_departments"] = allowed_departments
        if len(allowed_departments) == 1:
            department = allowed_departments[0]
            session[f"department_logged_in_{tenant_id}"] = True
            session[f"department_name_{tenant_id}"] = department
            session["current_department"] = department
            return redirect(url_for("department_dashboard", tenant_id=tenant_id))
        return redirect(url_for("workspace", tenant_id=tenant_id))

    departments = load_departments(tenant_id)
    department = departments.get(username.lower()) if isinstance(departments, dict) else None
    if isinstance(department, dict) and verify_stored_password(department.get("password"), password):
        session.update({"tenant_id": tenant_id, "role": "department", "user_id": username})
        session[f"department_logged_in_{tenant_id}"] = True
        session[f"department_name_{tenant_id}"] = username.lower()
        session["current_department"] = username.lower()
        return redirect(url_for("department_dashboard", tenant_id=tenant_id))

    return render_unified_login("Invalid username or password.")

    # ============================================================
    # DEFAULT GATEWAY BRANDING
    #
    # Used when NO Business ID has been entered yet.
    #
    # The first gateway page is therefore generic.
    # ============================================================

    default_branding = {
        "tenant_id": "",
        "tenant_name": "SmartService",
        "tenant_logo": None,
        "tenant_logo_url": None,
        "tenant_bg_color": "#f9f9f9",
        "tenant_primary_color": "#4CAF50",
        "tenant_primary_hover": "#45a049"
    }

    # ============================================================
    # GET
    #
    # Initial gateway:
    # No Business ID yet.
    # Therefore show generic branding.
    # ============================================================

    if request.method == "GET":

        return render_template(
            "gateway.html",
            error=None,
            **default_branding
        )

    # ============================================================
    # POST
    # ============================================================

    role = request.form.get(
        "role",
        ""
    ).strip().lower()

    tenant_id = request.form.get(
        "tenant_id",
        ""
    ).strip()

    user_id = request.form.get(
        "user_id",
        ""
    ).strip()

    # ============================================================
    # BUSINESS ID NOT ENTERED
    #
    # No tenant can be identified yet, so keep generic branding.
    # ============================================================

    if not tenant_id:

        return render_template(
            "gateway.html",
            error="Business ID is required",
            **default_branding
        )

    # ============================================================
    # NORMALIZE TENANT ID
    # ============================================================

    tenant_id = tenant_id.strip()

    # ============================================================
    # LOAD TENANT CONFIGURATION
    # ============================================================

    tenant_config = load_tenant_config(
        tenant_id
    )

    # ============================================================
    # INVALID / MISSING TENANT CONFIG
    # ============================================================

    if not isinstance(
        tenant_config,
        dict
    ):

        tenant_config = {
            "name": f"Tenant {tenant_id}",
            "primary_color": "#4CAF50",
            "primary_hover": "#45a049",
            "bg_color": "#f9f9f9"
        }

    # ============================================================
    # TENANT NAME
    # ============================================================

    tenant_name = tenant_config.get(
        "name",
        f"Tenant {tenant_id}"
    )

    # ============================================================
    # TENANT COLORS
    # ============================================================

    tenant_bg_color = tenant_config.get(
        "bg_color",
        "#f9f9f9"
    )

    tenant_primary_color = tenant_config.get(
        "primary_color",
        "#4CAF50"
    )

    tenant_primary_hover = tenant_config.get(
        "primary_hover",
        "#45a049"
    )

    # ============================================================
    # FIND TENANT LOGO
    #
    # IMPORTANT:
    #
    # Logo is physically stored here:
    #
    # static/
    #     tenants/
    #         me/
    #             logo.png
    #
    # Therefore we DO NOT use tenant_files here.
    #
    # We simply build:
    #
    # /static/tenants/me/logo.png
    #
    # ============================================================

    tenant_logo = None
    tenant_logo_url = None

    tenant_folder = os.path.join(
        app.static_folder,
        "tenants",
        tenant_id
    )

    # ============================================================
    # SEARCH FOR logo.*
    # ============================================================

    if os.path.isdir(
        tenant_folder
    ):

        try:

            for filename in os.listdir(
                tenant_folder
            ):

                if filename.lower().startswith(
                    "logo."
                ):

                    tenant_logo = filename

                    # ------------------------------------------------
                    # IMPORTANT:
                    #
                    # This is a STATIC file.
                    #
                    # DO NOT use:
                    #
                    # url_for("tenant_files", ...)
                    #
                    # ------------------------------------------------

                    tenant_logo_url = url_for(
                        "static",
                        filename=(
                            f"tenants/"
                            f"{tenant_id}/"
                            f"{filename}"
                        )
                    )

                    break

        except OSError as e:

            print(
                f"ERROR reading tenant logo "
                f"folder for {tenant_id}: {e}"
            )

    # ============================================================
    # DEBUG
    # ============================================================

    print(
        "========================================"
    )

    print(
        "GATEWAY TENANT"
    )

    print(
        "Business ID:",
        tenant_id
    )

    print(
        "Tenant name:",
        tenant_name
    )

    print(
        "Tenant folder:",
        tenant_folder
    )

    print(
        "Tenant logo:",
        tenant_logo
    )

    print(
        "Tenant logo URL:",
        tenant_logo_url
    )

    print(
        "Background:",
        tenant_bg_color
    )

    print(
        "========================================"
    )

    # ============================================================
    # COMMON TENANT BRANDING
    #
    # From this point onward, the gateway is tenant-branded.
    # ============================================================

    gateway_data = {
        "tenant_id": tenant_id,
        "tenant_name": tenant_name,
        "tenant_logo": tenant_logo,
        "tenant_logo_url": tenant_logo_url,
        "tenant_bg_color": tenant_bg_color,
        "tenant_primary_color": tenant_primary_color,
        "tenant_primary_hover": tenant_primary_hover
    }

    # ============================================================
    # VALIDATE ROLE
    # ============================================================

    if role not in [
        "admin",
        "department",
        "customer"
    ]:

        return render_template(
            "gateway.html",
            error="Invalid role selected",
            **gateway_data
        )

    # ============================================================
    # LOAD USERS
    # ============================================================

    allowed_users = load_users(
        tenant_id
    )

    # Safety
    if not isinstance(
        allowed_users,
        dict
    ):

        allowed_users = {}

    # ============================================================
    # FIRST-TIME TENANT
    # ============================================================

    first_time = (
        len(allowed_users) == 0
    )

    # ============================================================
    # FIRST-TIME SAFETY
    #
    # Only admin can initialize a new tenant.
    # ============================================================

    if first_time and role != "admin":

        return render_template(
            "gateway.html",
            error=(
                "System not initialized. "
                "Please login as admin first."
            ),
            **gateway_data
        )

    # ============================================================
    # CUSTOMER / DEPARTMENT USER VALIDATION
    # ============================================================

    if role in [
        "customer",
        "department"
    ]:

        user = allowed_users.get(
            user_id
        )

        # --------------------------------------------------------
        # USER DOES NOT EXIST
        # --------------------------------------------------------

        if not user:

            return render_template(
                "gateway.html",
                error=(
                    "Access denied: "
                    "User ID not registered"
                ),
                **gateway_data
            )

        # --------------------------------------------------------
        # ACCESS
        # --------------------------------------------------------

        access = user.get(
            "access",
            ""
        )

        if not isinstance(
            access,
            str
        ):

            access = ""

        access = access.strip().lower()

        # ========================================================
        # CUSTOMER
        # ========================================================

        if role == "customer":

            if access not in [
                "customer",
                "both"
            ]:

                return render_template(
                    "gateway.html",
                    error=(
                        "You are not allowed "
                        "to access customer area"
                    ),
                    **gateway_data
                )

        # ========================================================
        # DEPARTMENT
        # ========================================================

        if role == "department":

            if access not in [
                "department",
                "both"
            ]:

                return render_template(
                    "gateway.html",
                    error=(
                        "You are not allowed "
                        "to access department area"
                    ),
                    **gateway_data
                )

            # ----------------------------------------------------
            # SAVE DEPARTMENT ACCESS
            # ----------------------------------------------------

            session["user_departments"] = user.get(
                "departments",
                []
            )

    # ============================================================
    # SAVE TENANT SESSION
    # ============================================================

    session["tenant_id"] = tenant_id

    session["role"] = role

    # ============================================================
    # SAVE USER ID
    # ============================================================

    if user_id:

        session["user_id"] = user_id

    else:

        session.pop(
            "user_id",
            None
        )

    # ============================================================
    # ROUTING
    # ============================================================

    # ------------------------------------------------------------
    # ADMIN
    # ------------------------------------------------------------

    if role == "admin":

        return redirect(
            url_for(
                "admin_login",
                tenant_id=tenant_id
            )
        )

    # ------------------------------------------------------------
    # DEPARTMENT
    # ------------------------------------------------------------

    if role == "department":

        return redirect(
            url_for(
                "department_login",
                tenant_id=tenant_id
            )
        )

    # ------------------------------------------------------------
    # CUSTOMER
    # ------------------------------------------------------------

    if role == "customer":

        return redirect(
            url_for(
                "home",
                tenant_id=tenant_id
            )
        )

    # ============================================================
    # FALLBACK
    # ============================================================

    return render_template(
        "gateway.html",
        error="Unable to determine login destination",
        **gateway_data
    )



@app.route("/admin/<tenant_id>/login", methods=["GET", "POST"])
def admin_login(tenant_id):
    """Compatibility route: send legacy admin-login URLs to the unified gateway."""
    return redirect(url_for("gateway", tenant_id=tenant_id, destination="management"))


# ADMIN DASHBOARD
# ============================================================

# ============================================================
# ADMIN DASHBOARD
# ============================================================

@app.route("/admin/<tenant_id>/dashboard")
def admin_dashboard(tenant_id):

    # ========================================================
    # TENANT VALIDATION
    # ========================================================

    if not tenant_id:
        return "Tenant missing", 400

    # ========================================================
    # ADMIN SESSION CHECK
    # ========================================================

    if not session.get(f"admin_{tenant_id}"):
        return redirect(
            url_for(
                "admin_login",
                tenant_id=tenant_id
            )
        )

    # ========================================================
    # TENANT CONFIGURATION
    # ========================================================

    tenant_config = load_tenant_config(
        tenant_id
    ) or {}

    if not isinstance(tenant_config, dict):
        tenant_config = {}

    # ========================================================
    # MENU
    # ========================================================

    raw_menu = load_menu_items(
        tenant_id
    )

    menu_items = normalize_menu(
        raw_menu
    )

    if not isinstance(menu_items, dict):
        menu_items = {}

    # ========================================================
    # ZONES
    # ========================================================

    zones = load_zones(
        tenant_id
    )

    if not isinstance(zones, list):
        zones = []

    # ========================================================
    # LOGO
    # ========================================================

    try:
        logo_file, logo_version = get_tenant_logo(
            tenant_id
        )
    except Exception:
        logo_file = None
        logo_version = ""

    # ========================================================
    # STOCK
    # ========================================================

    try:
        stock_items = load_stock_items(
            tenant_id
        )
    except Exception:
        stock_items = []

    if not isinstance(stock_items, list):
        stock_items = []

    stock_items = [
        item
        for item in stock_items
        if not item.get("deleted", False)
    ]

    # --------------------------------------------------------
    # REMOVE INVALID STOCK RECORDS FROM DISPLAY
    # --------------------------------------------------------

    cleaned_stock_items = []

    for item in stock_items:

        if not isinstance(item, dict):
            continue

        # ----------------------------------------------------
        # INITIAL QUANTITY
        # ----------------------------------------------------

        try:
            initial_quantity = float(
                item.get(
                    "initial_quantity",
                    item.get(
                        "initial_qty",
                        0
                    )
                ) or 0
            )
        except (
            ValueError,
            TypeError
        ):
            initial_quantity = 0.0

        # ----------------------------------------------------
        # REMAINING QUANTITY
        # ----------------------------------------------------

        try:
            remaining_quantity = float(
                item.get(
                    "remaining_qty",
                    item.get(
                        "remaining_quantity",
                        0
                    )
                ) or 0
            )
        except (
            ValueError,
            TypeError
        ):
            remaining_quantity = 0.0

        # ----------------------------------------------------
        # SOLD QUANTITY
        # ----------------------------------------------------

        sold_quantity = (
            initial_quantity
            - remaining_quantity
        )

        if sold_quantity < 0:
            sold_quantity = 0

        item["sold_qty"] = round(
            sold_quantity,
            2
        )

        # ----------------------------------------------------
        # NORMALIZE REMAINING VALUE
        # ----------------------------------------------------

        item["remaining_qty"] = round(
            remaining_quantity,
            2
        )

        # ----------------------------------------------------
        # NORMALIZE INITIAL VALUE
        # ----------------------------------------------------

        item["initial_quantity"] = round(
            initial_quantity,
            2
        )

        # ----------------------------------------------------
        # CAPITAL VALUES: STRICTLY use the saved buying_price field.
        # Never fall back to selling price (price), cost_price, or unit_cost,
        # because legacy versions sometimes stored selling price in those fields.
        try:
            raw_buying_price = item.get("buying_price")
            buying_price = float(raw_buying_price) if raw_buying_price not in (None, "") else 0.0
            if buying_price < 0:
                buying_price = 0.0
        except (ValueError, TypeError):
            buying_price = 0.0
        item["buying_price"] = buying_price
        item["start_capital"] = round(initial_quantity * buying_price, 2)
        item["remaining_capital"] = round(remaining_quantity * buying_price, 2)

        # ----------------------------------------------------
        # STOCK STATUS
        # ----------------------------------------------------
        try:
            item["status"] = get_stock_status(item)
        except Exception:
            item["status"] = "Unknown"

        cleaned_stock_items.append(item)

    stock_items = cleaned_stock_items

    # Capital summaries include only active batches (batches with remaining items).
    # Fully depleted batches remain in stock history/table rows, but are excluded
    # from both the original-start and remaining-capital dashboard totals.
    active_stock_batches = [
        item for item in stock_items
        if float(item.get("remaining_qty", 0) or 0) > 0
    ]
    total_start_capital = round(sum(float(item.get("start_capital", 0) or 0) for item in active_stock_batches), 2)
    total_remaining_capital = round(sum(float(item.get("remaining_capital", 0) or 0) for item in active_stock_batches), 2)

    # ========================================================
    # DEPARTMENTS
    # ========================================================

    departments = load_departments(
        tenant_id
    ) or {}

    if not isinstance(
        departments,
        dict
    ):
        departments = {}

    # ========================================================
    # USERS / BUSINESS OPERATORS
    # ========================================================
    #
    # IMPORTANT:
    #
    # The old code loaded users twice:
    #
    #     users = load_users(...)
    #
    # and then:
    #
    #     users = load_users(...)
    #
    # The second block also allowed dictionaries.
    #
    # That can make the template iterate dictionary keys
    # rather than operator records.
    #
    # We normalize the result into a LIST.
    # ========================================================

    try:
        raw_users = load_users(
            tenant_id
        )
    except Exception:
        raw_users = []

    users = []

    if isinstance(raw_users, list):

        for user in raw_users:

            if isinstance(user, dict):
                users.append(user)

    elif isinstance(raw_users, dict):

        # ----------------------------------------------------
        # Case 1:
        # {
        #     "user1": {...},
        #     "user2": {...}
        # }
        # ----------------------------------------------------

        if all(
            isinstance(value, dict)
            for value in raw_users.values()
        ):

            for user_id, user_data in raw_users.items():

                operator = dict(
                    user_data
                )

                if not operator.get(
                    "user_id"
                ):
                    operator["user_id"] = (
                        user_data.get("id")
                        or user_id
                    )

                users.append(
                    operator
                )

        # ----------------------------------------------------
        # Case 2:
        # {
        #     "users": [...]
        # }
        # ----------------------------------------------------

        elif isinstance(
            raw_users.get("users"),
            list
        ):

            for user in raw_users["users"]:

                if isinstance(user, dict):
                    users.append(user)

    # ========================================================
    # BUSINESS OPERATORS
    # ========================================================
    #
    # Keep a dedicated variable so the HTML can use either:
    #
    #     users
    #
    # or:
    #
    #     operators
    #
    # without breaking existing dashboard code.
    # ========================================================

    operators = list(
        users
    )

    # ========================================================
    # DOCUMENTATION
    # ========================================================

    documentation_templates = []
    documentation_store = []

    # ========================================================
    # LOAD DOCUMENTATION TEMPLATES
    # ========================================================

    try:

        documentation_templates = (
            load_documentation_templates(
                tenant_id
            )
        )

        if not isinstance(
            documentation_templates,
            list
        ):
            documentation_templates = []

    except (
        NameError,
        TypeError,
        ValueError,
        FileNotFoundError,
        OSError
    ):

        documentation_templates = []

    # ========================================================
    # LOAD DOCUMENTATION STORE
    # ========================================================

    try:

        loaded_documents = (
            load_documentation_store(
                tenant_id
            )
        )

        # ----------------------------------------------------
        # Normal expected structure
        # ----------------------------------------------------

        if isinstance(
            loaded_documents,
            list
        ):

            documentation_store = [
                document
                for document in loaded_documents
                if isinstance(
                    document,
                    dict
                )
            ]

        # ----------------------------------------------------
        # Backward compatibility if old store is wrapped
        # ----------------------------------------------------

        elif isinstance(
            loaded_documents,
            dict
        ):

            possible_documents = (
                loaded_documents.get(
                    "documents"
                )
            )

            if isinstance(
                possible_documents,
                list
            ):

                documentation_store = [
                    document
                    for document in possible_documents
                    if isinstance(
                        document,
                        dict
                    )
                ]

            else:

                documentation_store = []

        else:

            documentation_store = []

    except (
        NameError,
        TypeError,
        ValueError,
        FileNotFoundError,
        OSError
    ):

        documentation_store = []

    # ========================================================
    # NEWEST DOCUMENTS FIRST
    # ========================================================
    #
    # This makes newly saved documents immediately appear at
    # the top of the documentation store.
    # ========================================================

    try:

        documentation_store.sort(
            key=lambda document: (
                document.get(
                    "created_at",
                    ""
                )
                if isinstance(
                    document,
                    dict
                )
                else ""
            ),
            reverse=True
        )

    except Exception:
        pass

    # ========================================================
    # STANDARD DOCUMENT TYPES
    # ========================================================

    document_types = [

        {
            "code": "RFQ",
            "name": "Request for Quotation",
            "category": "Procurement"
        },

        {
            "code": "QUOTATION",
            "name": "Quotation",
            "category": "Sales"
        },

        {
            "code": "PURCHASE_ORDER",
            "name": "Purchase Order",
            "category": "Procurement"
        },

        {
            "code": "SALES_ORDER",
            "name": "Sales Order",
            "category": "Sales"
        },

        {
            "code": "CONTRACT",
            "name": "Contract",
            "category": "Legal"
        },

        {
            "code": "DELIVERY_NOTE",
            "name": "Delivery Note",
            "category": "Logistics"
        },

        {
            "code": "WAYBILL",
            "name": "Waybill",
            "category": "Logistics"
        },

        {
            "code": "INVOICE",
            "name": "Invoice",
            "category": "Finance"
        },

        {
            "code": "GRN",
            "name": "Goods Received Note",
            "category": "Procurement"
        },

        {
            "code": "PAYMENT_PROOF",
            "name": "Payment Proof",
            "category": "Finance"
        },

        {
            "code": "CREDIT_NOTE",
            "name": "Credit Note",
            "category": "Finance"
        },

        {
            "code": "DEBIT_NOTE",
            "name": "Debit Note",
            "category": "Finance"
        },

        {
            "code": "TAX_INVOICE",
            "name": "Tax Invoice",
            "category": "Finance"
        },

        {
            "code": "CUSTOMS_DOCUMENT",
            "name": "Customs Document",
            "category": "Logistics"
        },

        {
            "code": "WARRANTY",
            "name": "Warranty / Service Report",
            "category": "Service"
        }

    ]

    # ========================================================
    # TENANT DISPLAY VALUES
    # ========================================================

    tenant_name = tenant_config.get(
        "name",
        "Tenant"
    )

    tenant_primary_color = (
        tenant_config.get(
            "primary_color"
        )
    )

    tenant_primary_hover = (
        tenant_config.get(
            "primary_hover"
        )
    )

    tenant_bg_color = (
        tenant_config.get(
            "bg_color"
        )
    )

    # ========================================================
    # DOCUMENTATION STORE URL
    # ========================================================

    documentation_store_url = (
        url_for(
            "admin_dashboard",
            tenant_id=tenant_id
        )
        + "#documentation-store"
    )

    # ========================================================
    # RENDER ADMIN DASHBOARD
    # ========================================================

    return render_template(

        "admin_dashboard.html",

        plan_features=workspace_feature_flags(tenant_id),

        # ====================================================
        # TENANT
        # ====================================================

        tenant_id=tenant_id,

        tenant_name=tenant_name,

        Tenant_name=tenant_name,

        tenant_primary_color=(
            tenant_primary_color
        ),

        tenant_primary_hover=(
            tenant_primary_hover
        ),

        tenant_bg_color=(
            tenant_bg_color
        ),

        # ====================================================
        # LOGO
        # ====================================================

        current_logo=logo_file,

        version=logo_version,

        # ====================================================
        # MENU
        # ====================================================

        menu_items=menu_items,

        # ====================================================
        # DEPARTMENTS
        # ====================================================

        departments=departments,

        # ====================================================
        # ZONES
        # ====================================================

        zones=zones,

        # ====================================================
        # STOCK
        # ====================================================

        stock_items=stock_items,
        total_start_capital=total_start_capital,
        total_remaining_capital=total_remaining_capital,
        stock_start_capital=round(sum(float(x.get("start_capital", 0) or 0) for x in active_stock_batches), 2),
        stock_remaining_capital=round(sum(float(x.get("remaining_capital", 0) or 0) for x in active_stock_batches), 2),

        # ====================================================
        # USERS
        # ====================================================

        users=users,

        # ====================================================
        # OPERATORS
        # ====================================================

        operators=operators,

        # ====================================================
        # ADMIN
        # ====================================================

        admin=session.get(
            f"admin_{tenant_id}"
        ),

        # ====================================================
        # DOCUMENTATION
        # ====================================================

        documentation_templates=(
            documentation_templates
        ),

        documentation_store=(
            documentation_store
        ),

        # Keep compatibility with existing HTML
        documents=(
            documentation_store
        ),

        documentation_store_url=(
            documentation_store_url
        ),

        # ====================================================
        # STANDARD DOCUMENT TYPES
        # ====================================================

        document_types=(
            document_types
        )
    )

@app.route("/admin/<tenant_id>/backup/download")
def backup_download(tenant_id):
    if not session.get(f"admin_{tenant_id}"):
        return redirect(url_for("admin_login", tenant_id=tenant_id))
    try:
        tenant = _validate_tenant_id(tenant_id)
        init_database(tenant)
        with _database_pool(tenant).connection() as conn:
            stores = conn.execute(
                "SELECT store_key, data FROM tradescaleup_json_store WHERE tenant_id = %s ORDER BY store_key",
                (tenant,),
            ).fetchall()
            assets = conn.execute(
                "SELECT asset_key, content_type, data FROM tradescaleup_assets WHERE tenant_id = %s ORDER BY asset_key",
                (tenant,),
            ).fetchall()
        payload = {
            "format": "sellence-backup",
            "version": 1,
            "tenant_id": tenant,
            "created_at": datetime.utcnow().isoformat() + "Z",
            "stores": [{"key": row[0], "data": row[1]} for row in stores],
            "assets": [{
                "key": row[0],
                "content_type": row[1],
                "data_base64": base64.b64encode(bytes(row[2])).decode("ascii"),
            } for row in assets],
        }
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(raw) > 25 * 1024 * 1024:
            flash("This workspace backup exceeds the 25 MB download limit. Contact support for assistance.", "error")
            return redirect(url_for("admin_dashboard", tenant_id=tenant_id) + "#backup-and-restore")
        response = send_file(
            io.BytesIO(raw),
            mimetype="application/json",
            as_attachment=True,
            download_name=f"sellence-{tenant.lower()}-backup-{date.today().isoformat()}.json",
        )
        response.headers["Cache-Control"] = "private, no-store"
        return response
    except (ValueError, WebsiteWorkspaceError):
        return "Workspace backup could not be created.", 400


@app.route("/admin/<tenant_id>/backup/restore", methods=["POST"])
def backup_restore(tenant_id):
    if not session.get(f"admin_{tenant_id}"):
        return redirect(url_for("admin_login", tenant_id=tenant_id))
    try:
        tenant = _validate_tenant_id(tenant_id)
    except (ValueError, TypeError):
        return "Invalid Business ID.", 400
    uploaded = request.files.get("backup_file")
    if not uploaded or not uploaded.filename:
        flash("Choose a Sellence backup file first.", "error")
        return redirect(url_for("admin_dashboard", tenant_id=tenant_id) + "#backup-and-restore")
    if request.content_length and request.content_length > 26 * 1024 * 1024:
        flash("Backup files must be 25 MB or smaller.", "error")
        return redirect(url_for("admin_dashboard", tenant_id=tenant_id) + "#backup-and-restore")
    raw = uploaded.read(25 * 1024 * 1024 + 1)
    if len(raw) > 25 * 1024 * 1024:
        flash("Backup files must be 25 MB or smaller.", "error")
        return redirect(url_for("admin_dashboard", tenant_id=tenant_id) + "#backup-and-restore")
    try:
        payload = json.loads(raw.decode("utf-8"))
        if not isinstance(payload, dict) or payload.get("format") != "sellence-backup" or payload.get("version") != 1:
            raise ValueError("Unsupported backup format.")
        if str(payload.get("tenant_id") or "").strip().upper() != tenant:
            raise ValueError("This backup belongs to a different Business ID.")
        stores = payload.get("stores")
        assets = payload.get("assets")
        if not isinstance(stores, list) or not isinstance(assets, list) or len(stores) > 1000 or len(assets) > 1000:
            raise ValueError("Backup contents are invalid.")
        clean_stores = []
        seen_store_keys = set()
        for item in stores:
            if not isinstance(item, dict):
                raise ValueError("Backup contains an invalid data record.")
            key = _validate_store_key(item.get("key"))
            if key in seen_store_keys:
                raise ValueError("Backup contains duplicate data records.")
            seen_store_keys.add(key)
            json.dumps(item.get("data"), ensure_ascii=False)
            clean_stores.append((key, json.dumps(item.get("data"), ensure_ascii=False)))
        clean_assets = []
        seen_asset_keys = set()
        total_asset_bytes = 0
        for item in assets:
            if not isinstance(item, dict):
                raise ValueError("Backup contains an invalid asset record.")
            key = _normalize_asset_key(item.get("key"))
            if key in seen_asset_keys:
                raise ValueError("Backup contains duplicate asset records.")
            seen_asset_keys.add(key)
            content_type = str(item.get("content_type") or "application/octet-stream")[:200]
            data = base64.b64decode(str(item.get("data_base64") or ""), validate=True)
            if not data or len(data) > 8 * 1024 * 1024:
                raise ValueError("A backup asset is empty or exceeds the 8 MB asset limit.")
            total_asset_bytes += len(data)
            if total_asset_bytes > 24 * 1024 * 1024:
                raise ValueError("The combined backup assets exceed the restore limit.")
            clean_assets.append((key, content_type, data))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError) as exc:
        flash(f"Backup was not restored: {str(exc) or 'Invalid backup file.'}", "error")
        return redirect(url_for("admin_dashboard", tenant_id=tenant_id) + "#backup-and-restore")

    try:
        init_database(tenant)
        with _database_pool(tenant).connection() as conn:
            with conn.transaction():
                conn.execute("DELETE FROM tradescaleup_json_store WHERE tenant_id = %s", (tenant,))
                conn.execute("DELETE FROM tradescaleup_assets WHERE tenant_id = %s", (tenant,))
                for key, serialized in clean_stores:
                    conn.execute(
                        "INSERT INTO tradescaleup_json_store (tenant_id, store_key, data, updated_at) VALUES (%s, %s, %s::jsonb, NOW())",
                        (tenant, key, serialized),
                    )
                for key, content_type, data in clean_assets:
                    conn.execute(
                        "INSERT INTO tradescaleup_assets (tenant_id, asset_key, content_type, data, updated_at) VALUES (%s, %s, %s, %s, NOW())",
                        (tenant, key, content_type, data),
                    )
        flash(f"Workspace restored successfully: {len(clean_stores)} data records and {len(clean_assets)} files. Current workspace data was replaced.", "success")
    except Exception:
        app.logger.exception("Sellence workspace restore failed for %s", tenant)
        flash("The backup could not be restored. Existing workspace data was not intentionally changed.", "error")
    return redirect(url_for("admin_dashboard", tenant_id=tenant_id) + "#backup-and-restore")


@app.route("/admin/<tenant_id>/add_department", methods=["POST"])
def add_department(tenant_id):
    if not tenant_id:
        return "Tenant missing", 400
    if not session.get(f"admin_{tenant_id}"):
        return redirect(url_for("admin_login", tenant_id=tenant_id))

    name = request.form.get("department_name", "").strip().lower()
    if not tenant_id:
        return redirect(url_for("gateway"))
    password = request.form.get("password", "").strip()
    
    if not name:
        return redirect(url_for("admin_dashboard", tenant_id=tenant_id))

    # LOAD PART (already correct, just kept here clearly)
    departments = load_departments(tenant_id)

    departments[name] = {
        "password": generate_password_hash(password) if password else "",
        }

    save_departments(tenant_id, departments)

    return redirect(url_for("admin_dashboard", tenant_id=tenant_id))







# ----------------- Admin Add Zone -----------------

@app.route("/add_zone", methods=["POST"])
def add_zone():
    tenant_id = session.get("tenant_id") or "default_tenant"

    zone_name = request.form.get("zone_name", "").strip()
    if not zone_name:
        return "Zone name is required", 400

    # Load existing zones safely
    zones = load_zones(tenant_id)
    if zone_name not in zones:
        zones.append(zone_name)
        save_zones(zones, tenant_id)

    # Redirect to admin dashboard — dashboard must always provide departments
    return redirect(url_for("admin_dashboard" ,tenant_id=tenant_id))







@app.route("/admin/<tenant_id>/delete_zone", methods=["POST"])
def delete_zone(tenant_id):
    if not session.get(f"admin_{tenant_id}"):
        return redirect(url_for("admin_login", tenant_id=tenant_id))

    zone = request.form.get("zone")

    # 1. Load zones (DICT)
    zones = load_zones(tenant_id)

    # 2. Delete zone key
    if zone in zones:
        zones.remove(zone)
        save_zones(zones, tenant_id)

        # 3. CLEAN UP departments that used this zone
        departments = load_departments(tenant_id)

        for dept in departments.values():
            if dept.get("zone") == zone:
                dept["zone"] = ""   # or None

        save_departments( tenant_id, departments)

        flash("Zone deleted successfully", "success")

    else:
        flash("Zone not found", "error")

    return redirect(url_for("admin_dashboard", tenant_id=tenant_id))






#_______________adding stock_________________
@app.route("/admin/<tenant_id>/stock", methods=["POST"])
def admin_stock_save(tenant_id):
    if not tenant_id:
        return "Tenant missing", 400

    if not session.get(f"admin_{tenant_id}"):
        return redirect(url_for("admin_login", tenant_id=tenant_id))

    existing_stock = load_stock_items(tenant_id)

    names = request.form.getlist("name")
    prices = request.form.getlist("price")
    buying_prices = request.form.getlist("buying_price")
    valuation_methods = request.form.getlist("valuation_method")
    initial_qtys = request.form.getlist("initial_quantity")

    for i in range(len(names)):
        name = names[i].strip()
        if not name:
            continue

        try:
            price = float(prices[i])
            # Buying price is mandatory and must never silently inherit the selling price.
            raw_buying_price = buying_prices[i].strip() if i < len(buying_prices) else ""
            if not raw_buying_price:
                continue
            buying_price = float(raw_buying_price)
            qty = int(initial_qtys[i])
            if price < 0 or buying_price < 0 or qty < 0:
                continue
        except (ValueError, TypeError):
            continue

        # ---------------- CREATE ITEM ----------------
        new_item = {
            "name": name,
            "price": price,  # selling price, used for revenue
            "buying_price": buying_price,  # purchase cost, used for capital valuation
            "unit_cost": buying_price,
            "valuation_method": valuation_methods[i],
            "initial_quantity": qty,
            "remaining_qty": qty,
            "expected_revenue": price * qty,
            "actual": 0.0
        }

        # ---------------- FIND EXISTING BATCHES ----------------
        same_items = [
            item for item in existing_stock
            if item.get("name", "").strip().lower() == name.lower()
        ]

        # ---------------- CORRECT BATCH NUMBER ----------------
        batch_number = max(
            [x.get("batch", 0) for x in same_items],
            default=0
        ) + 1

        new_item["batch"] = batch_number
        new_item["display_name"] = f"{name} Batch {batch_number}"

        # ---------------- SAVE ----------------
        existing_stock.append(new_item)

    save_stock_items(tenant_id, existing_stock)

    return redirect(url_for("admin_dashboard", tenant_id=tenant_id))




@app.route("/admin/<tenant_id>/update_stock_buying_price/<int:batch>", methods=["POST"])
def update_stock_buying_price(tenant_id, batch):
    """Update a specific stock batch's purchase price and save it explicitly."""
    if not session.get(f"admin_{tenant_id}"):
        return redirect(url_for("admin_login", tenant_id=tenant_id))

    item_name = request.form.get("stock_name", "").strip()
    raw_price = request.form.get("buying_price", "").strip()
    try:
        buying_price = float(raw_price)
        if buying_price < 0:
            raise ValueError
    except (ValueError, TypeError):
        flash("Enter a valid non-negative buying price.", "error")
        return redirect(url_for("admin_dashboard", tenant_id=tenant_id) + "#stock-overview")

    stock_items = load_stock_items(tenant_id)
    updated = False
    for stock_item in stock_items:
        try:
            same_batch = int(stock_item.get("batch", 0)) == int(batch)
        except (TypeError, ValueError):
            same_batch = False
        if same_batch and stock_item.get("name", "").strip().lower() == item_name.lower():
            stock_item["buying_price"] = buying_price
            updated = True
            break

    if updated:
        save_stock_items(tenant_id, stock_items)
        flash("Buying price updated. Capital totals now use this purchase price.", "success")
    else:
        flash("Stock batch was not found; buying price was not changed.", "error")
    return redirect(url_for("admin_dashboard", tenant_id=tenant_id) + "#stock-overview")


@app.route(
    "/admin/<tenant_id>/delete_stock/<name>/<int:batch>",
    methods=["POST"]
)
def delete_stock(tenant_id, name, batch):

    if not session.get(f"admin_{tenant_id}"):
        return jsonify({
            "success": False
        })

    stock_items = load_stock_items(tenant_id)

    for item in stock_items:

        if (
            item.get("name") == name
            and item.get("batch") == batch
        ):
            item["deleted"] = True
            break

    save_stock_items(
        tenant_id,
        stock_items
    )

    return jsonify({
        "success": True
    })   





# ----------------- Admin Add Menu Item -----------------
@app.route("/admin/<tenant_id>/add_menu_item", methods=["POST"])
def add_menu_item(tenant_id):

    if not tenant_id:
        return "Tenant missing", 400

    if not session.get(f"admin_{tenant_id}"):
        return redirect(url_for("admin_login", tenant_id=tenant_id))

    name = request.form.get("name", "").strip()

    if not name:
        return redirect(url_for("admin_dashboard", tenant_id=tenant_id))

    price = request.form.get("price", 0)
    valuation_method = request.form.get("valuation_method", "")
    department = request.form.get("department", "").strip().lower()

    # ---------------- IMAGE ----------------
    image = request.files.get("image")
    image_filename = None
    if image and image.filename:
        filename = secure_filename(image.filename)
        save_asset(tenant_id, f"menu/{filename}", image)
        image_filename = f"tenants/{tenant_id}/menu/{filename}"

    # ---------------- LOAD MENU ----------------
    menu = load_menu_items(tenant_id)

    # ---------------- DUPLICATE CHECK ----------------
    if name in menu:
        flash(f"'{name}' already exists in the menu.")
        return redirect(url_for("admin_dashboard", tenant_id=tenant_id))
    # ---------------- SAVE ITEM ----------------
    menu[name] = {
        "price": float(price),
        "valuation_method": valuation_method,
        "image": image_filename,
        "department": department or "general"
    }

    save_menu_items(tenant_id, menu)
    return redirect(url_for("admin_dashboard", tenant_id=tenant_id))




# ----------------- Admin Delete Menu Item -----------------
@app.route("/admin/<tenant_id>/delete_menu_item/<item_name>", methods=["POST"])
def delete_menu_item(tenant_id, item_name):

    if not session.get(f"admin_{tenant_id}"):
        return redirect(url_for("admin_login", tenant_id=tenant_id))

    # decode name (fix spaces / special chars)
    item_name = urllib.parse.unquote(item_name)

    menu = load_menu_items(tenant_id)

    if item_name in menu:
        item = menu[item_name]

        # delete image if exists
        if item.get("image"):
            stored_path = str(item["image"]).replace("\\", "/")
            prefix = f"tenants/{tenant_id}/"
            if stored_path.startswith(prefix):
                delete_asset(tenant_id, stored_path[len(prefix):])

        del menu[item_name]
        save_menu_items(tenant_id, menu)

    return redirect(url_for("admin_dashboard", tenant_id=tenant_id))







@app.route("/department/<tenant_id>/login", methods=["GET", "POST"])
def department_login(tenant_id):
    """Compatibility route: send legacy department-login URLs to the unified gateway."""
    return redirect(url_for("gateway", tenant_id=tenant_id))


@app.route("/admin/<tenant_id>/upload_logo", methods=["POST"])
def upload_logo(tenant_id):

    if not session.get(f"admin_{tenant_id}"):
        return redirect(url_for("admin_login", tenant_id=tenant_id))

    file = request.files.get("logo")

    if not file or file.filename == "":
        print("NO LOGO FILE")
        return redirect(url_for("admin_dashboard", tenant_id=tenant_id))

    filename = secure_filename(file.filename)
    if "." not in filename:
        flash("Choose a PNG, JPG, JPEG, or WEBP logo.", "error")
        return redirect(url_for("admin_dashboard", tenant_id=tenant_id))

    ext = filename.rsplit(".", 1)[-1].lower()
    if ext not in {"png", "jpg", "jpeg", "webp"}:
        flash("Choose a PNG, JPG, JPEG, or WEBP logo.", "error")
        return redirect(url_for("admin_dashboard", tenant_id=tenant_id))

    filename = f"logo.{ext}"

    for old_ext in ("png", "jpg", "jpeg", "webp"):
        delete_asset(tenant_id, f"logo.{old_ext}")
    save_asset(tenant_id, filename, file)

    return redirect(url_for("admin_dashboard", tenant_id=tenant_id))



@app.route("/admin/<tenant_id>/delete_department", methods=["POST"])
def delete_department(tenant_id):

    if not session.get(f"admin_{tenant_id}"):
        return redirect(url_for("admin_login", tenant_id=tenant_id))

    dept = request.form.get("department")

    departments = load_departments(tenant_id)

    if dept in departments:
        del departments[dept]
        save_departments(tenant_id, departments)

    return redirect(url_for("admin_dashboard", tenant_id=tenant_id))



def allocate_revenue_to_batches(
    stock,
    item_name,
    qty_sold,
    unit_price,
    paid_total
):

    batches = [
        b for b in stock
        if b["name"].strip().lower() == item_name.lower()
    ]

    batches.sort(key=lambda x: x.get("batch", 1))

    remaining_qty = qty_sold
    remaining_paid = paid_total

    for batch in batches:

        if remaining_qty <= 0:
            break

        sold_from_batch = min(
            batch.get("initial_quantity", 0)
            - batch.get("remaining_qty", 0),
            remaining_qty
        )

        if sold_from_batch <= 0:
            continue

        batch_value = sold_from_batch * unit_price

        allocated = min(batch_value, remaining_paid)

        batch["actual"] = batch.get("actual", 0) + allocated

        remaining_paid -= allocated
        remaining_qty -= sold_from_batch

    return stock


# ============================================================
# DEPARTMENT — DASHBOARD
# ============================================================

@app.route("/department/<tenant_id>/dashboard")
def department_dashboard(tenant_id):

    if not session.get(f"department_logged_in_{tenant_id}"):
        return redirect(
            url_for(
                "department_login",
                tenant_id=tenant_id
            )
        )

    department_name = session.get(
        f"department_name_{tenant_id}",
        ""
    ).strip().lower()

    orders = load_orders(tenant_id) or []

    pending_orders = []
    served_orders = []

    for order in orders:

        # Get only this department's items
        department_items = []

        for item in order.get("items", []):

            item_department = (
                item.get("department")
                or order.get("department")
                or "general"
            )

            item_department = str(
                item_department
            ).strip().lower()

            if item_department == department_name:
                department_items.append(item)

        # This order has nothing for this department
        if not department_items:
            continue

        # Get this department's status
        department_statuses = order.get(
            "department_statuses",
            {}
        )

        status = department_statuses.get(
            department_name,
            "Pending"
        )

        # Create department-specific copy
        department_order = dict(order)

        department_order["items"] = department_items
        department_order["department_status"] = status

        # ----------------------------------------
        # PUT INTO THE CORRECT SECTION
        # ----------------------------------------

        if status == "Served":
            served_orders.append(
                department_order
            )
        else:
            pending_orders.append(
                department_order
            )

    # Newest first
    pending_orders.reverse()
    served_orders.reverse()

    tenant_config = load_tenant_config(
        tenant_id
    )

    logo_file, logo_version = get_tenant_logo(
        tenant_id
    )

    return render_template(
        "department_dashboard.html",

        tenant_id=tenant_id,

        can_switch_workspace=session.get("multi_access", False),

        department_name=department_name,

        orders=pending_orders,

        served_orders=served_orders,

        tenant_name=tenant_config.get(
            "name",
            "Tenant"
        ),

        current_logo=logo_file,

        logo_version=logo_version,

        tenant_primary_color=tenant_config.get(
            "primary_color"
        ),

        tenant_primary_hover=tenant_config.get(
            "primary_hover"
        ),

        tenant_bg_color=tenant_config.get(
            "bg_color"
        ),

        get_user_color=get_user_color
    )



@app.route(
    "/department/<tenant_id>/update_payment",
    methods=["POST"]
)
def update_payment(tenant_id):

    # ============================================================
    # SECURITY CHECK
    # ============================================================

    if not session.get(
        f"department_logged_in_{tenant_id}"
    ):
        return redirect(
            url_for(
                "department_login",
                tenant_id=tenant_id
            )
        )

    # ============================================================
    # FORM DATA
    # ============================================================

    order_id = request.form.get(
        "order_id",
        ""
    ).strip()

    item_id = request.form.get(
        "item_id",
        ""
    ).strip()

    amount_paid_raw = request.form.get(
        "amount_paid",
        ""
    ).strip()

    # ============================================================
    # BASIC VALIDATION
    # ============================================================

    if not order_id or not item_id:
        flash(
            "Missing order or item information."
        )

        return redirect(
            url_for(
                "department_dashboard",
                tenant_id=tenant_id
            )
        )

    if not amount_paid_raw:
        flash(
            "Payment amount is required."
        )

        return redirect(
            url_for(
                "department_dashboard",
                tenant_id=tenant_id
            )
        )

    # ============================================================
    # CONVERT PAYMENT
    # ============================================================

    try:
        amount_paid = float(
            amount_paid_raw
        )

    except (
        ValueError,
        TypeError
    ):
        flash(
            "Invalid payment amount."
        )

        return redirect(
            url_for(
                "department_dashboard",
                tenant_id=tenant_id
            )
        )

    # ============================================================
    # PAYMENT CANNOT BE NEGATIVE
    #
    # UNDERPAYMENT IS ALLOWED.
    #
    # Examples:
    #
    # Total = 10,000
    #
    # 0       -> allowed
    # 2,000   -> allowed
    # 5,000   -> allowed
    # 10,000  -> allowed
    # 12,000  -> allowed
    #
    # ============================================================

    if amount_paid < 0:
        flash(
            "Payment cannot be negative."
        )

        return redirect(
            url_for(
                "department_dashboard",
                tenant_id=tenant_id
            )
        )

    # ============================================================
    # LOAD ORDERS
    # ============================================================

    orders = load_orders(
        tenant_id
    )

    if not isinstance(
        orders,
        list
    ):
        orders = []

    order_found = False
    item_found = False

    # ============================================================
    # FIND ORDER
    # ============================================================

    for order in orders:

        if order.get(
            "order_id"
        ) != order_id:
            continue

        order_found = True

        # ========================================================
        # FIND ITEM
        # ========================================================

        for item in order.get(
            "items",
            []
        ):

            if item.get(
                "item_id"
            ) != item_id:
                continue

            item_found = True

            # ====================================================
            # ITEM TOTAL
            # ====================================================

            try:
                qty = float(
                    item.get(
                        "qty",
                        0
                    )
                    or 0
                )
            except (
                ValueError,
                TypeError
            ):
                qty = 0.0

            try:
                price = float(
                    item.get(
                        "price",
                        0
                    )
                    or 0
                )
            except (
                ValueError,
                TypeError
            ):
                price = 0.0

            line_total = (
                qty * price
            )

            # ====================================================
            # OLD PAYMENT
            # ====================================================

            try:
                old_paid = float(
                    item.get(
                        "paid",
                        0
                    )
                    or 0
                )
            except (
                ValueError,
                TypeError
            ):
                old_paid = 0.0

            # ====================================================
            # IMPORTANT
            #
            # UNDERPAYMENT IS FULLY ALLOWED.
            #
            # DO NOT PUT THIS BACK:
            #
            # if amount_paid < line_total:
            #
            # That was the reason underpayment was rejected.
            # ====================================================

            # ====================================================
            # DO NOT ALLOW PAYMENT TO GO BACKWARDS
            #
            # Existing paid = 5,000
            # New payment    = 3,000
            #
            # This remains rejected.
            #
            # ====================================================

            if amount_paid < old_paid:

                flash(
                    f"Payment cannot be reduced "
                    f"below the existing paid amount "
                    f"of {old_paid:.2f}."
                )

                return redirect(
                    url_for(
                        "department_dashboard",
                        tenant_id=tenant_id
                    )
                )

            # ====================================================
            # ADDITIONAL PAYMENT
            # ====================================================

            additional_paid = (
                amount_paid -
                old_paid
            )

            # ====================================================
            # UPDATE PAYMENT
            # ====================================================

            item["paid"] = amount_paid
            item["payment_status"] = (
                "Paid" if amount_paid >= line_total and line_total > 0
                else "Partially Paid" if amount_paid > 0
                else "Unpaid"
            )

            # ====================================================
            # PROCESS NEW PAYMENT
            # ====================================================

            if additional_paid > 0:

                # ------------------------------------------------
                # LOAD STOCK
                # ------------------------------------------------

                stock = load_stock_items(
                    tenant_id
                )

                if not isinstance(
                    stock,
                    list
                ):
                    stock = []

                # =================================================
                # STOCK DEDUCTION
                #
                # Stock is deducted only once for the item.
                # Payment amount does NOT determine stock quantity.
                # =================================================

                if not item.get(
                    "batch_usage"
                ):

                    # ---------------------------------------------
                    # AVAILABLE STOCK
                    # ---------------------------------------------

                    available_stock = sum(

                        float(
                            batch.get(
                                "remaining_qty",
                                0
                            )
                            or 0
                        )

                        for batch in stock

                        if (

                            batch.get(
                                "name",
                                ""
                            )
                            .strip()
                            .lower()

                            ==

                            item.get(
                                "name",
                                ""
                            )
                            .strip()
                            .lower()

                            and

                            not batch.get(
                                "deleted",
                                False
                            )

                        )

                    )

                    # ---------------------------------------------
                    # CHECK STOCK
                    # ---------------------------------------------

                    if available_stock < qty:

                        item["paid"] = old_paid

                        flash(
                            f"Not enough stock for "
                            f"{item.get('name', '')}. "
                            f"Available: "
                            f"{available_stock}, "
                            f"Required: "
                            f"{qty}."
                        )

                        return redirect(
                            url_for(
                                "department_dashboard",
                                tenant_id=tenant_id
                            )
                        )

                    # ---------------------------------------------
                    # DEDUCT STOCK
                    # ---------------------------------------------

                    stock, batch_usage = deduct_stock(
                        stock,
                        item.get(
                            "name",
                            ""
                        ),
                        qty,
                        price
                    )

                    # ---------------------------------------------
                    # SAVE BATCH USAGE
                    # ---------------------------------------------

                    item["batch_usage"] = (
                        batch_usage
                    )

                    # ---------------------------------------------
                    # SAVE STOCK
                    # ---------------------------------------------

                    save_stock_items(
                        tenant_id,
                        stock
                    )

                # =================================================
                # ITEM ALREADY HAD STOCK DEDUCTED
                # =================================================

                else:

                    stock = load_stock_items(
                        tenant_id
                    )

                    if not isinstance(
                        stock,
                        list
                    ):
                        stock = []

                # =================================================
                # ADDITIONAL PAYMENT → REVENUE
                #
                # Underpayment:
                #
                # Total = 10,000
                # Paid  = 3,000
                #
                # 3,000 is recorded.
                #
                # Later:
                #
                # Paid = 7,000
                #
                # Additional = 4,000
                #
                # Total actual = 7,000.
                #
                # Overpayment:
                #
                # Total = 10,000
                # Paid  = 12,000
                #
                # Additional = 2,000.
                #
                # =================================================

                batch_usage = item.get(
                    "batch_usage",
                    []
                )

                total_batch_qty = sum(

                    float(
                        usage.get(
                            "qty",
                            0
                        )
                        or 0
                    )

                    for usage in batch_usage

                )

                if total_batch_qty > 0:

                    for usage in batch_usage:

                        batch_number = usage.get(
                            "batch"
                        )

                        try:
                            batch_qty = float(
                                usage.get(
                                    "qty",
                                    0
                                )
                                or 0
                            )
                        except (
                            ValueError,
                            TypeError
                        ):
                            batch_qty = 0.0

                        if batch_qty <= 0:
                            continue

                        # -----------------------------------------
                        # FIND STOCK BATCH
                        # -----------------------------------------

                        batch = next(

                            (
                                b

                                for b in stock

                                if (

                                    b.get(
                                        "name",
                                        ""
                                    )
                                    .strip()
                                    .lower()

                                    ==

                                    item.get(
                                        "name",
                                        ""
                                    )
                                    .strip()
                                    .lower()

                                    and

                                    _same_stock_batch_number(b.get("batch", 1), batch_number)

                                )
                            ),

                            None

                        )

                        if not batch:
                            continue

                        # -----------------------------------------
                        # PROPORTIONAL PAYMENT
                        # -----------------------------------------

                        allocated = (

                            additional_paid

                            *

                            (
                                batch_qty
                                /
                                total_batch_qty
                            )

                        )

                        try:
                            existing_actual = float(
                                batch.get(
                                    "actual",
                                    0
                                )
                                or 0
                            )
                        except (
                            ValueError,
                            TypeError
                        ):
                            existing_actual = 0.0

                        batch["actual"] = (
                            existing_actual
                            +
                            allocated
                        )

                        # Keep the exact revenue-to-batch allocation on the
                        # order item so cancellation can reverse this payment
                        # without estimating from current stock quantities.
                        revenue_allocations = item.setdefault("revenue_allocations", [])
                        revenue_allocations.append({
                            "batch": batch_number,
                            "amount": allocated
                        })

                    save_stock_items(
                        tenant_id,
                        stock
                    )

            # ====================================================
            # SAVE ORDERS
            # ====================================================

            save_orders(
                tenant_id,
                orders
            )

            # ====================================================
            # FEEDBACK
            # ====================================================

            if amount_paid == 0:

                flash(
                    "Payment updated successfully. "
                    "Item remains unpaid."
                )

            elif amount_paid < line_total:

                remaining = (
                    line_total -
                    amount_paid
                )

                flash(
                    f"Payment updated successfully. "
                    f"Remaining balance: "
                    f"{remaining:.2f}"
                )

            elif amount_paid == line_total:

                flash(
                    "Payment updated successfully. "
                    "Item is fully paid."
                )

            else:

                overpayment = (
                    amount_paid -
                    line_total
                )

                flash(
                    f"Payment updated successfully. "
                    f"Overpayment: "
                    f"{overpayment:.2f}"
                )

            break

        break

    # ============================================================
    # NOT FOUND
    # ============================================================

    if not order_found:

        flash(
            "Order not found."
        )

    elif not item_found:

        flash(
            "Item not found."
        )

    # ============================================================
    # RETURN
    # ============================================================

    return redirect(
        url_for(
            "department_dashboard",
            tenant_id=tenant_id
        )
    )



@app.route("/add_expenditure", methods=["POST"])
def add_expenditure():

    item = request.form.get("item")
    try:
        cost = float(request.form.get("cost",0))
    except:
        cost = 0

    tenant_id = session.get("tenant_id")

    department = session.get(
        f"department_name_{tenant_id}",
        "general"
    )

    expenses = load_json(
        "expenses.json",
        tenant_id,
        []
    )

    new_expense = {
        "item": item,
        "cost": cost,
        "department": department,
        "timestamp": datetime.now().isoformat()
    }

    expenses.append(new_expense)

    save_json(
        expenses,
        "expenses.json",
        tenant_id
    )

    return redirect(
        url_for(
            "department_dashboard",
            tenant_id=tenant_id
        )
    )






@app.route("/admin/<tenant_id>/delete_user", methods=["POST"])
def delete_user(tenant_id):

    if not session.get(f"admin_{tenant_id}"):
        return redirect(url_for("admin_login", tenant_id=tenant_id))

    user_id = request.form.get("user_id")

    users = load_users(tenant_id)

    if user_id in users:
        del users[user_id]

    save_users(tenant_id, users)

    return redirect(url_for("admin_dashboard", tenant_id=tenant_id))







@app.route("/admin/<tenant_id>/add_user", methods=["POST"])
def add_user(tenant_id):

    if not session.get(f"admin_{tenant_id}"):
        return redirect(url_for("admin_login", tenant_id=tenant_id))

    user_id = request.form.get("user_id", "").strip()

    password = request.form.get("password", "")

    departments = request.form.getlist("departments")

    if not user_id or not password:
        return redirect(url_for("admin_dashboard", tenant_id=tenant_id))

    configured_departments = load_departments(tenant_id)
    if not isinstance(configured_departments, dict):
        configured_departments = {}
    if "all" in departments:
        departments = ["all"]
    else:
        available_departments = {str(name).strip().lower(): name for name in configured_departments}
        departments = list(dict.fromkeys(
            available_departments[name.strip().lower()]
            for name in departments
            if name.strip().lower() in available_departments
        ))
    if not departments:
        flash("Choose at least one department or All Departments before adding the operator.", "error")
        return redirect(url_for("admin_dashboard", tenant_id=tenant_id) + "#users")

    users = load_users(tenant_id)

    users[user_id] = {
        "password": generate_password_hash(password),
        "access": "department",
        "departments": departments
    }

    save_users(tenant_id, users)

    return redirect(url_for("admin_dashboard", tenant_id=tenant_id))





# ============================================================
# DEPARTMENT — MARK ORDER SERVED
# ============================================================

@app.route(
    "/mark_order_served/<tenant_id>",
    methods=["POST"]
)
def mark_order_served(tenant_id):

    # ------------------------------------------------------------
    # SECURITY CHECK
    # ------------------------------------------------------------

    if not session.get(
        f"department_logged_in_{tenant_id}"
    ):

        return redirect(
            url_for(
                "department_login",
                tenant_id=tenant_id
            )
        )

    # ------------------------------------------------------------
    # FORM DATA
    # ------------------------------------------------------------

    order_id = request.form.get(
        "order_id",
        ""
    ).strip()

    return_section = request.form.get(
        "return_section",
        "active"
    ).strip().lower()

    # Only allow known dashboard sections

    if return_section not in (
        "active",
        "served"
    ):

        return_section = "active"

    # ------------------------------------------------------------
    # DEPARTMENT
    # ------------------------------------------------------------

    department_name = session.get(
        f"department_name_{tenant_id}",
        ""
    ).strip().lower()

    # ------------------------------------------------------------
    # VALIDATION
    # ------------------------------------------------------------

    if not order_id:

        flash(
            "Missing order ID."
        )

        return redirect(
            url_for(
                "department_dashboard",
                tenant_id=tenant_id,
                section=return_section
            )
        )

    if not department_name:

        flash(
            "Department information is missing."
        )

        return redirect(
            url_for(
                "department_dashboard",
                tenant_id=tenant_id,
                section=return_section
            )
        )

    # ------------------------------------------------------------
    # LOAD ORDERS
    # ------------------------------------------------------------

    orders = load_orders(
        tenant_id
    )

    if not isinstance(
        orders,
        list
    ):

        orders = []

    # ------------------------------------------------------------
    # FIND ORDER
    # ------------------------------------------------------------

    for order in orders:

        if order.get(
            "order_id"
        ) != order_id:

            continue

        # --------------------------------------------------------
        # FIND THIS DEPARTMENT'S ITEMS
        # --------------------------------------------------------

        department_items = []

        for item in order.get(
            "items",
            []
        ):

            item_department = (
                item.get("department")
                or order.get("department")
                or "general"
            )

            if (
                str(item_department)
                .strip()
                .lower()
                ==
                department_name
            ):

                department_items.append(
                    item
                )

        # --------------------------------------------------------
        # THIS ORDER DOES NOT BELONG TO THIS DEPARTMENT
        # --------------------------------------------------------

        if not department_items:

            flash(
                "No items from this department were found "
                "in this order."
            )

            return redirect(
                url_for(
                    "department_dashboard",
                    tenant_id=tenant_id,
                    section=return_section
                )
            )

        # --------------------------------------------------------
        # DEPARTMENT STATUS STORAGE
        # --------------------------------------------------------

        if not isinstance(
            order.get(
                "department_statuses"
            ),
            dict
        ):

            order["department_statuses"] = {}

        # --------------------------------------------------------
        # MARK THIS DEPARTMENT AS SERVED
        #
        # IMPORTANT:
        #
        # This does NOT mark other departments served.
        # --------------------------------------------------------

        order["department_statuses"][
            department_name
        ] = "Served"

        # --------------------------------------------------------
        # STORE SERVED TIME
        #
        # Useful for AI reports and future reporting.
        # --------------------------------------------------------

        if not isinstance(
            order.get(
                "department_served_at"
            ),
            dict
        ):

            order["department_served_at"] = {}

        order["department_served_at"][
            department_name
        ] = datetime.now().isoformat()

        # --------------------------------------------------------
        # SAVE
        # --------------------------------------------------------

        save_orders(
            tenant_id,
            orders
        )

        # --------------------------------------------------------
        # SUCCESS
        # --------------------------------------------------------

        flash(
            f"{department_name.capitalize()} "
            f"order marked as served."
        )

        # --------------------------------------------------------
        # RETURN TO SAME PAGE / SECTION
        # --------------------------------------------------------

        return redirect(
            url_for(
                "department_dashboard",
                tenant_id=tenant_id,
                section=return_section
            )
        )

    # ------------------------------------------------------------
    # ORDER NOT FOUND
    # ------------------------------------------------------------

    flash(
        "Order not found."
    )

    return redirect(
        url_for(
            "department_dashboard",
            tenant_id=tenant_id,
            section=return_section
        )
    )

# ============================================================
# DEPARTMENT — UNMARK ORDER SERVED
# ============================================================

@app.route(
    "/unmark_order_served/<tenant_id>",
    methods=["POST"]
)
def unmark_order_served(tenant_id):

    # ------------------------------------------------------------
    # SECURITY CHECK
    # ------------------------------------------------------------

    if not session.get(
        f"department_logged_in_{tenant_id}"
    ):

        return redirect(
            url_for(
                "department_login",
                tenant_id=tenant_id
            )
        )

    # ------------------------------------------------------------
    # FORM DATA
    # ------------------------------------------------------------

    order_id = request.form.get(
        "order_id",
        ""
    ).strip()

    return_section = request.form.get(
        "return_section",
        "served"
    ).strip().lower()

    # Only allow known sections

    if return_section not in (
        "active",
        "served"
    ):

        return_section = "served"

    # ------------------------------------------------------------
    # DEPARTMENT
    # ------------------------------------------------------------

    department_name = session.get(
        f"department_name_{tenant_id}",
        ""
    ).strip().lower()

    # ------------------------------------------------------------
    # VALIDATION
    # ------------------------------------------------------------

    if not order_id:

        flash(
            "Missing order ID."
        )

        return redirect(
            url_for(
                "department_dashboard",
                tenant_id=tenant_id,
                section=return_section
            )
        )

    if not department_name:

        flash(
            "Department information is missing."
        )

        return redirect(
            url_for(
                "department_dashboard",
                tenant_id=tenant_id,
                section=return_section
            )
        )

    # ------------------------------------------------------------
    # LOAD ORDERS
    # ------------------------------------------------------------

    orders = load_orders(
        tenant_id
    )

    if not isinstance(
        orders,
        list
    ):

        orders = []

    # ------------------------------------------------------------
    # FIND ORDER
    # ------------------------------------------------------------

    for order in orders:

        if order.get(
            "order_id"
        ) != order_id:

            continue

        # --------------------------------------------------------
        # STATUS STORAGE
        # --------------------------------------------------------

        if not isinstance(
            order.get(
                "department_statuses"
            ),
            dict
        ):

            order["department_statuses"] = {}

        # --------------------------------------------------------
        # RETURN THIS DEPARTMENT TO PENDING
        #
        # OTHER DEPARTMENTS ARE NOT TOUCHED.
        # --------------------------------------------------------

        order["department_statuses"][
            department_name
        ] = "Pending"

        # --------------------------------------------------------
        # REMOVE SERVED TIMESTAMP FOR THIS DEPARTMENT
        # --------------------------------------------------------

        if isinstance(
            order.get(
                "department_served_at"
            ),
            dict
        ):

            order["department_served_at"].pop(
                department_name,
                None
            )

        # --------------------------------------------------------
        # SAVE
        # --------------------------------------------------------

        save_orders(
            tenant_id,
            orders
        )

        # --------------------------------------------------------
        # SUCCESS
        # --------------------------------------------------------

        flash(
            f"{department_name.capitalize()} "
            f"order returned to pending."
        )

        # --------------------------------------------------------
        # RETURN TO SAME PAGE / SECTION
        # --------------------------------------------------------

        return redirect(
            url_for(
                "department_dashboard",
                tenant_id=tenant_id,
                section=return_section
            )
        )

    # ------------------------------------------------------------
    # ORDER NOT FOUND
    # ------------------------------------------------------------

    flash(
        "Order not found."
    )

    return redirect(
        url_for(
            "department_dashboard",
            tenant_id=tenant_id,
            section=return_section
        )
    )



@app.route("/cancel_order/<tenant_id>", methods=["POST"])
def cancel_order(tenant_id):
    """Permanently remove an order for its customer or assigned department.

    Stock consumed by the order is restored to the same batches when batch
    usage is recorded; older orders without batch usage are restored FIFO.
    """
    order_id = str(request.form.get("order_id", "")).strip()
    role = str(session.get("role", "")).strip().lower()
    is_admin = bool(session.get(f"admin_{tenant_id}"))
    is_customer = session.get("tenant_id") == tenant_id and role == "customer"
    is_department = bool(session.get(f"department_logged_in_{tenant_id}"))
    if not (is_admin or is_customer or is_department):
        flash("Please sign in before cancelling an order.", "error")
        return redirect(url_for("gateway"))
    if not order_id:
        flash("Order ID is required.", "error")
        return redirect(url_for("home", tenant_id=tenant_id) if is_customer else url_for("department_dashboard", tenant_id=tenant_id))

    orders = load_orders(tenant_id)
    if not isinstance(orders, list):
        orders = []
    target = next((o for o in orders if str(o.get("order_id", "")) == order_id), None)
    if target is None:
        flash("Order was not found; it may already have been cancelled.", "error")
        return redirect(url_for("home", tenant_id=tenant_id) if is_customer else url_for("department_dashboard", tenant_id=tenant_id))

    # Customers may cancel only their own orders.
    if is_customer and str(target.get("user_id", "")) != str(session.get("user_id", "")):
        flash("You can only cancel orders placed by your customer account.", "error")
        return redirect(url_for("home", tenant_id=tenant_id))

    # A department can cancel only orders containing its own items.
    if is_department and not is_admin:
        dept = str(session.get(f"department_name_{tenant_id}", "")).strip().lower()
        item_depts = {str(i.get("department") or target.get("department") or "general").strip().lower() for i in target.get("items", [])}
        if dept not in item_depts:
            flash("This order does not belong to your department.", "error")
            return redirect(url_for("department_dashboard", tenant_id=tenant_id))

    stock = load_stock_items(tenant_id)
    if not isinstance(stock, list):
        stock = []
    for ordered_item in target.get("items", []):
        item_name = str(ordered_item.get("name", "")).strip().lower()
        qty_to_restore = 0.0
        usages = ordered_item.get("batch_usage") or []
        if usages:
            for usage in usages:
                try:
                    qty = float(usage.get("qty", 0) or 0)
                except (ValueError, TypeError):
                    qty = 0.0
                batch_no = usage.get("batch")
                match = next((b for b in stock if not b.get("deleted", False) and str(b.get("name", "")).strip().lower() == item_name and _same_stock_batch_number(b.get("batch", 1), batch_no)), None)
                if match is not None:
                    match["remaining_qty"] = float(match.get("remaining_qty", 0) or 0) + qty
                else:
                    qty_to_restore += qty
        else:
            try:
                qty_to_restore = float(ordered_item.get("qty", 0) or 0)
            except (ValueError, TypeError):
                qty_to_restore = 0.0
        # Reverse the exact revenue allocations recorded when payments
        # were applied. This is more reliable than deriving revenue from
        # quantity or the current paid balance at cancellation time.
        # The confirmed payment amount is the source of truth. Support
        # legacy field names as well as the current per-item `paid` field.
        paid_value = ordered_item.get(
            "paid",
            ordered_item.get(
                "amount_paid",
                ordered_item.get(
                    "paid_amount",
                    ordered_item.get("payment_amount", 0)
                )
            )
        )
        try:
            item_paid = max(0.0, float(paid_value or 0))
        except (ValueError, TypeError):
            item_paid = 0.0

        # Some older/imported orders record confirmation as a status without
        # persisting the numeric paid field. A confirmed-paid item represents
        # its full line total and must still reverse that revenue on cancellation.
        item_payment = ordered_item.get("payment", {})
        order_payment = target.get("payment", {})
        item_payment_status = str(
            ordered_item.get("payment_status")
            or (item_payment.get("status", "") if isinstance(item_payment, dict) else "")
        ).strip().lower()
        order_payment_status = str(
            target.get("payment_status")
            or (order_payment.get("status", "") if isinstance(order_payment, dict) else "")
        ).strip().lower()
        if item_paid <= 0 and (
            item_payment_status in {"paid", "fully paid", "confirmed", "confirmed paid"}
            or order_payment_status in {"paid", "fully paid", "confirmed", "confirmed paid"}
        ):
            try:
                item_paid = max(
                    0.0,
                    float(ordered_item.get("line_total") or (
                        float(ordered_item.get("qty", 0) or 0)
                        * float(ordered_item.get("price", 0) or 0)
                    ))
                )
            except (ValueError, TypeError):
                item_paid = 0.0

        allocations = ordered_item.get("revenue_allocations") or []
        reversed_amount = 0.0
        if allocations:
            for allocation in allocations:
                try:
                    amount = max(0.0, float(allocation.get("amount", 0) or 0))
                except (ValueError, TypeError):
                    amount = 0.0
                if amount <= 0:
                    continue
                batch_no = allocation.get("batch")
                match = next((b for b in stock if str(b.get("name", "")).strip().lower() == item_name and _same_stock_batch_number(b.get("batch", 1), batch_no)), None)
                if match is None:
                    continue
                try:
                    current_actual = max(0.0, float(match.get("actual", 0) or 0))
                except (ValueError, TypeError):
                    current_actual = 0.0
                reversal = min(current_actual, amount)
                match["actual"] = max(0.0, current_actual - reversal)
                reversed_amount += reversal

        # Legacy orders predate revenue_allocations. Use their recorded batch
        # usage to apportion the paid amount where possible.
        elif item_paid > 0 and usages:
            total_used_qty = 0.0
            for usage in usages:
                try:
                    total_used_qty += max(0.0, float(usage.get("qty", 0) or 0))
                except (ValueError, TypeError):
                    continue
            if total_used_qty > 0:
                for usage in usages:
                    try:
                        used_qty = max(0.0, float(usage.get("qty", 0) or 0))
                    except (ValueError, TypeError):
                        used_qty = 0.0
                    if used_qty <= 0:
                        continue
                    batch_no = usage.get("batch")
                    match = next((b for b in stock if str(b.get("name", "")).strip().lower() == item_name and _same_stock_batch_number(b.get("batch", 1), batch_no)), None)
                    if match is None:
                        continue
                    try:
                        current_actual = max(0.0, float(match.get("actual", 0) or 0))
                    except (ValueError, TypeError):
                        current_actual = 0.0
                    reversal = min(current_actual, item_paid * (used_qty / total_used_qty))
                    match["actual"] = max(0.0, current_actual - reversal)
                    reversed_amount += reversal

        # If a legacy batch reference is missing, reverse any remaining amount
        # from the same product's recorded actual revenue. This also covers
        # paid items whose batch-usage metadata was not saved.
        remaining_reversal = max(0.0, item_paid - reversed_amount)
        if remaining_reversal > 0:
            revenue_batches = []
            for batch in stock:
                if str(batch.get("name", "")).strip().lower() != item_name:
                    continue
                try:
                    batch_actual = max(0.0, float(batch.get("actual", 0) or 0))
                except (ValueError, TypeError):
                    batch_actual = 0.0
                if batch_actual > 0:
                    revenue_batches.append((batch, batch_actual))
            total_product_actual = sum(amount for _, amount in revenue_batches)
            if total_product_actual > 0:
                remaining_reversal = min(remaining_reversal, total_product_actual)
                for index, (batch, batch_actual) in enumerate(revenue_batches):
                    share = (remaining_reversal if index == len(revenue_batches) - 1
                             else remaining_reversal * batch_actual / total_product_actual)
                    reversal = min(batch_actual, share)
                    batch["actual"] = max(0.0, batch_actual - reversal)

        if qty_to_restore > 0:
            batches = sorted([b for b in stock if not b.get("deleted", False) and str(b.get("name", "")).strip().lower() == item_name], key=lambda b: b.get("batch", 1))
            for batch in batches:
                try:
                    original = float(batch.get("initial_quantity", 0) or 0)
                    remaining = float(batch.get("remaining_qty", 0) or 0)
                except (ValueError, TypeError):
                    original, remaining = 0.0, 0.0
                restore = min(qty_to_restore, max(0.0, original - remaining))
                batch["remaining_qty"] = remaining + restore
                qty_to_restore -= restore
                if qty_to_restore <= 0:
                    break

    save_stock_items(tenant_id, stock)
    orders = [o for o in orders if str(o.get("order_id", "")) != order_id]
    save_orders(tenant_id, orders)

    # Remove associated order-level receipt records when they are keyed by this order.
    for store_name in ("documentation_store.json", "documents.json", "receipts.json"):
        records = load_json(store_name, tenant_id, [])
        if isinstance(records, list):
            filtered = [r for r in records if not isinstance(r, dict) or str(r.get("order_id", r.get("reference", ""))) != order_id]
            if len(filtered) != len(records):
                save_json(filtered, store_name, tenant_id)

    flash("Order cancelled and deleted. Stock quantities have been restored where applicable.", "success")
    if is_customer:
        return redirect(url_for("home", tenant_id=tenant_id))
    if is_department and not is_admin:
        return redirect(url_for("department_dashboard", tenant_id=tenant_id, section="active"))
    return redirect(url_for("admin_dashboard", tenant_id=tenant_id))


@app.route("/logout")
def logout():
    tenant_id = session.get("tenant_id")
    session.clear()
    return redirect(url_for(
        "gateway",
        tenant_id=tenant_id or None,
        destination="management",
    ))



if __name__ == "__main__":
    print("STARTING SERVER...")
    socketio.run(
    app,
    host="0.0.0.0",
    port=int(os.environ.get("PORT", "5001")),
    debug=False,
    use_reloader=False,
    allow_unsafe_werkzeug=True
)
