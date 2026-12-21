"""Web application for editing the Aesthetic Finishes.pdf license template with Auth & Admin Panel."""

from __future__ import annotations

import io
import logging
import os
import secrets
import threading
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

import pymupdf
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
    create_custom_font,
    create_custom_template,
    delete_account,
    delete_custom_font,
    delete_custom_template,
    get_account_by_id,
    get_custom_template_by_id,
    get_custom_template_by_slug,
    get_user_more_values,
    init_db,
    is_postgres_configured,
    list_accounts,
    list_custom_fonts,
    list_custom_templates,
    ping_db,
    regenerate_account_key,
    save_user_more_values,
    start_user_session,
    toggle_account_active,
    touch_account_last_seen,
    update_active_users,
    update_custom_template,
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
    countries = _get_all_countries()
    selected_country = (request.args.get("country") or "dubai").strip().lower()
    if selected_country not in countries:
        selected_country = "dubai"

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
    custom_templates = list_custom_templates(include_pdf=False)
    custom_fonts = list_custom_fonts(include_bytes=False)
    active_count = max(1, update_active_users())
    created_account = session.pop("last_created_account", None)
    return render_template(
        "admin.html",
        current_user=user,
        accounts=accounts,
        custom_templates=custom_templates,
        custom_fonts=custom_fonts,
        created_account=created_account,
        initial_active_users=active_count,
        using_postgres=is_postgres_configured(),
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
        flash(f"Uploaded custom font '{font_name}'.", "success")
    except Exception as exc:
        flash(f"Invalid font file: {exc}", "error")
    return redirect(url_for("admin_dashboard"))


@app.post("/admin/fonts/<int:font_id>/delete")
@login_required(admin_only=True)
def admin_delete_font(font_id: int):
    delete_custom_font(font_id)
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
        return jsonify({"ok": True, "template": updated})
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400


@app.post("/admin/templates/<int:template_id>/delete")
@login_required(admin_only=True)
def admin_delete_template(template_id: int):
    delete_custom_template(template_id)
    flash("Template deleted.", "success")
    return redirect(url_for("admin_dashboard"))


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
    country = (request.args.get("country") or "dubai").strip().lower()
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
def api_save_more_values():
    data = request.get_json(silent=True) or {}
    country = (data.get("country") or "").strip().lower()
    values = data.get("values")
    if not country or not isinstance(values, dict):
        return jsonify({"error": "Invalid payload"}), 400
    save_user_more_values(g.current_user["id"], country, values)
    return jsonify({"ok": True})


# ---------------------------------------------------------------------------
# Preview speed-up: cache template/fonts, serialize PyMuPDF work (not thread-safe)
# ---------------------------------------------------------------------------
_RENDER_LOCK = threading.Lock()
_TMPL_CACHE: dict[str, tuple[tuple, dict[str, Any]]] = {}
_FONT_CACHE: dict[str, Any] = {"key": None, "fonts": []}
PREVIEW_DPI = 120
_perf_log = logging.getLogger("gunicorn.error")  # gunicorn-এর লগে দেখা যায়


def _cached_template(slug: str) -> dict[str, Any] | None:
    meta = get_custom_template_by_slug(slug, include_pdf=False)
    if not meta:
        return None
    key = (meta["id"], meta.get("updated_at"))
    hit = _TMPL_CACHE.get(slug)
    if hit and hit[0] == key:
        return hit[1]
    full = get_custom_template_by_slug(slug, include_pdf=True)
    if full:
        if len(_TMPL_CACHE) >= 4:
            _TMPL_CACHE.pop(next(iter(_TMPL_CACHE)))
        _TMPL_CACHE[slug] = (key, full)
    return full


def _cached_fonts() -> list[dict[str, Any]]:
    meta = list_custom_fonts(include_bytes=False)
    key = tuple((f["id"], f["created_at"]) for f in meta)
    if _FONT_CACHE["key"] != key:
        _FONT_CACHE["fonts"] = list_custom_fonts(include_bytes=True) if meta else []
        _FONT_CACHE["key"] = key
    return _FONT_CACHE["fonts"]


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
def api_preview():
    payload = _extract_payload()
    try:
        page_index = int(request.args.get("page", 0))
    except ValueError:
        page_index = 0
    try:
        pdf_bytes, _ = _render_pdf_from_payload(payload)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404
    _t1 = time.perf_counter()
    with _RENDER_LOCK:
        png_bytes = render_pdf_page_png(pdf_bytes, page_index=page_index, dpi=PREVIEW_DPI)
    _perf_log.info("render_png %.0f ms", (time.perf_counter() - _t1) * 1000)
    return send_file(
        io.BytesIO(png_bytes),
        mimetype="image/png",
        max_age=0,
    )


@app.post("/api/download")
@login_required()
def api_download():
    payload = _extract_payload()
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