"""Web application for editing the Aesthetic Finishes.pdf license template."""

from __future__ import annotations

import io
import os
import webbrowser
from threading import Timer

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
    return render_template(
        "index.html",
        initial_license=generate_random_license_number(),
        initial_tax=generate_random_tax_registration(),
        initial_manager=generate_random_manager_name(),
    )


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
