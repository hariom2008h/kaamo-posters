"""Stable error codes and user-facing Hindi messages for kaamo-posters."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict


class ErrorCode:
    PHOTO_TOO_SMALL = "PHOTO_TOO_SMALL"
    PHOTO_BLURRY = "PHOTO_BLURRY"
    NO_FACE = "NO_FACE"
    SIDE_FACE = "SIDE_FACE"
    PHOTO_INVALID = "PHOTO_INVALID"
    PHOTO_PATH_FORBIDDEN = "PHOTO_PATH_FORBIDDEN"
    PROHIBITED_TERMS = "PROHIBITED_TERMS"
    PHONE_CONSENT_REQUIRED = "PHONE_CONSENT_REQUIRED"
    TEMPLATE_NOT_FOUND = "TEMPLATE_NOT_FOUND"
    TEMPLATE_INVALID = "TEMPLATE_INVALID"
    RATE_LIMITED = "RATE_LIMITED"
    UNAUTHORIZED = "UNAUTHORIZED"
    RENDER_FAILED = "RENDER_FAILED"


HINDI_MESSAGES: Dict[str, str] = {
    ErrorCode.PHOTO_TOO_SMALL: "फ़ोटो बहुत छोटी है। कृपया साफ़ और बड़ी फ़ोटो (कम से कम 600px) अपलोड करें।",
    ErrorCode.PHOTO_BLURRY: "फ़ोटो धुंधली है। कृपया अच्छी रोशनी में साफ़ फ़ोटो लें।",
    ErrorCode.NO_FACE: "फ़ोटो में चेहरा साफ़ नहीं दिख रहा। कृपया सामने से ली गई फ़ोटो अपलोड करें।",
    ErrorCode.SIDE_FACE: "कृपया साइड की बजाय सीधे कैमरे की ओर देखते हुए फ़ोटो अपलोड करें।",
    ErrorCode.PHOTO_INVALID: "फ़ोटो पढ़ी नहीं जा सकी। कृपया दूसरी JPG या PNG फ़ोटो चुनें।",
    ErrorCode.PHOTO_PATH_FORBIDDEN: "अमान्य फ़ोटो पाथ।",
    ErrorCode.PROHIBITED_TERMS: "नाम या शहर में प्रतिबंधित शब्द हैं (जैसे verified, guaranteed, best)। कृपया सुधारें।",
    ErrorCode.PHONE_CONSENT_REQUIRED: "पोस्टर पर फ़ोन नंबर दिखाने के लिए अलग सहमति आवश्यक है।",
    ErrorCode.TEMPLATE_NOT_FOUND: "चुना गया पोस्टर टेम्पलेट उपलब्ध नहीं है।",
    ErrorCode.TEMPLATE_INVALID: "पोस्टर टेम्पलेट मान्य नहीं है।",
    ErrorCode.RATE_LIMITED: "आप एक घंटे में अधिकतम 5 पोस्टर बना सकते हैं। कृपया थोड़ी देर बाद प्रयास करें।",
    ErrorCode.UNAUTHORIZED: "अनधिकृत अनुरोध।",
    ErrorCode.RENDER_FAILED: "पोस्टर तैयार करने में समस्या आई। कृपया पुनः प्रयास करें।",
}


@dataclass
class PosterError(Exception):
    code: str
    detail: str = ""

    @property
    def hindi_message(self) -> str:
        return HINDI_MESSAGES.get(self.code, HINDI_MESSAGES[ErrorCode.RENDER_FAILED])

    def __str__(self) -> str:
        return f"{self.code}: {self.detail}" if self.detail else self.code
