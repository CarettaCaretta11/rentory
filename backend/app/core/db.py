"""Database engine, session factory and the declarative Base every model inherits from."""

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends
from sqlalchemy import Enum, MetaData, create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import settings

# Stable constraint names -> Alembic can diff/drop constraints reliably.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


# Every connection runs in UTC, so timestamps read back from the DB always serialize as "Z",
# whatever timezone the Postgres server is set to (a local install in Korea defaults to KST).
# Use these args for any engine you create (tests, Alembic, scripts).
PG_CONNECT_ARGS = {"options": "-c timezone=UTC"}

engine = create_engine(settings.database_url, pool_pre_ping=True, connect_args=PG_CONNECT_ARGS)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    with SessionLocal() as db:
        yield db


DbSession = Annotated[Session, Depends(get_db)]


def str_enum(enum_cls: type) -> Enum:
    """Portable enum column: stored as VARCHAR(32) holding the StrEnum value strings.

    Use it for every enum column:  status: Mapped[MyStatus] = mapped_column(str_enum(MyStatus))
    """
    return Enum(
        enum_cls,
        native_enum=False,
        length=32,
        values_callable=lambda members: [m.value for m in members],
    )
