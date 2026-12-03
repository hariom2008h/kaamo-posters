"""Background worker: renders queued posters. Never logs names, cities, phones or photos."""

from __future__ import annotations

import asyncio
import io
import logging
import time
from typing import Dict, Optional

from src.compliance import check_prohibited_terms
from src.errors import ErrorCode, PosterError
from src.render.compose import RenderRequest, render_poster
from src.store import Store

logger = logging.getLogger("kaamo_posters.jobs")


def process_one_job(store: Store) -> Optional[str]:
    """Claim and render one job. The uploaded photo copy is always deleted afterwards."""
    job = store.claim_next()
    if not job:
        return None
    t0 = time.time()
    payload = job["payload"]
    try:
        photo = store.get_blob(job["photo_blob"]) if job["photo_blob"] else None
        if not photo:
            raise PosterError(ErrorCode.PHOTO_INVALID, "Photo missing.")
        fields = payload.get("fields") or {}
        check_prohibited_terms([fields.get("name"), fields.get("city"), fields.get("title"), *(fields.get("services") or [])])
        folder = store.materialize_template(job["template_id"])
        res = render_poster(RenderRequest(
            template_dir=folder, photo=photo["data"], name=fields.get("name", ""), city=fields.get("city"),
            title=fields.get("title"), services=fields.get("services") or [], qr_url=payload["qrUrl"],
            phone=fields.get("phone"), phone_consent=bool(payload.get("phoneConsent")),
            outputs=tuple(payload.get("outputs") or ["status"])))
        fmt = (payload.get("format") or "png").lower()
        files: Dict[str, str] = {}
        for kind, img in res.images.items():
            buf = io.BytesIO()
            if fmt in ("jpg", "jpeg"):
                img.convert("RGB").save(buf, format="JPEG", quality=90, optimize=True)
                ctype = "image/jpeg"
            else:
                img.convert("RGB").save(buf, format="PNG", optimize=True)
                ctype = "image/png"
            files[kind] = store.put_blob(buf.getvalue(), ctype)
        store.mark_done(job["id"], files)
        logger.info("job_done id=%s template=%s source=%s ms=%d", job["id"], job["template_id"], job["source"], int((time.time() - t0) * 1000))
    except PosterError as exc:
        store.mark_failed(job["id"], exc.code)
        logger.warning("job_failed id=%s template=%s error=%s", job["id"], job["template_id"], exc.code)
    except Exception:
        store.mark_failed(job["id"], ErrorCode.RENDER_FAILED)
        logger.exception("job_error id=%s template=%s", job["id"], job["template_id"])
    finally:
        store.delete_blob(job["photo_blob"])   # DPDP: the uploaded photo is removed as soon as the job ends
    return job["id"]


async def worker_loop(store: Store, stop: asyncio.Event, poll: float = 0.4) -> None:
    last_purge = 0.0
    while not stop.is_set():
        try:
            did = await asyncio.to_thread(process_one_job, store)
            if time.time() - last_purge > 600:
                last_purge = time.time()
                from src.config import PUBLIC_RETENTION_HOURS, POSTER_RETENTION_DAYS
                await asyncio.to_thread(store.requeue_stuck)
                n = await asyncio.to_thread(store.purge, PUBLIC_RETENTION_HOURS, POSTER_RETENTION_DAYS)
                if n:
                    logger.info("purged=%d", n)
        except Exception:
            logger.exception("worker_loop_error")
            did = None
        if not did:
            try:
                await asyncio.wait_for(stop.wait(), timeout=poll)
            except asyncio.TimeoutError:
                pass
