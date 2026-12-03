"""Database tables (SQLAlchemy Core). Runs on Neon/Postgres in production and SQLite in tests/dev.

Files (templates, temporary input photos, finished posters) are kept in the `blobs` /
`template_files` tables, so the service needs no object storage and nothing on the
(ephemeral) Render disk.
"""

from __future__ import annotations

import os
from typing import Optional

import sqlalchemy as sa

metadata = sa.MetaData()

settings = sa.Table(
    "settings", metadata,
    sa.Column("key", sa.String(64), primary_key=True),
    sa.Column("value", sa.Text, nullable=False),
)

templates = sa.Table(
    "templates", metadata,
    sa.Column("id", sa.String(64), primary_key=True),
    sa.Column("name", sa.String(120), nullable=False),
    sa.Column("categories", sa.Text, nullable=False, default="[]"),   # JSON list
    sa.Column("version", sa.Integer, nullable=False, default=1),
    sa.Column("enabled", sa.Boolean, nullable=False, default=False),
    sa.Column("public", sa.Boolean, nullable=False, default=True),    # shown on the public site
    sa.Column("builtin", sa.Boolean, nullable=False, default=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
)

template_files = sa.Table(
    "template_files", metadata,
    sa.Column("template_id", sa.String(64), primary_key=True),
    sa.Column("filename", sa.String(120), primary_key=True),
    sa.Column("content_type", sa.String(60), nullable=False),
    sa.Column("data", sa.LargeBinary, nullable=False),
)

api_keys = sa.Table(
    "api_keys", metadata,
    sa.Column("id", sa.String(36), primary_key=True),
    sa.Column("name", sa.String(120), nullable=False),
    sa.Column("prefix", sa.String(16), nullable=False),               # first characters, to recognise a key
    sa.Column("key_hash", sa.String(64), nullable=False, unique=True),  # sha256 of the key; the key itself is never stored
    sa.Column("rate_per_hour", sa.Integer, nullable=False, default=60),
    sa.Column("allowed_qr_hosts", sa.Text, nullable=False, default="[]"),
    sa.Column("allowed_templates", sa.Text, nullable=True),            # JSON list, null = all enabled templates
    sa.Column("revoked", sa.Boolean, nullable=False, default=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
)

jobs = sa.Table(
    "jobs", metadata,
    sa.Column("id", sa.String(36), primary_key=True),
    sa.Column("source", sa.String(10), nullable=False),               # "public" | "key"
    sa.Column("key_id", sa.String(36), nullable=True),
    sa.Column("owner", sa.String(64), nullable=False),                # hashed client id, for rate limits
    sa.Column("template_id", sa.String(64), nullable=False),
    sa.Column("status", sa.String(12), nullable=False),               # queued | rendering | done | failed
    sa.Column("error", sa.String(40), nullable=True),
    sa.Column("payload", sa.Text, nullable=False),
    sa.Column("photo_blob", sa.String(36), nullable=True),
    sa.Column("files", sa.Text, nullable=False, default="{}"),        # JSON {kind: blob_id}
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
)
sa.Index("idx_jobs_status_created", jobs.c.status, jobs.c.created_at)
sa.Index("idx_jobs_source_created", jobs.c.source, jobs.c.created_at)

blobs = sa.Table(
    "blobs", metadata,
    sa.Column("id", sa.String(36), primary_key=True),
    sa.Column("content_type", sa.String(60), nullable=False),
    sa.Column("data", sa.LargeBinary, nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
)


def database_url(raw: Optional[str] = None) -> str:
    url = raw or os.environ.get("DATABASE_URL") or "sqlite:////tmp/kaamo_posters.db"
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg2://" + url[len("postgresql://"):]
    return url


def make_engine(raw: Optional[str] = None) -> sa.Engine:
    url = database_url(raw)
    if url.startswith("sqlite"):
        return sa.create_engine(url, connect_args={"check_same_thread": False})
    # Neon closes idle connections and scales to zero: test them before use.
    return sa.create_engine(url, pool_pre_ping=True, pool_size=3, max_overflow=2, pool_recycle=240)
