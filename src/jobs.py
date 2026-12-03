"""DB-backed async job queue (PostgreSQL FOR UPDATE SKIP LOCKED / SQLite local) and worker."""

from __future__ import annotations

import asyncio
import io
import json
import logging
import sqlite3
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.config import TEMPLATES_DIR
from src.errors import ErrorCode, HINDI_MESSAGES, PosterError
from src.render.compose import RenderRequest, render_poster
from src.storage import StorageBackend, validate_provider_photo_path

# Privacy rule (Section 6.7): Never log names, cities, phones, or photo URLs.
logger = logging.getLogger("kaamo_posters.jobs")


@dataclass
class JobRecord:
    id: str
    provider_id: str
    template_id: str
    status: str  # queued | rendering | done | failed
    error: Optional[str]
    files: Dict[str, str]
    payload: Dict[str, Any]


class JobQueue:
    """SQLite-backed queue for local dev/tests; includes Postgres FOR UPDATE SKIP LOCKED SQL."""

    POSTGRES_CLAIM_SQL = """
        UPDATE poster_service_jobs
        SET status = 'rendering', updated_at = NOW()
        WHERE id = (
            SELECT id FROM poster_service_jobs
            WHERE status = 'queued'
            ORDER BY created_at ASC
            FOR UPDATE SKIP LOCKED
            LIMIT 1
        )
        RETURNING id, provider_id, template_id, payload_json;
    """

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS poster_service_jobs (
                    id TEXT PRIMARY KEY,
                    provider_id TEXT NOT NULL,
                    template_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    error TEXT,
                    files_json TEXT NOT NULL DEFAULT '{}',
                    payload_json TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            conn.commit()

    def enqueue(self, provider_id: str, template_id: str, payload: Dict[str, Any]) -> str:
        job_id = str(uuid.uuid4())
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO poster_service_jobs
                (id, provider_id, template_id, status, error, files_json, payload_json, created_at, updated_at)
                VALUES (?, ?, ?, 'queued', NULL, '{}', ?, ?, ?)
                """,
                (job_id, provider_id, template_id, json.dumps(payload, ensure_ascii=False), now, now),
            )
            conn.commit()
        logger.info("job_enqueued job_id=%s template_id=%s", job_id, template_id)
        return job_id

    def get(self, job_id: str) -> Optional[JobRecord]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM poster_service_jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            return None
        return JobRecord(
            id=row["id"],
            provider_id=row["provider_id"],
            template_id=row["template_id"],
            status=row["status"],
            error=row["error"],
            files=json.loads(row["files_json"]),
            payload=json.loads(row["payload_json"]),
        )

    def claim_next(self) -> Optional[JobRecord]:
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM poster_service_jobs WHERE status = 'queued' ORDER BY created_at ASC LIMIT 1"
            ).fetchone()
            if not row:
                conn.rollback()
                return None
            conn.execute(
                "UPDATE poster_service_jobs SET status = 'rendering', updated_at = ? WHERE id = ?",
                (time.time(), row["id"]),
            )
            conn.commit()
        return JobRecord(
            id=row["id"],
            provider_id=row["provider_id"],
            template_id=row["template_id"],
            status="rendering",
            error=None,
            files={},
            payload=json.loads(row["payload_json"]),
        )

    def mark_done(self, job_id: str, files: Dict[str, str]) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE poster_service_jobs SET status = 'done', error = NULL, files_json = ?, updated_at = ? WHERE id = ?",
                (json.dumps(files), time.time(), job_id),
            )
            conn.commit()

    def mark_failed(self, job_id: str, error_code: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE poster_service_jobs SET status = 'failed', error = ?, updated_at = ? WHERE id = ?",
                (error_code, time.time(), job_id),
            )
            conn.commit()


def process_one_job(
    queue: JobQueue,
    storage: StorageBackend,
    templates_dir: Path = TEMPLATES_DIR,
) -> Optional[str]:
    """Claim and execute a single queued job; always deletes input photo copy afterwards."""
    job = queue.claim_next()
    if not job:
        return None

    t0 = time.time()
    payload = job.payload
    photo_path: Optional[str] = payload.get("photoPath")
    validated_path: Optional[str] = None

    try:
        validated_path = validate_provider_photo_path(photo_path or "", job.provider_id)
        photo_bytes = storage.fetch_input_photo(validated_path)

        fields = payload.get("fields") or {}
        outputs = tuple(payload.get("outputs") or ["status"])
        img_format = (payload.get("format") or "png").lower()
        req = RenderRequest(
            template_dir=templates_dir / job.template_id,
            photo=photo_bytes,
            name=fields.get("name", ""),
            city=fields.get("city"),
            title=fields.get("title"),
            services=fields.get("services") or [],
            qr_url=payload.get("qrUrl", "https://kaamo-web.vercel.app/"),
            phone=fields.get("phone"),
            phone_consent=bool(payload.get("phoneConsent", False)),
            outputs=outputs,
        )
        res = render_poster(req)

        uploaded: Dict[str, str] = {}
        for kind, img in res.images.items():
            buf = io.BytesIO()
            if img_format in ("jpg", "jpeg"):
                img.convert("RGB").save(buf, format="JPEG", quality=90, optimize=True)
                ext, ctype = "jpg", "image/jpeg"
            else:
                img.convert("RGB").save(buf, format="PNG", optimize=True)
                ext, ctype = "png", "image/png"
            out_key = f"{job.provider_id}/{job.id}_{kind}.{ext}"
            uploaded[kind] = storage.upload_poster(out_key, buf.getvalue(), content_type=ctype)

        queue.mark_done(job.id, uploaded)
        logger.info("job_done job_id=%s template_id=%s ms=%d", job.id, job.template_id, int((time.time() - t0) * 1000))
    except PosterError as exc:
        queue.mark_failed(job.id, exc.code)
        logger.warning("job_failed job_id=%s template_id=%s error=%s", job.id, job.template_id, exc.code)
    except Exception:
        queue.mark_failed(job.id, ErrorCode.RENDER_FAILED)
        logger.exception("job_unexpected_error job_id=%s template_id=%s", job.id, job.template_id)
    finally:
        # DPDP requirement (Section 7): delete input photo copy right after job finishes
        if validated_path:
            try:
                storage.delete_input_photo(validated_path)
            except Exception:
                logger.warning("input_cleanup_failed job_id=%s", job.id)

    return job.id


async def worker_loop(
    queue: JobQueue,
    storage: StorageBackend,
    stop_event: asyncio.Event,
    poll_interval: float = 0.25,
) -> None:
    while not stop_event.is_set():
        processed = await asyncio.to_thread(process_one_job, queue, storage)
        if not processed:
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=poll_interval)
            except asyncio.TimeoutError:
                pass
