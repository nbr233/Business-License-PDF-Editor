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
COUNTRY_TEMPLATES = {
    "dubai": {
        "label": "Dubai",
        "template_path": TEMPLATE_PDF_PATH,
    },
}
FONT_CANDIDATES = [
    BASE_DIR / "fonts" / "arial.ttf",
    Path(r"C:\Windows\Fonts\arial.ttf"),
    Path("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"),
    Path("/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf"),
]

FONT_STYLES = {
    "auto": {
        "label": "Auto (Match Original PDF)",
        "files": [],
        "builtin": "helv",
    },
    "arial": {
        "label": "Arial",
        "files": FONT_CANDIDATES,
        "builtin": "helv",
    },
    "arial_bold": {
        "label": "Arial Bold",
        "files": [
            BASE_DIR / "fonts" / "arialbd.ttf",
            Path(r"C:\Windows\Fonts\arialbd.ttf"),
            Path("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
            Path("/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf"),
        ],
        "builtin": "hebo",
    },
    "arial_italic": {
        "label": "Arial Italic",
        "files": [
            BASE_DIR / "fonts" / "ariali.ttf",
            Path(r"C:\Windows\Fonts\ariali.ttf"),
            Path("/usr/share/fonts/truetype/liberation/LiberationSans-Italic.ttf"),
            Path("/usr/share/fonts/truetype/liberation2/LiberationSans-Italic.ttf"),
        ],
        "builtin": "heit",
    },
    "arial_bold_italic": {
        "label": "Arial Bold Italic",
        "files": [
            BASE_DIR / "fonts" / "arialbi.ttf",
            Path(r"C:\Windows\Fonts\arialbi.ttf"),
            Path("/usr/share/fonts/truetype/liberation/LiberationSans-BoldItalic.ttf"),
            Path("/usr/share/fonts/truetype/liberation2/LiberationSans-BoldItalic.ttf"),
        ],
        "builtin": "hebi",
    },
    "calibri": {
        "label": "Calibri",
        "files": [
            BASE_DIR / "fonts" / "calibri.ttf",
            Path(r"C:\Windows\Fonts\calibri.ttf"),
            Path("/usr/share/fonts/truetype/crosextra/Carlito-Regular.ttf"),
        ],
        "builtin": "helv",
    },
    "calibri_bold": {
        "label": "Calibri Bold",
        "files": [
            BASE_DIR / "fonts" / "calibrib.ttf",
            Path(r"C:\Windows\Fonts\calibrib.ttf"),
            Path("/usr/share/fonts/truetype/crosextra/Carlito-Bold.ttf"),
        ],
        "builtin": "hebo",
    },
    "courier_new": {
        "label": "Courier New",
        "files": [
            BASE_DIR / "fonts" / "cour.ttf",
            Path(r"C:\Windows\Fonts\cour.ttf"),
            Path("/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf"),
            Path("/usr/share/fonts/truetype/liberation2/LiberationMono-Regular.ttf"),
        ],
        "builtin": "cour",
    },
    "courier_new_bold": {
        "label": "Courier New Bold",
        "files": [
            BASE_DIR / "fonts" / "courbd.ttf",
            Path(r"C:\Windows\Fonts\courbd.ttf"),
            Path("/usr/share/fonts/truetype/liberation/LiberationMono-Bold.ttf"),
            Path("/usr/share/fonts/truetype/liberation2/LiberationMono-Bold.ttf"),
        ],
        "builtin": "cobo",
    },
    "courier_new_italic": {
        "label": "Courier New Italic",
        "files": [
            BASE_DIR / "fonts" / "couri.ttf",
            Path(r"C:\Windows\Fonts\couri.ttf"),
            Path("/usr/share/fonts/truetype/liberation/LiberationMono-Italic.ttf"),
        ],
        "builtin": "coit",
    },
    "courier_new_bold_italic": {
        "label": "Courier New Bold Italic",
        "files": [
            BASE_DIR / "fonts" / "courbi.ttf",
            Path(r"C:\Windows\Fonts\courbi.ttf"),
            Path("/usr/share/fonts/truetype/liberation/LiberationMono-BoldItalic.ttf"),
        ],
        "builtin": "cobi",
    },
    "times_new_roman": {
        "label": "Times New Roman",
        "files": [
            BASE_DIR / "fonts" / "times.ttf",
            Path(r"C:\Windows\Fonts\times.ttf"),
            Path("/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf"),
            Path("/usr/share/fonts/truetype/liberation2/LiberationSerif-Regular.ttf"),
        ],
        "builtin": "tiro",
    },
    "times_new_roman_bold": {
        "label": "Times New Roman Bold",
        "files": [
            BASE_DIR / "fonts" / "timesbd.ttf",
            Path(r"C:\Windows\Fonts\timesbd.ttf"),
            Path("/usr/share/fonts/truetype/liberation/LiberationSerif-Bold.ttf"),
            Path("/usr/share/fonts/truetype/liberation2/LiberationSerif-Bold.ttf"),
        ],
        "builtin": "tibo",
    },
    "times_new_roman_italic": {
        "label": "Times New Roman Italic",
        "files": [
            BASE_DIR / "fonts" / "timesi.ttf",
            Path(r"C:\Windows\Fonts\timesi.ttf"),
            Path("/usr/share/fonts/truetype/liberation/LiberationSerif-Italic.ttf"),
        ],
        "builtin": "tiit",
    },
    "times_new_roman_bold_italic": {
        "label": "Times New Roman Bold Italic",
        "files": [
            BASE_DIR / "fonts" / "timesbi.ttf",
            Path(r"C:\Windows\Fonts\timesbi.ttf"),
            Path("/usr/share/fonts/truetype/liberation/LiberationSerif-BoldItalic.ttf"),
        ],
        "builtin": "tibi",
    },
    "verdana": {
        "label": "Verdana",
        "files": [BASE_DIR / "fonts" / "verdana.ttf", Path(r"C:\Windows\Fonts\verdana.ttf")],
        "builtin": "helv",
    },
    "verdana_bold": {
        "label": "Verdana Bold",
        "files": [BASE_DIR / "fonts" / "verdanab.ttf", Path(r"C:\Windows\Fonts\verdanab.ttf")],
        "builtin": "hebo",
    },
    "tahoma": {
        "label": "Tahoma",
        "files": [BASE_DIR / "fonts" / "tahoma.ttf", Path(r"C:\Windows\Fonts\tahoma.ttf")],
        "builtin": "helv",
    },
    "tahoma_bold": {
        "label": "Tahoma Bold",
        "files": [BASE_DIR / "fonts" / "tahomabd.ttf", Path(r"C:\Windows\Fonts\tahomabd.ttf")],
        "builtin": "hebo",
    },
    "georgia": {
        "label": "Georgia",
        "files": [BASE_DIR / "fonts" / "georgia.ttf", Path(r"C:\Windows\Fonts\georgia.ttf")],
        "builtin": "tiro",
    },
    "segoe_ui": {
        "label": "Segoe UI",
        "files": [BASE_DIR / "fonts" / "segoeui.ttf", Path(r"C:\Windows\Fonts\segoeui.ttf")],
        "builtin": "helv",
    },
    "segoe_ui_bold": {
        "label": "Segoe UI Bold",
        "files": [BASE_DIR / "fonts" / "segoeuib.ttf", Path(r"C:\Windows\Fonts\segoeuib.ttf")],
        "builtin": "hebo",
    },
}


def strip_subset_prefix(font_name: str) -> str:
    """Remove 6-letter PDF subset prefix like 'EMQMJM+ArialMT' -> 'ArialMT'."""
    return re.sub(r"^[A-Z]{6}\+", "", (font_name or "").strip())


def auto_match_font_style(pdf_font: str, pdf_flags: int = 0) -> str:
    """Map an extracted PDF font name + flags to the closest FONT_STYLES key."""
    clean = strip_subset_prefix(pdf_font).lower()
    is_bold = bool(pdf_flags & 16) or any(k in clean for k in ("bold", "heavy", "black", "semibold", "demi", "-bd", "bd"))
    is_italic = bool(pdf_flags & 2) or any(k in clean for k in ("italic", "oblique", "slant", "-it", "bi"))
    is_mono = bool(pdf_flags & 8) or any(k in clean for k in ("courier", "mono", "consolas", "menlo", "inconsolata"))
    is_serif = (bool(pdf_flags & 4) or any(k in clean for k in ("times", "serif", "georgia", "garamond", "cambria"))) and not is_mono

    if "courier" in clean or is_mono:
        if is_bold and is_italic:
            return "courier_new_bold_italic"
        if is_bold:
            return "courier_new_bold"
        if is_italic:
            return "courier_new_italic"
        return "courier_new"

    if "calibri" in clean:
        return "calibri_bold" if is_bold else "calibri"
    if "verdana" in clean:
        return "verdana_bold" if is_bold else "verdana"
    if "tahoma" in clean:
        return "tahoma_bold" if is_bold else "tahoma"
    if "segoe" in clean:
        return "segoe_ui_bold" if is_bold else "segoe_ui"

    if "arial" in clean or "helvetica" in clean or "sans" in clean:
        if is_bold and is_italic:
            return "arial_bold_italic"
        if is_bold:
            return "arial_bold"
        if is_italic:
            return "arial_italic"
        return "arial"

    if "georgia" in clean:
        return "georgia"
    if "times" in clean or is_serif:
        if is_bold and is_italic:
            return "times_new_roman_bold_italic"
        if is_bold:
            return "times_new_roman_bold"
        if is_italic:
            return "times_new_roman_italic"
        return "times_new_roman"

    if is_bold and is_italic:
        return "arial_bold_italic"
    if is_bold:
        return "arial_bold"
    if is_italic:
        return "arial_italic"
    return "arial"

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
    """Keep prefix '23' from '2309155.51' and randomize the last 7 digits."""
    part1 = f"{secrets.randbelow(100000):05d}"
    part2 = f"{secrets.randbelow(100):02d}"
    return f"23{part1}.{part2}"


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


def _resolve_page_font(
    page: pymupdf.Page,
    style_key: str | None,
    cache: dict[str, tuple[str, pymupdf.Font]],
) -> tuple[str, pymupdf.Font]:
    """Resolve and cache a font on `page` for the requested font style key."""
    key = (style_key or "arial").strip().lower()
    if key not in FONT_STYLES:
        key = "arial"
    if key in cache:
        return cache[key]

    meta = FONT_STYLES[key]
    for candidate in meta["files"]:
        if candidate.exists():
            fontname = f"custom_font_{key}"
            page.insert_font(fontname=fontname, fontfile=str(candidate))
            pair = (fontname, pymupdf.Font(fontfile=str(candidate)))
            cache[key] = pair
            return pair

    builtin = meta["builtin"]
    pair = (builtin, pymupdf.Font(builtin))
    cache[key] = pair
    return pair


def build_license_pdf_bytes(
    *,
    license_number: str,
    company_name: str,
    company_type: str,
    tax_registration: str,
    address: str,
    manager_name: str,
    phone_number: str,
    field_fonts: dict[str, str] | None = None,
    country: str = "dubai",
    template_path: Path | None = None,
) -> bytes:
    """Edit a fresh copy of the selected country template PDF in memory and return PDF bytes."""
    if template_path is None:
        meta = COUNTRY_TEMPLATES.get((country or "dubai").strip().lower()) or COUNTRY_TEMPLATES["dubai"]
        template_path = meta["template_path"]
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

    fonts_map = field_fonts or {}
    font_cache: dict[str, tuple[str, pymupdf.Font]] = {}

    def put_single_line(key: str, value: str) -> None:
        val = (value or "").strip()
        if not val:
            return
        spec = FIELD_SPECS[key]
        fname, _ = _resolve_page_font(page, fonts_map.get(key), font_cache)
        x, y = spec["origin"]
        page.insert_text(
            (x, y),
            val,
            fontname=fname,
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
    act_fname, act_measure = _resolve_page_font(
        page, fonts_map.get("company_type"), font_cache
    )
    act_lines = _wrap_address_lines(
        company_type, act_measure, act_spec["fontsize"], act_spec["max_width"]
    )
    if act_lines:
        ax_act, ay_act = act_spec["origin"]
        for idx, line in enumerate(act_lines[:2]):
            page.insert_text(
                (ax_act, ay_act + idx * act_spec["line_height"]),
                line,
                fontname=act_fname,
                fontsize=act_spec["fontsize"],
                color=act_spec["color"],
            )

    # Multi-line address placement without overlapping Issue Date (y_top=395.31)
    addr_spec = FIELD_SPECS["address"]
    addr_fname, addr_measure = _resolve_page_font(
        page, fonts_map.get("address"), font_cache
    )
    addr_lines = _wrap_address_lines(
        address, addr_measure, addr_spec["fontsize"], addr_spec["max_width"]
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
                fontname=addr_fname,
                fontsize=fontsize,
                color=addr_spec["color"],
            )

    pdf_bytes = doc.tobytes(garbage=3, deflate=True)
    doc.close()
    return pdf_bytes


def render_pdf_page_png(pdf_bytes: bytes, page_index: int = 0, dpi: int = 60) -> bytes:
    """Render a page of generated PDF bytes to PNG for crisp live browser preview."""
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    pix = None
    try:
        idx = max(0, min(page_index, len(doc) - 1))
        pix = doc[idx].get_pixmap(dpi=dpi, alpha=False)
        return pix.tobytes("png")
    finally:
        pix = None
        doc.close()


def render_pdf_page_preview_jpeg(
    pdf_bytes: bytes, page_index: int = 0, dpi: int = 72, quality: int = 70
) -> bytes:
    """Render a lightweight JPEG preview (10-20x smaller than PNG) for low-RAM hosting."""
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    pix = None
    try:
        idx = max(0, min(page_index, len(doc) - 1))
        pix = doc[idx].get_pixmap(dpi=dpi, alpha=False)
        return pix.tobytes("jpeg", jpg_quality=quality)
    finally:
        pix = None
        doc.close()


def get_pdf_page_count(pdf_bytes: bytes) -> int:
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        return len(doc)
    finally:
        doc.close()


def generate_random_last_digits(template_str: str, num_digits: int = 5) -> str:
    """Replace the last `num_digits` ASCII digit characters in template_str with random digits."""
    n = max(1, min(int(num_digits or 5), 18))
    raw = (template_str or "").strip()
    if not raw:
        return "".join(secrets.choice("0123456789") for _ in range(n))
    chars = list(raw)
    remaining = n
    for i in range(len(chars) - 1, -1, -1):
        if remaining <= 0:
            break
        if chars[i].isdigit():
            chars[i] = secrets.choice("0123456789")
            remaining -= 1
    return "".join(chars)


def generate_custom_field_random_value(field: dict) -> str:
    """Generate an initial or re-rolled random value for a custom template's random field."""
    rtype = (field.get("random_type") or "digits").strip().lower()
    if rtype == "manager_name":
        raw_names = field.get("random_names")
        if isinstance(raw_names, str):
            custom_names = [line.strip() for line in raw_names.splitlines() if line.strip()]
        elif isinstance(raw_names, list):
            custom_names = [str(n).strip() for n in raw_names if str(n).strip()]
        else:
            custom_names = []
        if custom_names:
            return secrets.choice(custom_names)
        return generate_random_manager_name()
    template_str = (field.get("random_template") or "").strip()
    if not template_str:
        targets = field.get("targets") or []
        if targets:
            template_str = (targets[0].get("original_text") or "").strip()
    return generate_random_last_digits(template_str, int(field.get("random_digits") or 5))


def extract_pdf_template_structure(pdf_bytes: bytes) -> dict:
    """Extract all pages, clickable text spans, and per-character boxes from an uploaded PDF."""
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        if len(doc) == 0:
            raise ValueError("Uploaded PDF has no pages.")

        pages_out = []
        for page_idx, page in enumerate(doc):
            rect = page.rect
            font_xref_by_name: dict[str, int] = {}
            for fitem in page.get_fonts(full=True):
                fxref, _fext, _ftype, fbase = fitem[:4]
                if fbase:
                    font_xref_by_name[fbase] = int(fxref)
                    font_xref_by_name[strip_subset_prefix(fbase)] = int(fxref)

            raw_spans = []
            rd = page.get_text("rawdict")
            for b in rd.get("blocks", []):
                for line in b.get("lines", []):
                    for s in line.get("spans", []):
                        chars = s.get("chars") or []
                        full_txt = "".join(c.get("c", "") for c in chars)
                        ltrim = len(full_txt) - len(full_txt.lstrip())
                        rtrim = len(full_txt.rstrip())
                        trimmed_chars = chars[ltrim:rtrim]
                        txt = full_txt.strip()
                        if not txt or not trimmed_chars:
                            continue

                        char_boxes = [
                            [
                                round(float(c["bbox"][0]), 2),
                                round(float(c["bbox"][1]), 2),
                                round(float(c["bbox"][2]), 2),
                                round(float(c["bbox"][3]), 2),
                                round(float(c["origin"][0]), 2),
                                round(float(c["origin"][1]), 2),
                            ]
                            for c in trimmed_chars
                        ]
                        x0 = min(cb[0] for cb in char_boxes)
                        y0 = min(cb[1] for cb in char_boxes)
                        x1 = max(cb[2] for cb in char_boxes)
                        y1 = max(cb[3] for cb in char_boxes)
                        ox, oy = char_boxes[0][4], char_boxes[0][5]
                        c_int = int(s.get("color", 0))
                        raw_font = str(s.get("font") or "")
                        clean_font = strip_subset_prefix(raw_font)
                        flags_int = int(s.get("flags", 0))
                        raw_spans.append(
                            {
                                "page": page_idx,
                                "text": txt,
                                "char_boxes": char_boxes,
                                "bbox": [round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)],
                                "origin": [round(ox, 2), round(oy, 2)],
                                "fontsize": round(float(s.get("size", 10.0)), 2),
                                "pdf_font": clean_font,
                                "pdf_raw_font": raw_font,
                                "pdf_flags": flags_int,
                                "pdf_font_xref": font_xref_by_name.get(raw_font)
                                or font_xref_by_name.get(clean_font),
                                "detected_style": auto_match_font_style(clean_font, flags_int),
                                "color": [
                                    round(((c_int >> 16) & 0xFF) / 255.0, 4),
                                    round(((c_int >> 8) & 0xFF) / 255.0, 4),
                                    round((c_int & 0xFF) / 255.0, 4),
                                ],
                                "color_hex": f"#{c_int:06x}",
                            }
                        )

            # Compute safe right bound before next span on same horizontal line
            for idx, sp in enumerate(raw_spans):
                sx0, sy0, sx1, sy1 = sp["bbox"]
                right_limit = float(rect.width) - 28.0
                for j, other in enumerate(raw_spans):
                    if idx == j:
                        continue
                    ox0, oy0, ox1, oy1 = other["bbox"]
                    if min(sy1, oy1) - max(sy0, oy0) > 2.0 and ox0 >= sx1 - 1.0:
                        right_limit = min(right_limit, ox0 - 6.0)
                sp["id"] = f"p{page_idx}_s{idx}"
                sp["max_width"] = round(max(sx1 - sp["origin"][0], right_limit - sp["origin"][0], 40.0), 2)
                sp["redact"] = [
                    round(max(0.0, sx0 - 1.0), 2),
                    round(sy0 + 0.5, 2),
                    round(sx1 + 1.5, 2),
                    round(sy1 - 0.5, 2),
                ]

            pages_out.append(
                {
                    "page": page_idx,
                    "width": round(float(rect.width), 2),
                    "height": round(float(rect.height), 2),
                    "spans": raw_spans,
                }
            )

        return {"page_count": len(doc), "pages": pages_out}
    finally:
        doc.close()


def _try_embedded_pdf_font(
    doc: pymupdf.Document,
    page: pymupdf.Page,
    target: dict,
    text: str,
    cache: dict[str, tuple[str, pymupdf.Font]],
) -> tuple[str, pymupdf.Font] | None:
    """Use the PDF's own embedded font bytes when non-subsetted and full glyph coverage exists."""
    xref = target.get("pdf_font_xref")
    raw_font = str(target.get("pdf_raw_font") or "")
    # Subsetted fonts (6-char prefix like 'EMQMJM+') may have CID remapping or missing glyphs
    if not xref or re.match(r"^[A-Z]{6}\+", raw_font):
        return None
    cache_key = f"embedded_{xref}"
    if cache_key in cache:
        fname, fobj = cache[cache_key]
        if all(fobj.has_glyph(ord(ch)) for ch in text if not ch.isspace()):
            return fname, fobj
        return None

    try:
        _name, ext, _subtype, buf = doc.extract_font(int(xref))
        if not buf or ext not in ("ttf", "otf"):
            return None
        fobj = pymupdf.Font(fontbuffer=buf)
        if not all(fobj.has_glyph(ord(ch)) for ch in text if not ch.isspace()):
            return None
        fname = f"pdf_emb_{xref}"
        page.insert_font(fontname=fname, fontbuffer=buf)
        pair = (fname, fobj)
        cache[cache_key] = pair
        return pair
    except Exception:
        return None


def _try_uploaded_custom_font(
    page: pymupdf.Page,
    custom_fonts: list[dict],
    *,
    explicit_id: int | None = None,
    pdf_font_name: str = "",
    cache: dict[str, tuple[str, pymupdf.Font]],
) -> tuple[str, pymupdf.Font] | None:
    """Resolve an admin-uploaded TTF/OTF font by ID or matching font name."""
    if not custom_fonts:
        return None
    chosen = None
    if explicit_id is not None:
        chosen = next((cf for cf in custom_fonts if int(cf["id"]) == explicit_id), None)
    elif pdf_font_name:
        norm = re.sub(r"[^a-z0-9]", "", strip_subset_prefix(pdf_font_name).lower())
        for cf in custom_fonts:
            cf_norm = re.sub(r"[^a-z0-9]", "", (cf.get("name") or "").lower())
            if cf_norm and (cf_norm == norm or cf_norm in norm or norm in cf_norm):
                chosen = cf
                break
    if not chosen or not chosen.get("font_bytes"):
        return None

    cache_key = f"uploaded_{chosen['id']}"
    if cache_key in cache:
        return cache[cache_key]
    buf = bytes(chosen["font_bytes"])
    fobj = pymupdf.Font(fontbuffer=buf)
    fname = f"uploaded_font_{chosen['id']}"
    page.insert_font(fontname=fname, fontbuffer=buf)
    pair = (fname, fobj)
    cache[cache_key] = pair
    return pair


def _resolve_target_font(
    *,
    doc: pymupdf.Document,
    page: pymupdf.Page,
    style_key: str,
    target: dict,
    sample_text: str,
    uploaded_fonts: list[dict],
    font_cache: dict[str, tuple[str, pymupdf.Font]],
) -> tuple[str, pymupdf.Font]:
    """Resolve font for a field target or inline run (embedded -> uploaded -> auto-match)."""
    key = (style_key or "auto").strip()
    resolved: tuple[str, pymupdf.Font] | None = None

    if key.startswith("uploaded:"):
        try:
            cf_id = int(key.split(":", 1)[1])
            resolved = _try_uploaded_custom_font(
                page, uploaded_fonts, explicit_id=cf_id, cache=font_cache
            )
        except ValueError:
            resolved = None
    elif key == "auto":
        resolved = _try_embedded_pdf_font(doc, page, target, sample_text, font_cache)
        if resolved is None:
            resolved = _try_uploaded_custom_font(
                page,
                uploaded_fonts,
                pdf_font_name=str(target.get("pdf_font") or ""),
                cache=font_cache,
            )
        if resolved is None:
            matched_key = target.get("detected_style") or auto_match_font_style(
                str(target.get("pdf_font") or ""),
                int(target.get("pdf_flags") or 0),
            )
            resolved = _resolve_page_font(page, matched_key, font_cache)

    if resolved is None:
        resolved = _resolve_page_font(page, key if key != "auto" else "arial", font_cache)
    return resolved


def _draw_inline_reflow_target(
    *,
    doc: pymupdf.Document,
    page: pymupdf.Page,
    field: dict,
    target: dict,
    val: str,
    style_override: str,
    uploaded_fonts: list[dict],
    font_cache: dict[str, tuple[str, pymupdf.Font]],
) -> None:
    """Render an inline-reflow target where surrounding static text shifts smoothly."""
    runs = target.get("runs") or []
    if not runs:
        return

    origin = target.get("origin") or [50.0, 100.0]
    ox, oy = float(origin[0]), float(origin[1])
    base_fs = float(target.get("fontsize", 10.0))
    max_width = max(40.0, float(target.get("max_width") or (page.rect.width - ox - 28.0)))
    line_height = float(target.get("line_height") or round(base_fs * 1.32, 2))

    # Resolve font & normalized text for each run
    resolved_runs: list[dict] = []
    for run in runs:
        rtype = run.get("type") or "static"
        if rtype == "field":
            rtext = val
            if not rtext:
                continue
            r_style = style_override
        else:
            rtext = re.sub(r"[ \t\r\n]+", " ", str(run.get("text") or ""))
            if not rtext:
                continue
            r_style = "auto"

        fname, mfont = _resolve_target_font(
            doc=doc,
            page=page,
            style_key=r_style,
            target=run,
            sample_text=rtext,
            uploaded_fonts=uploaded_fonts,
            font_cache=font_cache,
        )
        fs = float(run.get("fontsize") or base_fs)
        col = tuple(float(c) for c in (run.get("color") or [0.0, 0.0, 0.0]))
        resolved_runs.append(
            {
                "text": rtext,
                "fontname": fname,
                "mfont": mfont,
                "fontsize": fs,
                "color": col,
            }
        )

    # Strict single-line mode: suffix shifts left/right on that exact line; line below never moves
    if target.get("single_line"):
        # Measure full single-line width first
        total_w = 0.0
        has_drawn = False
        pending_space = False
        for rr in resolved_runs:
            raw = rr["text"]
            if raw == " ":
                pending_space = True
                continue
            has_lead = raw[0] == " "
            has_trail = raw[-1] == " "
            body = raw.strip(" ")
            if (has_lead or pending_space) and has_drawn:
                total_w += rr["mfont"].text_length(" ", fontsize=rr["fontsize"])
            if body:
                total_w += rr["mfont"].text_length(body, fontsize=rr["fontsize"])
                has_drawn = True
            pending_space = has_trail

        scale = 1.0
        if total_w > max_width and total_w > 0:
            scale = max(0.62, max_width / total_w)

        cur_x = ox
        has_drawn = False
        pending_space = False
        for rr in resolved_runs:
            raw = rr["text"]
            if raw == " ":
                pending_space = True
                continue
            fs = round(rr["fontsize"] * scale, 2)
            has_lead = raw[0] == " "
            has_trail = raw[-1] == " "
            body = raw.strip(" ")
            if (has_lead or pending_space) and has_drawn:
                cur_x += rr["mfont"].text_length(" ", fontsize=fs)
            if body:
                page.insert_text(
                    (cur_x, oy),
                    body,
                    fontname=rr["fontname"],
                    fontsize=fs,
                    color=rr["color"],
                )
                cur_x += rr["mfont"].text_length(body, fontsize=fs)
                has_drawn = True
            pending_space = has_trail
        return

    # Multi-line paragraph mode: word-wrap smoothly across redacted lines
    tokens: list[dict] = []
    for rr in resolved_runs:
        for part in re.findall(r"\S+|\s+", rr["text"]):
            tokens.append(
                {
                    "text": part,
                    "is_space": part.isspace(),
                    "fontname": rr["fontname"],
                    "mfont": rr["mfont"],
                    "fontsize": rr["fontsize"],
                    "color": rr["color"],
                }
            )

    cur_x = ox
    cur_y = oy
    prev_was_space = True

    for tok in tokens:
        if tok["is_space"]:
            if "\n" in tok["text"]:
                cur_x = ox
                cur_y += line_height
                prev_was_space = True
                continue
            if prev_was_space:
                continue
            sp_w = tok["mfont"].text_length(" ", fontsize=tok["fontsize"])
            if cur_x + sp_w <= ox + max_width:
                cur_x += sp_w
                prev_was_space = True
            else:
                cur_x = ox
                cur_y += line_height
                prev_was_space = True
            continue

        word = tok["text"]
        word_w = tok["mfont"].text_length(word, fontsize=tok["fontsize"])
        if cur_x > ox and cur_x + word_w > ox + max_width:
            cur_x = ox
            cur_y += line_height

        page.insert_text(
            (cur_x, cur_y),
            word,
            fontname=tok["fontname"],
            fontsize=tok["fontsize"],
            color=tok["color"],
        )
        cur_x += word_w
        prev_was_space = False


def build_custom_template_pdf_bytes(
    *,
    pdf_bytes: bytes,
    fields_config: list[dict],
    values: dict[str, str],
    field_fonts: dict[str, str] | None = None,
    custom_fonts: list[dict] | None = None,
) -> bytes:
    """Edit an uploaded custom template PDF in memory according to mapped field targets."""
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        fonts_map = field_fonts or {}
        uploaded_fonts = custom_fonts or []
        targets_by_page: dict[int, list[tuple[dict, dict]]] = {}
        for field in fields_config or []:
            for target in field.get("targets") or []:
                p_idx = int(target.get("page", 0))
                if 0 <= p_idx < len(doc):
                    targets_by_page.setdefault(p_idx, []).append((field, target))

        for p_idx, pairs in targets_by_page.items():
            page = doc[p_idx]
            for _field, target in pairs:
                rects = target.get("redact_rects")
                if isinstance(rects, list) and rects:
                    for rb in rects:
                        if rb and len(rb) == 4:
                            page.add_redact_annot(pymupdf.Rect(*rb), fill=None)
                else:
                    redact_box = target.get("redact") or target.get("bbox")
                    if redact_box and len(redact_box) == 4:
                        page.add_redact_annot(pymupdf.Rect(*redact_box), fill=None)

            page.apply_redactions(
                images=pymupdf.PDF_REDACT_IMAGE_NONE,
                graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
            )

            font_cache: dict[str, tuple[str, pymupdf.Font]] = {}

            for field, target in pairs:
                fid = str(field.get("id") or "")
                val = (values.get(fid) or "").strip()
                style_key = str(fonts_map.get(fid) or field.get("font_style") or "auto").strip()

                if target.get("inline_reflow") and target.get("runs"):
                    _draw_inline_reflow_target(
                        doc=doc,
                        page=page,
                        field=field,
                        target=target,
                        val=val,
                        style_override=style_key,
                        uploaded_fonts=uploaded_fonts,
                        font_cache=font_cache,
                    )
                    continue

                if not val:
                    continue

                fontname, measure_font = _resolve_target_font(
                    doc=doc,
                    page=page,
                    style_key=style_key,
                    target=target,
                    sample_text=val,
                    uploaded_fonts=uploaded_fonts,
                    font_cache=font_cache,
                )

                origin = target.get("origin")
                bbox = target.get("redact") or target.get("bbox") or [50, 50, 200, 62]
                fontsize = float(target.get("fontsize", 10.0))
                if not origin or len(origin) != 2:
                    ox = float(bbox[0])
                    oy = float(bbox[1]) + fontsize
                else:
                    ox, oy = float(origin[0]), float(origin[1])

                color = tuple(float(c) for c in (target.get("color") or [0.0, 0.0, 0.0]))
                max_width = float(target.get("max_width") or 360.0)
                line_height = float(target.get("line_height") or round(fontsize * 1.22, 2))
                is_multiline = field.get("input_type") == "multiline" or "\n" in val

                if is_multiline or measure_font.text_length(val, fontsize=fontsize) > max_width:
                    lines = _wrap_address_lines(val, measure_font, fontsize, max_width)
                else:
                    lines = [val]

                # Compress line height gently if multi-line target height would otherwise overflow
                box_bottom = float(bbox[3]) if len(bbox) == 4 else oy
                avail_span = box_bottom - oy
                draw_size = fontsize
                draw_lh = line_height
                if len(lines) > 1 and avail_span > 16.0 and (len(lines) - 1) * line_height > avail_span + 2.0:
                    draw_lh = avail_span / max(len(lines) - 1, 1)
                    draw_size = min(fontsize, max(7.2, draw_lh * 0.85))

                for line_idx, line in enumerate(lines):
                    page.insert_text(
                        (ox, oy + line_idx * draw_lh),
                        line,
                        fontname=fontname,
                        fontsize=draw_size,
                        color=color,
                    )

        return doc.tobytes(garbage=3, deflate=True)
    finally:
        doc.close()

# ======================================================================
# LINE-ONLY PATCH (appended): single-line inline fields never wrap.
# The text after the field follows directly, only inside that one line.
# Multi-line paragraphs still use the original function above.
# ======================================================================
_orig_draw_inline_reflow_target = _draw_inline_reflow_target


def _draw_inline_reflow_target(
    *,
    doc: pymupdf.Document,
    page: pymupdf.Page,
    field: dict,
    target: dict,
    val: str,
    style_override: str,
    uploaded_fonts: list[dict],
    font_cache: dict[str, tuple[str, pymupdf.Font]],
) -> None:
    runs = target.get("runs") or []
    if not runs:
        return

    base_fs = float(target.get("fontsize", 10.0))

    # Decide single-line or not: explicit flag, else infer from mapped box height
    line_only = target.get("line_only")
    if line_only is None:
        line_only = target.get("single_line")
    if line_only is None:
        bb = target.get("bbox") or [0, 0, 0, 0]
        line_only = (float(bb[3]) - float(bb[1])) <= base_fs * 1.9

    if not line_only:
        # Multi-line paragraph: use the original wrapping logic unchanged
        return _orig_draw_inline_reflow_target(
            doc=doc,
            page=page,
            field=field,
            target=target,
            val=val,
            style_override=style_override,
            uploaded_fonts=uploaded_fonts,
            font_cache=font_cache,
        )

    origin = target.get("origin") or [50.0, 100.0]
    ox, oy = float(origin[0]), float(origin[1])
    max_width = max(40.0, float(target.get("max_width") or (page.rect.width - ox - 36.0)))

    # Build pieces (text + font + size + color) in order
    seq: list[dict] = []
    for run in runs:
        if (run.get("type") or "static") == "field":
            rtext = val
            r_style = style_override
        else:
            rtext = re.sub(r"[ \t\r\n]+", " ", str(run.get("text") or ""))
            r_style = "auto"
        if not rtext:
            continue

        fname, mfont = _resolve_target_font(
            doc=doc,
            page=page,
            style_key=r_style,
            target=run,
            sample_text=rtext,
            uploaded_fonts=uploaded_fonts,
            font_cache=font_cache,
        )
        seq.append(
            {
                "text": rtext,
                "fontname": fname,
                "mfont": mfont,
                "fontsize": float(run.get("fontsize") or base_fs),
                "is_field": (run.get("type") or "static") == "field",
                "color": tuple(float(c) for c in (run.get("color") or [0.0, 0.0, 0.0])),
            }
        )

    if not seq:
        return

    # Tidy edges and the joins between pieces (no double spaces)
    seq[0]["text"] = seq[0]["text"].lstrip()
    seq[-1]["text"] = seq[-1]["text"].rstrip()
    for i in range(1, len(seq)):
        if seq[i - 1]["text"].endswith(" "):
            seq[i]["text"] = seq[i]["text"].lstrip()
    seq = [s for s in seq if s["text"]]
    if not seq:
        return

    total_w = sum(s["mfont"].text_length(s["text"], fontsize=s["fontsize"]) for s in seq)

    # Overflow: shrink the whole line a little (down to 75%), never wrap.
    # To disable shrinking, change this to: scale = 1.0
    scale = 1.0
    if total_w > max_width:
        scale = max(0.75, max_width / total_w)

    def _space_w(mf, fs: float) -> float:
        w = mf.text_length(" ", fontsize=fs)
        # glyph না থাকলে 0 আসে, তখন স্বাভাবিক প্রস্থ ধরা হবে
        if w <= 0.05 * fs or w > 0.6 * fs:
            w = 0.27 * fs
        return w

    def _piece_w(s, fs: float) -> float:
        raw = s["text"]
        body = raw.strip(" ")
        mf = s["mfont"]
        if not body:
            return _space_w(mf, fs) * len(raw)
        lead = len(raw) - len(raw.lstrip(" "))
        trail = len(raw) - len(raw.rstrip(" "))
        return (_space_w(mf, fs) * lead
                + mf.text_length(body, fontsize=fs)
                + _space_w(mf, fs) * trail)

    def _draw_piece(s, x0: float, fs: float) -> float:
        raw = s["text"]
        body = raw.strip(" ")
        mf = s["mfont"]
        if not body:
            return x0 + _space_w(mf, fs) * len(raw)
        lead = len(raw) - len(raw.lstrip(" "))
        trail = len(raw) - len(raw.rstrip(" "))
        x0 += _space_w(mf, fs) * lead
        page.insert_text((x0, oy), body, fontname=s["fontname"], fontsize=fs, color=s["color"])
        return x0 + mf.text_length(body, fontsize=fs) + _space_w(mf, fs) * trail

    # ---- FIXED MODE: suffix নিজের আসল জায়গায় থাকে, নাম ছোট হলে gap থাকে ----
    if field.get("fixed_gap") or target.get("fixed_gap"):
        fi = next((i for i, s in enumerate(seq) if s.get("is_field")), None)
        bb = target.get("bbox")
        if fi is not None and bb and len(bb) == 4:
            pre, fld, post = seq[:fi], seq[fi], seq[fi + 1:]
            post_w = sum(_piece_w(s, s["fontsize"]) for s in post)
            suffix_x = float(bb[2]) - post_w

            x = ox
            for s in pre:
                x = _draw_piece(s, x, s["fontsize"])

            room = max(10.0, suffix_x - x - 2.0)
            fsz = fld["fontsize"]
            fw = _piece_w(fld, fsz)
            if fw > room:
                fsz = max(fsz * 0.6, fsz * room / fw)
            x = _draw_piece(fld, x, fsz)

            sx = max(suffix_x, x)
            for s in post:
                sx = _draw_piece(s, sx, s["fontsize"])
            return
    # ---- end FIXED MODE ----

    x = ox
    for s in seq:
        x = _draw_piece(s, x, s["fontsize"] * scale)

# ======================================================================
# SHIFT-TEXT PATCH (appended): multi-line ফিল্ডের লাইন কমলে/বাড়লে
# তার নিচের mapped ফিল্ডগুলোর লেখা উপরে/নিচে সরে যায়।
# ব্যাকগ্রাউন্ড/ছবি/বর্ডার একদম ছোঁয়া হয় না।
# বন্ধ করতে: AUTO_SHIFT_ENABLED = False
# ======================================================================
import logging

AUTO_SHIFT_ENABLED = True
_SHIFT_TOL = 2.0
_base_build_custom_template_pdf_bytes = build_custom_template_pdf_bytes


def _shift_orig_lines(target: dict, line_height: float) -> int:
    txt = str(target.get("original_text") or "")
    if txt and not txt.startswith("Custom ("):
        return max(1, txt.count("\n") + 1)
    bb = target.get("redact") or target.get("bbox") or [0, 0, 0, 0]
    h = float(bb[3]) - float(bb[1])
    return max(1, int(round(h / max(line_height, 1.0))))


def _moved_target(t: dict, dy: float, ext: float) -> dict:
    """origin নিচে/উপরে সরায়; মোছার জায়গা (redact_rects) আসল জায়গাতেই থাকে।"""
    nt = dict(t)
    rects = t.get("redact_rects")
    red = t.get("redact") or t.get("bbox")
    if not (isinstance(rects, list) and rects) and red and len(red) == 4:
        nt["redact_rects"] = [list(red)]
    origin = t.get("origin")
    if origin and len(origin) == 2:
        nt["origin"] = [origin[0], origin[1] + dy]
    if red and len(red) == 4:
        # শুধু সীমা হিসাবের জন্য, যাতে বাড়তি লাইনে লেখা চেপে না যায়
        nt["redact"] = [red[0], red[1] + dy, red[2], red[3] + dy + ext]
    return nt


def _shifted_fields(pdf_bytes, fields_config, values, field_fonts, custom_fonts):
    fonts_map = field_fonts or {}
    uploaded_fonts = custom_fonts or []
    events: dict[int, list[tuple[float, float, tuple[int, int]]]] = {}

    scratch = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        caches: dict[int, dict] = {}
        for fi, field in enumerate(fields_config or []):
            if field.get("input_type") != "multiline" or not field.get("shift_below"):
                continue
            fid = str(field.get("id") or "")
            val = (values.get(fid) or "").strip()
            style_key = str(fonts_map.get(fid) or field.get("font_style") or "auto").strip()
            for ti, target in enumerate(field.get("targets") or []):
                if target.get("inline_reflow"):
                    continue
                p_idx = int(target.get("page", 0))
                if not 0 <= p_idx < len(scratch):
                    continue
                fontsize = float(target.get("fontsize", 10.0))
                max_width = float(target.get("max_width") or 360.0)
                line_height = float(target.get("line_height") or round(fontsize * 1.22, 2))
                if val:
                    _fn, mfont = _resolve_target_font(
                        doc=scratch,
                        page=scratch[p_idx],
                        style_key=style_key,
                        target=target,
                        sample_text=val,
                        uploaded_fonts=uploaded_fonts,
                        font_cache=caches.setdefault(p_idx, {}),
                    )
                    new_lines = max(1, len(_wrap_address_lines(val, mfont, fontsize, max_width)))
                else:
                    new_lines = 1
                delta = (new_lines - _shift_orig_lines(target, line_height)) * line_height
                if abs(delta) < 0.5:
                    continue
                bb = target.get("bbox") or target.get("redact")
                if not bb or len(bb) != 4:
                    continue
                events.setdefault(p_idx, []).append((float(bb[3]), delta, (fi, ti)))
    finally:
        scratch.close()

    if not events:
        return None

    new_fields = []
    for fi, field in enumerate(fields_config or []):
        nf = dict(field)
        is_frozen = bool(field.get("freeze_position"))
        nts = []
        for ti, t in enumerate(field.get("targets") or []):
            evs = events.get(int(t.get("page", 0))) or []
            bb = t.get("bbox") or t.get("redact") or [0, 0, 0, 0]
            top = float(bb[1])
            dy = 0.0 if is_frozen else sum(d for b, d, key in evs if key != (fi, ti) and top >= b - _SHIFT_TOL)
            ext = max((d for b, d, key in evs if key == (fi, ti) and d > 0), default=0.0)
            nts.append(_moved_target(t, dy, ext) if (dy or ext) else t)
        nf["targets"] = nts
        new_fields.append(nf)
    return new_fields


def build_custom_template_pdf_bytes(
    *,
    pdf_bytes: bytes,
    fields_config: list[dict],
    values: dict[str, str],
    field_fonts: dict[str, str] | None = None,
    custom_fonts: list[dict] | None = None,
) -> bytes:
    cfg = fields_config
    if AUTO_SHIFT_ENABLED:
        try:
            shifted = _shifted_fields(pdf_bytes, fields_config, values, field_fonts, custom_fonts)
            if shifted is not None:
                cfg = shifted
        except Exception:
            logging.exception("shift-text failed; using original layout")
            cfg = fields_config
    return _base_build_custom_template_pdf_bytes(
        pdf_bytes=pdf_bytes,
        fields_config=cfg,
        values=values,
        field_fonts=field_fonts,
        custom_fonts=custom_fonts,
    )


# ======================================================================
# COMPANION PATCH (appended): split করা অংশ সরলে ওই একই লাইনের
# বাকি unmapped লেখাও (যেমন "Phone :") সাথে সরে যায়।
# ======================================================================
def _target_rects(t: dict) -> list:
    rects = t.get("redact_rects")
    if isinstance(rects, list) and rects:
        return [r for r in rects if r and len(r) == 4]
    rb = t.get("redact") or t.get("bbox")
    return [rb] if rb and len(rb) == 4 else []


def _in_rects(cx: float, cy: float, rects: list, pad: float = 0.6) -> bool:
    return any(
        r[0] - pad <= cx <= r[2] + pad and r[1] - pad <= cy <= r[3] + pad
        for r in rects
    )


def _page_char_lines(page) -> list[list[dict]]:
    xref_by_name: dict[str, int] = {}
    for it in page.get_fonts(full=True):
        xref, base = it[0], it[3]
        if base:
            xref_by_name[base] = int(xref)
            xref_by_name[strip_subset_prefix(base)] = int(xref)

    out: list[list[dict]] = []
    for b in page.get_text("rawdict").get("blocks", []):
        for ln in b.get("lines", []):
            chars: list[dict] = []
            for si, s in enumerate(ln.get("spans", [])):
                raw_font = str(s.get("font") or "")
                clean = strip_subset_prefix(raw_font)
                flags = int(s.get("flags", 0))
                ci = int(s.get("color", 0))
                meta = {
                    "fontsize": round(float(s.get("size", 10.0)), 2),
                    "color": [
                        round(((ci >> 16) & 0xFF) / 255.0, 4),
                        round(((ci >> 8) & 0xFF) / 255.0, 4),
                        round((ci & 0xFF) / 255.0, 4),
                    ],
                    "pdf_font": clean,
                    "pdf_raw_font": raw_font,
                    "pdf_flags": flags,
                    "pdf_font_xref": xref_by_name.get(raw_font) or xref_by_name.get(clean),
                    "detected_style": auto_match_font_style(clean, flags),
                }
                for c in s.get("chars") or []:
                    bb = c["bbox"]
                    chars.append(
                        {
                            "c": c.get("c", ""),
                            "bbox": [float(bb[0]), float(bb[1]), float(bb[2]), float(bb[3])],
                            "origin": [float(c["origin"][0]), float(c["origin"][1])],
                            "cx": (float(bb[0]) + float(bb[2])) / 2.0,
                            "cy": (float(bb[1]) + float(bb[3])) / 2.0,
                            "span": si,
                            "meta": meta,
                        }
                    )
            if chars:
                out.append(chars)
    return out


def _add_companions(pdf_bytes, orig_fields, shifted_fields, values):
    """সরে যাওয়া target-এর লাইনের বাকি unmapped লেখাকে synthetic ফিল্ড বানিয়ে সরায়।"""
    pairs = []
    for fo, fs_ in zip(orig_fields or [], shifted_fields or []):
        for to, ts in zip(fo.get("targets") or [], fs_.get("targets") or []):
            if ts is to or to.get("inline_reflow"):
                continue
            o0, o1 = to.get("origin"), ts.get("origin")
            if not (o0 and o1 and len(o0) == 2 and len(o1) == 2):
                continue
            dy = float(o1[1]) - float(o0[1])
            if abs(dy) >= 0.3:
                pairs.append((int(to.get("page", 0)), to, dy))
    if not pairs:
        return [], {}

    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    extra_fields: list[dict] = []
    extra_values: dict[str, str] = {}
    try:
        page_cache: dict[int, tuple] = {}
        done: set[tuple[int, int]] = set()
        for p_idx, to, dy in pairs:
            if not 0 <= p_idx < len(doc):
                continue
            if p_idx not in page_cache:
                all_rects: list = []
                for f in orig_fields or []:
                    for t in f.get("targets") or []:
                        if int(t.get("page", 0)) == p_idx:
                            all_rects.extend(_target_rects(t))
                page_cache[p_idx] = (_page_char_lines(doc[p_idx]), all_rects)
            lines, all_rects = page_cache[p_idx]
            own = _target_rects(to)

            for li, chars in enumerate(lines):
                if (p_idx, li) in done:
                    continue
                if not any(_in_rects(c["cx"], c["cy"], own) for c in chars):
                    continue
                done.add((p_idx, li))

                # mapped অংশ বাদ দিয়ে বাকি অংশগুলোকে chunk করা
                chunks: list[list[dict]] = []
                cur: list[dict] = []
                cur_span = None
                for c in chars:
                    if _in_rects(c["cx"], c["cy"], all_rects):
                        if cur:
                            chunks.append(cur)
                        cur, cur_span = [], None
                        continue
                    if cur and c["span"] != cur_span:
                        chunks.append(cur)
                        cur = []
                    cur.append(c)
                    cur_span = c["span"]
                if cur:
                    chunks.append(cur)

                for ch in chunks:
                    idxs = [i for i, c in enumerate(ch) if c["c"].strip()]
                    if not idxs:
                        continue
                    seg = ch[idxs[0] : idxs[-1] + 1]
                    text = "".join(c["c"] for c in seg)
                    x0 = min(c["bbox"][0] for c in seg)
                    y0 = min(c["bbox"][1] for c in seg)
                    x1 = max(c["bbox"][2] for c in seg)
                    y1 = max(c["bbox"][3] for c in seg)
                    meta = seg[0]["meta"]
                    rect = [
                        round(max(0.0, x0 - 0.5), 2),
                        round(y0 + 0.4, 2),
                        round(x1 + 0.8, 2),
                        round(y1 - 0.4, 2),
                    ]
                    cid = f"__companion_{len(extra_fields)}"
                    extra_values[cid] = text
                    extra_fields.append(
                        {
                            "id": cid,
                            "label": "",
                            "section": "main",
                            "input_type": "text",
                            "font_style": "auto",
                            "targets": [
                                {
                                    "page": p_idx,
                                    "redact_rects": [rect],
                                    "redact": rect,
                                    "bbox": [x0, y0, x1, y1],
                                    "origin": [seg[0]["origin"][0], seg[0]["origin"][1] + dy],
                                    "fontsize": meta["fontsize"],
                                    "color": meta["color"],
                                    "pdf_font": meta["pdf_font"],
                                    "pdf_raw_font": meta["pdf_raw_font"],
                                    "pdf_flags": meta["pdf_flags"],
                                    "pdf_font_xref": meta["pdf_font_xref"],
                                    "detected_style": meta["detected_style"],
                                    "max_width": float(doc[p_idx].rect.width),
                                    "line_height": round(meta["fontsize"] * 1.22, 2),
                                    "original_text": text,
                                }
                            ],
                        }
                    )
    finally:
        doc.close()
    return extra_fields, extra_values


def build_custom_template_pdf_bytes(
    *,
    pdf_bytes: bytes,
    fields_config: list[dict],
    values: dict[str, str],
    field_fonts: dict[str, str] | None = None,
    custom_fonts: list[dict] | None = None,
) -> bytes:
    cfg, vals = fields_config, values
    if AUTO_SHIFT_ENABLED:
        try:
            shifted = _shifted_fields(pdf_bytes, fields_config, values, field_fonts, custom_fonts)
            if shifted is not None:
                extra_fields, extra_vals = _add_companions(
                    pdf_bytes, fields_config, shifted, values
                )
                cfg = list(shifted) + extra_fields
                vals = {**values, **extra_vals}
        except Exception:
            logging.exception("shift-text failed; using original layout")
            cfg, vals = fields_config, values
    return _base_build_custom_template_pdf_bytes(
        pdf_bytes=pdf_bytes,
        fields_config=cfg,
        values=vals,
        field_fonts=field_fonts,
        custom_fonts=custom_fonts,
    )


# ======================================================================
# BOLD PATCH (appended): ফিল্ডে bold চালু থাকলে bold ফন্টে বসায়।
# ======================================================================
import logging

_prev_build_for_bold = build_custom_template_pdf_bytes


def _bold_style_key(key: str) -> str | None:
    key = (key or "").strip()
    if not key or key == "auto" or key.startswith("uploaded:"):
        return None
    if "bold" in key:
        return key
    if key.endswith("_italic"):
        cand = key[: -len("_italic")] + "_bold_italic"
    else:
        cand = key + "_bold"
    return cand if cand in FONT_STYLES else None


def _force_bold_meta(meta: dict) -> dict:
    m = dict(meta)
    det = str(
        m.get("detected_style")
        or auto_match_font_style(str(m.get("pdf_font") or ""), int(m.get("pdf_flags") or 0))
    )
    if "bold" in det:
        return m  # আগে থেকেই bold
    bk = _bold_style_key(det)
    if not bk:
        return m
    m["detected_style"] = bk
    # embedded/uploaded ফন্টের বদলে bold ফন্ট যেন বেছে নেয়
    m["pdf_font_xref"] = None
    m["pdf_raw_font"] = ""
    m["pdf_font"] = ""
    return m


def _bold_field(field: dict) -> dict:
    nf = dict(field)
    style = str(field.get("font_style") or "auto").strip()
    if style != "auto":
        bk = _bold_style_key(style)
        if bk:
            nf["font_style"] = bk
        return nf

    new_targets = []
    for t in field.get("targets") or []:
        nt = _force_bold_meta(t)
        if t.get("runs"):
            nt["runs"] = [
                _force_bold_meta(r) if (r.get("type") or "static") == "field" else r
                for r in t["runs"]
            ]
        new_targets.append(nt)
    nf["targets"] = new_targets
    return nf


def build_custom_template_pdf_bytes(
    *,
    pdf_bytes: bytes,
    fields_config: list[dict],
    values: dict[str, str],
    field_fonts: dict[str, str] | None = None,
    custom_fonts: list[dict] | None = None,
) -> bytes:
    cfg = fields_config
    try:
        if any(f.get("bold") for f in fields_config or []):
            cfg = [_bold_field(f) if f.get("bold") else f for f in fields_config]
    except Exception:
        logging.exception("bold patch failed; continuing without bold")
        cfg = fields_config
    return _prev_build_for_bold(
        pdf_bytes=pdf_bytes,
        fields_config=cfg,
        values=values,
        field_fonts=field_fonts,
        custom_fonts=custom_fonts,
    )