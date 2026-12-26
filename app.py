"""Web application for editing the Aesthetic Finishes.pdf license template with Auth & Admin Panel."""

from __future__ import annotations

import io
import logging
import os
import secrets
import threading
import time
import webbrowser
from datetime import datetime
from email.utils import parseaddr
from functools import wraps
from threading import Timer
from typing import Any, Callable

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass

import pymupdf
import requests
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
    MAX_SUBSCRIPTION_PLANS,
    activate_manual_subscription,
    authenticate_account,
    check_and_record_rate_limit,
    clear_account_session,
    create_account,
    create_custom_font,
    create_custom_template,
    create_payment_method,
    create_subscription_plan,
    delete_account,
    delete_custom_font,
    delete_custom_template,
    delete_payment_method,
    delete_subscription_plan,
    extend_user_subscription,
    get_account_by_activation_key,
    get_account_by_id,
    get_accounts_by_email,
    get_app_settings,
    get_custom_template_by_id,
    get_custom_template_by_slug,
    get_payment_method_by_id,
    get_subscription_plan_by_id,
    get_user_more_values,
    get_user_subscription_summary,
    init_db,
    is_postgres_configured,
    list_accounts,
    list_all_subscriptions,
    list_custom_fonts,
    list_custom_templates,
    list_payment_methods,
    list_payment_submissions,
    list_subscription_plans,
    list_user_payments,
    list_user_subscriptions,
    ping_db,
    regenerate_account_key,
    register_user_with_trial,
    reject_payment_request,
    save_user_more_values,
    set_account_allowed_templates,
    set_subscription_status,
    start_user_session,
    submit_payment_request,
    suspend_user_active_subscriptions,
    toggle_account_active,
    toggle_payment_method,
    toggle_subscription_plan,
    touch_account_last_seen,
    update_active_users,
    update_app_settings,
    update_custom_template,
    update_payment_method,
    update_subscription_plan,
    verify_payment_and_activate,
)
from pdf_editor import (
    COUNTRY_TEMPLATES,
    FONT_STYLES,
    build_custom_template_pdf_bytes,
    build_license_pdf_bytes,
    extract_pdf_template_structure,
    generate_custom_field_random_value,
    generate_random_license_number,
    generate_random_manager_name,
    generate_random_tax_registration,
    get_pdf_page_count,
    render_pdf_page_png,
    render_pdf_page_preview_jpeg,
    sanitize_filename,
)

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
_secret_key = (os.environ.get("SECRET_KEY") or "").strip()
if not _secret_key:
    if os.environ.get("RENDER", "").lower() == "true":
        logging.warning("SECRET_KEY is not set on Render; set SECRET_KEY in Environment Variables.")
    _secret_key = "local-dev-secret-change-in-production-7f9a2b4c8e1d"
app.secret_key = _secret_key
app.config.update(
    MAX_CONTENT_LENGTH=15 * 1024 * 1024,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("RENDER", "").lower() == "true",
)


@app.template_filter("datetime_fmt")
def _datetime_fmt(ts: Any) -> str:
    if not ts:
        return "—"
    try:
        return datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError, OSError):
        return "—"


def _smtp_configured() -> bool:
    return bool(
        (os.environ.get("SMTP_HOST") or "").strip()
        and (os.environ.get("SMTP_USER") or "").strip()
        and (os.environ.get("SMTP_PASSWORD") or "").strip()
    )


def _send_email(*, to_email: str, subject: str, body: str) -> tuple[bool, str]:
    """Send an email using the Brevo HTTP REST API. Returns (ok, reason)."""
    api_key = (os.environ.get("BREVO_API_KEY") or "").strip()
    from_addr = (
        os.environ.get("SMTP_FROM")
        or os.environ.get("SMTP_USER")
        or ""
    ).strip()

    if not api_key:
        logging.warning("BREVO_API_KEY not configured; skipping recovery email to %s", to_email)
        return False, "smtp_not_configured"
    if not from_addr:
        logging.warning("SMTP_FROM not configured; skipping recovery email to %s", to_email)
        return False, "smtp_not_configured"

    sender_name, sender_email = parseaddr(from_addr)
    sender: dict[str, str] = {"email": sender_email or from_addr}
    if sender_name:
        sender["name"] = sender_name

    payload = {
        "sender": sender,
        "to": [{"email": to_email}],
        "subject": subject,
        "textContent": body,
    }
    headers = {
        "api-key": api_key,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }

    try:
        resp = requests.post(
            "https://api.brevo.com/v3/smtp/email",
            json=payload,
            headers=headers,
            timeout=15,
        )
        if not (200 <= resp.status_code < 300):
            logging.error(
                "Brevo API error %s sending email to %s: %s",
                resp.status_code,
                to_email,
                resp.text,
            )
            if "unauthorized" in resp.text.lower() and "ip" in resp.text.lower():
                return False, "smtp_unauthorized_ip"
            resp.raise_for_status()
        return True, "sent"
    except requests.RequestException:
        logging.exception("Failed to send recovery email to %s via Brevo API", to_email)
        return False, "send_failed"
    except Exception:
        logging.exception("Failed to send recovery email to %s", to_email)
        return False, "send_failed"


def _get_client_ip() -> str:
    return (request.remote_addr or "unknown").strip()[:80]


def subscription_required(fn: Callable) -> Callable:
    """Block expired/suspended/unsubscribed non-admin users from protected features."""
    @wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        user = g.current_user
        sub_summary = get_user_subscription_summary(user)
        g.subscription_summary = sub_summary
        if not sub_summary["has_access"]:
            if _is_api_request():
                return (
                    jsonify(
                        {
                            "error": "subscription_required",
                            "status": sub_summary["status"],
                            "message": "Your subscription or free trial is not active. Please choose a plan to continue.",
                            "redirect": url_for("plans_page"),
                        }
                    ),
                    402,
                )
            return redirect(url_for("plans_page"))
        return fn(*args, **kwargs)
    return wrapper


@app.errorhandler(413)
def file_too_large(_err):
    if _is_api_request():
        return jsonify({"error": "File is too large (max 15 MB)."}), 413
    flash("Uploaded PDF exceeds the 15 MB limit.", "error")
    return redirect(url_for("admin_dashboard"))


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


def _get_all_countries() -> dict[str, dict[str, Any]]:
    countries: dict[str, dict[str, Any]] = {
        code: {"label": meta["label"], "builtin": True}
        for code, meta in COUNTRY_TEMPLATES.items()
    }
    for tmpl in list_custom_templates(include_pdf=False):
        if tmpl.get("is_active", True):
            countries[tmpl["slug"]] = {
                "label": tmpl["country_name"],
                "builtin": False,
                "id": tmpl["id"],
            }
    return countries


def _get_allowed_countries_for_user(user: dict[str, Any]) -> dict[str, dict[str, Any]]:
    all_countries = _get_all_countries()
    if user.get("role") == "admin":
        return all_countries
    allowed = user.get("allowed_templates_list")
    if allowed is None:
        return all_countries
    allowed_set = set(allowed)
    return {slug: meta for slug, meta in all_countries.items() if slug in allowed_set}


def _is_country_allowed_for_user(user: dict[str, Any], country_slug: str) -> bool:
    if user.get("role") == "admin":
        return True
    allowed = user.get("allowed_templates_list")
    if allowed is None:
        return True
    return country_slug in set(allowed)


def _parse_allowed_templates_from_form() -> list[str] | None:
    """Parse template access mode/checkboxes from an admin form.
    Returns None for 'all templates', or a list of allowed slugs.
    """
    mode = (request.form.get("template_access_mode") or "").strip().lower()
    if mode == "all":
        return None
    if mode == "selected":
        return [s.strip().lower() for s in request.form.getlist("allowed_templates") if s.strip()]
    return None


def _extract_payload() -> dict[str, Any]:
    data = request.get_json(silent=True) if request.is_json else request.values
    raw_country = (data.get("country") or "dubai").strip().lower()
    raw_values = data.get("values")
    values = (
        {str(k): str(v) for k, v in raw_values.items()}
        if isinstance(raw_values, dict)
        else {}
    )
    raw_fonts = data.get("field_fonts")
    field_fonts = (
        {str(k): str(v) for k, v in raw_fonts.items()}
        if isinstance(raw_fonts, dict)
        else {}
    )
    return {
        "country": raw_country,
        "values": values,
        "field_fonts": field_fonts,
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
            sub_summary = get_user_subscription_summary(account)
            if not sub_summary["has_access"]:
                return redirect(url_for("plans_page"))
            return redirect(url_for("index"))

    return render_template("login.html", error=error, userid=userid_value)


@app.route("/register", methods=["GET", "POST"])
def register():
    error = None
    created = None
    form_data = {"name": "", "email": "", "phone": "", "username": ""}
    settings = get_app_settings()
    trial_hours_raw = settings.get("trial_duration_hours", "3")
    try:
        trial_hours_val = float(trial_hours_raw)
        trial_label = (
            f"{int(trial_hours_val)} hour{'s' if int(trial_hours_val) != 1 else ''}"
            if trial_hours_val.is_integer()
            else f"{trial_hours_val:g} hours"
        )
    except ValueError:
        trial_hours_val = 3.0
        trial_label = "3 hours"

    if request.method == "POST":
        name = (request.form.get("name") or "").strip()
        email = (request.form.get("email") or "").strip()
        phone = (request.form.get("phone") or "").strip()
        username = (request.form.get("username") or "").strip()
        form_data = {"name": name, "email": email, "phone": phone, "username": username}

        ip = _get_client_ip()
        if not check_and_record_rate_limit(f"reg:{ip}", max_attempts=10, window_seconds=900):
            error = "Too many registration attempts. Please try again later."
        else:
            try:
                account, trial_sub = register_user_with_trial(
                    name=name,
                    email=email,
                    phone=phone,
                    username=username,
                )
                created = {
                    "name": account["name"],
                    "userid": account["userid"],
                    "email": account["email"],
                    "phone": account.get("phone", ""),
                    "activation_key": account["activation_key"],
                    "trial_started": trial_sub is not None,
                    "trial_label": trial_label,
                    "trial_expires_at": trial_sub["expires_at"] if trial_sub else None,
                }
            except ValueError as exc:
                error = str(exc)
            except Exception:
                logging.exception("Unexpected error during user registration")
                error = "Could not create account right now. Please try again."

    return render_template(
        "register.html",
        error=error,
        created=created,
        form_data=form_data,
        trial_hours=trial_hours_val,
        trial_label=trial_label,
    )


@app.get("/recover")
def recover_page():
    return render_template("login.html", error=None, userid="", show_recovery=True)


@app.post("/api/recover/username")
def api_recover_username():
    data = request.get_json(silent=True) or request.form
    activation_key = (data.get("activation_key") or "").strip()
    if not activation_key or len(activation_key) < 6:
        return jsonify({"error": "Please enter a valid Activation Key."}), 400

    ip = _get_client_ip()
    if not check_and_record_rate_limit(f"rec_u_ip:{ip}", max_attempts=5, window_seconds=900):
        return jsonify({"error": "Too many recovery attempts. Please wait 15 minutes and try again."}), 429
    if not check_and_record_rate_limit(f"rec_u_k:{activation_key[:10]}", max_attempts=3, window_seconds=900):
        return jsonify({"error": "Too many attempts for this key. Please wait 15 minutes."}), 429

    account = get_account_by_activation_key(activation_key)
    if account and account.get("email"):
        _send_email(
            to_email=account["email"],
            subject="Your Username Recovery — Business License PDF Editor",
            body=(
                f"Hello,\n\n"
                f"You requested your username.\n"
                f"Username: {account['userid']}\n\n"
                f"If you did not request this, please ignore this email.\n"
            ),
        )
    # Always return generic message so attackers cannot probe valid keys
    return jsonify(
        {
            "ok": True,
            "message": "If an account matches that Activation Key, the Username has been sent to its registered email address.",
        }
    )


@app.post("/api/recover/key")
def api_recover_key():
    data = request.get_json(silent=True) or request.form
    email = (data.get("email") or "").strip().lower()
    if not email or "@" not in email:
        return jsonify({"error": "Please enter a valid Email Address."}), 400

    ip = _get_client_ip()
    if not check_and_record_rate_limit(f"rec_k_ip:{ip}", max_attempts=5, window_seconds=900):
        return jsonify({"error": "Too many recovery attempts. Please wait 15 minutes and try again."}), 429
    if not check_and_record_rate_limit(f"rec_k_e:{email}", max_attempts=3, window_seconds=900):
        return jsonify({"error": "Too many recovery requests for this email. Please wait 15 minutes."}), 429

    accounts = get_accounts_by_email(email)
    send_ok = True
    send_reason = "sent"
    if accounts:
        lines = [
            f"Username: {a['userid']}\nActivation Key: {a['activation_key']}"
            for a in accounts
        ]
        send_ok, send_reason = _send_email(
            to_email=email,
            subject="Account Recovery (Username & Activation Key) — Business License PDF Editor",
            body=(
                "Hello,\n\n"
                "Here are your account login details:\n\n"
                + "\n\n".join(lines)
                + "\n\nKeep your Activation Key confidential.\n"
                "If you did not request this, please contact support immediately.\n"
            ),
        )
    if accounts and not send_ok:
        if send_reason == "smtp_unauthorized_ip":
            return (
                jsonify(
                    {
                        "error": "Email server blocked this request (Unauthorized IP address). Please authorize this server IP in your Brevo/SMTP security settings."
                    }
                ),
                503,
            )
        if send_reason == "smtp_not_configured":
            return (
                jsonify(
                    {
                        "error": "Email recovery is not configured yet. Please contact the administrator."
                    }
                ),
                503,
            )
        return (
            jsonify(
                {
                    "error": "Could not send recovery email right now. Please try again later or contact support."
                }
            ),
            502,
        )
    return jsonify(
        {
            "ok": True,
            "message": "If an account matches that Email Address, your Username and Activation Key have been sent to your email.",
        }
    )


@app.get("/plans")
@login_required()
def plans_page():
    user = g.current_user
    sub_summary = get_user_subscription_summary(user)
    plans = list_subscription_plans(active_only=True)
    payment_methods = list_payment_methods(active_only=True, include_qr=False)
    settings = get_app_settings()
    user_payments = list_user_payments(user["id"])[:10]
    active_count = max(1, update_active_users())
    return render_template(
        "plans.html",
        current_user=user,
        subscription=sub_summary,
        plans=plans,
        payment_methods=payment_methods,
        settings=settings,
        user_payments=user_payments,
        initial_active_users=active_count,
    )


@app.post("/api/plans/submit-payment")
@login_required()
def api_submit_payment():
    data = request.get_json(silent=True) or request.form
    try:
        plan_id = int(data.get("plan_id") or 0)
    except (TypeError, ValueError):
        return jsonify({"error": "Please select a valid subscription plan."}), 400
    txid = (data.get("txid") or "").strip()
    payment_phone = (data.get("payment_phone") or "").strip()

    try:
        payment = submit_payment_request(
            account_id=g.current_user["id"],
            plan_id=plan_id,
            txid=txid,
            payment_phone=payment_phone,
        )
        return jsonify(
            {
                "ok": True,
                "message": "Payment submitted successfully! Your subscription will activate once an administrator verifies your Transaction ID.",
                "payment": {
                    "id": payment["id"],
                    "plan_name": payment["plan_name"],
                    "amount": payment["amount"],
                    "currency": payment["currency"],
                    "txid": payment["txid"],
                    "status": payment["status"],
                },
            }
        )
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception:
        logging.exception("Unexpected error submitting payment")
        return jsonify({"error": "Could not submit payment right now. Please try again."}), 500


@app.get("/api/me/subscription")
@login_required()
def api_me_subscription():
    return jsonify(get_user_subscription_summary(g.current_user))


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
@subscription_required
def index():
    user = g.current_user
    sub_summary = g.subscription_summary
    active_count = max(1, update_active_users())
    countries = _get_allowed_countries_for_user(user)
    if not countries:
        return render_template(
            "index.html",
            current_user=user,
            countries={},
            selected_country="",
            no_templates_assigned=True,
            custom_template=None,
            more_values={},
            custom_random_values={},
            page_count=1,
            subscription=sub_summary,
            initial_license=generate_random_license_number(),
            initial_tax=generate_random_tax_registration(),
            initial_manager=generate_random_manager_name(),
            initial_active_users=active_count,
        )
    selected_country = (request.args.get("country") or next(iter(countries))).strip().lower()
    if selected_country not in countries:
        selected_country = next(iter(countries))

    custom_template = None
    more_values: dict[str, str] = {}
    custom_random_values: dict[str, str] = {}
    page_count = 3
    if selected_country != "dubai":
        tmpl = get_custom_template_by_slug(selected_country, include_pdf=True)
        if tmpl:
            page_count = get_pdf_page_count(tmpl["pdf_bytes"])
            norm_fields = []
            for f in tmpl["fields"]:
                nf = dict(f)
                sec = (nf.get("section") or ("more" if nf.get("is_more") else "main")).strip().lower()
                if sec not in ("random", "main", "more"):
                    sec = "main"
                nf["section"] = sec
                nf["is_more"] = sec == "more"
                norm_fields.append(nf)
                if sec == "random":
                    custom_random_values[str(nf.get("id") or "")] = generate_custom_field_random_value(nf)
            custom_template = {
                "id": tmpl["id"],
                "slug": tmpl["slug"],
                "country_name": tmpl["country_name"],
                "original_filename": tmpl["original_filename"],
                "fields": norm_fields,
                "page_count": page_count,
            }
            more_values = get_user_more_values(user["id"], selected_country)
        else:
            selected_country = "dubai"

    return render_template(
        "index.html",
        current_user=user,
        countries=countries,
        selected_country=selected_country,
        custom_template=custom_template,
        more_values=more_values,
        custom_random_values=custom_random_values,
        page_count=page_count,
        subscription=sub_summary,
        initial_license=generate_random_license_number(),
        initial_tax=generate_random_tax_registration(),
        initial_manager=generate_random_manager_name(),
        initial_active_users=active_count,
    )


def _super_admin_userid() -> str:
    return (os.environ.get("INITIAL_ADMIN_USERID") or "admin").strip().lower()


def _is_super_admin(account: dict[str, Any] | None) -> bool:
    if not account:
        return False
    return (
        str(account.get("role") or "").strip().lower() == "admin"
        and str(account.get("userid") or "").strip().lower() == _super_admin_userid()
    )


def _cannot_manage_account(target: dict[str, Any] | None) -> bool:
    return bool(target and _is_super_admin(target) and not _is_super_admin(g.current_user))


@app.get("/admin")
@login_required(admin_only=True)
def admin_dashboard():
    user = g.current_user
    accounts = list_accounts()
    if not _is_super_admin(user):
        accounts = [acc for acc in accounts if not _is_super_admin(acc)]
    now = time.time()
    user_sub_map: dict[int, dict[str, Any]] = {}
    for acc in accounts:
        last_seen = acc.get("last_seen")
        acc["is_online"] = bool(
            acc.get("active_session_token")
            and last_seen
            and (now - float(last_seen)) <= ACTIVE_TTL_SECONDS
        )
        user_sub_map[acc["id"]] = get_user_subscription_summary(acc)
    custom_templates = list_custom_templates(include_pdf=False)
    custom_fonts = list_custom_fonts(include_bytes=False)
    plans = list_subscription_plans(active_only=False)
    payment_methods = list_payment_methods(active_only=False, include_qr=False)
    settings = get_app_settings()
    pay_status = (request.args.get("pay_status") or "").strip().lower()
    pay_search = (request.args.get("pay_search") or "").strip()
    payments = list_payment_submissions(status_filter=pay_status, search=pay_search, limit=200)
    all_subs = list_all_subscriptions(limit=200)
    pending_payments_count = sum(1 for p in list_payment_submissions(status_filter="pending", limit=500))
    active_count = max(1, update_active_users())
    created_account = session.pop("last_created_account", None)
    active_section = (request.args.get("section") or "users").strip().lower()
    if active_section not in ("users", "templates", "fonts", "subscriptions"):
        active_section = "users"
    active_panel = (request.args.get("panel") or "").strip().lower()
    all_countries = _get_all_countries()
    return render_template(
        "admin.html",
        current_user=user,
        accounts=accounts,
        user_sub_map=user_sub_map,
        custom_templates=custom_templates,
        all_countries=all_countries,
        custom_fonts=custom_fonts,
        plans=plans,
        payment_methods=payment_methods,
        max_plans=MAX_SUBSCRIPTION_PLANS,
        settings=settings,
        payments=payments,
        pay_status=pay_status,
        pay_search=pay_search,
        pending_payments_count=pending_payments_count,
        all_subscriptions=all_subs,
        active_section=active_section,
        active_panel=active_panel,
        smtp_configured=_smtp_configured(),
        created_account=created_account,
        initial_active_users=active_count,
        using_postgres=is_postgres_configured(),
    )


def _parse_features_text(raw: str) -> list[str]:
    return [line.strip() for line in (raw or "").replace("\r\n", "\n").split("\n") if line.strip()]


@app.post("/admin/plans")
@login_required(admin_only=True)
def admin_create_plan():
    try:
        create_subscription_plan(
            name=request.form.get("name") or "",
            price=float(request.form.get("price") or 0),
            currency=request.form.get("currency") or get_app_settings().get("currency", "BDT"),
            duration_days=int(request.form.get("duration_days") or 30),
            description=request.form.get("description") or "",
            features=_parse_features_text(request.form.get("features") or ""),
            badge=request.form.get("badge") or "",
            display_order=int(request.form.get("display_order") or 1),
            is_active=request.form.get("is_active") in ("on", "1", "true", "yes"),
        )
        flash("Subscription plan created.", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    except Exception:
        logging.exception("Failed to create subscription plan")
        flash("Could not create plan. Please check the values.", "error")
    return redirect(url_for("admin_dashboard", section="subscriptions"))


@app.post("/admin/plans/<int:plan_id>/edit")
@login_required(admin_only=True)
def admin_edit_plan(plan_id: int):
    try:
        update_subscription_plan(
            plan_id,
            name=request.form.get("name") or "",
            price=float(request.form.get("price") or 0),
            currency=request.form.get("currency") or get_app_settings().get("currency", "BDT"),
            duration_days=int(request.form.get("duration_days") or 30),
            description=request.form.get("description") or "",
            features=_parse_features_text(request.form.get("features") or ""),
            badge=request.form.get("badge") or "",
            display_order=int(request.form.get("display_order") or 1),
            is_active=request.form.get("is_active") in ("on", "1", "true", "yes"),
        )
        flash("Subscription plan updated. Existing subscriptions remain unaffected.", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    except Exception:
        logging.exception("Failed to update subscription plan")
        flash("Could not update plan. Please check the values.", "error")
    return redirect(url_for("admin_dashboard", section="subscriptions"))


@app.post("/admin/plans/<int:plan_id>/toggle")
@login_required(admin_only=True)
def admin_toggle_plan(plan_id: int):
    try:
        new_state = toggle_subscription_plan(plan_id)
        flash(f"Plan {'enabled' if new_state else 'disabled'}.", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    return redirect(url_for("admin_dashboard", section="subscriptions"))


@app.post("/admin/plans/<int:plan_id>/delete")
@login_required(admin_only=True)
def admin_delete_plan(plan_id: int):
    try:
        delete_subscription_plan(plan_id)
        flash("Subscription plan deleted.", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    return redirect(url_for("admin_dashboard", section="subscriptions"))


@app.post("/admin/settings")
@login_required(admin_only=True)
def admin_save_settings():
    trial_raw = (request.form.get("trial_duration_hours") or "3").strip()
    try:
        trial_val = float(trial_raw)
        if trial_val < 0 or trial_val > 720:
            raise ValueError("Trial duration must be between 0 and 720 hours.")
    except ValueError as exc:
        flash(str(exc), "error")
        return redirect(url_for("admin_dashboard", section="subscriptions"))

    update_app_settings(
        {
            "trial_duration_hours": str(int(trial_val) if trial_val.is_integer() else trial_val),
            "currency": (request.form.get("currency") or "BDT").strip().upper()[:10],
            "payment_phone": (request.form.get("payment_phone") or "").strip()[:40],
            "payment_methods": (request.form.get("payment_methods") or "").strip()[:200],
            "payment_instructions": (request.form.get("payment_instructions") or "").strip()[:1000],
            "payment_extra_details": (request.form.get("payment_extra_details") or "").strip()[:600],
        }
    )
    flash("Subscription settings saved.", "success")
    return redirect(url_for("admin_dashboard", section="subscriptions"))


_ALLOWED_QR_MIMES = {
    "image/png": "image/png",
    "image/jpeg": "image/jpeg",
    "image/jpg": "image/jpeg",
    "image/webp": "image/webp",
    "image/gif": "image/gif",
}


def _read_uploaded_qr_image(file_storage) -> tuple[bytes | None, str]:
    if not file_storage or not file_storage.filename:
        return None, ""
    data = file_storage.read()
    if not data:
        return None, ""
    if len(data) > 5 * 1024 * 1024:
        raise ValueError("QR code image must be 5 MB or smaller.")
    mime = (file_storage.mimetype or "").strip().lower()
    if mime not in _ALLOWED_QR_MIMES:
        ext = file_storage.filename.rsplit(".", 1)[-1].lower() if "." in file_storage.filename else ""
        ext_map = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp", "gif": "image/gif"}
        mime = ext_map.get(ext, "")
    if not mime:
        raise ValueError("QR code must be a PNG, JPG, WEBP, or GIF image.")
    return data, _ALLOWED_QR_MIMES.get(mime, mime)


@app.get("/payment-methods/<int:method_id>/qr")
@login_required()
def payment_method_qr(method_id: int):
    pm = get_payment_method_by_id(method_id, include_qr=True)
    if not pm or not pm.get("qr_image"):
        return jsonify({"error": "QR image not found"}), 404
    return send_file(
        io.BytesIO(pm["qr_image"]),
        mimetype=pm.get("qr_mime") or "image/png",
        max_age=0,
    )


@app.post("/admin/payment-methods")
@login_required(admin_only=True)
def admin_create_payment_method():
    try:
        qr_bytes, qr_mime = _read_uploaded_qr_image(request.files.get("qr_file"))
        create_payment_method(
            name=request.form.get("name") or "",
            account_number=request.form.get("account_number") or "",
            instructions=request.form.get("instructions") or "",
            qr_image=qr_bytes,
            qr_mime=qr_mime,
            is_active=request.form.get("is_active") in ("on", "1", "true", "yes"),
            display_order=int(request.form.get("display_order") or 1),
        )
        flash("Payment method added.", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    except Exception:
        logging.exception("Failed to create payment method")
        flash("Could not add payment method.", "error")
    return redirect(url_for("admin_dashboard", section="subscriptions"))


@app.post("/admin/payment-methods/<int:method_id>/edit")
@login_required(admin_only=True)
def admin_edit_payment_method(method_id: int):
    try:
        qr_bytes, qr_mime = _read_uploaded_qr_image(request.files.get("qr_file"))
        update_payment_method(
            method_id,
            name=request.form.get("name") or "",
            account_number=request.form.get("account_number") or "",
            instructions=request.form.get("instructions") or "",
            qr_image=qr_bytes,
            qr_mime=qr_mime,
            remove_qr=request.form.get("remove_qr") in ("on", "1", "true", "yes"),
            is_active=request.form.get("is_active") in ("on", "1", "true", "yes"),
            display_order=int(request.form.get("display_order") or 1),
        )
        flash("Payment method updated.", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    except Exception:
        logging.exception("Failed to update payment method")
        flash("Could not update payment method.", "error")
    return redirect(url_for("admin_dashboard", section="subscriptions"))


@app.post("/admin/payment-methods/<int:method_id>/toggle")
@login_required(admin_only=True)
def admin_toggle_payment_method(method_id: int):
    try:
        new_state = toggle_payment_method(method_id)
        flash(f"Payment method {'enabled' if new_state else 'disabled'}.", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    return redirect(url_for("admin_dashboard", section="subscriptions"))


@app.post("/admin/payment-methods/<int:method_id>/delete")
@login_required(admin_only=True)
def admin_delete_payment_method(method_id: int):
    try:
        delete_payment_method(method_id)
        flash("Payment method deleted.", "success")
    except Exception:
        logging.exception("Failed to delete payment method")
        flash("Could not delete payment method.", "error")
    return redirect(url_for("admin_dashboard", section="subscriptions"))


@app.post("/admin/payments/<int:payment_id>/verify")
@login_required(admin_only=True)
def admin_verify_payment(payment_id: int):
    try:
        res = verify_payment_and_activate(payment_id, g.current_user["id"])
        if request.form.get("template_access_mode"):
            account_id_raw = (request.form.get("account_id") or "").strip()
            if account_id_raw.isdigit():
                allowed = _parse_allowed_templates_from_form()
                set_account_allowed_templates(int(account_id_raw), allowed)
        flash("Payment verified, template access updated, and subscription activated!", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    except Exception:
        logging.exception("Failed to verify payment")
        flash("Could not verify payment.", "error")
    return redirect(url_for("admin_dashboard", section="subscriptions", panel="paymentQueueCard"))


@app.post("/admin/accounts/<int:account_id>/templates")
@login_required(admin_only=True)
def admin_update_account_templates(account_id: int):
    acc = get_account_by_id(account_id)
    if not acc or _cannot_manage_account(acc):
        flash("Account not found." if not acc else "Only Super Admin can manage this account.", "error")
        return redirect(url_for("admin_dashboard", section="users"))
    allowed = _parse_allowed_templates_from_form()
    set_account_allowed_templates(account_id, allowed)
    if allowed is None:
        flash(f"Updated template access for '{acc['userid']}': All templates allowed.", "success")
    else:
        flash(f"Updated template access for '{acc['userid']}': {len(allowed)} template(s) allowed.", "success")
    return redirect(url_for("admin_dashboard", section="users"))


@app.post("/admin/payments/<int:payment_id>/reject")
@login_required(admin_only=True)
def admin_reject_payment(payment_id: int):
    reason = (request.form.get("reason") or "").strip()
    try:
        reject_payment_request(payment_id, g.current_user["id"], reason=reason)
        flash("Payment request rejected.", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    return redirect(url_for("admin_dashboard", section="subscriptions"))


@app.post("/admin/subscriptions/activate")
@login_required(admin_only=True)
def admin_manual_activate_sub():
    try:
        account_id = int(request.form.get("account_id") or 0)
        duration_days = int(request.form.get("duration_days") or 30)
        plan_id_raw = (request.form.get("plan_id") or "").strip()
        plan_id = int(plan_id_raw) if plan_id_raw.isdigit() else None
        notes = (request.form.get("notes") or "").strip()
        activate_manual_subscription(
            account_id=account_id,
            duration_days=duration_days,
            plan_id=plan_id,
            notes=notes or "Manually activated by admin",
        )
        flash(f"Subscription manually activated for {duration_days} day(s).", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    return redirect(url_for("admin_dashboard", section="users"))


@app.post("/admin/subscriptions/extend")
@login_required(admin_only=True)
def admin_extend_sub():
    try:
        account_id = int(request.form.get("account_id") or 0)
        extra_days = int(request.form.get("extra_days") or 0)
        if extra_days < 1:
            raise ValueError("Please enter at least 1 extra day to extend.")
        extend_user_subscription(account_id, extra_days)
        flash(f"Subscription extended by {extra_days} day(s).", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    return redirect(url_for("admin_dashboard", section="users"))


@app.post("/admin/subscriptions/suspend")
@login_required(admin_only=True)
def admin_suspend_sub():
    try:
        account_id = int(request.form.get("account_id") or 0)
        cnt = suspend_user_active_subscriptions(account_id)
        flash(f"Suspended {cnt} active subscription(s).", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    return redirect(url_for("admin_dashboard", section="users"))


@app.post("/admin/subscriptions/<int:sub_id>/status")
@login_required(admin_only=True)
def admin_set_sub_status(sub_id: int):
    status = (request.form.get("status") or "").strip().lower()
    try:
        set_subscription_status(sub_id, status)
        flash(f"Subscription status updated to '{status}'.", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    return redirect(url_for("admin_dashboard", section="subscriptions"))


@app.get("/api/admin/users/<int:account_id>/history")
@login_required(admin_only=True)
def api_admin_user_history(account_id: int):
    acc = get_account_by_id(account_id)
    if not acc or _cannot_manage_account(acc):
        return jsonify({"error": "Account not found"}), 404
    sub_summary = get_user_subscription_summary(acc)
    subs = list_user_subscriptions(account_id)
    pays = list_user_payments(account_id)
    return jsonify(
        {
            "account": {
                "id": acc["id"],
                "name": acc["name"],
                "userid": acc["userid"],
                "email": acc["email"],
                "phone": acc.get("phone", ""),
                "role": acc["role"],
                "is_active": acc["is_active"],
            },
            "summary": sub_summary,
            "subscriptions": subs,
            "payments": pays,
        }
    )


@app.post("/admin/fonts")
@login_required(admin_only=True)
def admin_upload_font():
    font_name = (request.form.get("font_name") or "").strip()
    font_file = request.files.get("font_file")
    if not font_name:
        flash("Font name is required.", "error")
        return redirect(url_for("admin_dashboard"))
    if not font_file or not font_file.filename:
        flash("Please choose a .ttf or .otf font file.", "error")
        return redirect(url_for("admin_dashboard"))
    font_bytes = font_file.read()
    try:
        pymupdf.Font(fontbuffer=font_bytes)
        create_custom_font(
            name=font_name,
            original_filename=font_file.filename,
            font_bytes=font_bytes,
        )
        _clear_preview_caches()
        flash(f"Uploaded custom font '{font_name}'.", "success")
    except Exception as exc:
        flash(f"Invalid font file: {exc}", "error")
    return redirect(url_for("admin_dashboard"))


@app.post("/admin/fonts/<int:font_id>/delete")
@login_required(admin_only=True)
def admin_delete_font(font_id: int):
    delete_custom_font(font_id)
    _clear_preview_caches()
    flash("Custom font deleted.", "success")
    return redirect(url_for("admin_dashboard"))


@app.post("/admin/templates")
@login_required(admin_only=True)
def admin_upload_template():
    country_name = (request.form.get("country_name") or "").strip()
    pdf_file = request.files.get("pdf_file")
    if not country_name:
        flash("Country name is required.", "error")
        return redirect(url_for("admin_dashboard"))
    if not pdf_file or not pdf_file.filename:
        flash("Please choose a PDF template file to upload.", "error")
        return redirect(url_for("admin_dashboard"))

    pdf_bytes = pdf_file.read()
    if not pdf_bytes or not pdf_bytes.lstrip().startswith(b"%PDF"):
        flash("Uploaded file does not appear to be a valid PDF.", "error")
        return redirect(url_for("admin_dashboard"))

    try:
        extract_pdf_template_structure(pdf_bytes)
        tmpl = create_custom_template(
            country_name=country_name,
            original_filename=pdf_file.filename,
            pdf_bytes=pdf_bytes,
            fields_config=[],
        )
        flash(
            f"Uploaded template for '{tmpl['country_name']}'. Now add fields and click PDF text spots to map them.",
            "success",
        )
        return redirect(url_for("admin_template_builder", template_id=tmpl["id"]))
    except Exception as exc:
        flash(f"Could not process PDF: {exc}", "error")
        return redirect(url_for("admin_dashboard"))


@app.get("/admin/templates/<int:template_id>")
@login_required(admin_only=True)
def admin_template_builder(template_id: int):
    tmpl = get_custom_template_by_id(template_id, include_pdf=True)
    if not tmpl:
        flash("Template not found.", "error")
        return redirect(url_for("admin_dashboard"))

    structure = extract_pdf_template_structure(tmpl["pdf_bytes"])
    active_count = max(1, update_active_users())
    font_choices = {k: {"label": v["label"]} for k, v in FONT_STYLES.items()}
    for cf in list_custom_fonts(include_bytes=False):
        font_choices[f"uploaded:{cf['id']}"] = {"label": f"Uploaded: {cf['name']}"}
    return render_template(
        "admin_template_builder.html",
        current_user=g.current_user,
        font_styles=font_choices,
        template={
            "id": tmpl["id"],
            "slug": tmpl["slug"],
            "country_name": tmpl["country_name"],
            "original_filename": tmpl["original_filename"],
            "fields": tmpl["fields"],
        },
        structure=structure,
        initial_active_users=active_count,
    )


@app.get("/admin/templates/<int:template_id>/page/<int:page_idx>.png")
@login_required(admin_only=True)
def admin_template_page_image(template_id: int, page_idx: int):
    tmpl = get_custom_template_by_id(template_id, include_pdf=True)
    if not tmpl:
        return jsonify({"error": "not_found"}), 404
    png_bytes = render_pdf_page_png(tmpl["pdf_bytes"], page_index=page_idx, dpi=150)
    return send_file(io.BytesIO(png_bytes), mimetype="image/png", max_age=0)


@app.post("/api/admin/templates/<int:template_id>")
@login_required(admin_only=True)
def api_admin_save_template(template_id: int):
    data = request.get_json(silent=True) or {}
    country_name = (data.get("country_name") or "").strip()
    fields = data.get("fields")
    if not isinstance(fields, list):
        return jsonify({"error": "Invalid fields list."}), 400
    try:
        updated = update_custom_template(
            template_id,
            country_name=country_name,
            fields_config=fields,
        )
        _clear_preview_caches()
        return jsonify({"ok": True, "template": updated})
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400


@app.post("/admin/templates/<int:template_id>/delete")
@login_required(admin_only=True)
def admin_delete_template(template_id: int):
    delete_custom_template(template_id)
    _clear_preview_caches()
    flash("Template deleted.", "success")
    return redirect(url_for("admin_dashboard"))


@app.post("/admin/accounts")
@login_required(admin_only=True)
def admin_create_account():
    role = (request.form.get("role") or "").strip().lower()
    name = (request.form.get("name") or "").strip()
    email = (request.form.get("email") or "").strip()
    phone = (request.form.get("phone") or "").strip()
    userid = (request.form.get("userid") or "").strip()
    if not phone:
        flash("Phone number is required.", "error")
        return redirect(url_for("admin_dashboard"))
    try:
        created = create_account(name=name, email=email, userid=userid, role=role, phone=phone)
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
    if not acc or _cannot_manage_account(acc):
        flash("Account not found." if not acc else "Only Super Admin can manage this account.", "error")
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
    acc = get_account_by_id(account_id)
    if _cannot_manage_account(acc):
        flash("Only Super Admin can manage this account.", "error")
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
    acc = get_account_by_id(account_id)
    if _cannot_manage_account(acc):
        flash("Only Super Admin can manage this account.", "error")
        return redirect(url_for("admin_dashboard"))
    clear_account_session(account_id)
    flash("Active session cleared.", "success")
    return redirect(url_for("admin_dashboard"))


@app.post("/admin/accounts/<int:account_id>/delete")
@login_required(admin_only=True)
def admin_delete_account(account_id: int):
    if account_id == g.current_user["id"]:
        flash("You cannot delete your own currently logged-in account.", "error")
        return redirect(url_for("admin_dashboard"))
    acc = get_account_by_id(account_id)
    if _cannot_manage_account(acc):
        flash("Only Super Admin can manage this account.", "error")
        return redirect(url_for("admin_dashboard"))
    delete_account(account_id)
    flash("Account deleted.", "success")
    return redirect(url_for("admin_dashboard"))


@app.get("/api/randomize")
@login_required()
@subscription_required
def api_randomize():
    country = (request.args.get("country") or "dubai").strip().lower()
    if not _is_country_allowed_for_user(g.current_user, country):
        return jsonify({"error": "You do not have access to this template."}), 403
    if country != "dubai":
        tmpl = get_custom_template_by_slug(country, include_pdf=False)
        if not tmpl:
            return jsonify({"error": "Unknown template"}), 404
        values: dict[str, str] = {}
        for f in tmpl["fields"]:
            sec = (f.get("section") or ("more" if f.get("is_more") else "main")).strip().lower()
            if sec == "random":
                values[str(f.get("id") or "")] = generate_custom_field_random_value(f)
        return jsonify({"values": values})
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


@app.post("/api/more-values")
@login_required()
@subscription_required
def api_save_more_values():
    data = request.get_json(silent=True) or {}
    country = (data.get("country") or "").strip().lower()
    values = data.get("values")
    if not country or not isinstance(values, dict):
        return jsonify({"error": "Invalid payload"}), 400
    if not _is_country_allowed_for_user(g.current_user, country):
        return jsonify({"error": "You do not have access to this template."}), 403
    save_user_more_values(g.current_user["id"], country, values)
    return jsonify({"ok": True})


# ---------------------------------------------------------------------------
# Preview speed-up: cache template/fonts/PNG, serialize PyMuPDF work (not thread-safe)
# ---------------------------------------------------------------------------
import hashlib
import json as _json
from collections import OrderedDict

_RENDER_LOCK = threading.Lock()
_TMPL_CACHE: dict[str, tuple[float, tuple, dict[str, Any]]] = {}
_FONT_CACHE: dict[str, Any] = {"ts": 0.0, "key": None, "fonts": []}
_PREVIEW_CACHE: "OrderedDict[str, bytes]" = OrderedDict()
_PREVIEW_CACHE_BYTES = 0
_PREVIEW_CACHE_MAX_BYTES = 4 * 1024 * 1024  # Hard 4 MB cap for low-RAM Render free tier
_PREVIEW_CACHE_LOCK = threading.Lock()
_PREVIEW_META_TTL = 60.0
_PREVIEW_CACHE_MAX_ITEMS = 48
PREVIEW_DPI = 72
PREVIEW_JPEG_QUALITY = 68
_perf_log = logging.getLogger("gunicorn.error")


def _clear_preview_caches() -> None:
    global _PREVIEW_CACHE_BYTES
    _TMPL_CACHE.clear()
    _FONT_CACHE["ts"] = 0.0
    _FONT_CACHE["key"] = None
    with _PREVIEW_CACHE_LOCK:
        _PREVIEW_CACHE.clear()
        _PREVIEW_CACHE_BYTES = 0


def _cached_template(slug: str) -> dict[str, Any] | None:
    now = time.time()
    hit = _TMPL_CACHE.get(slug)
    if hit and (now - hit[0]) < _PREVIEW_META_TTL:
        return hit[2]
    meta = get_custom_template_by_slug(slug, include_pdf=False)
    if not meta:
        return None
    key = (meta["id"], meta.get("updated_at"))
    if hit and hit[1] == key:
        _TMPL_CACHE[slug] = (now, key, hit[2])
        return hit[2]
    full = get_custom_template_by_slug(slug, include_pdf=True)
    if full:
        if len(_TMPL_CACHE) >= 4:
            _TMPL_CACHE.pop(next(iter(_TMPL_CACHE)))
        _TMPL_CACHE[slug] = (now, key, full)
    return full


def _cached_fonts() -> list[dict[str, Any]]:
    now = time.time()
    if _FONT_CACHE["key"] is not None and (now - _FONT_CACHE["ts"]) < _PREVIEW_META_TTL:
        return _FONT_CACHE["fonts"]
    meta = list_custom_fonts(include_bytes=False)
    key = tuple((f["id"], f["created_at"]) for f in meta)
    if _FONT_CACHE["key"] != key:
        _FONT_CACHE["fonts"] = list_custom_fonts(include_bytes=True) if meta else []
        _FONT_CACHE["key"] = key
    _FONT_CACHE["ts"] = now
    return _FONT_CACHE["fonts"]


def _make_preview_cache_key(user_id: int, page_index: int, payload: dict[str, Any]) -> str:
    raw = _json.dumps(
        {
            "u": user_id,
            "p": page_index,
            "payload": payload,
            "t": _TMPL_CACHE.get(payload["country"], (0, None, None))[1],
            "f": _FONT_CACHE.get("key"),
        },
        sort_keys=True,
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha1(raw).hexdigest()


def _render_pdf_from_payload(payload: dict[str, Any]) -> tuple[bytes, str]:
    country = payload["country"]
    if country == "dubai":
        with _RENDER_LOCK:
            pdf_bytes = build_license_pdf_bytes(
                license_number=payload["license_number"],
                company_name=payload["company_name"],
                company_type=payload["company_type"],
                tax_registration=payload["tax_registration"],
                address=payload["address"],
                manager_name=payload["manager_name"],
                phone_number=payload["phone_number"],
                field_fonts=payload.get("field_fonts"),
            )
        filename = sanitize_filename(payload["company_name"])
        return pdf_bytes, filename

    tmpl = _cached_template(country)
    if not tmpl:
        raise ValueError(f"Unknown template country: {country}")

    values = dict(payload.get("values") or {})
    missing_more = any(
        ((f.get("section") == "more") or bool(f.get("is_more"))) and str(f.get("id") or "") not in values
        for f in tmpl["fields"]
    )
    if missing_more:
        saved_more = get_user_more_values(g.current_user["id"], country)
        for field in tmpl["fields"]:
            fid = str(field.get("id") or "")
            is_more = (field.get("section") == "more") or bool(field.get("is_more"))
            if is_more and fid not in values and fid in saved_more:
                values[fid] = saved_more[fid]

    custom_fonts = _cached_fonts()
    _t0 = time.perf_counter()
    with _RENDER_LOCK:
        pdf_bytes = build_custom_template_pdf_bytes(
            pdf_bytes=tmpl["pdf_bytes"],
            fields_config=tmpl["fields"],
            values=values,
            custom_fonts=custom_fonts,
        )
    _perf_log.info("build_pdf %s %.0f ms", country, (time.perf_counter() - _t0) * 1000)

    filename_base = ""
    for field in tmpl["fields"]:
        if field.get("is_filename"):
            filename_base = (values.get(str(field.get("id"))) or "").strip()
            break
    if not filename_base:
        for field in tmpl["fields"]:
            if "company" in (field.get("label") or "").lower():
                filename_base = (values.get(str(field.get("id"))) or "").strip()
                break
    if not filename_base:
        for field in tmpl["fields"]:
            if (field.get("section") or "main") == "main" and not field.get("is_more"):
                filename_base = (values.get(str(field.get("id"))) or "").strip()
                break
    filename = sanitize_filename(filename_base, fallback=f"{tmpl['country_name']} License")
    return pdf_bytes, filename


@app.post("/api/preview")
@login_required()
@subscription_required
def api_preview():
    global _PREVIEW_CACHE_BYTES
    payload = _extract_payload()
    if not _is_country_allowed_for_user(g.current_user, payload["country"]):
        return jsonify({"error": "You do not have access to this template."}), 403
    try:
        page_index = int(request.args.get("page", 0))
    except ValueError:
        page_index = 0

    if payload["country"] != "dubai":
        _cached_template(payload["country"])
        _cached_fonts()

    cache_key = _make_preview_cache_key(g.current_user["id"], page_index, payload)
    with _PREVIEW_CACHE_LOCK:
        cached_img = _PREVIEW_CACHE.get(cache_key)
        if cached_img is not None:
            _PREVIEW_CACHE.move_to_end(cache_key)
            return send_file(io.BytesIO(cached_img), mimetype="image/jpeg", max_age=15)

    try:
        pdf_bytes, _ = _render_pdf_from_payload(payload)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404
    _t1 = time.perf_counter()
    with _RENDER_LOCK:
        img_bytes = render_pdf_page_preview_jpeg(
            pdf_bytes,
            page_index=page_index,
            dpi=PREVIEW_DPI,
            quality=PREVIEW_JPEG_QUALITY,
        )
    del pdf_bytes
    _perf_log.info("render_preview_jpg %.0f ms %d B", (time.perf_counter() - _t1) * 1000, len(img_bytes))

    if len(img_bytes) <= _PREVIEW_CACHE_MAX_BYTES:
        with _PREVIEW_CACHE_LOCK:
            old = _PREVIEW_CACHE.pop(cache_key, None)
            if old is not None:
                _PREVIEW_CACHE_BYTES -= len(old)
            _PREVIEW_CACHE[cache_key] = img_bytes
            _PREVIEW_CACHE_BYTES += len(img_bytes)
            while (
                len(_PREVIEW_CACHE) > _PREVIEW_CACHE_MAX_ITEMS
                or _PREVIEW_CACHE_BYTES > _PREVIEW_CACHE_MAX_BYTES
            ):
                _k, evicted = _PREVIEW_CACHE.popitem(last=False)
                _PREVIEW_CACHE_BYTES -= len(evicted)

    return send_file(
        io.BytesIO(img_bytes),
        mimetype="image/jpeg",
        max_age=15,
    )


@app.post("/api/download")
@login_required()
@subscription_required
def api_download():
    payload = _extract_payload()
    if not _is_country_allowed_for_user(g.current_user, payload["country"]):
        return jsonify({"error": "You do not have access to this template."}), 403
    try:
        pdf_bytes, filename = _render_pdf_from_payload(payload)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404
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