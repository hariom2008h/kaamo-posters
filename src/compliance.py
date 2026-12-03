"""DPDP, directory-only compliance, and prohibited-terms checks."""

from __future__ import annotations

import re
from typing import Iterable, Optional

from src.config import MANDATORY_FOOTER_TEXT
from src.errors import ErrorCode, PosterError

# Prohibited claims for directory-only intermediary model (IT Act Sec 79 + DPDP)
PROHIBITED_PATTERNS = [
    r"\bverified\b",
    r"\bcertified\b",
    r"\bguaranteed?\b",
    r"\bbest\b",
    r"\bno\.?\s*1\b",
    r"\bnumber\s*one\b",
    r"\b100%\b",
    r"\btop\s*rated\b",
    r"\b5\s*star\b",
    r"₹\s*\d+",
    r"\brs\.?\s*\d+",
    r"सत्यापित",
    r"गारंटी",
    r"सर्वश्रेष्ठ",
    r"प्रमाणित",
]

_COMPILED_PATTERNS = [re.compile(p, re.IGNORECASE) for p in PROHIBITED_PATTERNS]


def check_prohibited_terms(texts: Iterable[Optional[str]]) -> None:
    """Reject text containing prohibited claims, ratings, or price promises."""
    for raw in texts:
        if not raw:
            continue
        for pat in _COMPILED_PATTERNS:
            if pat.search(raw):
                raise PosterError(
                    ErrorCode.PROHIBITED_TERMS,
                    "Input contains a prohibited claim or price/rating promise.",
                )


def validate_phone_consent(phone: Optional[str], phone_consent: bool) -> Optional[str]:
    """Allow phone numbers only when explicit separate consent is true."""
    if not phone or not phone.strip():
        return None
    if not phone_consent:
        raise PosterError(
            ErrorCode.PHONE_CONSENT_REQUIRED,
            "Phone number provided without explicit phone_consent=True.",
        )
    cleaned = re.sub(r"[^\d+\-\s]", "", phone.strip())
    return cleaned if cleaned else None


def ensure_mandatory_footer(footer_text: str) -> None:
    if MANDATORY_FOOTER_TEXT not in (footer_text or ""):
        raise PosterError(
            ErrorCode.TEMPLATE_INVALID,
            f"Template footer must contain mandatory text: {MANDATORY_FOOTER_TEXT}",
        )
