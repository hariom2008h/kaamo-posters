"""Service tests on a SQLite Store: public flow, admin, API keys, abuse controls, template upload safety, deletion."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

os.environ["POSTER_NO_AUTOAPP"] = "1"
os.environ["ADMIN_CODE"] = "test-admin-code-123"
os.environ.pop("TURNSTILE_SECRET", None)

import sqlalchemy as sa
from fastapi.testclient import TestClient

from src.config import TEMPLATES_DIR
from src.jobs import process_one_job
from src.server import create_app
from src.store import Store

ROOT = Path(__file__).resolve().parent.parent
PHOTO = (ROOT / "tests" / "fixtures" / "photo_01_light_navy.jpg").read_bytes()
ADMIN = {"X-Admin-Request": "1"}


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        p = Path(self.tmp.name)
        self.store = Store(sa.create_engine(f"sqlite:///{p/'t.db'}"), p / "cache")
        self.app = create_app(store=self.store, start_worker=False)
        self.c = TestClient(self.app)

    def tearDown(self):
        self.tmp.cleanup()

    # helpers
    def public_post(self, **over):
        data = {"template_id": "plumber-01", "name": "रमेश कुमार", "city": "जयपुर", "title": "PLUMBER",
                "services": "नल, पाइप", "owner_confirm": "true"}
        data.update(over)
        return self.c.post("/api/public/posters", data=data, files={"photo": ("p.jpg", PHOTO, "image/jpeg")})

    def login(self):
        r = self.c.post("/admin/api/login", json={"code": "test-admin-code-123"}, headers=ADMIN)
        self.assertEqual(r.status_code, 200)

    def photo_blobs(self):
        with self.store.engine.connect() as c:
            return [r.photo_blob for r in c.execute(sa.text("select photo_blob from jobs")) if r.photo_blob]

    # public
    def test_public_flow_and_input_deleted(self):
        self.assertTrue(self.c.get("/api/public/templates").json())
        r = self.public_post()
        self.assertEqual(r.status_code, 202, r.text)
        jid = r.json()["jobId"]
        self.assertEqual(self.c.get(f"/api/public/posters/{jid}").json()["status"], "queued")
        process_one_job(self.store)
        j = self.c.get(f"/api/public/posters/{jid}").json()
        self.assertEqual(j["status"], "done", j)
        f = self.c.get(j["files"]["status"])
        self.assertEqual(f.status_code, 200)
        self.assertTrue(f.content.startswith(b"\x89PNG"))
        self.assertEqual(self.photo_blobs(), [])

    def test_ownership_required(self):
        r = self.public_post(owner_confirm="false")
        self.assertEqual(r.status_code, 400)

    def test_prohibited_term(self):
        self.assertEqual(self.public_post(title="BEST VERIFIED").status_code, 400)

    def test_phone_needs_consent(self):
        self.assertEqual(self.public_post(phone="9876543210", phone_consent="false").status_code, 400)

    def test_burst_limit(self):
        codes = [self.public_post().status_code for _ in range(5)]
        self.assertIn(429, codes)

    # admin
    def test_admin_requires_login_and_code(self):
        self.assertEqual(self.c.get("/admin/api/templates").status_code, 401)
        r = self.c.post("/admin/api/login", json={"code": "wrong"}, headers=ADMIN)
        self.assertEqual(r.status_code, 401)
        self.login()
        self.assertEqual(self.c.get("/admin/api/templates").status_code, 200)

    def test_admin_mutation_needs_header(self):
        self.login()
        r = self.c.put("/admin/api/settings", json={"public_enabled": False})
        self.assertEqual(r.status_code, 403)
        r = self.c.put("/admin/api/settings", json={"public_enabled": False}, headers=ADMIN)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.public_post().status_code, 503)

    # keys
    def make_key(self, **over):
        self.login()
        body = {"name": "Kaamo", "allowed_qr_hosts": ["kaamo.example.com"], "rate_per_hour": 60}
        body.update(over)
        r = self.c.post("/admin/api/keys", json=body, headers=ADMIN)
        self.assertEqual(r.status_code, 200, r.text)
        self.c.cookies.clear()
        return r.json()["key"]

    def key_post(self, key, qr="https://kaamo.example.com/p/1"):
        return self.c.post("/v1/posters", headers={"Authorization": f"Bearer {key}"},
                           data={"template_id": "plumber-01", "name": "रमेश", "qr_url": qr},
                           files={"photo": ("p.jpg", PHOTO, "image/jpeg")})

    def test_key_flow(self):
        key = self.make_key()
        self.assertEqual(self.c.get("/v1/templates").status_code, 401)
        r = self.key_post(key)
        self.assertEqual(r.status_code, 202, r.text)
        process_one_job(self.store)
        j = self.c.get(f"/v1/posters/{r.json()['jobId']}", headers={"Authorization": f"Bearer {key}"}).json()
        self.assertEqual(j["status"], "done", j)
        self.assertTrue(j["files"]["status"].startswith("http"))

    def test_key_qr_host_forbidden(self):
        key = self.make_key()
        self.assertEqual(self.key_post(key, "https://evil.example.org/x").status_code, 400)
        self.assertEqual(self.key_post(key, "http://kaamo.example.com/x").status_code, 400)

    def test_key_revoke(self):
        key = self.make_key()
        self.login()
        kid = self.c.get("/admin/api/keys").json()[0]["id"]
        self.c.delete(f"/admin/api/keys/{kid}", headers=ADMIN)
        self.assertEqual(self.key_post(key).status_code, 401)

    def test_key_rate_limit(self):
        key = self.make_key(rate_per_hour=2)
        codes = [self.key_post(key).status_code for _ in range(3)]
        self.assertEqual(codes, [202, 202, 429])

    # template upload safety
    def bundle(self, tid="my-tpl"):
        d = TEMPLATES_DIR / "plumber-01"
        spec = json.loads((d / "template.json").read_text(encoding="utf-8"))
        spec["id"] = tid
        files = [("files", ("template.json", json.dumps(spec).encode(), "application/json"))]
        for n in ("background.png", "overlay.png", "preview.jpg"):
            files.append(("files", (n, (d / n).read_bytes(), "image/png")))
        return files

    def test_template_upload_ok_then_disabled(self):
        self.login()
        r = self.c.post("/admin/api/templates", files=self.bundle(), headers=ADMIN)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(r.json()["enabled"])

    def test_template_upload_rejects_svg_and_script(self):
        self.login()
        files = self.bundle() + [("files", ("x.svg", b"<svg><script>alert(1)</script></svg>", "image/svg+xml"))]
        self.assertEqual(self.c.post("/admin/api/templates", files=files, headers=ADMIN).status_code, 400)
        files = self.bundle() + [("files", ("a.html", b"<script>1</script>", "text/html"))]
        self.assertEqual(self.c.post("/admin/api/templates", files=files, headers=ADMIN).status_code, 400)

    def test_purge_removes_old_outputs(self):
        self.public_post()
        process_one_job(self.store)
        with self.store.engine.begin() as c:
            c.execute(sa.text("update jobs set created_at='2000-01-01 00:00:00'"))
        self.store.purge(24, 30)
        with self.store.engine.connect() as c:
            self.assertEqual(c.execute(sa.text("select count(*) from jobs")).scalar(), 0)
            self.assertEqual(c.execute(sa.text("select count(*) from blobs")).scalar(), 0)

    def test_pages_and_healthz(self):
        self.assertEqual(self.c.get("/healthz").status_code, 200)
        for p in ("/", "/admin", "/privacy", "/static/app.js"):
            self.assertEqual(self.c.get(p).status_code, 200, p)


if __name__ == "__main__":
    unittest.main()
