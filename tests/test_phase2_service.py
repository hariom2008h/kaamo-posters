"""Phase 2 tests: auth, rate limit, SSRF guard, input deletion, phone consent, prohibited terms, template upload security."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from src.auth import SlidingWindowRateLimiter
from src.config import TEMPLATES_DIR
from src.errors import ErrorCode, PosterError
from src.jobs import JobQueue, process_one_job
from src.server import create_app
from src.storage import LocalStorageBackend
from src.templates.validate_assets import validate_template_bundle

ROOT = Path(__file__).resolve().parent.parent
FIX_DIR = ROOT / "tests" / "fixtures"
SECRET = "test-super-secret-token"


class TestPhase2Service(unittest.TestCase):
    def setUp(self) -> None:
        os.environ["POSTER_API_SECRET"] = SECRET
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)
        self.queue = JobQueue(self.tmp_path / "jobs.db")
        self.storage = LocalStorageBackend(self.tmp_path / "storage")
        self.limiter = SlidingWindowRateLimiter(max_requests=5, window_seconds=3600)
        self.app = create_app(
            queue=self.queue,
            storage=self.storage,
            rate_limiter=self.limiter,
            start_worker=False,  # deterministic worker stepping
        )
        self.client = TestClient(self.app)
        self.headers = {"Authorization": f"Bearer {SECRET}"}

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _stage_input_photo(self, provider_id: str, fixture_name: str = "photo_01_light_navy.jpg") -> str:
        rel = f"provider-photos/{provider_id}.jpg"
        dest = self.storage.inputs_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(FIX_DIR / fixture_name, dest)
        return rel

    def test_healthz_and_auth_enforcement(self):
        r = self.client.get("/healthz")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"status": "ok"})

        body = {
            "templateId": "plumber-01",
            "providerId": "prov-100",
            "fields": {"name": "राजेश शर्मा", "city": "चित्तौड़गढ़"},
            "photoPath": "provider-photos/prov-100.jpg",
            "qrUrl": "https://kaamo-web.vercel.app/p/100",
        }
        # No auth header -> 401
        self.assertEqual(self.client.post("/v1/jobs", json=body).status_code, 401)
        # Wrong token -> 401
        self.assertEqual(
            self.client.post("/v1/jobs", json=body, headers={"Authorization": "Bearer wrong"}).status_code,
            401,
        )

    def test_ssrf_and_cross_provider_photo_path_rejected(self):
        bad_paths = [
            "https://evil.example.com/photo.jpg",
            "../etc/passwd.jpg",
            "provider-photos/other-provider.jpg",
        ]
        for bp in bad_paths:
            resp = self.client.post(
                "/v1/jobs",
                headers=self.headers,
                json={
                    "templateId": "plumber-01",
                    "providerId": "prov-200",
                    "fields": {"name": "राजेश शर्मा"},
                    "photoPath": bp,
                    "qrUrl": "https://kaamo-web.vercel.app/p/200",
                },
            )
            self.assertEqual(resp.status_code, 400)
            self.assertEqual(resp.json()["detail"]["error"], ErrorCode.PHOTO_PATH_FORBIDDEN)

    def test_rate_limit_refuses_6th_request_in_one_hour(self):
        for i in range(5):
            rel = self._stage_input_photo("prov-rate")
            r = self.client.post(
                "/v1/jobs",
                headers=self.headers,
                json={
                    "templateId": "plumber-01",
                    "providerId": "prov-rate",
                    "fields": {"name": "राजेश शर्मा"},
                    "photoPath": rel,
                    "qrUrl": "https://kaamo-web.vercel.app/p/rate",
                },
            )
            self.assertEqual(r.status_code, 202, f"Request {i + 1} failed: {r.text}")

        # 6th request must be refused with 429 RATE_LIMITED
        r6 = self.client.post(
            "/v1/jobs",
            headers=self.headers,
            json={
                "templateId": "plumber-01",
                "providerId": "prov-rate",
                "fields": {"name": "राजेश शर्मा"},
                "photoPath": "provider-photos/prov-rate.jpg",
                "qrUrl": "https://kaamo-web.vercel.app/p/rate",
            },
        )
        self.assertEqual(r6.status_code, 429)
        self.assertEqual(r6.json()["detail"]["error"], ErrorCode.RATE_LIMITED)

    def test_full_async_job_and_input_photo_deleted_after_finish(self):
        rel = self._stage_input_photo("prov-clean", "photo_07_jcb_yellow.jpg")
        input_file = self.storage.inputs_dir / rel
        self.assertTrue(input_file.exists())

        r = self.client.post(
            "/v1/jobs",
            headers=self.headers,
            json={
                "templateId": "jcb-01",
                "providerId": "prov-clean",
                "fields": {
                    "name": "हरिओम गुर्जर",
                    "city": "चित्तौड़गढ़",
                    "services": ["मिट्टी खुदाई", "लोडिंग कार्य"],
                    "phone": "+91 98765 43210",
                },
                "phoneConsent": True,
                "photoPath": rel,
                "qrUrl": "https://kaamo-web.vercel.app/p/jcb-clean",
                "outputs": ["status", "square"],
            },
        )
        self.assertEqual(r.status_code, 202)
        job_id = r.json()["jobId"]

        # Step worker synchronously
        processed = process_one_job(self.queue, self.storage)
        self.assertEqual(processed, job_id)

        # Input photo copy MUST be deleted immediately after job finishes
        self.assertFalse(input_file.exists(), "Input photo was not deleted after job completion!")

        status_resp = self.client.get(f"/v1/jobs/{job_id}", headers=self.headers)
        self.assertEqual(status_resp.status_code, 200)
        data = status_resp.json()
        self.assertEqual(data["status"], "done")
        self.assertIn("status", data["files"])
        self.assertIn("square", data["files"])

    def test_phone_without_consent_and_prohibited_terms_fail_cleanly(self):
        # 1. Phone without consent -> PHONE_CONSENT_REQUIRED + input deleted
        rel1 = self._stage_input_photo("prov-nophone")
        r1 = self.client.post(
            "/v1/jobs",
            headers=self.headers,
            json={
                "templateId": "plumber-01",
                "providerId": "prov-nophone",
                "fields": {"name": "राजेश शर्मा", "phone": "+91 98765 43210"},
                "phoneConsent": False,
                "photoPath": rel1,
                "qrUrl": "https://kaamo-web.vercel.app/p/nophone",
            },
        )
        jid1 = r1.json()["jobId"]
        process_one_job(self.queue, self.storage)
        j1 = self.client.get(f"/v1/jobs/{jid1}", headers=self.headers).json()
        self.assertEqual(j1["status"], "failed")
        self.assertEqual(j1["error"], ErrorCode.PHONE_CONSENT_REQUIRED)
        self.assertFalse((self.storage.inputs_dir / rel1).exists())

        # 2. Prohibited term ("Verified") -> PROHIBITED_TERMS
        rel2 = self._stage_input_photo("prov-prohib")
        r2 = self.client.post(
            "/v1/jobs",
            headers=self.headers,
            json={
                "templateId": "plumber-01",
                "providerId": "prov-prohib",
                "fields": {"name": "Verified Best Plumber"},
                "photoPath": rel2,
                "qrUrl": "https://kaamo-web.vercel.app/p/prohib",
            },
        )
        jid2 = r2.json()["jobId"]
        process_one_job(self.queue, self.storage)
        j2 = self.client.get(f"/v1/jobs/{jid2}", headers=self.headers).json()
        self.assertEqual(j2["status"], "failed")
        self.assertEqual(j2["error"], ErrorCode.PROHIBITED_TERMS)

    def test_template_upload_security_rejects_svg_script_bad_font_and_off_canvas(self):
        tpl_dir = TEMPLATES_DIR / "plumber-01"
        good_json = json.loads((tpl_dir / "template.json").read_text(encoding="utf-8"))
        good_bg = (tpl_dir / "background.png").read_bytes()

        # Valid bundle passes
        schema, sanitized = validate_template_bundle(
            {"template.json": json.dumps(good_json).encode("utf-8"), "background.png": good_bg}
        )
        self.assertEqual(schema.id, "plumber-01")
        self.assertIn("background.png", sanitized)

        # 1. SVG rejected
        with self.assertRaises(PosterError):
            validate_template_bundle(
                {
                    "template.json": json.dumps(good_json).encode("utf-8"),
                    "background.png": good_bg,
                    "overlay.svg": b"<svg xmlns='http://www.w3.org/2000/svg'></svg>",
                }
            )

        # 2. <script> inside template.json rejected
        bad_script = json.loads(json.dumps(good_json))
        bad_script["name"] = "<script>alert(1)</script>"
        with self.assertRaises(PosterError):
            validate_template_bundle(
                {"template.json": json.dumps(bad_script).encode("utf-8"), "background.png": good_bg}
            )

        # 3. Unknown font rejected
        bad_font = json.loads(json.dumps(good_json))
        bad_font["fields"][0]["font"] = "ComicSansMS-900"
        with self.assertRaises(PosterError):
            validate_template_bundle(
                {"template.json": json.dumps(bad_font).encode("utf-8"), "background.png": good_bg}
            )

        # 4. Coordinate off canvas rejected
        bad_coord = json.loads(json.dumps(good_json))
        bad_coord["photo"]["x"] = 900
        with self.assertRaises(PosterError):
            validate_template_bundle(
                {"template.json": json.dumps(bad_coord).encode("utf-8"), "background.png": good_bg}
            )

        # 5. Missing mandatory DPDP footer rejected
        bad_footer = json.loads(json.dumps(good_json))
        bad_footer["footer"]["text"] = "Best service guaranteed!"
        with self.assertRaises(PosterError):
            validate_template_bundle(
                {"template.json": json.dumps(bad_footer).encode("utf-8"), "background.png": good_bg}
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
