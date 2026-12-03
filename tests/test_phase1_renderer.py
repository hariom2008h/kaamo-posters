"""Phase 1 tests: 10-photo rendering, palette contrast, Devanagari shaping, QR scanning, golden regression."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from src.config import TEMPLATES_DIR
from src.errors import ErrorCode, PosterError
from src.render.compose import RenderRequest, render_poster
from src.render.palette import contrast_ratio, extract_palette, hex_to_rgb
from src.render.photo import load_image_safe

ROOT = Path(__file__).resolve().parent.parent
FIX_DIR = ROOT / "tests" / "fixtures"
GOLD_DIR = ROOT / "tests" / "golden"


class TestPhase1Renderer(unittest.TestCase):
    def test_all_10_valid_photos_render_cleanly(self):
        photos = sorted(FIX_DIR.glob("photo_*.jpg"))
        self.assertEqual(len(photos), 10)
        for p in photos:
            res = render_poster(
                RenderRequest(
                    template_dir=TEMPLATES_DIR / "plumber-01",
                    photo=p,
                    name="राजेश कुमार शर्मा",
                    city="चित्तौड़गढ़",
                    services=["नल फिटिंग", "टंकी सफ़ाई", "मोटर रिपेयर"],
                    qr_url="https://kaamo-web.vercel.app/p/demo",
                )
            )
            img = res.images["status"]
            self.assertEqual(img.size, (1080, 1920))
            # Accent must achieve >= 3.0 contrast ratio against bg
            cr = contrast_ratio(hex_to_rgb(res.palette.accent), hex_to_rgb(res.palette.bg))
            self.assertGreaterEqual(cr, 3.0, f"Low contrast {cr:.2f} for {p.name}")

    def test_white_on_white_triggers_fixed_color_fallback(self):
        img = load_image_safe(FIX_DIR / "photo_06_white_on_white.jpg")
        fixed = {"bg": "#1B2620", "accent": "#D9A441", "light": "#F1EFEA"}
        pal = extract_palette(img, fixed_colors=fixed, color_mode="fromPhoto")
        self.assertTrue(pal.used_fallback)
        self.assertEqual(pal.bg, fixed["bg"])
        self.assertEqual(pal.accent, fixed["accent"])

    def test_invalid_photos_return_clear_error_codes(self):
        cases = [
            ("invalid_tiny.jpg", ErrorCode.PHOTO_TOO_SMALL),
            ("invalid_blurry.jpg", ErrorCode.PHOTO_BLURRY),
            ("invalid_no_face.jpg", ErrorCode.NO_FACE),
            ("invalid_corrupt.jpg", ErrorCode.PHOTO_INVALID),
        ]
        for fname, expected_code in cases:
            with self.assertRaises(PosterError) as ctx:
                render_poster(
                    RenderRequest(
                        template_dir=TEMPLATES_DIR / "plumber-01",
                        photo=FIX_DIR / fname,
                        name="राजेश शर्मा",
                        city="चित्तौड़गढ़",
                        qr_url="https://kaamo-web.vercel.app/p/demo",
                    )
                )
            self.assertEqual(ctx.exception.code, expected_code, f"Wrong error for {fname}")

    def test_qr_code_is_scannable_in_rendered_poster(self):
        url = "https://kaamo-web.vercel.app/p/plumber-laxman"
        res = render_poster(
            RenderRequest(
                template_dir=TEMPLATES_DIR / "plumber-01",
                photo=FIX_DIR / "photo_01_light_navy.jpg",
                name="श्री लक्ष्मण सिंह राठौड़",
                city="चित्तौड़गढ़",
                services=["नल फिटिंग"],
                qr_url=url,
            )
        )
        # Crop QR region (with small margin) and decode via OpenCV QRCodeDetector
        qr_crop = res.images["status"].crop((90, 1484, 282, 1676))
        bgr = cv2.cvtColor(np.array(qr_crop), cv2.COLOR_RGB2BGR)
        decoded, _, _ = cv2.QRCodeDetector().detectAndDecode(bgr)
        self.assertEqual(decoded, url)

    def test_golden_images_match_visual_regression(self):
        cases = [
            (
                "golden_plumber_hindi_conjuncts.png",
                RenderRequest(
                    template_dir=TEMPLATES_DIR / "plumber-01",
                    photo=FIX_DIR / "photo_01_light_navy.jpg",
                    name="श्री लक्ष्मण सिंह राठौड़",
                    city="चित्तौड़गढ़, राजस्थान",
                    title="HOME REPAIR EXPERT",
                    services=["नल व पाइप फिटिंग", "पानी की टंकी सफ़ाई", "मोटर रिपेयर", "बाथरूम फिटिंग", "लीकेज मरम्मत"],
                    qr_url="https://kaamo-web.vercel.app/p/plumber-laxman",
                ),
            ),
            (
                "golden_long_name_empty_city.png",
                RenderRequest(
                    template_dir=TEMPLATES_DIR / "plumber-01",
                    photo=FIX_DIR / "photo_03_warm_terracotta.jpg",
                    name="श्री क्षेत्रपाल त्रिवेदी श्रवण कुमार शर्मा चित्तौड़गढ़",
                    city="",
                    title="HOME REPAIR EXPERT",
                    services=["पाइपलाइन फिटिंग", "गीज़र इंस्टॉलेशन", "टंकी कनेक्शन"],
                    qr_url="https://kaamo-web.vercel.app/p/plumber-long",
                ),
            ),
            (
                "golden_jcb_with_phone_consent.png",
                RenderRequest(
                    template_dir=TEMPLATES_DIR / "jcb-01",
                    photo=FIX_DIR / "photo_07_jcb_yellow.jpg",
                    name="हरिओम गुर्जर (JCB)",
                    city="भदेसर, चित्तौड़गढ़",
                    title="JCB & EXCAVATOR SERVICE",
                    services=["मिट्टी खुदाई", "नींव व प्लॉट समतलीकरण", "तालाब व सड़क कार्य", "लोडिंग कार्य"],
                    qr_url="https://kaamo-web.vercel.app/p/jcb-hariom",
                    phone="+91 98765 43210",
                    phone_consent=True,
                ),
            ),
            (
                "golden_borewell_white_fallback.png",
                RenderRequest(
                    template_dir=TEMPLATES_DIR / "borewell-tractor-01",
                    photo=FIX_DIR / "photo_06_white_on_white.jpg",
                    name="रमेश चंद्र धाकड़",
                    city="निम्बाहेड़ा, राजस्थान",
                    title="BOREWELL & TRACTOR SERVICE",
                    services=["बोरवेल ड्रिलिंग", "ट्रैक्टर ट्रॉली", "खेती जुताई", "पानी टैंकर"],
                    qr_url="https://kaamo-web.vercel.app/p/borewell-ramesh",
                ),
            ),
        ]
        for fname, req in cases:
            expected = np.array(Image.open(GOLD_DIR / fname).convert("RGB"), dtype=np.int16)
            actual = np.array(render_poster(req).images["status"].convert("RGB"), dtype=np.int16)
            mean_diff = float(np.abs(expected - actual).mean())
            self.assertLessEqual(mean_diff, 0.5, f"Golden drift for {fname}: mean_diff={mean_diff:.3f}")

    def test_square_output_and_cli(self):
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td)
            proc = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "src.cli",
                    "--template",
                    "plumber-01",
                    "--photo",
                    str(FIX_DIR / "photo_01_light_navy.jpg"),
                    "--name",
                    "श्री लक्ष्मण सिंह राठौड़",
                    "--city",
                    "चित्तौड़गढ़",
                    "--services",
                    "नल फिटिंग,टंकी सफ़ाई",
                    "--outputs",
                    "status,square",
                    "--format",
                    "jpg",
                    "--out",
                    str(out_dir),
                ],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertTrue((out_dir / "plumber-01_status.jpg").exists())
            self.assertTrue((out_dir / "plumber-01_square.jpg").exists())
            sq = Image.open(out_dir / "plumber-01_square.jpg")
            self.assertEqual(sq.size, (1080, 1080))


if __name__ == "__main__":
    unittest.main(verbosity=2)
