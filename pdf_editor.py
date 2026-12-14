"""PDF editor for the Aesthetic Finishes.pdf business license template."""

from __future__ import annotations

import os
import re
import secrets
from pathlib import Path
from typing import Iterable

import pymupdf

BASE_DIR = Path(__file__).resolve().parent
TEMPLATE_PDF_PATH = BASE_DIR / "Aesthetic Finishes.pdf"
FONT_CANDIDATES = [
    BASE_DIR / "fonts" / "arial.ttf",
    Path(r"C:\Windows\Fonts\arial.ttf"),
    Path("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"),
    Path("/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf"),
]

MANAGER_NAMES = [
    "Laila Shibli",
    "Tariq Al Mansoori",
    "Omar Al Hashimi",
    "Nadia Haddad",
    "Rami Khoury",
    "Sara Al Maktoum",
    "Ziad Darwish",
    "Yasmine Nassar",
    "Karim Badawi",
    "Hassan Al Suwaidi",
    "Farah Al Zaabi",
    "Majid Al Nuaimi",
    "Dina Khalil",
    "Samer Jabbour",
    "Layla Al Qasimi",
    "Bilal Mansour",
    "Rania Al Falasi",
    "Fadi Karam",
    "Huda Al Ketbi",
    "Nabil Haddad",
    "Salma Al Mazrouei",
    "Wael Barakat",
    "Maya Salameh",
    "Adel Al Dhaheri",
]

# Exact field coordinates, font sizes, and colors extracted from Aesthetic Finishes.pdf
FIELD_SPECS = {
    "license_number": {
        "redact": (278.0, 178.0, 380.0, 191.0),
        "origin": (281.74, 188.28),
        "fontsize": 9.82,
        "color": (0x13 / 255, 0x16 / 255, 0x17 / 255),
    },
    "company_name": {
        "redact": (51.0, 236.0, 450.0, 250.0),
        "origin": (52.47, 246.08),
        "fontsize": 9.82,
        "color": (0.0, 0.0, 0.0),
    },
    "company_type": {
        "redact": (51.0, 277.0, 450.0, 290.0),
        "origin": (52.47, 286.51),
        "fontsize": 9.82,
        "color": (0.0, 0.0, 0.0),
    },
    "activities": {
        # Right bound stops at 275.0 so Code '7020.00' (x0=286.89) is never touched
        "redact": (51.0, 532.0, 275.0, 546.0),
        "origin": (52.69, 542.43),
        "fontsize": 9.82,
        "line_height": 11.80,
        "max_width": 220.0,
        "color": (0.0, 0.0, 0.0),
    },
    "tax_registration": {
        "redact": (278.0, 299.0, 380.0, 313.0),
        "origin": (281.74, 309.68),
        "fontsize": 9.82,
        "color": (0x13 / 255, 0x16 / 255, 0x17 / 255),
    },
    "address": {
        # Bottom stops at 394.5 so Issue Date (top=395.31) is never touched
        "redact": (51.0, 350.5, 450.0, 394.5),
        "origin": (52.69, 360.20),
        "fontsize": 9.75,
        "line_height": 11.80,
        "max_width": 365.0,
        "color": (0x13 / 255, 0x16 / 255, 0x17 / 255),
    },
    "manager_name": {
        "redact": (51.0, 490.5, 450.0, 504.0),
        "origin": (52.69, 500.24),
        "fontsize": 9.74,
        "color": (0.0, 0.0, 0.0),
    },
    "phone_number": {
        "redact": (284.0, 570.0, 450.0, 584.0),
        "origin": (286.89, 580.61),
        "fontsize": 9.07,
        "color": (0.0, 0.0, 0.0),
    },
}


def generate_random_license_number() -> str:
    """Keep prefix '2309' from '2309155.51' and randomize the last 5 digits."""
    part1 = f"{secrets.randbelow(1000):03d}"
    part2 = f"{secrets.randbelow(100):02d}"
    return f"2309{part1}.{part2}"


def generate_random_tax_registration() -> str:
    """Keep prefix '23' from '2318110' and randomize the last 5 digits."""
    suffix = f"{secrets.randbelow(100000):05d}"
    return f"23{suffix}"


def generate_random_manager_name() -> str:
    """Pick a random manager name."""
    return secrets.choice(MANAGER_NAMES)


def sanitize_filename(name: str, fallback: str = "Business License") -> str:
    """Sanitize company name into a safe PDF download filename."""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", (name or "")).strip()
    cleaned = re.sub(r"\s+", " ", cleaned).rstrip(". ")
    if not cleaned:
        cleaned = fallback
    return f"{cleaned}.pdf"


def _wrap_address_lines(
    text: str, font: pymupdf.Font, fontsize: float, max_width: float
) -> list[str]:
    """Split and word-wrap address text to fit within max_width."""
    raw_lines = [ln.strip() for ln in (text or "").replace("\r\n", "\n").split("\n")]
    wrapped: list[str] = []

    for raw in raw_lines:
        if not raw:
            continue
        words = raw.split()
        current = ""
        for word in words:
            candidate = f"{current} {word}".strip()
            if font.text_length(candidate, fontsize=fontsize) <= max_width:
                current = candidate
            else:
                if current:
                    wrapped.append(current)
                current = word
        if current:
            wrapped.append(current)

    return wrapped


def _load_arial_font() -> tuple[str, pymupdf.Font]:
    """Return font file path (or metric-compatible built-in 'helv') and PyMuPDF Font."""
    for candidate in FONT_CANDIDATES:
        if candidate.exists():
            return str(candidate), pymupdf.Font(fontfile=str(candidate))
    return "helv", pymupdf.Font("helv")


def build_license_pdf_bytes(
    *,
    license_number: str,
    company_name: str,
    company_type: str,
    tax_registration: str,
    address: str,
    manager_name: str,
    phone_number: str,
    template_path: Path = TEMPLATE_PDF_PATH,
) -> bytes:
    """Edit a fresh copy of Aesthetic Finishes.pdf in memory and return PDF bytes."""
    if not template_path.exists():
        raise FileNotFoundError(f"Template PDF not found: {template_path}")

    doc = pymupdf.open(str(template_path))
    page = doc[0]

    # Remove only the old text in the target boxes while keeping all images and lines intact
    for spec in FIELD_SPECS.values():
        page.add_redact_annot(pymupdf.Rect(*spec["redact"]), fill=None)

    page.apply_redactions(
        images=pymupdf.PDF_REDACT_IMAGE_NONE,
        graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
    )

    font_path, measure_font = _load_arial_font()
    if font_path != "helv":
        fontname = "template_arial"
        page.insert_font(fontname=fontname, fontfile=font_path)
    else:
        fontname = "helv"

    def put_single_line(key: str, value: str) -> None:
        val = (value or "").strip()
        if not val:
            return
        spec = FIELD_SPECS[key]
        x, y = spec["origin"]
        page.insert_text(
            (x, y),
            val,
            fontname=fontname,
            fontsize=spec["fontsize"],
            color=spec["color"],
        )

    put_single_line("license_number", license_number)
    put_single_line("company_name", company_name)
    put_single_line("company_type", company_type)
    put_single_line("tax_registration", tax_registration)
    put_single_line("manager_name", manager_name)
    put_single_line("phone_number", phone_number)

    # Mirror Company Type into Activities (wrapped before Code '7020.00' at x=286.89)
    act_spec = FIELD_SPECS["activities"]
    act_lines = _wrap_address_lines(
        company_type, measure_font, act_spec["fontsize"], act_spec["max_width"]
    )
    if act_lines:
        ax_act, ay_act = act_spec["origin"]
        for idx, line in enumerate(act_lines[:2]):
            page.insert_text(
                (ax_act, ay_act + idx * act_spec["line_height"]),
                line,
                fontname=fontname,
                fontsize=act_spec["fontsize"],
                color=act_spec["color"],
            )

    # Multi-line address placement without overlapping Issue Date (y_top=395.31)
    addr_spec = FIELD_SPECS["address"]
    addr_lines = _wrap_address_lines(
        address, measure_font, addr_spec["fontsize"], addr_spec["max_width"]
    )
    if addr_lines:
        ax, ay = addr_spec["origin"]
        line_count = len(addr_lines)
        if line_count <= 4:
            fontsize = addr_spec["fontsize"]
            line_height = addr_spec["line_height"]
        else:
            # Compress spacing slightly if user enters 5+ lines so it never hits Issue Date
            available_span = 35.4  # 395.59 - 360.20
            line_height = available_span / max(line_count - 1, 1)
            fontsize = min(addr_spec["fontsize"], max(7.5, line_height * 0.85))

        for idx, line in enumerate(addr_lines):
            page.insert_text(
                (ax, ay + idx * line_height),
                line,
                fontname=fontname,
                fontsize=fontsize,
                color=addr_spec["color"],
            )

    pdf_bytes = doc.tobytes(garbage=3, deflate=True)
    doc.close()
    return pdf_bytes


def render_pdf_page_png(pdf_bytes: bytes, page_index: int = 0, dpi: int = 150) -> bytes:
    """Render a page of generated PDF bytes to PNG for crisp live browser preview."""
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        idx = max(0, min(page_index, len(doc) - 1))
        pix = doc[idx].get_pixmap(dpi=dpi)
        return pix.tobytes("png")
    finally:
        doc.close()
