"""FastAPI HTTP service for kaamo-posters."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Dict, List, Literal, Optional

from fastapi import Depends, FastAPI, File, HTTPException, UploadFile
from pydantic import BaseModel, Field

from src.auth import SlidingWindowRateLimiter, require_bearer_auth
from src.config import RATE_LIMIT_MAX_PER_HOUR, TEMPLATES_DIR
from src.errors import ErrorCode, HINDI_MESSAGES, PosterError
from src.jobs import JobQueue, worker_loop
from src.storage import LocalStorageBackend, StorageBackend, SupabaseStorageBackend, validate_provider_photo_path
from src.templates.validate_assets import validate_template_bundle


class JobFields(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    city: Optional[str] = Field(default=None, max_length=120)
    title: Optional[str] = Field(default=None, max_length=80)
    services: List[str] = Field(default_factory=list, max_items=10)
    phone: Optional[str] = Field(default=None, max_length=25)


class CreateJobRequest(BaseModel):
    templateId: str = Field(..., min_length=2, max_length=64)
    providerId: str = Field(..., min_length=3, max_length=64)
    fields: JobFields
    photoPath: str = Field(..., min_length=5, max_length=256)
    qrUrl: str = Field(..., min_length=10, max_length=256)
    outputs: List[Literal["status", "square"]] = Field(default_factory=lambda: ["status"])
    format: Literal["png", "jpg"] = "png"
    phoneConsent: bool = False


def create_app(
    queue: Optional[JobQueue] = None,
    storage: Optional[StorageBackend] = None,
    rate_limiter: Optional[SlidingWindowRateLimiter] = None,
    start_worker: bool = True,
) -> FastAPI:
    app = FastAPI(title="kaamo-posters", version="1.0.0")

    job_queue = queue or JobQueue(Path(os.environ.get("POSTER_QUEUE_DB", "/tmp/kaamo_posters_jobs.db")))
    if storage is not None:
        storage_backend = storage
    elif os.environ.get("SUPABASE_URL") and os.environ.get("SUPABASE_SERVICE_ROLE_KEY"):
        storage_backend = SupabaseStorageBackend()
    else:
        storage_backend = LocalStorageBackend(Path(os.environ.get("POSTER_LOCAL_STORAGE", "/tmp/kaamo_posters_storage")))

    limiter = rate_limiter or SlidingWindowRateLimiter(max_requests=RATE_LIMIT_MAX_PER_HOUR)

    app.state.queue = job_queue
    app.state.storage = storage_backend
    app.state.limiter = limiter
    stop_event = asyncio.Event()

    @app.on_event("startup")
    async def _startup() -> None:
        if start_worker:
            app.state.worker_task = asyncio.create_task(worker_loop(job_queue, storage_backend, stop_event))

    @app.on_event("shutdown")
    async def _shutdown() -> None:
        stop_event.set()
        task = getattr(app.state, "worker_task", None)
        if task:
            await task

    @app.get("/healthz")
    def healthz() -> Dict[str, str]:
        return {"status": "ok"}

    @app.post("/v1/jobs", status_code=202, dependencies=[Depends(require_bearer_auth)])
    def create_job(req: CreateJobRequest) -> Dict[str, str]:
        # Enforce SSRF-safe photoPath ownership immediately
        try:
            validate_provider_photo_path(req.photoPath, req.providerId)
        except PosterError as exc:
            raise HTTPException(
                status_code=400,
                detail={"error": exc.code, "messageHi": exc.hindi_message},
            ) from exc

        # Enforce hourly per-provider rate limit
        limiter.check_and_record(req.providerId)

        # Verify template exists
        if not (TEMPLATES_DIR / req.templateId / "template.json").exists():
            raise HTTPException(
                status_code=404,
                detail={
                    "error": ErrorCode.TEMPLATE_NOT_FOUND,
                    "messageHi": HINDI_MESSAGES[ErrorCode.TEMPLATE_NOT_FOUND],
                },
            )

        job_id = job_queue.enqueue(
            provider_id=req.providerId,
            template_id=req.templateId,
            payload=req.dict(),
        )
        return {"jobId": job_id}

    @app.get("/v1/jobs/{job_id}", dependencies=[Depends(require_bearer_auth)])
    def get_job(job_id: str) -> Dict[str, object]:
        rec = job_queue.get(job_id)
        if not rec:
            raise HTTPException(status_code=404, detail={"error": "JOB_NOT_FOUND"})
        resp: Dict[str, object] = {"status": rec.status}
        if rec.error:
            resp["error"] = rec.error
            resp["errorMessageHi"] = HINDI_MESSAGES.get(rec.error, HINDI_MESSAGES[ErrorCode.RENDER_FAILED])
        if rec.files:
            resp["files"] = rec.files
        return resp

    @app.post("/v1/templates/validate", dependencies=[Depends(require_bearer_auth)])
    async def validate_template_upload(files: List[UploadFile] = File(...)) -> Dict[str, object]:
        bundle: Dict[str, bytes] = {}
        for uf in files:
            bundle[uf.filename or ""] = await uf.read()
        try:
            schema, sanitized = validate_template_bundle(bundle)
        except PosterError as exc:
            raise HTTPException(
                status_code=400,
                detail={"error": exc.code, "detail": exc.detail, "messageHi": exc.hindi_message},
            ) from exc
        return {
            "valid": True,
            "templateId": schema.id,
            "version": schema.version,
            "sanitizedFiles": sorted(sanitized.keys()),
        }

    return app


app = create_app(start_worker=bool(os.environ.get("POSTER_ENABLE_WORKER", "1") == "1"))
