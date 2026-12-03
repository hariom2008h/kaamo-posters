"""Photo quality validation, face-centered cropping, shape masking, and bottom fade."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Tuple, Union

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageOps

from src.config import BLUR_LAPLACIAN_THRESHOLD, MIN_PHOTO_SHORT_SIDE
from src.errors import ErrorCode, PosterError
from src.render.palette import hex_to_rgb

_FRONTAL_CASCADE = cv2.CascadeClassifier(
    str(Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml")
)
_FRONTAL_ALT_CASCADE = cv2.CascadeClassifier(
    str(Path(cv2.data.haarcascades) / "haarcascade_frontalface_alt2.xml")
)
_PROFILE_CASCADE = cv2.CascadeClassifier(
    str(Path(cv2.data.haarcascades) / "haarcascade_profileface.xml")
)


@dataclass
class PhotoCheckResult:
    width: int
    height: int
    blur_score: float
    face_box: Tuple[int, int, int, int]  # (x, y, w, h) in original image coords


def load_image_safe(source: Union[Path, bytes, Image.Image]) -> Image.Image:
    try:
        if isinstance(source, Image.Image):
            img = source.copy()
        elif isinstance(source, (bytes, bytearray)):
            import io

            img = Image.open(io.BytesIO(source))
        else:
            img = Image.open(source)
        img = ImageOps.exif_transpose(img)
        return img.convert("RGB")
    except Exception as exc:
        raise PosterError(ErrorCode.PHOTO_INVALID, str(exc)) from exc


def compute_blur_score(img: Image.Image) -> float:
    """Compute Laplacian variance on a normalized grayscale image."""
    gray = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2GRAY)
    h, w = gray.shape[:2]
    scale = min(1.0, 800.0 / max(h, w))
    if scale < 1.0:
        gray = cv2.resize(gray, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def detect_face(img: Image.Image) -> Tuple[int, int, int, int]:
    """Detect the primary frontal face; raise SIDE_FACE or NO_FACE if absent."""
    gray = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2GRAY)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gray)
    gray_eq = cv2.equalizeHist(gray)
    h, w = gray.shape[:2]
    min_dim = max(48, int(min(h, w) * 0.12))

    faces = ()
    for cand in (clahe, gray, gray_eq):
        for cascade in (_FRONTAL_CASCADE, _FRONTAL_ALT_CASCADE):
            faces = cascade.detectMultiScale(
                cand, scaleFactor=1.08, minNeighbors=4, minSize=(min_dim, min_dim)
            )
            if len(faces) > 0:
                break
        if len(faces) > 0:
            break
    if len(faces) > 0:
        # Largest frontal face
        x, y, fw, fh = max(faces, key=lambda b: int(b[2]) * int(b[3]))
        return (int(x), int(y), int(fw), int(fh))

    # Check if a side/profile face exists (normal or flipped)
    profiles = _PROFILE_CASCADE.detectMultiScale(
        gray_eq, scaleFactor=1.08, minNeighbors=3, minSize=(min_dim, min_dim)
    )
    if len(profiles) == 0:
        flipped = cv2.flip(gray_eq, 1)
        profiles = _PROFILE_CASCADE.detectMultiScale(
            flipped, scaleFactor=1.08, minNeighbors=3, minSize=(min_dim, min_dim)
        )
    if len(profiles) > 0:
        raise PosterError(ErrorCode.SIDE_FACE, "Only a side-profile face was detected.")

    raise PosterError(ErrorCode.NO_FACE, "No frontal face detected in photo.")


def validate_photo(img: Image.Image, require_face: bool = True) -> PhotoCheckResult:
    w, h = img.size
    if min(w, h) < MIN_PHOTO_SHORT_SIDE:
        raise PosterError(
            ErrorCode.PHOTO_TOO_SMALL,
            f"Shorter side {min(w, h)}px is below minimum {MIN_PHOTO_SHORT_SIDE}px.",
        )

    blur_score = compute_blur_score(img)
    if blur_score < BLUR_LAPLACIAN_THRESHOLD:
        raise PosterError(
            ErrorCode.PHOTO_BLURRY,
            f"Blur score {blur_score:.1f} is below threshold {BLUR_LAPLACIAN_THRESHOLD:.1f}.",
        )

    if require_face:
        face_box = detect_face(img)
    else:
        face_box = (w // 4, h // 6, w // 2, h // 3)

    return PhotoCheckResult(width=w, height=h, blur_score=blur_score, face_box=face_box)


def face_centered_crop(
    img: Image.Image,
    face_box: Tuple[int, int, int, int],
    target_w: int,
    target_h: int,
) -> Image.Image:
    """Crop photo to target aspect ratio centered on face with portrait headroom."""
    iw, ih = img.size
    fx, fy, fw, fh = face_box
    face_cx = fx + fw / 2.0
    face_cy = fy + fh * 0.42  # Place eyes/face slightly above vertical center (natural headroom)

    target_ratio = target_w / target_h
    img_ratio = iw / ih

    if img_ratio > target_ratio:
        crop_h = ih
        crop_w = int(round(ih * target_ratio))
    else:
        crop_w = iw
        crop_h = int(round(iw / target_ratio))

    # Position crop window around face center (face positioned at ~36% from top)
    left = int(round(face_cx - crop_w / 2.0))
    top = int(round(face_cy - crop_h * 0.36))

    left = max(0, min(iw - crop_w, left))
    top = max(0, min(ih - crop_h, top))

    cropped = img.crop((left, top, left + crop_w, top + crop_h))
    return cropped.resize((target_w, target_h), Image.Resampling.LANCZOS)


def build_shape_mask(w: int, h: int, shape: str, border_radius: int = 40) -> Image.Image:
    """Create a smooth anti-aliased alpha mask (2x supersampled)."""
    sw, sh = w * 2, h * 2
    mask = Image.new("L", (sw, sh), 0)
    draw = ImageDraw.Draw(mask)

    if shape == "arch":
        # Semi-circle top + straight sides down to bottom
        r = sw // 2
        draw.pieslice([0, 0, sw, sw], start=180, end=360, fill=255)
        draw.rectangle([0, r, sw, sh], fill=255)
    elif shape == "circle":
        d = min(sw, sh)
        ox = (sw - d) // 2
        oy = (sh - d) // 2
        draw.ellipse([ox, oy, ox + d, oy + d], fill=255)
    elif shape == "rounded":
        draw.rounded_rectangle([0, 0, sw, sh], radius=border_radius * 2, fill=255)
    else:
        draw.rectangle([0, 0, sw, sh], fill=255)

    return mask.resize((w, h), Image.Resampling.LANCZOS)


def apply_bottom_fade(photo_rgba: Image.Image, bg_hex: str, fade_bottom: float) -> Image.Image:
    """Blend the bottom portion of the portrait smoothly into the poster bg color."""
    if fade_bottom <= 0.0:
        return photo_rgba

    w, h = photo_rgba.size
    arr = np.array(photo_rgba, dtype=np.float32)
    bg_rgb = np.array(hex_to_rgb(bg_hex), dtype=np.float32)

    fade_start = int(h * (1.0 - min(1.0, fade_bottom)))
    fade_len = max(1, h - fade_start)
    y_idx = np.arange(fade_start, h, dtype=np.float32)
    t = (y_idx - fade_start) / fade_len
    # Smoothstep curve for natural editorial fade
    alpha = (t * t * (3.0 - 2.0 * t))[:, None, None]

    arr[fade_start:h, :, :3] = arr[fade_start:h, :, :3] * (1.0 - alpha) + bg_rgb * alpha
    # Also gently feather the very bottom alpha edge so it sits seamlessly on bg
    arr[fade_start:h, :, 3:4] = arr[fade_start:h, :, 3:4] * (1.0 - alpha * 0.85)
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), mode="RGBA")


def prepare_photo(
    source: Union[Path, bytes, Image.Image],
    target_w: int,
    target_h: int,
    shape: str,
    fade_bottom: float,
    bg_hex: str,
    border_radius: int = 40,
    face_box: Optional[Tuple[int, int, int, int]] = None,
) -> Image.Image:
    img = load_image_safe(source)
    if face_box is None:
        check = validate_photo(img, require_face=True)
        face_box = check.face_box
    cropped = face_centered_crop(img, face_box, target_w, target_h).convert("RGBA")
    faded = apply_bottom_fade(cropped, bg_hex, fade_bottom)
    mask = build_shape_mask(target_w, target_h, shape, border_radius)
    # Combine existing alpha with shape mask
    existing_alpha = faded.getchannel("A")
    combined_alpha = Image.fromarray(
        ((np.array(existing_alpha, dtype=np.uint16) * np.array(mask, dtype=np.uint16)) // 255).astype(np.uint8),
        mode="L",
    )
    faded.putalpha(combined_alpha)
    return faded
