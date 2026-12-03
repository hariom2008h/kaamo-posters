"""Poster composition engine: background + photo + overlay + text + chips + QR + DPDP footer."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union

import numpy as np
from PIL import Image, ImageDraw

from src.compliance import check_prohibited_terms, ensure_mandatory_footer, validate_phone_consent
from src.errors import ErrorCode, PosterError
from src.render.palette import Palette, extract_palette, hex_to_rgb
from src.render.photo import load_image_safe, prepare_photo, validate_photo
from src.render.qr import render_qr
from src.render.text import draw_field_text, draw_service_chips, load_font, measure_text
from src.templates.schema import TemplateSchema, load_template


@dataclass
class RenderRequest:
    template_dir: Path
    photo: Union[Path, bytes, Image.Image]
    name: str
    city: Optional[str] = None
    title: Optional[str] = None
    services: Optional[List[str]] = None
    qr_url: str = "https://kaamo-web.vercel.app/"
    phone: Optional[str] = None
    phone_consent: bool = False
    outputs: Tuple[str, ...] = ("status",)
    require_face: bool = True


@dataclass
class RenderResult:
    images: Dict[str, Image.Image]
    palette: Palette
    template_id: str


def _resolve_color(ref: str, palette: Palette) -> str:
    if ref == "bg":
        return palette.bg
    if ref == "accent":
        return palette.accent
    if ref == "light":
        return palette.light
    return ref


def _prepare_background(template_dir: Path, template: TemplateSchema, palette: Palette) -> Image.Image:
    w, h = template.size.w, template.size.h
    bg_path = template_dir / "background.png"
    base_rgb = np.array(hex_to_rgb(palette.bg), dtype=np.float32)

    if bg_path.exists():
        bg_img = Image.open(bg_path).convert("RGBA").resize((w, h), Image.Resampling.LANCZOS)
        if template.colorMode == "fromPhoto":
            # Blend template background texture cleanly onto the extracted photo palette bg
            arr = np.array(bg_img, dtype=np.float32)
            # Compute luminance modulation from template background (preserves subtle gradient/vignette)
            lum = (0.299 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.114 * arr[:, :, 2]) / 255.0
            mod = 0.78 + 0.44 * lum[:, :, None]
            tinted = np.clip(base_rgb * mod, 0, 255)
            arr[:, :, :3] = tinted
            arr[:, :, 3] = 255
            return Image.fromarray(arr.astype(np.uint8), mode="RGBA")
        return bg_img

    return Image.new("RGBA", (w, h), hex_to_rgb(palette.bg) + (255,))


def _draw_brand_header(draw: ImageDraw.ImageDraw, canvas_w: int, palette: Palette) -> None:
    """Draw clean KAAMO brand wordmark inside WhatsApp safe area (y=215)."""
    accent_rgb = hex_to_rgb(palette.accent)
    light_rgb = hex_to_rgb(palette.light)
    bg_rgb = hex_to_rgb(palette.bg)

    brand_font = load_font("Inter-800", 40)
    sub_font = load_font("NotoDevanagari-500", 22)

    label = "KAAMO"
    tw, th = measure_text(draw, label, brand_font)
    pill_w = tw + 56
    pill_h = th + 24
    px = (canvas_w - pill_w) // 2
    py = 205
    pill_bg = tuple(int(round(bg_rgb[i] * 0.82 + accent_rgb[i] * 0.18)) for i in range(3))
    draw.rounded_rectangle(
        [px, py, px + pill_w, py + pill_h],
        radius=pill_h // 2,
        fill=pill_bg + (255,),
        outline=accent_rgb + (255,),
        width=2,
    )
    bbox = draw.textbbox((0, 0), label, font=brand_font)
    draw.text(
        (px + (pill_w - tw) // 2, py + (pill_h - th) // 2 - bbox[1]),
        label,
        font=brand_font,
        fill=light_rgb + (255,),
    )

    sub = "स्थानीय सेवा डायरेक्टरी"
    stw, sth = measure_text(draw, sub, sub_font)
    sbbox = draw.textbbox((0, 0), sub, font=sub_font)
    draw.text(
        ((canvas_w - stw) // 2, py + pill_h + 12 - sbbox[1]),
        sub,
        font=sub_font,
        fill=accent_rgb + (235,),
    )


def _compose_square(status_img: Image.Image, palette: Palette) -> Image.Image:
    """Create a balanced 1080x1080 square cut from the rendered 1080x1920 status poster."""
    # Crop the essential safe-area content (y=200..1740 -> 1080x1540) and fit nicely into 1080x1080
    safe = status_img.crop((0, 195, 1080, 1745))
    canvas = Image.new("RGBA", (1080, 1080), hex_to_rgb(palette.bg) + (255,))
    scale = 1040 / safe.height
    nw = int(round(safe.width * scale))
    nh = 1040
    resized = safe.resize((nw, nh), Image.Resampling.LANCZOS)
    canvas.paste(resized, ((1080 - nw) // 2, 20), resized)
    return canvas


def render_poster(req: RenderRequest) -> RenderResult:
    """Validate inputs & template, extract palette, and render poster output(s)."""
    template = load_template(req.template_dir)
    ensure_mandatory_footer(template.footer.text)

    # Compliance checks
    check_prohibited_terms([req.name, req.city, req.title, *(req.services or [])])
    allowed_phone = validate_phone_consent(req.phone, req.phone_consent)

    # Photo validation (size, blur, frontal face)
    raw_photo = load_image_safe(req.photo)
    photo_check = validate_photo(raw_photo, require_face=req.require_face)

    # Extract palette from photo (or fallback)
    palette = extract_palette(
        raw_photo,
        fixed_colors=template.fixedColors.dict(),
        color_mode=template.colorMode,
    )

    # Base canvas
    canvas = _prepare_background(req.template_dir, template, palette)
    draw = ImageDraw.Draw(canvas, "RGBA")

    # Subtle arch frame glow behind portrait
    p = template.photo
    accent_rgb = hex_to_rgb(palette.accent)
    if p.shape == "arch":
        pad = 10
        r = (p.w + pad * 2) // 2
        draw.pieslice(
            [p.x - pad, p.y - pad, p.x + p.w + pad, p.y - pad + r * 2],
            start=180,
            end=360,
            outline=accent_rgb + (180,),
            width=4,
        )

    # Prepare & paste face-centered shaped portrait
    prepared_photo = prepare_photo(
        raw_photo,
        target_w=p.w,
        target_h=p.h,
        shape=p.shape,
        fade_bottom=p.fadeBottom,
        bg_hex=palette.bg,
        border_radius=p.borderRadius,
        face_box=photo_check.face_box,
    )
    canvas.alpha_composite(prepared_photo, (p.x, p.y))

    # Optional decorative overlay above photo
    overlay_path = req.template_dir / "overlay.png"
    if overlay_path.exists():
        overlay = Image.open(overlay_path).convert("RGBA").resize(
            (template.size.w, template.size.h), Image.Resampling.LANCZOS
        )
        canvas.alpha_composite(overlay, (0, 0))

    draw = ImageDraw.Draw(canvas, "RGBA")
    _draw_brand_header(draw, template.size.w, palette)

    # Field values
    field_values: Dict[str, Optional[str]] = {
        "name": req.name.strip(),
        "city": (req.city or "").strip() or None,
        "title": (req.title or template.defaultTitle).strip(),
        "phone": allowed_phone,
    }

    # Handle empty city without leaving an awkward vertical gap
    city_present = bool(field_values["city"])
    y_shift_after_city = 0

    # Render fields in vertical order
    for f in sorted(template.fields, key=lambda item: item.y):
        val = field_values.get(f.key)
        if not val:
            if f.key == "city":
                y_shift_after_city = -56
            continue
        draw_y = f.y + (y_shift_after_city if f.y > 1240 else 0)
        draw_field_text(
            draw=draw,
            text=val,
            x=f.x,
            y=draw_y,
            w=f.w,
            h=f.h,
            font_key=f.font,
            max_size=f.maxSize,
            min_size=f.minSize,
            color_hex=_resolve_color(f.color, palette),
            align=f.align,
            chip_hex=_resolve_color(f.chip, palette) if f.chip else None,
        )

    # Render services chips
    svc = template.services
    svc_y = svc.y + y_shift_after_city
    draw_service_chips(
        draw=draw,
        items=req.services or [],
        x=svc.x,
        y=svc_y,
        w=svc.w,
        font_key=svc.chipFont,
        font_size=svc.size,
        max_items=svc.maxItems,
        bg_hex=palette.bg,
        accent_hex=palette.accent,
        light_hex=palette.light,
    )

    # Render QR code + CTA card beside QR (inside safe area)
    qr = template.qr
    qr_img = render_qr(
        url=req.qr_url,
        size=qr.size,
        fg_hex=_resolve_color(qr.fg, palette),
        bg_hex=_resolve_color(qr.bg, palette),
    )
    # Soft card container around QR & CTA
    card_x = max(72, qr.x - 24)
    card_y = qr.y - 18
    card_w = template.size.w - card_x * 2
    card_h = qr.size + 36
    bg_rgb = hex_to_rgb(palette.bg)
    lt_rgb = hex_to_rgb(palette.light)
    ac_rgb = hex_to_rgb(palette.accent)
    card_fill = tuple(int(round(bg_rgb[i] * 0.88 + lt_rgb[i] * 0.12)) for i in range(3))
    card_border = tuple(int(round(bg_rgb[i] * 0.35 + ac_rgb[i] * 0.65)) for i in range(3))
    draw.rounded_rectangle(
        [card_x, card_y, card_x + card_w, card_y + card_h],
        radius=26,
        fill=card_fill + (255,),
        outline=card_border + (255,),
        width=2,
    )
    canvas.alpha_composite(qr_img, (qr.x, qr.y))

    draw = ImageDraw.Draw(canvas, "RGBA")
    cta_x = qr.x + qr.size + 32
    cta_w = card_x + card_w - cta_x - 24
    cta_head_font = load_font("NotoDevanagari-700", 32)
    cta_sub_font = load_font("NotoDevanagari-500", 24)
    cta_head = "QR स्कैन करें — Kaamo पर प्रोफ़ाइल देखें"
    if allowed_phone:
        cta_sub = f"संपर्क: {allowed_phone}"
    else:
        cta_sub = "सीधे कॉल या व्हाट्सऐप के लिए स्कैन करें"

    # Fit CTA head safely
    draw_field_text(
        draw=draw,
        text=cta_head,
        x=cta_x,
        y=qr.y + 18,
        w=cta_w,
        h=52,
        font_key="NotoDevanagari-700",
        max_size=30,
        min_size=20,
        color_hex=palette.light,
        align="left",
    )
    draw_field_text(
        draw=draw,
        text=cta_sub,
        x=cta_x,
        y=qr.y + 78,
        w=cta_w,
        h=44,
        font_key="NotoDevanagari-500",
        max_size=24,
        min_size=18,
        color_hex=palette.accent,
        align="left",
    )

    # Mandatory DPDP directory-only footer
    ft = template.footer
    draw_field_text(
        draw=draw,
        text=ft.text,
        x=ft.x,
        y=ft.y,
        w=ft.w,
        h=ft.h,
        font_key=ft.font,
        max_size=ft.size,
        min_size=16,
        color_hex=_resolve_color(ft.color, palette),
        align=ft.align,
    )

    outputs: Dict[str, Image.Image] = {}
    for out_kind in req.outputs:
        if out_kind == "status":
            outputs["status"] = canvas.convert("RGB")
        elif out_kind == "square":
            outputs["square"] = _compose_square(canvas, palette).convert("RGB")
        else:
            raise PosterError(ErrorCode.RENDER_FAILED, f"Unsupported output kind: {out_kind}")

    return RenderResult(images=outputs, palette=palette, template_id=template.id)


def save_output_image(img: Image.Image, dest: Path, fmt: str = "PNG") -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if fmt.upper() in ("JPG", "JPEG"):
        img.convert("RGB").save(dest, format="JPEG", quality=90, optimize=True)
    else:
        img.convert("RGB").save(dest, format="PNG", optimize=True)
    return dest
