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
    "arial": {
        "label": "Arial (Default)",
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
}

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


def render_pdf_page_png(pdf_bytes: bytes, page_index: int = 0, dpi: int = 150) -> bytes:
    """Render a page of generated PDF bytes to PNG for crisp live browser preview."""
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        idx = max(0, min(page_index, len(doc) - 1))
        pix = doc[idx].get_pixmap(dpi=dpi)
        return pix.tobytes("png")
    finally:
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
                        raw_spans.append(
                            {
                                "page": page_idx,
                                "text": txt,
                                "char_boxes": char_boxes,
                                "bbox": [round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)],
                                "origin": [round(ox, 2), round(oy, 2)],
                                "fontsize": round(float(s.get("size", 10.0)), 2),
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


def build_custom_template_pdf_bytes(
    *,
    pdf_bytes: bytes,
    fields_config: list[dict],
    values: dict[str, str],
    field_fonts: dict[str, str] | None = None,
) -> bytes:
    """Edit an uploaded custom template PDF in memory according to mapped field targets."""
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        fonts_map = field_fonts or {}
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
                if not val:
                    continue

                style_key = fonts_map.get(fid) or field.get("font_style") or "arial"
                fontname, measure_font = _resolve_page_font(page, style_key, font_cache)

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
