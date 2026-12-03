"""All database operations: settings, templates, API keys, jobs and temporary files."""

from __future__ import annotations

import hashlib
import json
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import sqlalchemy as sa

from src import db
from src.db import api_keys, blobs, jobs, settings, template_files, templates


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


DEFAULT_SETTINGS = {
    "public_enabled": "1",
    "public_rate_per_hour": "5",
    "public_rate_per_day": "15",
    "public_daily_cap": "500",          # all public posters per day, a safety stop against cost spikes
}


class Store:
    def __init__(self, engine: Optional[sa.Engine] = None, cache_dir: Optional[Path] = None) -> None:
        self.engine = engine or db.make_engine()
        self.cache_dir = Path(cache_dir or "/tmp/kaamo_posters_templates")
        self.is_pg = self.engine.dialect.name == "postgresql"

    # ---- setup ------------------------------------------------------------
    def init(self) -> None:
        db.metadata.create_all(self.engine)
        with self.engine.begin() as c:
            for k, v in DEFAULT_SETTINGS.items():
                if not c.execute(sa.select(settings.c.key).where(settings.c.key == k)).first():
                    c.execute(settings.insert().values(key=k, value=v))

    def get_setting(self, key: str) -> str:
        with self.engine.connect() as c:
            row = c.execute(sa.select(settings.c.value).where(settings.c.key == key)).first()
        return row[0] if row else DEFAULT_SETTINGS.get(key, "")

    def all_settings(self) -> Dict[str, str]:
        with self.engine.connect() as c:
            rows = c.execute(sa.select(settings.c.key, settings.c.value)).all()
        out = dict(DEFAULT_SETTINGS)
        out.update({k: v for k, v in rows})
        return out

    def set_setting(self, key: str, value: str) -> None:
        if key not in DEFAULT_SETTINGS:
            raise KeyError(key)
        with self.engine.begin() as c:
            if c.execute(sa.select(settings.c.key).where(settings.c.key == key)).first():
                c.execute(settings.update().where(settings.c.key == key).values(value=value))
            else:
                c.execute(settings.insert().values(key=key, value=value))

    # ---- blobs ------------------------------------------------------------
    def put_blob(self, data: bytes, content_type: str) -> str:
        bid = str(uuid.uuid4())
        with self.engine.begin() as c:
            c.execute(blobs.insert().values(id=bid, content_type=content_type, data=data, created_at=_now()))
        return bid

    def get_blob(self, blob_id: str) -> Optional[Dict[str, Any]]:
        with self.engine.connect() as c:
            row = c.execute(sa.select(blobs.c.data, blobs.c.content_type).where(blobs.c.id == blob_id)).first()
        return {"data": bytes(row[0]), "content_type": row[1]} if row else None

    def delete_blob(self, blob_id: Optional[str]) -> None:
        if blob_id:
            with self.engine.begin() as c:
                c.execute(blobs.delete().where(blobs.c.id == blob_id))

    # ---- templates --------------------------------------------------------
    def sync_builtin_templates(self, templates_dir: Path) -> None:
        """Make the templates shipped in the repo available. An admin's enable/disable choice is kept."""
        for tdir in sorted(Path(templates_dir).glob("*/template.json")):
            folder = tdir.parent
            meta = json.loads(tdir.read_text(encoding="utf-8"))
            tid = meta["id"]
            files = {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()}
            exists = self.get_template(tid)
            if exists and exists["version"] >= int(meta.get("version", 1)) and exists["builtin"]:
                continue
            self.save_template(
                tid, meta.get("name", tid), meta.get("categories", []), int(meta.get("version", 1)), files,
                builtin=True, enabled=True if not exists else exists["enabled"],
                public=True if not exists else exists["public"],
            )

    def save_template(self, tid: str, name: str, categories: List[str], version: int, files: Dict[str, bytes],
                      builtin: bool = False, enabled: bool = False, public: bool = True) -> None:
        ctypes = {".json": "application/json", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}
        with self.engine.begin() as c:
            c.execute(template_files.delete().where(template_files.c.template_id == tid))
            for fn, data in files.items():
                c.execute(template_files.insert().values(
                    template_id=tid, filename=fn, data=data,
                    content_type=ctypes.get(Path(fn).suffix.lower(), "application/octet-stream")))
            vals = dict(name=name, categories=json.dumps(categories, ensure_ascii=False), version=version,
                        enabled=enabled, public=public, builtin=builtin)
            if c.execute(sa.select(templates.c.id).where(templates.c.id == tid)).first():
                c.execute(templates.update().where(templates.c.id == tid).values(**vals))
            else:
                c.execute(templates.insert().values(id=tid, created_at=_now(), **vals))
        # drop the cached copy so the new files are used
        import shutil
        shutil.rmtree(self.cache_dir / tid, ignore_errors=True)

    @staticmethod
    def _template_row(r: Any) -> Dict[str, Any]:
        return {"id": r.id, "name": r.name, "categories": json.loads(r.categories or "[]"), "version": r.version,
                "enabled": bool(r.enabled), "public": bool(r.public), "builtin": bool(r.builtin)}

    def list_templates(self, enabled_only: bool = False, public_only: bool = False) -> List[Dict[str, Any]]:
        q = sa.select(templates).order_by(templates.c.created_at, templates.c.id)
        if enabled_only:
            q = q.where(templates.c.enabled.is_(True))
        if public_only:
            q = q.where(templates.c.public.is_(True))
        with self.engine.connect() as c:
            return [self._template_row(r) for r in c.execute(q)]

    def get_template(self, tid: str) -> Optional[Dict[str, Any]]:
        with self.engine.connect() as c:
            r = c.execute(sa.select(templates).where(templates.c.id == tid)).first()
        return self._template_row(r) if r else None

    def update_template(self, tid: str, **changes: Any) -> bool:
        allowed = {k: v for k, v in changes.items() if k in ("enabled", "public") and v is not None}
        if not allowed:
            return False
        with self.engine.begin() as c:
            res = c.execute(templates.update().where(templates.c.id == tid).values(**allowed))
        return res.rowcount > 0

    def delete_template(self, tid: str) -> bool:
        t = self.get_template(tid)
        if not t or t["builtin"]:
            return False
        with self.engine.begin() as c:
            c.execute(template_files.delete().where(template_files.c.template_id == tid))
            c.execute(templates.delete().where(templates.c.id == tid))
        return True

    def template_file(self, tid: str, filename: str) -> Optional[Dict[str, Any]]:
        with self.engine.connect() as c:
            r = c.execute(sa.select(template_files.c.data, template_files.c.content_type).where(
                template_files.c.template_id == tid, template_files.c.filename == filename)).first()
        return {"data": bytes(r[0]), "content_type": r[1]} if r else None

    def materialize_template(self, tid: str) -> Path:
        """Write the template's files to the local cache (the renderer reads a folder) and return it."""
        t = self.get_template(tid)
        if not t:
            raise FileNotFoundError(tid)
        folder = self.cache_dir / tid
        marker = folder / ".version"
        if marker.exists() and marker.read_text() == str(t["version"]):
            return folder
        folder.mkdir(parents=True, exist_ok=True)
        with self.engine.connect() as c:
            rows = c.execute(sa.select(template_files.c.filename, template_files.c.data).where(
                template_files.c.template_id == tid)).all()
        for fn, data in rows:
            (folder / Path(fn).name).write_bytes(bytes(data))
        marker.write_text(str(t["version"]))
        return folder

    # ---- API keys ---------------------------------------------------------
    @staticmethod
    def hash_key(raw: str) -> str:
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def create_key(self, name: str, rate_per_hour: int, allowed_qr_hosts: List[str],
                   allowed_templates: Optional[List[str]] = None) -> Dict[str, Any]:
        raw = "kp_" + secrets.token_urlsafe(32)
        kid = str(uuid.uuid4())
        with self.engine.begin() as c:
            c.execute(api_keys.insert().values(
                id=kid, name=name, prefix=raw[:9], key_hash=self.hash_key(raw), rate_per_hour=rate_per_hour,
                allowed_qr_hosts=json.dumps(allowed_qr_hosts),
                allowed_templates=json.dumps(allowed_templates) if allowed_templates else None,
                revoked=False, created_at=_now()))
        return {"id": kid, "key": raw}   # the raw key is shown once and never stored

    @staticmethod
    def _key_row(r: Any) -> Dict[str, Any]:
        return {"id": r.id, "name": r.name, "prefix": r.prefix, "rate_per_hour": r.rate_per_hour,
                "allowed_qr_hosts": json.loads(r.allowed_qr_hosts or "[]"),
                "allowed_templates": json.loads(r.allowed_templates) if r.allowed_templates else None,
                "revoked": bool(r.revoked), "created_at": _aware(r.created_at).isoformat() if r.created_at else None,
                "last_used_at": _aware(r.last_used_at).isoformat() if r.last_used_at else None}

    def verify_key(self, raw: str) -> Optional[Dict[str, Any]]:
        if not raw or len(raw) > 128:
            return None
        with self.engine.begin() as c:
            r = c.execute(sa.select(api_keys).where(api_keys.c.key_hash == self.hash_key(raw))).first()
            if not r or r.revoked:
                return None
            c.execute(api_keys.update().where(api_keys.c.id == r.id).values(last_used_at=_now()))
        return self._key_row(r)

    def list_keys(self) -> List[Dict[str, Any]]:
        with self.engine.connect() as c:
            rows = c.execute(sa.select(api_keys).order_by(api_keys.c.created_at.desc())).all()
        out = []
        for r in rows:
            d = self._key_row(r)
            d["jobs_24h"] = self.count_jobs(key_id=r.id, since_seconds=86400)
            out.append(d)
        return out

    def revoke_key(self, key_id: str) -> bool:
        with self.engine.begin() as c:
            res = c.execute(api_keys.update().where(api_keys.c.id == key_id).values(revoked=True))
        return res.rowcount > 0

    # ---- jobs -------------------------------------------------------------
    def enqueue(self, source: str, owner: str, template_id: str, payload: Dict[str, Any],
                photo_blob: str, key_id: Optional[str] = None) -> str:
        jid = str(uuid.uuid4())
        with self.engine.begin() as c:
            c.execute(jobs.insert().values(
                id=jid, source=source, key_id=key_id, owner=owner, template_id=template_id, status="queued",
                payload=json.dumps(payload, ensure_ascii=False), photo_blob=photo_blob, files="{}",
                created_at=_now(), updated_at=_now()))
        return jid

    @staticmethod
    def _job_row(r: Any) -> Dict[str, Any]:
        return {"id": r.id, "source": r.source, "key_id": r.key_id, "owner": r.owner, "template_id": r.template_id,
                "status": r.status, "error": r.error, "payload": json.loads(r.payload), "photo_blob": r.photo_blob,
                "files": json.loads(r.files or "{}")}

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self.engine.connect() as c:
            r = c.execute(sa.select(jobs).where(jobs.c.id == job_id)).first()
        return self._job_row(r) if r else None

    def claim_next(self) -> Optional[Dict[str, Any]]:
        with self.engine.begin() as c:
            q = sa.select(jobs).where(jobs.c.status == "queued").order_by(jobs.c.created_at).limit(1)
            if self.is_pg:
                q = q.with_for_update(skip_locked=True)
            r = c.execute(q).first()
            if not r:
                return None
            c.execute(jobs.update().where(jobs.c.id == r.id).values(status="rendering", updated_at=_now()))
        return self._job_row(r)

    def mark_done(self, job_id: str, files: Dict[str, str]) -> None:
        with self.engine.begin() as c:
            c.execute(jobs.update().where(jobs.c.id == job_id).values(
                status="done", files=json.dumps(files), photo_blob=None, updated_at=_now()))

    def mark_failed(self, job_id: str, error: str) -> None:
        with self.engine.begin() as c:
            c.execute(jobs.update().where(jobs.c.id == job_id).values(
                status="failed", error=error, photo_blob=None, updated_at=_now()))

    def requeue_stuck(self, older_than_seconds: int = 300) -> int:
        """Jobs left 'rendering' by a restart are failed so users are not left waiting forever."""
        cutoff = _now() - timedelta(seconds=older_than_seconds)
        with self.engine.begin() as c:
            rows = c.execute(sa.select(jobs.c.id, jobs.c.photo_blob).where(
                jobs.c.status == "rendering", jobs.c.updated_at < cutoff)).all()
            for jid, pb in rows:
                c.execute(jobs.update().where(jobs.c.id == jid).values(status="failed", error="RENDER_FAILED", photo_blob=None))
                if pb:
                    c.execute(blobs.delete().where(blobs.c.id == pb))
        return len(rows)

    def count_jobs(self, source: Optional[str] = None, key_id: Optional[str] = None,
                   owner: Optional[str] = None, since_seconds: int = 3600) -> int:
        q = sa.select(sa.func.count()).select_from(jobs).where(jobs.c.created_at >= _now() - timedelta(seconds=since_seconds))
        if source:
            q = q.where(jobs.c.source == source)
        if key_id:
            q = q.where(jobs.c.key_id == key_id)
        if owner:
            q = q.where(jobs.c.owner == owner)
        with self.engine.connect() as c:
            return int(c.execute(q).scalar() or 0)

    def count_queued(self) -> int:
        with self.engine.connect() as c:
            return int(c.execute(sa.select(sa.func.count()).select_from(jobs).where(jobs.c.status == "queued")).scalar() or 0)

    def stats(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        for label, secs in (("24h", 86400), ("7d", 7 * 86400)):
            since = _now() - timedelta(seconds=secs)
            with self.engine.connect() as c:
                rows = c.execute(sa.select(jobs.c.source, jobs.c.status, sa.func.count()).where(
                    jobs.c.created_at >= since).group_by(jobs.c.source, jobs.c.status)).all()
                errs = c.execute(sa.select(jobs.c.error, sa.func.count()).where(
                    jobs.c.created_at >= since, jobs.c.status == "failed").group_by(jobs.c.error)).all()
            out[label] = {"by_source_status": [{"source": s, "status": st, "count": n} for s, st, n in rows],
                          "errors": {e or "?": n for e, n in errs}}
        return out

    def purge(self, public_hours: int, keyed_days: int) -> int:
        """Delete finished posters (and their job rows) after the retention period."""
        now = _now()
        removed = 0
        for source, delta in (("public", timedelta(hours=public_hours)), ("key", timedelta(days=keyed_days))):
            with self.engine.begin() as c:
                rows = c.execute(sa.select(jobs.c.id, jobs.c.files, jobs.c.photo_blob).where(
                    jobs.c.source == source, jobs.c.created_at < now - delta)).all()
                for jid, files, pb in rows:
                    for bid in json.loads(files or "{}").values():
                        c.execute(blobs.delete().where(blobs.c.id == bid))
                    if pb:
                        c.execute(blobs.delete().where(blobs.c.id == pb))
                    c.execute(jobs.delete().where(jobs.c.id == jid))
                removed += len(rows)
        return removed
