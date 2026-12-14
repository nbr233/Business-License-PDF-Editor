"""Web application for editing the Aesthetic Finishes.pdf license template."""

from __future__ import annotations

import io
import os
import sqlite3
import tempfile
import time
import webbrowser
from pathlib import Path
from threading import Lock, Timer

from flask import Flask, jsonify, render_template, request, send_file

from pdf_editor import (
    build_license_pdf_bytes,
    generate_random_license_number,
    generate_random_manager_name,
    generate_random_tax_registration,
    render_pdf_page_png,
    sanitize_filename,
)

app = Flask(__name__)

ACTIVE_TTL_SECONDS = 45
_PRESENCE_DB_PATH = Path(tempfile.gettempdir()) / "license_editor_presence.db"
_PRESENCE_LOCK = Lock()


def _init_presence_db() -> sqlite3.Connection:
    conn = sqlite3.connect(_PRESENCE_DB_PATH, timeout=5.0)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS active_users (client_id TEXT PRIMARY KEY, last_seen REAL NOT NULL)"
    )
    return conn


def _update_active_users(client_id: str | None = None, *, remove: bool = False) -> int:
    """Prune stale sessions, update/remove client_id, and return active user count."""
    now = time.time()
    cutoff = now - ACTIVE_TTL_SECONDS
    cid = (client_id or "").strip()[:128]
    with _PRESENCE_LOCK:
        conn = _init_presence_db()
        try:
            conn.execute("DELETE FROM active_users WHERE last_seen < ?", (cutoff,))
            if cid:
                if remove:
                    conn.execute("DELETE FROM active_users WHERE client_id = ?", (cid,))
                else:
                    conn.execute(
                        "INSERT INTO active_users (client_id, last_seen) VALUES (?, ?) "
                        "ON CONFLICT(client_id) DO UPDATE SET last_seen = excluded.last_seen",
                        (cid, now),
                    )
            conn.commit()
            row = conn.execute("SELECT COUNT(*) FROM active_users").fetchone()
            return int(row[0]) if row else 0
        finally:
            conn.close()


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
def health():
    return jsonify({"status": "ok"}), 200


@app.get("/")
def index():
    active_count = max(1, _update_active_users())
    return render_template(
        "index.html",
        initial_license=generate_random_license_number(),
        initial_tax=generate_random_tax_registration(),
        initial_manager=generate_random_manager_name(),
        initial_active_users=active_count,
    )


@app.post("/api/heartbeat")
def api_heartbeat():
    data = request.get_json(silent=True) or {}
    client_id = data.get("client_id") or request.values.get("client_id")
    count = _update_active_users(client_id)
    return jsonify({"active_users": count})


@app.post("/api/leave")
def api_leave():
    data = request.get_json(force=True, silent=True)
    client_id = None
    if isinstance(data, dict):
        client_id = data.get("client_id")
    if not client_id:
        client_id = request.values.get("client_id")
    count = _update_active_users(client_id, remove=True)
    return jsonify({"active_users": count})


@app.get("/api/randomize")
def api_randomize():
    return jsonify(
        {
            "license_number": generate_random_license_number(),
            "tax_registration": generate_random_tax_registration(),
            "manager_name": generate_random_manager_name(),
        }
    )


@app.post("/api/preview")
def api_preview():
    payload = _extract_payload()
    page_index = int(request.args.get("page", 0))
    pdf_bytes = build_license_pdf_bytes(**payload)
    png_bytes = render_pdf_page_png(pdf_bytes, page_index=page_index, dpi=150)
    return send_file(
        io.BytesIO(png_bytes),
        mimetype="image/png",
        max_age=0,
    )


@app.post("/api/download")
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
