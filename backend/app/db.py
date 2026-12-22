"""Database engine and session helpers (synchronous SQLAlchemy 2.0)."""

from __future__ import annotations

from collections.abc import Iterator

from fastapi import Request
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker


def make_engine(url: str) -> Engine:
    # hide_parameters: never put bound values (e.g. node tokens) into exception messages/logs.
    return create_engine(url, pool_pre_ping=True, pool_size=10, max_overflow=10,
                         hide_parameters=True)


def make_sessionmaker(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)


def release_db(session: Session) -> None:
    """Return the request's connection to the pool before streaming a long response body.

    Loaded ORM objects stay usable (``expire_on_commit=False``); ``get_db``'s final
    ``close()`` is then a no-op.
    """
    session.close()


def get_db(request: Request) -> Iterator[Session]:
    """FastAPI dependency: one session per request, rolled back on error."""
    factory: sessionmaker[Session] = request.app.state.sessionmaker
    session = factory()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


# Postgres SQLSTATEs for "could not get the lock in time" and "deadlock detected".
LOCK_NOT_AVAILABLE = "55P03"
DEADLOCK_DETECTED = "40P01"


def set_lock_timeout(session: Session, seconds: float) -> None:
    """``SET LOCAL lock_timeout`` for the session's current transaction (defence in depth for
    request paths that lock node/replica rows or blob advisory locks)."""
    ms = max(int(seconds * 1000), 1)
    session.execute(text(f"SET LOCAL lock_timeout = '{ms}ms'"))


def is_lock_timeout(exc: BaseException) -> bool:
    orig = getattr(exc, "orig", None) if isinstance(exc, DBAPIError) else None
    return getattr(orig, "sqlstate", None) in (LOCK_NOT_AVAILABLE, DEADLOCK_DETECTED)
