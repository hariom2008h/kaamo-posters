"""Upload security validator for template bundles (no SVG/HTML/scripts, metadata stripping)."""

from __future__ import annotations

import io
import json
import re
from pathlib import Path
from typing import Dict, Tuple

from PIL import Image

from src.config import ALLOWED_TEMPLATE_EXTENSIONS, MAX_TEMPLATE_IMAGE_BYTES, MAX_TEMPLATE_IMAGE_DIM
from src.errors import ErrorCode, PosterError
from src.templates.schema import TemplateSchema

DANGEROUS_TEXT_RE = re.compile(rb"<\s*(script|svg|html|iframe|object|embed)\b", re.IGNORECASE)


def sanitize_image_bytes(filename: str, raw: bytes) -> Tuple[bytes, str]:
    """Validate size/dimensions and re-encode image to strip metadata & hidden payloads."""
    if len(raw) > MAX_TEMPLATE_IMAGE_BYTES:
        raise PosterError(
            ErrorCode.TEMPLATE_INVALID,
            f"Asset '{filename}' exceeds {MAX_TEMPLATE_IMAGE_BYTES // (1024 * 1024)} MB limit.",
        )

    # Guard against disguised SVG/HTML payloads
    head = raw[:4096]
    if DANGEROUS_TEXT_RE.search(head):
        raise PosterError(
            ErrorCode.TEMPLATE_INVALID,
            f"Asset '{filename}' contains forbidden markup/script content.",
        )

    ext = Path(filename).suffix.lower()
    if ext not in (".png", ".jpg", ".jpeg"):
        raise PosterError(ErrorCode.TEMPLATE_INVALID, f"Unsupported image extension: {ext}")

    try:
        with Image.open(io.BytesIO(raw)) as img:
            img.verify()
        with Image.open(io.BytesIO(raw)) as img:
            w, h = img.size
            if w > MAX_TEMPLATE_IMAGE_DIM or h > MAX_TEMPLATE_IMAGE_DIM:
                raise PosterError(
                    ErrorCode.TEMPLATE_INVALID,
                    f"Asset '{filename}' dimensions ({w}x{h}) exceed {MAX_TEMPLATE_IMAGE_DIM}px.",
                )
            out = io.BytesIO()
            if ext == ".png":
                mode = "RGBA" if "A" in img.getbands() else "RGB"
                img.convert(mode).save(out, format="PNG", optimize=True)
                return out.getvalue(), "image/png"
            else:
                img.convert("RGB").save(out, format="JPEG", quality=90, optimize=True)
                return out.getvalue(), "image/jpeg"
    except PosterError:
        raise
    except Exception as exc:
        raise PosterError(ErrorCode.TEMPLATE_INVALID, f"Invalid image '{filename}': {exc}") from exc


def validate_template_bundle(files: Dict[str, bytes]) -> Tuple[TemplateSchema, Dict[str, bytes]]:
    """Validate an uploaded template folder dict {filename: bytes} and return sanitized files."""
    if not files:
        raise PosterError(ErrorCode.TEMPLATE_INVALID, "Template bundle is empty.")

    sanitized: Dict[str, bytes] = {}
    template_json_raw: bytes | None = None

    for raw_name, content in files.items():
        # Prevent path traversal
        name = Path(raw_name).name
        if name != raw_name or ".." in raw_name or "/" in raw_name or "\\" in raw_name:
            raise PosterError(ErrorCode.TEMPLATE_INVALID, f"Invalid asset filename: {raw_name}")

        ext = Path(name).suffix.lower()
        if ext not in ALLOWED_TEMPLATE_EXTENSIONS:
            raise PosterError(
                ErrorCode.TEMPLATE_INVALID,
                f"Forbidden file type '{name}'. Allowed: .json, .png, .jpg only (no SVG/HTML).",
            )

        if ext == ".json":
            if name != "template.json":
                raise PosterError(ErrorCode.TEMPLATE_INVALID, f"Unexpected JSON file: {name}")
            if DANGEROUS_TEXT_RE.search(content):
                raise PosterError(ErrorCode.TEMPLATE_INVALID, "template.json contains forbidden script/HTML markup.")
            template_json_raw = content
        else:
            clean_bytes, _ = sanitize_image_bytes(name, content)
            sanitized[name] = clean_bytes

    if template_json_raw is None:
        raise PosterError(ErrorCode.TEMPLATE_INVALID, "Missing required template.json.")
    if "background.png" not in sanitized:
        raise PosterError(ErrorCode.TEMPLATE_INVALID, "Missing required background.png.")

    try:
        parsed = json.loads(template_json_raw.decode("utf-8"))
        schema = TemplateSchema.parse_obj(parsed)
    except Exception as exc:
        raise PosterError(ErrorCode.TEMPLATE_INVALID, f"Schema validation failed: {exc}") from exc

    sanitized["template.json"] = json.dumps(schema.dict(), ensure_ascii=False, indent=2).encode("utf-8")
    return schema, sanitized
