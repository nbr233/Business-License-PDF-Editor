"""Web application for editing the Aesthetic Finishes.pdf license template with Auth & Admin Panel."""

from __future__ import annotations

import io
import os
import secrets
import time
import webbrowser
from functools import wraps
from threading import Timer
from typing import Any, Callable

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass

from flask import (
    Flask,
    Response,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from werkzeug.middleware.proxy_fix import ProxyFix

from db import (
    ACTIVE_TTL_SECONDS,
    authenticate_account,
    clear_account_session,
    create_account,
    delete_account,
    get_account_by_id,
    init_db,
    is_postgres_configured,
    list_accounts,
    ping_db,
    regenerate_account_key,
    start_user_session,
    toggle_account_active,
    touch_account_last_seen,
    update_active_users,
)
from pdf_editor import (
    build_license_pdf_bytes,
    generate_random_license_number,
    generate_random_manager_name,
    generate_random_tax_registration,
    render_pdf_page_png,
    sanitize_filename,
)

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
app.secret_key = (
    os.environ.get("SECRET_KEY")
    or "local-dev-secret-change-in-production-7f9a2b4c8e1d"
)
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("RENDER", "").lower() == "true",
)


def _init_db_with_retry(attempts: int = 3, delay: float = 1.5) -> None:
    for idx in range(attempts):
        try:
            init_db()
            return
        except Exception:
            if idx == attempts - 1:
                raise
            time.sleep(delay)


# Initialize database schema & bootstrap admin on startup
_init_db_with_retry()


def _is_api_request() -> bool:
    return request.path.startswith("/api/") or request.is_json


def _get_request_tab_id() -> str:
    tab_id = (request.headers.get("X-Tab-Id") or "").strip()
    if not tab_id and request.is_json:
        data = request.get_json(silent=True)
        if isinstance(data, dict):
            tab_id = (data.get("client_id") or "").strip()
    return tab_id[:128]


def _validate_current_session() -> tuple[dict[str, Any] | None, str | None]:
    """Verify the Flask session against DB and enforce single-device/single-tab login."""
    account_id = session.get("account_id")
    if not account_id:
        return None, None

    account = get_account_by_id(int(account_id))
    if not account or not account["is_active"]:
        session.clear()
        return None, "account_disabled"

    token = session.get("session_token")
    if not token or token != account.get("active_session_token"):
        session.clear()
        return None, "other_device"

    # Enforce per-tab ownership on API calls without clearing the shared browser cookie
    if _is_api_request() and account.get("active_tab_id"):
        req_tab = _get_request_tab_id()
        if not req_tab or req_tab != account.get("active_tab_id"):
            return None, "other_tab"

    return account, None


def login_required(*, admin_only: bool = False) -> Callable:
    def decorator(fn: Callable) -> Callable:
        @wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            account, reason = _validate_current_session()
            if not account:
                if _is_api_request():
                    login_url = url_for("login", reason=reason) if reason else url_for("login")
                    return (
                        jsonify(
                            {
                                "error": reason or "unauthorized",
                                "redirect": login_url,
                            }
                        ),
                        401,
                    )
                if reason:
                    return redirect(url_for("login", reason=reason))
                return redirect(url_for("login"))

            if admin_only and account["role"] != "admin":
                if _is_api_request():
                    return jsonify({"error": "forbidden"}), 403
                return redirect(url_for("index"))

            g.current_user = account
            return fn(*args, **kwargs)

        return wrapper

    return decorator


def _extract_payload() -> dict[str, str]:
    data = request.get_json(silent=True) if request.is_json else request.values
    return {
        "license_number": (data.get("license_number") or "").strip(),
        "company_name": (data.get("company_name") or "").strip(),
        "company_type": (data.get("company_type") or "").strip(),
        "tax_registration": (data.get("tax_registration") or "").strip(),
        "address": data.get("address") or "",
        "manager_name": (data.get("manager_name") or "").strip(),
        "phone_number": (data.get("phone_number") or "").strip(),
    }


@app.get("/health")
def health() -> tuple[Response, int]:
    db_ok = ping_db()
    status_code = 200 if db_ok else 503
    return jsonify({"status": "ok" if db_ok else "degraded", "postgres": is_postgres_configured()}), status_code


@app.route("/login", methods=["GET", "POST"])
def login():
    error = None
    reason = request.args.get("reason")
    if reason == "other_device":
        error = "You were logged out because this ID signed in on another tab, browser, or device."
    elif reason == "other_tab":
        error = "This ID is active in another tab or window. Sign in here to switch to this tab (the previous one will be logged out)."
    elif reason == "account_disabled":
        error = "Your account has been deactivated by an administrator."

    userid_value = ""
    if request.method == "POST":
        userid_value = (request.form.get("userid") or "").strip()
        activation_key = (request.form.get("activation_key") or "").strip()
        tab_id = (request.form.get("tab_id") or "").strip() or secrets.token_hex(16)
        account, auth_error = authenticate_account(userid_value, activation_key)
        if auth_error or not account:
            error = auth_error or "Invalid credentials."
        else:
            session.clear()
            session["account_id"] = account["id"]
            session["session_token"] = start_user_session(account["id"], tab_id=tab_id)
            if account["role"] == "admin":
                return redirect(url_for("admin_dashboard"))
            return redirect(url_for("index"))

    return render_template("login.html", error=error, userid=userid_value)


@app.route("/logout", methods=["GET", "POST"])
def logout():
    account_id = session.get("account_id")
    token = session.get("session_token")
    if account_id:
        clear_account_session(int(account_id), expected_token=token)
    session.clear()
    return redirect(url_for("login"))


@app.get("/")
@login_required()
def index():
    user = g.current_user
    active_count = max(1, update_active_users())
    return render_template(
        "index.html",
        current_user=user,
        initial_license=generate_random_license_number(),
        initial_tax=generate_random_tax_registration(),
        initial_manager=generate_random_manager_name(),
        initial_active_users=active_count,
    )


@app.get("/admin")
@login_required(admin_only=True)
def admin_dashboard():
    user = g.current_user
    accounts = list_accounts()
    now = time.time()
    for acc in accounts:
        last_seen = acc.get("last_seen")
        acc["is_online"] = bool(
            acc.get("active_session_token")
            and last_seen
            and (now - float(last_seen)) <= ACTIVE_TTL_SECONDS
        )
    active_count = max(1, update_active_users())
    created_account = session.pop("last_created_account", None)
    return render_template(
        "admin.html",
        current_user=user,
        accounts=accounts,
        created_account=created_account,
        initial_active_users=active_count,
        using_postgres=is_postgres_configured(),
    )


@app.post("/admin/accounts")
@login_required(admin_only=True)
def admin_create_account():
    role = (request.form.get("role") or "").strip().lower()
    name = (request.form.get("name") or "").strip()
    email = (request.form.get("email") or "").strip()
    userid = (request.form.get("userid") or "").strip()
    try:
        created = create_account(name=name, email=email, userid=userid, role=role)
        session["last_created_account"] = {
            "name": created["name"],
            "email": created["email"],
            "userid": created["userid"],
            "role": created["role"],
            "activation_key": created["activation_key"],
        }
        flash(
            f"{created['role'].title()} '{created['userid']}' created with 18-digit key.",
            "success",
        )
    except ValueError as exc:
        flash(str(exc), "error")
    return redirect(url_for("admin_dashboard"))


@app.post("/admin/accounts/<int:account_id>/regenerate")
@login_required(admin_only=True)
def admin_regenerate_key(account_id: int):
    acc = get_account_by_id(account_id)
    if not acc:
        flash("Account not found.", "error")
        return redirect(url_for("admin_dashboard"))
    new_key = regenerate_account_key(account_id)
    session["last_created_account"] = {
        "name": acc["name"],
        "email": acc["email"],
        "userid": acc["userid"],
        "role": acc["role"],
        "activation_key": new_key,
    }
    flash(f"Generated a new 18-digit key for '{acc['userid']}'.", "success")
    return redirect(url_for("admin_dashboard"))


@app.post("/admin/accounts/<int:account_id>/toggle")
@login_required(admin_only=True)
def admin_toggle_account(account_id: int):
    if account_id == g.current_user["id"]:
        flash("You cannot deactivate your own admin account.", "error")
        return redirect(url_for("admin_dashboard"))
    try:
        new_state = toggle_account_active(account_id)
        flash(
            f"Account {'activated' if new_state else 'deactivated'}.",
            "success",
        )
    except ValueError as exc:
        flash(str(exc), "error")
    return redirect(url_for("admin_dashboard"))


@app.post("/admin/accounts/<int:account_id>/kick")
@login_required(admin_only=True)
def admin_kick_account(account_id: int):
    clear_account_session(account_id)
    flash("Active session cleared.", "success")
    return redirect(url_for("admin_dashboard"))


@app.post("/admin/accounts/<int:account_id>/delete")
@login_required(admin_only=True)
def admin_delete_account(account_id: int):
    if account_id == g.current_user["id"]:
        flash("You cannot delete your own currently logged-in account.", "error")
        return redirect(url_for("admin_dashboard"))
    delete_account(account_id)
    flash("Account deleted.", "success")
    return redirect(url_for("admin_dashboard"))


@app.get("/api/randomize")
@login_required()
def api_randomize():
    return jsonify(
        {
            "license_number": generate_random_license_number(),
            "tax_registration": generate_random_tax_registration(),
            "manager_name": generate_random_manager_name(),
        }
    )


@app.post("/api/heartbeat")
@login_required()
def api_heartbeat():
    data = request.get_json(silent=True) or {}
    client_id = data.get("client_id") or request.values.get("client_id")
    user = g.current_user
    touch_account_last_seen(user["id"])
    count = update_active_users(client_id, userid=user["userid"])
    return jsonify({"active_users": count})


@app.post("/api/leave")
def api_leave():
    data = request.get_json(force=True, silent=True)
    client_id = None
    if isinstance(data, dict):
        client_id = data.get("client_id")
    if not client_id:
        client_id = request.values.get("client_id")
    count = update_active_users(client_id, remove=True)
    return jsonify({"active_users": count})


@app.post("/api/preview")
@login_required()
def api_preview():
    payload = _extract_payload()
    try:
        page_index = int(request.args.get("page", 0))
    except ValueError:
        page_index = 0
    pdf_bytes = build_license_pdf_bytes(**payload)
    png_bytes = render_pdf_page_png(pdf_bytes, page_index=page_index, dpi=150)
    return send_file(
        io.BytesIO(png_bytes),
        mimetype="image/png",
        max_age=0,
    )


@app.post("/api/download")
@login_required()
def api_download():
    payload = _extract_payload()
    pdf_bytes = build_license_pdf_bytes(**payload)
    filename = sanitize_filename(payload["company_name"])
    return send_file(
        io.BytesIO(pdf_bytes),
        mimetype="application/pdf",
        as_attachment=True,
        download_name=filename,
    )


if __name__ == "__main__":
    is_cloud = "PORT" in os.environ
    host = "0.0.0.0" if is_cloud else "127.0.0.1"
    port = int(os.environ.get("PORT", "5000"))
    print(f"Starting Business License PDF Editor at http://{host}:{port}")
    if not is_cloud:
        Timer(1.0, lambda: webbrowser.open(f"http://127.0.0.1:{port}")).start()
    app.run(host=host, port=port, debug=False)
