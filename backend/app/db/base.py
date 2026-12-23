"""SQLAlchemy 2 declarative base, naming conventions and exact cross-dialect types."""

from decimal import Decimal

from sqlalchemy import JSON, MetaData, Numeric, String, Text, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.types import TypeDecorator

# Explicit naming convention ensures deterministic Alembic migrations and downgrades.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


# Cross-dialect types: native PostgreSQL JSONB / NUMERIC / UUID, safe exact SQLite equivalents.
JSONDoc = JSON().with_variant(JSONB(), "postgresql")
UUIDType = Uuid(as_uuid=True)
SHA256Type = String(64)


class ExactDecimal(TypeDecorator[Decimal]):
    """Exact Decimal storage without floating-point rounding on any dialect.

    - PostgreSQL: unconstrained ``NUMERIC`` (preserves arbitrary precision & scale).
    - SQLite / others: canonical decimal string in ``TEXT`` (avoids SQLite REAL affinity).
    """

    impl = Text
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name == "postgresql":
            return dialect.type_descriptor(Numeric(asdecimal=True))
        return dialect.type_descriptor(Text())

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, (Decimal, str, int)):
            raise TypeError(
                "Financial amounts require Decimal, string or integer input"
            )
        dec = value if isinstance(value, Decimal) else Decimal(str(value))
        if not dec.is_finite():
            raise ValueError(f"Non-finite financial amount rejected: {value!r}")
        if dialect.name == "postgresql":
            return dec
        return format(dec, "f")

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        if isinstance(value, Decimal):
            return value
        return Decimal(value)
