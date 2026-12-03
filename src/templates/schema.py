"""Strict schema validation for template.json (zero code, strict bounds, bundled fonts)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, Field, root_validator, validator

from src.config import BUNDLED_FONTS, MANDATORY_FOOTER_TEXT, SAFE_AREA_BOTTOM, SAFE_AREA_TOP
from src.errors import ErrorCode, PosterError

HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
PALETTE_KEYS = {"bg", "accent", "light"}


def _is_valid_color_ref(v: str) -> bool:
    return v in PALETTE_KEYS or bool(HEX_COLOR_RE.match(v))


class StrictModel(BaseModel):
    class Config:
        extra = "forbid"


class SizeSpec(StrictModel):
    w: int = Field(..., ge=512, le=4096)
    h: int = Field(..., ge=512, le=4096)


class FixedColorsSpec(StrictModel):
    bg: str
    accent: str
    light: str

    @validator("bg", "accent", "light")
    def check_hex(cls, v: str) -> str:
        if not HEX_COLOR_RE.match(v):
            raise ValueError(f"Invalid hex color: {v}")
        return v


class PhotoSpec(StrictModel):
    x: int = Field(..., ge=0)
    y: int = Field(..., ge=0)
    w: int = Field(..., ge=100)
    h: int = Field(..., ge=100)
    shape: Literal["arch", "circle", "rounded", "rect"] = "arch"
    fadeBottom: float = Field(0.45, ge=0.0, le=1.0)
    borderRadius: int = Field(40, ge=0, le=500)


class FieldSpec(StrictModel):
    key: Literal["name", "city", "title", "phone"]
    x: int = Field(..., ge=0)
    y: int = Field(..., ge=0)
    w: int = Field(..., ge=40)
    h: int = Field(..., ge=20)
    font: str
    maxSize: int = Field(..., ge=14, le=160)
    minSize: int = Field(..., ge=12, le=120)
    color: str
    align: Literal["left", "center", "right"] = "center"
    chip: Optional[str] = None
    optional: bool = False

    @validator("font")
    def check_font(cls, v: str) -> str:
        if v not in BUNDLED_FONTS:
            raise ValueError(f"Font '{v}' is not in bundled font list")
        return v

    @validator("color")
    def check_color(cls, v: str) -> str:
        if not _is_valid_color_ref(v):
            raise ValueError(f"Invalid color reference: {v}")
        return v

    @validator("chip")
    def check_chip(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and not _is_valid_color_ref(v):
            raise ValueError(f"Invalid chip color reference: {v}")
        return v

    @root_validator
    def check_sizes(cls, values: Dict) -> Dict:
        mn, mx = values.get("minSize"), values.get("maxSize")
        if mn is not None and mx is not None and mn > mx:
            raise ValueError("minSize cannot exceed maxSize")
        return values


class ServicesSpec(StrictModel):
    x: int = Field(..., ge=0)
    y: int = Field(..., ge=0)
    w: int = Field(..., ge=100)
    chipFont: str
    size: int = Field(31, ge=16, le=64)
    maxItems: int = Field(5, ge=1, le=8)

    @validator("chipFont")
    def check_font(cls, v: str) -> str:
        if v not in BUNDLED_FONTS:
            raise ValueError(f"Font '{v}' is not in bundled font list")
        return v


class QrSpec(StrictModel):
    x: int = Field(..., ge=0)
    y: int = Field(..., ge=0)
    size: int = Field(..., ge=80, le=400)
    fg: str = "bg"
    bg: str = "light"

    @validator("fg", "bg")
    def check_color(cls, v: str) -> str:
        if not _is_valid_color_ref(v):
            raise ValueError(f"Invalid QR color reference: {v}")
        return v


class FooterSpec(StrictModel):
    text: str = MANDATORY_FOOTER_TEXT
    x: int = Field(90, ge=0)
    y: int = Field(1700, ge=0)
    w: int = Field(900, ge=100)
    h: int = Field(40, ge=20)
    font: str = "NotoDevanagari-500"
    size: int = Field(22, ge=14, le=40)
    color: str = "light"
    align: Literal["left", "center", "right"] = "center"

    @validator("text")
    def check_mandatory(cls, v: str) -> str:
        if MANDATORY_FOOTER_TEXT not in v:
            raise ValueError(f"Footer must include mandatory text: {MANDATORY_FOOTER_TEXT}")
        return v

    @validator("font")
    def check_font(cls, v: str) -> str:
        if v not in BUNDLED_FONTS:
            raise ValueError(f"Font '{v}' is not in bundled font list")
        return v

    @validator("color")
    def check_color(cls, v: str) -> str:
        if not _is_valid_color_ref(v):
            raise ValueError(f"Invalid footer color reference: {v}")
        return v


class TemplateSchema(StrictModel):
    id: str = Field(..., regex=r"^[a-z0-9][a-z0-9\-]{1,63}$")
    version: int = Field(..., ge=1)
    name: str = Field(..., min_length=1, max_length=120)
    categories: List[str] = Field(..., min_items=1)
    size: SizeSpec
    colorMode: Literal["fromPhoto", "fixed"] = "fromPhoto"
    fixedColors: FixedColorsSpec
    photo: PhotoSpec
    fields: List[FieldSpec] = Field(..., min_items=1)
    services: ServicesSpec
    qr: QrSpec
    footer: FooterSpec
    defaultTitle: str = "SERVICE PARTNER"

    @root_validator
    def validate_bounds(cls, values: Dict) -> Dict:
        size = values.get("size")
        photo = values.get("photo")
        fields = values.get("fields") or []
        services = values.get("services")
        qr = values.get("qr")
        footer = values.get("footer")
        if not (size and photo and services and qr and footer):
            return values

        cw, ch = size.w, size.h

        def _check_box(label: str, x: int, y: int, w: int, h: int) -> None:
            if x < 0 or y < 0 or x + w > cw or y + h > ch:
                raise ValueError(f"{label} box ({x},{y},{w},{h}) exceeds canvas ({cw}x{ch})")

        _check_box("photo", photo.x, photo.y, photo.w, photo.h)
        for f in fields:
            _check_box(f"field:{f.key}", f.x, f.y, f.w, f.h)
        _check_box("services", services.x, services.y, services.w, 120)
        _check_box("qr", qr.x, qr.y, qr.size, qr.size)
        _check_box("footer", footer.x, footer.y, footer.w, footer.h)

        if cw == 1080 and ch == 1920:
            if photo.y < SAFE_AREA_TOP:
                raise ValueError(f"Photo y={photo.y} violates WhatsApp safe area top ({SAFE_AREA_TOP})")
            if qr.y + qr.size > SAFE_AREA_BOTTOM:
                raise ValueError(f"QR bottom exceeds WhatsApp safe area bottom ({SAFE_AREA_BOTTOM})")
            if footer.y + footer.h > SAFE_AREA_BOTTOM:
                raise ValueError(f"Footer bottom exceeds WhatsApp safe area bottom ({SAFE_AREA_BOTTOM})")

        return values


def load_template(template_dir: Path) -> TemplateSchema:
    json_path = template_dir / "template.json"
    if not json_path.exists():
        raise PosterError(ErrorCode.TEMPLATE_NOT_FOUND, f"Missing template.json in {template_dir}")
    try:
        raw = json.loads(json_path.read_text(encoding="utf-8"))
        return TemplateSchema.parse_obj(raw)
    except Exception as exc:
        raise PosterError(ErrorCode.TEMPLATE_INVALID, str(exc)) from exc
