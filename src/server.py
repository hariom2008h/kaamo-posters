"""kaamo-posters HTTP service: public poster page, API for apps (API keys), and admin panel."""

from __future__ import annotations

import asyncio
import io
import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

import httpx
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps

from src import auth
from src.auth import ADMIN_COOKIE, SlidingWindowLimiter, http_error
from src.compliance import check_prohibited_terms, validate_phone_consent
from src.config import (GRIEVANCE_EMAIL, MAX_UPLOAD_PHOTO_BYTES, PUBLIC_SITE_URL, TEMPLATES_DIR)
from src.errors import ErrorCode, HINDI_MESSAGES, PosterError
from src.jobs import worker_loop
from src.store import Store
from src.templates.validate_assets import validate_template_bundle

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
_TEMPLATE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9\-]{1,62}$")
MAX_QUEUE = 60


def _err(exc: PosterError, status: int = 400) -> HTTPException:
    return http_error(status, exc.code, exc.hindi_message)


def base_url(request: Request) -> str:
    env = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")
    if env:
        return env
    proto = request.headers.get("x-forwarded-proto", request.url.scheme)
    host = request.headers.get("x-forwarded-host", request.headers.get("host", request.url.netloc))
    return f"{proto}://{host}"


def normalize_photo(raw: bytes) -> bytes:
    """Re-encode the upload (fixes phone rotation, drops metadata, limits size)."""
    if len(raw) > MAX_UPLOAD_PHOTO_BYTES:
        raise PosterError(ErrorCode.PHOTO_INVALID, "Photo too large.")
    try:
        with Image.open(io.BytesIO(raw)) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
            im.thumbnail((2000, 2000))
            out = io.BytesIO()
            im.save(out, format="JPEG", quality=92)
            return out.getvalue()
    except Exception as exc:
        raise PosterError(ErrorCode.PHOTO_INVALID, "Unreadable image.") from exc


def clean_fields(name: str, city: str, title: str, services: str, phone: str, phone_consent: bool) -> Dict[str, Any]:
    name, city, title = name.strip(), city.strip(), title.strip()
    items = [s.strip() for s in re.split(r"[,\n،]", services or "") if s.strip()]
    if not name or len(name) > 60 or len(city) > 60 or len(title) > 40 or len(items) > 8 or any(len(i) > 40 for i in items):
        raise PosterError(ErrorCode.INVALID_INPUT, "Field length.")
    check_prohibited_terms([name, city, title, *items])
    ph = validate_phone_consent(phone, phone_consent)
    return {"name": name, "city": city, "title": title or None, "services": items, "phone": ph}


def wa_link(phone: str) -> str:
    digits = re.sub(r"\D", "", phone)
    if len(digits) == 10:
        digits = "91" + digits
    return f"https://wa.me/{digits}"


def create_app(store: Optional[Store] = None, start_worker: bool = True) -> FastAPI:
    app = FastAPI(title="kaamo-posters", version="2.0.0", docs_url=None, redoc_url=None, openapi_url=None)
    st = store or Store(cache_dir=Path(os.environ.get("POSTER_TEMPLATE_CACHE", "/tmp/kaamo_posters_templates")))
    st.init()
    st.sync_builtin_templates(TEMPLATES_DIR)
    app.state.store = st
    app.state.limiter = SlidingWindowLimiter()
    limiter: SlidingWindowLimiter = app.state.limiter
    stop = asyncio.Event()

    @app.on_event("startup")
    async def _start() -> None:
        if start_worker:
            app.state.worker = asyncio.create_task(worker_loop(st, stop))

    @app.on_event("shutdown")
    async def _stop() -> None:
        stop.set()
        t = getattr(app.state, "worker", None)
        if t:
            await t

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        if not request.url.path.startswith(("/files/", "/v1/", "/api/", "/admin/api/")):
            resp.headers.setdefault(
                "Content-Security-Policy",
                "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
                "script-src 'self' https://challenges.cloudflare.com; frame-src https://challenges.cloudflare.com; "
                "connect-src 'self'; frame-ancestors 'none'")
        return resp

    @app.exception_handler(HTTPException)
    async def _http_exc(request: Request, exc: HTTPException):
        detail = exc.detail if isinstance(exc.detail, dict) else {"error": "ERROR", "messageHi": str(exc.detail)}
        return JSONResponse(status_code=exc.status_code, content={"detail": detail})

    # ---------------- shared -----------------
    def enqueue_poster(source: str, owner: str, template_id: str, fields: Dict[str, Any], photo_raw: bytes, qr_url: str,
                       outputs: List[str], fmt: str, phone_consent: bool, key_id: Optional[str] = None) -> str:
        if st.count_queued() >= MAX_QUEUE:
            raise http_error(503, ErrorCode.PUBLIC_DISABLED)
        try:
            photo = normalize_photo(photo_raw)
        except PosterError as exc:
            raise _err(exc)
        blob = st.put_blob(photo, "image/jpeg")
        payload = {"fields": fields, "qrUrl": qr_url, "outputs": outputs, "format": fmt, "phoneConsent": phone_consent}
        return st.enqueue(source, owner, template_id, payload, blob, key_id=key_id)

    def job_response(job: Dict[str, Any], prefix: str) -> Dict[str, Any]:
        out: Dict[str, Any] = {"status": job["status"]}
        if job["error"]:
            out["error"] = job["error"]
            out["errorMessageHi"] = HINDI_MESSAGES.get(job["error"], HINDI_MESSAGES[ErrorCode.RENDER_FAILED])
        if job["files"]:
            ext = "jpg" if (job["payload"].get("format") or "png") in ("jpg", "jpeg") else "png"
            out["files"] = {k: f"{prefix}/files/{v}.{ext}" for k, v in job["files"].items()}
        return out

    @app.get("/healthz")
    def healthz() -> Dict[str, str]:
        return {"status": "ok"}

    @app.get("/files/{name}")
    def get_file(name: str, download: int = 0):
        blob = st.get_blob(name.rsplit(".", 1)[0])
        if not blob:
            raise http_error(404, "NOT_FOUND", "फ़ाइल नहीं मिली या समय सीमा समाप्त हो चुकी है।")
        headers = {"Cache-Control": "private, max-age=3600"}
        if download:
            headers["Content-Disposition"] = f'attachment; filename="poster.{name.rsplit(".", 1)[-1]}"'
        return Response(content=blob["data"], media_type=blob["content_type"], headers=headers)

    # ---------------- public (no sign-in) -----------------
    @app.get("/api/public/config")
    def public_config() -> Dict[str, Any]:
        return {"enabled": st.get_setting("public_enabled") == "1",
                "turnstileSiteKey": os.environ.get("TURNSTILE_SITE_KEY", ""),
                "grievanceEmail": GRIEVANCE_EMAIL}

    @app.get("/api/public/templates")
    def public_templates() -> List[Dict[str, Any]]:
        return [{"id": t["id"], "name": t["name"], "categories": t["categories"],
                 "previewUrl": f"/api/templates/{t['id']}/preview.jpg"}
                for t in st.list_templates(enabled_only=True, public_only=True)]

    @app.get("/api/templates/{tid}/preview.jpg")
    def template_preview(tid: str):
        t = st.get_template(tid)
        if not t or not t["enabled"] or not t["public"]:
            raise http_error(404, ErrorCode.TEMPLATE_NOT_FOUND)
        f = st.template_file(tid, "preview.jpg")
        if not f:
            raise http_error(404, ErrorCode.TEMPLATE_NOT_FOUND)
        return Response(content=f["data"], media_type="image/jpeg", headers={"Cache-Control": "public, max-age=300"})

    @app.post("/api/public/posters", status_code=202)
    async def public_create(
        request: Request,
        template_id: str = Form(...), name: str = Form(...), city: str = Form(""), title: str = Form(""),
        services: str = Form(""), phone: str = Form(""), phone_consent: bool = Form(False),
        owner_confirm: bool = Form(False), turnstile_token: str = Form(""), photo: UploadFile = File(...),
    ) -> Dict[str, str]:
        if st.get_setting("public_enabled") != "1":
            raise http_error(503, ErrorCode.PUBLIC_DISABLED)
        ip = auth.client_ip(request)
        owner = auth.owner_id(ip)
        if not limiter.allow(f"burst:{owner}", 3, 60):
            raise http_error(429, ErrorCode.RATE_LIMITED)
        secret = os.environ.get("TURNSTILE_SECRET", "")
        if secret:
            try:
                async with httpx.AsyncClient(timeout=8) as hc:
                    r = await hc.post("https://challenges.cloudflare.com/turnstile/v0/siteverify",
                                      data={"secret": secret, "response": turnstile_token, "remoteip": ip})
                ok = bool(r.json().get("success"))
            except Exception:
                ok = False
            if not ok:
                raise http_error(400, ErrorCode.CAPTCHA_FAILED)
        if not owner_confirm:
            raise http_error(400, ErrorCode.OWNERSHIP_REQUIRED)
        hourly = int(st.get_setting("public_rate_per_hour") or 5)
        daily = int(st.get_setting("public_rate_per_day") or 15)
        cap = int(st.get_setting("public_daily_cap") or 500)
        if (st.count_jobs("public", owner=owner, since_seconds=3600) >= hourly
                or st.count_jobs("public", owner=owner, since_seconds=86400) >= daily
                or st.count_jobs("public", since_seconds=86400) >= cap):
            raise http_error(429, ErrorCode.RATE_LIMITED)
        t = st.get_template(template_id)
        if not t or not t["enabled"] or not t["public"]:
            raise http_error(404, ErrorCode.TEMPLATE_NOT_FOUND)
        try:
            fields = clean_fields(name, city, title, services, phone, phone_consent)
        except PosterError as exc:
            raise _err(exc)
        raw = await photo.read(MAX_UPLOAD_PHOTO_BYTES + 1)
        qr = wa_link(fields["phone"]) if fields["phone"] else PUBLIC_SITE_URL
        jid = enqueue_poster("public", owner, template_id, fields, raw, qr, ["status"], "png", bool(phone_consent))
        return {"jobId": jid}

    @app.get("/api/public/posters/{job_id}")
    def public_status(job_id: str) -> Dict[str, Any]:
        job = st.get_job(job_id)
        if not job or job["source"] != "public":
            raise http_error(404, "NOT_FOUND", "यह पोस्टर नहीं मिला।")
        return job_response(job, "")

    # ---------------- API for apps (API key) -----------------
    def require_key(request: Request) -> Dict[str, Any]:
        key = st.verify_key(auth.extract_api_key(request))
        if not key:
            raise http_error(401, ErrorCode.UNAUTHORIZED)
        return key

    @app.get("/v1/templates")
    def v1_templates(key: Dict[str, Any] = Depends(require_key)) -> List[Dict[str, Any]]:
        allowed = key["allowed_templates"]
        return [{"id": t["id"], "name": t["name"], "categories": t["categories"]}
                for t in st.list_templates(enabled_only=True) if not allowed or t["id"] in allowed]

    @app.post("/v1/posters", status_code=202)
    async def v1_create(
        request: Request, key: Dict[str, Any] = Depends(require_key),
        template_id: str = Form(...), name: str = Form(...), city: str = Form(""), title: str = Form(""),
        services: str = Form(""), phone: str = Form(""), phone_consent: bool = Form(False),
        qr_url: str = Form(...), outputs: str = Form("status"), format: str = Form("png"),
        end_user_id: str = Form(""), photo: UploadFile = File(...),
    ) -> Dict[str, str]:
        if not limiter.allow(f"key:{key['id']}", key["rate_per_hour"], 3600):
            raise http_error(429, ErrorCode.RATE_LIMITED)
        if end_user_id and not limiter.allow(f"keyuser:{key['id']}:{end_user_id}", 5, 3600):
            raise http_error(429, ErrorCode.RATE_LIMITED)    # the caller's own user is limited too
        t = st.get_template(template_id)
        if not t or not t["enabled"]:
            raise http_error(404, ErrorCode.TEMPLATE_NOT_FOUND)
        if key["allowed_templates"] and template_id not in key["allowed_templates"]:
            raise http_error(403, ErrorCode.TEMPLATE_FORBIDDEN)
        parsed = urlparse(qr_url)
        host = (parsed.hostname or "").lower()
        if parsed.scheme != "https" or not host or host not in [h.lower() for h in key["allowed_qr_hosts"]]:
            raise http_error(400, ErrorCode.QR_HOST_FORBIDDEN)
        outs = [o for o in re.split(r"[,\s]+", outputs) if o in ("status", "square")] or ["status"]
        fmt = "jpg" if format.lower() in ("jpg", "jpeg") else "png"
        try:
            fields = clean_fields(name, city, title, services, phone, phone_consent)
        except PosterError as exc:
            raise _err(exc)
        raw = await photo.read(MAX_UPLOAD_PHOTO_BYTES + 1)
        owner = auth.owner_id("key:" + key["id"] + ":" + end_user_id)
        jid = enqueue_poster("key", owner, template_id, fields, raw, qr_url, outs, fmt, bool(phone_consent), key_id=key["id"])
        return {"jobId": jid}

    @app.get("/v1/posters/{job_id}")
    def v1_status(job_id: str, request: Request, key: Dict[str, Any] = Depends(require_key)) -> Dict[str, Any]:
        job = st.get_job(job_id)
        if not job or job["key_id"] != key["id"]:
            raise http_error(404, "NOT_FOUND", "यह पोस्टर नहीं मिला।")
        return job_response(job, base_url(request))

    # ---------------- admin -----------------
    @app.post("/admin/api/login")
    async def admin_login(request: Request, response: Response) -> Dict[str, bool]:
        ip = auth.client_ip(request)
        if not auth._admin_code():
            raise http_error(503, "ADMIN_DISABLED", "एडमिन अभी चालू नहीं है (ADMIN_CODE सेट नहीं है)।")
        if not limiter.allow(f"login:{ip}", 5, 900, record=False) or not limiter.allow("login:all", 30, 3600, record=False):
            raise http_error(429, ErrorCode.RATE_LIMITED, "बहुत बार गलत कोड डाला गया। 15 मिनट बाद कोशिश करें।")
        body = await request.json()
        if not auth.admin_code_ok(str(body.get("code", ""))):
            limiter.allow(f"login:{ip}", 5, 900)      # count only failures
            limiter.allow("login:all", 30, 3600)
            raise http_error(401, ErrorCode.UNAUTHORIZED, "कोड सही नहीं है।")
        secure = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
        response.set_cookie(ADMIN_COOKIE, auth.make_admin_token(), max_age=auth.ADMIN_SESSION_SECONDS,
                            httponly=True, samesite="strict", secure=secure, path="/")
        return {"ok": True}

    @app.post("/admin/api/logout")
    def admin_logout(response: Response) -> Dict[str, bool]:
        response.delete_cookie(ADMIN_COOKIE, path="/")
        return {"ok": True}

    adm = [Depends(auth.require_admin)]

    @app.get("/admin/api/me", dependencies=adm)
    def admin_me() -> Dict[str, bool]:
        return {"ok": True}

    @app.get("/admin/api/templates", dependencies=adm)
    def admin_templates() -> List[Dict[str, Any]]:
        return st.list_templates()

    @app.get("/admin/api/templates/{tid}/preview.jpg", dependencies=adm)
    def admin_preview(tid: str):
        f = st.template_file(tid, "preview.jpg")
        if not f:
            raise http_error(404, ErrorCode.TEMPLATE_NOT_FOUND)
        return Response(content=f["data"], media_type="image/jpeg")

    @app.post("/admin/api/templates", dependencies=adm)
    async def admin_upload_template(files: List[UploadFile] = File(...)) -> Dict[str, Any]:
        bundle: Dict[str, bytes] = {}
        for uf in files[:12]:
            bundle[Path(uf.filename or "").name] = await uf.read(6 * 1024 * 1024)
        try:
            schema, sanitized = validate_template_bundle(bundle)
        except PosterError as exc:
            raise http_error(400, exc.code, exc.hindi_message, detail=exc.detail)
        if not _TEMPLATE_ID_RE.match(schema.id):
            raise http_error(400, ErrorCode.TEMPLATE_INVALID, "टेम्पलेट id में सिर्फ़ छोटे अंग्रेज़ी अक्षर, अंक और - हो सकते हैं।")
        existing = st.get_template(schema.id)
        if existing and existing["builtin"]:
            raise http_error(409, ErrorCode.TEMPLATE_INVALID, "यह id पहले से बने टेम्पलेट की है। नई id रखें।")
        st.save_template(schema.id, schema.name, list(schema.categories), int(schema.version), sanitized,
                         builtin=False, enabled=False if not existing else existing["enabled"],
                         public=True if not existing else existing["public"])
        return {"id": schema.id, "version": schema.version, "enabled": bool(existing and existing["enabled"])}

    @app.patch("/admin/api/templates/{tid}", dependencies=adm)
    async def admin_patch_template(tid: str, request: Request) -> Dict[str, bool]:
        body = await request.json()
        if not st.update_template(tid, enabled=body.get("enabled"), public=body.get("public")):
            raise http_error(404, ErrorCode.TEMPLATE_NOT_FOUND)
        return {"ok": True}

    @app.delete("/admin/api/templates/{tid}", dependencies=adm)
    def admin_delete_template(tid: str) -> Dict[str, bool]:
        if not st.delete_template(tid):
            raise http_error(400, ErrorCode.TEMPLATE_INVALID, "यह टेम्पलेट हटाया नहीं जा सकता (बिल्ट-इन या मौजूद नहीं)। इसे बंद कर दें।")
        return {"ok": True}

    @app.get("/admin/api/keys", dependencies=adm)
    def admin_keys() -> List[Dict[str, Any]]:
        return st.list_keys()

    @app.post("/admin/api/keys", dependencies=adm)
    async def admin_create_key(request: Request) -> Dict[str, Any]:
        b = await request.json()
        name = str(b.get("name", "")).strip()[:120]
        hosts = [str(h).strip().lower() for h in (b.get("allowed_qr_hosts") or []) if str(h).strip()]
        if not name or not hosts or any("/" in h or ":" in h or " " in h for h in hosts):
            raise http_error(400, ErrorCode.INVALID_INPUT, "नाम और कम से कम एक QR डोमेन (जैसे kaamo-web.vercel.app) ज़रूरी है।")
        rate = max(1, min(int(b.get("rate_per_hour") or 60), 10000))
        tpls = [str(t) for t in (b.get("allowed_templates") or [])] or None
        return st.create_key(name, rate, hosts, tpls)

    @app.delete("/admin/api/keys/{kid}", dependencies=adm)
    def admin_revoke_key(kid: str) -> Dict[str, bool]:
        if not st.revoke_key(kid):
            raise http_error(404, "NOT_FOUND", "कुंजी नहीं मिली।")
        return {"ok": True}

    @app.get("/admin/api/settings", dependencies=adm)
    def admin_get_settings() -> Dict[str, str]:
        return st.all_settings()

    @app.put("/admin/api/settings", dependencies=adm)
    async def admin_put_settings(request: Request) -> Dict[str, str]:
        b = await request.json()
        for k, v in b.items():
            try:
                if k == "public_enabled":
                    v = "1" if v in (True, "1", 1) else "0"
                else:
                    v = str(max(0, min(int(v), 1000000)))
                st.set_setting(k, v)
            except (KeyError, ValueError):
                raise http_error(400, ErrorCode.INVALID_INPUT)
        return st.all_settings()

    @app.get("/admin/api/stats", dependencies=adm)
    def admin_stats() -> Dict[str, Any]:
        return {**st.stats(), "queued": st.count_queued(), "public_24h": st.count_jobs("public", since_seconds=86400)}

    # ---------------- pages -----------------
    @app.get("/")
    def home():
        return FileResponse(WEB_DIR / "index.html")

    @app.get("/admin")
    def admin_page():
        return FileResponse(WEB_DIR / "admin.html")

    @app.get("/privacy")
    def privacy_page():
        return FileResponse(WEB_DIR / "privacy.html")

    if WEB_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")
    return app


app = create_app(start_worker=os.environ.get("POSTER_ENABLE_WORKER", "1") == "1") if os.environ.get("POSTER_NO_AUTOAPP") != "1" else None  # type: ignore
