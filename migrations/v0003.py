"""Add per-account encrypted model credentials (append-only v3)."""

from sqlalchemy import BigInteger, Column, ForeignKey, MetaData, String, Table

from migrations.v0001 import users

metadata = MetaData()
account_credentials = Table(
    "account_credentials",
    metadata,
    Column("owner_id", ForeignKey(users.c.id, ondelete="CASCADE"), primary_key=True),
    Column("provider_id", String(32), nullable=False),
    Column("tier", String(16), nullable=False, default=""),
    Column("key_tail", String(16), nullable=False),
    Column("ciphertext", String(512), nullable=False),
    Column("updated_at", BigInteger, nullable=False),
)
