"""Hindi (Devanagari) + Latin mixed-script HarfBuzz/raqm shaping, auto-fit, and service chips."""

from __future__ import annotations

import re
from typing import List, Optional, Tuple

from PIL import ImageDraw, ImageFont

from src.config import BUNDLED_FONTS
from src.render.palette import hex_to_rgb

# Map Devanagari font keys to matching Inter weight for embedded Latin words (e.g. "Kaamo", "QR", "JCB")
_LATIN_FALLBACK_MAP = {
    "NotoDevanagari-500": "Inter-500",
    "NotoDevanagari-700": "Inter-700",
    "NotoDevanagari-800": "Inter-800",
}

_LATIN_RUN_RE = re.compile(r"([A-Za-z0-9@#&+/:._\-()]+)")


def _blend_rgb(base: Tuple[int, int, int], overlay: Tuple[int, int, int], alpha: float) -> Tuple[int, int, int]:
    return tuple(int(round(base[i] * (1.0 - alpha) + overlay[i] * alpha)) for i in range(3))


def load_font(font_key: str, size: int) -> ImageFont.FreeTypeFont:
    font_path = BUNDLED_FONTS[font_key]
    return ImageFont.truetype(
        str(font_path),
        size=size,
        layout_engine=ImageFont.Layout.RAQM,
    )


def _split_runs(text: str, font_key: str) -> List[Tuple[str, str]]:
    """Split mixed Devanagari + Latin text into script-matched font runs (zero tofu boxes)."""
    latin_key = _LATIN_FALLBACK_MAP.get(font_key)
    if not latin_key:
        return [(text, font_key)]

    parts = _LATIN_RUN_RE.split(text)
    runs: List[Tuple[str, str]] = []
    for part in parts:
        if not part:
            continue
        if _LATIN_RUN_RE.fullmatch(part) and any(ch.isascii() and ch.isalpha() for ch in part):
            runs.append((part, latin_key))
        else:
            runs.append((part, font_key))
    return runs or [(text, font_key)]


def measure_mixed_text(draw: ImageDraw.ImageDraw, text: str, font_key: str, size: int) -> Tuple[int, int, int]:
    """Return (total_width, height, top_offset) across mixed script runs."""
    runs = _split_runs(text, font_key)
    total_w = 0
    min_top = 0
    max_bot = 0
    first = True
    for seg, fkey in runs:
        font = load_font(fkey, size)
        adv = int(round(draw.textlength(seg, font=font)))
        bbox = draw.textbbox((0, 0), seg, font=font)
        total_w += max(adv, bbox[2] - bbox[0])
        if first:
            min_top, max_bot = bbox[1], bbox[3]
            first = False
        else:
            min_top = min(min_top, bbox[1])
            max_bot = max(max_bot, bbox[3])
    return (total_w, max(1, max_bot - min_top), min_top)


def draw_mixed_text(
    draw: ImageDraw.ImageDraw,
    xy: Tuple[int, int],
    text: str,
    font_key: str,
    size: int,
    fill: Tuple[int, ...],
) -> None:
    """Draw mixed Devanagari + Latin runs seamlessly on a unified baseline."""
    x, y = xy
    primary_font = load_font(font_key, size)
    primary_ascent, _ = primary_font.getmetrics()
    cur_x = float(x)
    for seg, fkey in _split_runs(text, font_key):
        font = load_font(fkey, size)
        ascent, _ = font.getmetrics()
        # Align Latin and Devanagari baselines cleanly
        dy = (primary_ascent - ascent) * 0.55 if fkey != font_key else 0.0
        draw.text((cur_x, y + dy), seg, font=font, fill=fill)
        cur_x += draw.textlength(seg, font=font)


def measure_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont) -> Tuple[int, int]:
    bbox = draw.textbbox((0, 0), text, font=font)
    return (bbox[2] - bbox[0], bbox[3] - bbox[1])


def fit_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font_key: str,
    max_w: int,
    max_size: int,
    min_size: int,
) -> Tuple[str, int, Tuple[int, int, int]]:
    """Shrink from max_size to min_size; if still too wide, truncate cleanly with ellipsis."""
    clean = " ".join(text.strip().split())
    for size in range(max_size, min_size - 1, -2):
        tw, th, top = measure_mixed_text(draw, clean, font_key, size)
        if tw <= max_w:
            return clean, size, (tw, th, top)

    ellipsis = "…"
    lo, hi = 1, len(clean)
    best = ellipsis
    while lo <= hi:
        mid = (lo + hi) // 2
        candidate = clean[:mid].rstrip() + ellipsis
        tw, _, _ = measure_mixed_text(draw, candidate, font_key, min_size)
        if tw <= max_w:
            best = candidate
            lo = mid + 1
        else:
            hi = mid - 1
    tw, th, top = measure_mixed_text(draw, best, font_key, min_size)
    return best, min_size, (tw, th, top)


def draw_field_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    x: int,
    y: int,
    w: int,
    h: int,
    font_key: str,
    max_size: int,
    min_size: int,
    color_hex: str,
    align: str = "center",
    chip_hex: Optional[str] = None,
) -> int:
    """Draw auto-fitted mixed-script text (optionally inside a pill chip) and return bottom Y."""
    fitted, size, (tw, th, top) = fit_text(
        draw,
        text,
        font_key,
        max_w=(w - 56) if chip_hex else w,
        max_size=max_size,
        min_size=min_size,
    )

    if chip_hex:
        pad_x = 32
        pad_y = 12
        pill_w = min(w, tw + pad_x * 2)
        pill_h = max(h, th + pad_y * 2)
        if align == "center":
            px = x + (w - pill_w) // 2
        elif align == "right":
            px = x + w - pill_w
        else:
            px = x
        py = y + (h - pill_h) // 2
        draw.rounded_rectangle(
            [px, py, px + pill_w, py + pill_h],
            radius=pill_h // 2,
            fill=hex_to_rgb(chip_hex) + (255,),
        )
        tx = px + (pill_w - tw) // 2
        ty = py + (pill_h - th) // 2 - top
        draw_mixed_text(draw, (tx, ty), fitted, font_key, size, fill=hex_to_rgb(color_hex) + (255,))
        return py + pill_h

    if align == "center":
        tx = x + (w - tw) // 2
    elif align == "right":
        tx = x + w - tw
    else:
        tx = x
    ty = y + (h - th) // 2 - top
    draw_mixed_text(draw, (tx, ty), fitted, font_key, size, fill=hex_to_rgb(color_hex) + (255,))
    return y + h


def draw_service_chips(
    draw: ImageDraw.ImageDraw,
    items: List[str],
    x: int,
    y: int,
    w: int,
    font_key: str,
    font_size: int,
    max_items: int,
    bg_hex: str,
    accent_hex: str,
    light_hex: str,
    max_rows: int = 2,
) -> int:
    """Render wrapped centered service chips, dropping lowest-priority trailing items if needed."""
    cleaned = [" ".join(s.strip().split()) for s in items if s and s.strip()][:max_items]
    if not cleaned:
        return y

    pad_x = 26
    pad_y = 12
    gap_x = 16
    gap_y = 16

    rows: List[List[Tuple[str, int, int, int, int, int]]] = [[]]
    row_widths: List[int] = [0]

    for item in cleaned:
        tw, th, top = measure_mixed_text(draw, item, font_key, font_size)
        chip_w = min(w, tw + pad_x * 2)
        chip_h = th + pad_y * 2
        needed = chip_w if not rows[-1] else row_widths[-1] + gap_x + chip_w
        if needed <= w:
            rows[-1].append((item, chip_w, chip_h, tw, th, top))
            row_widths[-1] = needed
        else:
            if len(rows) >= max_rows:
                break
            rows.append([(item, chip_w, chip_h, tw, th, top)])
            row_widths.append(chip_w)

    bg_rgb = hex_to_rgb(bg_hex)
    ac_rgb = hex_to_rgb(accent_hex)
    lt_rgb = hex_to_rgb(light_hex)
    # True dark-surface tint blended onto bg_rgb (never solid white!)
    chip_fill = _blend_rgb(bg_rgb, lt_rgb, 0.11) + (255,)
    chip_border = _blend_rgb(bg_rgb, ac_rgb, 0.72) + (255,)
    text_fill = lt_rgb + (255,)

    cur_y = y
    for r_idx, row in enumerate(rows):
        if not row:
            continue
        rw = row_widths[r_idx]
        cur_x = x + (w - rw) // 2
        row_h = max(ch for _, _, ch, _, _, _ in row)
        for label, cw, ch, tw, th, top in row:
            draw.rounded_rectangle(
                [cur_x, cur_y, cur_x + cw, cur_y + row_h],
                radius=row_h // 2,
                fill=chip_fill,
                outline=chip_border,
                width=2,
            )
            tx = cur_x + (cw - tw) // 2
            ty = cur_y + (row_h - th) // 2 - top
            draw_mixed_text(draw, (tx, ty), label, font_key, font_size, fill=text_fill)
            cur_x += cw + gap_x
        cur_y += row_h + gap_y

    return cur_y
