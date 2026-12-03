"""Central configuration for kaamo-posters."""

from __future__ import annotations

import os
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
FONTS_DIR = Path(os.environ.get("POSTER_FONTS_DIR", str(ROOT_DIR / "fonts")))
TEMPLATES_DIR = Path(os.environ.get("POSTER_TEMPLATES_DIR", str(ROOT_DIR / "templates")))

# Bundled fonts only — template.json cannot reference arbitrary system/URL fonts.
BUNDLED_FONTS = {
    "NotoDevanagari-500": FONTS_DIR / "NotoSansDevanagari-Regular.ttf",
    "NotoDevanagari-700": FONTS_DIR / "NotoSansDevanagari-Bold.ttf",
    "NotoDevanagari-800": FONTS_DIR / "NotoSansDevanagari-Bold.ttf",
    "Inter-400": FONTS_DIR / "Inter-Regular.otf",
    "Inter-500": FONTS_DIR / "Inter-Medium.otf",
    "Inter-700": FONTS_DIR / "Inter-Bold.otf",
    "Inter-800": FONTS_DIR / "Inter-ExtraBold.otf",
}

MANDATORY_FOOTER_TEXT = "Kaamo सिर्फ़ एक डायरेक्टरी है।"

# WhatsApp status safe area: keep essential content between y=180 and y=1740
SAFE_AREA_TOP = 180
SAFE_AREA_BOTTOM = 1740

# Photo quality thresholds
MIN_PHOTO_SHORT_SIDE = int(os.environ.get("MIN_PHOTO_SHORT_SIDE", "600"))
BLUR_LAPLACIAN_THRESHOLD = float(os.environ.get("BLUR_LAPLACIAN_THRESHOLD", "45.0"))

# Template upload security limits
MAX_TEMPLATE_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MB
MAX_TEMPLATE_IMAGE_DIM = 4096
ALLOWED_TEMPLATE_EXTENSIONS = {".json", ".png", ".jpg", ".jpeg"}

# Rate limiting & retention
RATE_LIMIT_MAX_PER_HOUR = int(os.environ.get("RATE_LIMIT_MAX_PER_HOUR", "5"))
POSTER_RETENTION_DAYS = int(os.environ.get("POSTER_RETENTION_DAYS", "30"))

# Public (no sign-in) usage and retention
PUBLIC_RETENTION_HOURS = int(os.environ.get("PUBLIC_RETENTION_HOURS", "24"))
MAX_UPLOAD_PHOTO_BYTES = int(os.environ.get("MAX_UPLOAD_PHOTO_BYTES", str(8 * 1024 * 1024)))
PUBLIC_SITE_URL = os.environ.get("PUBLIC_SITE_URL", "https://kaamo-posters.onrender.com/")
GRIEVANCE_EMAIL = os.environ.get("GRIEVANCE_EMAIL", "")
