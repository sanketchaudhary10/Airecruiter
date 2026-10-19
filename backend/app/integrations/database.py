from functools import lru_cache

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Connection, make_url
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings


class Database:
    def __init__(self, settings: Settings) -> None:
        if settings.database_url is None:
            raise ValueError("DATABASE_URL is required.")
        url = make_url(settings.database_url.get_secret_value()).set(
            drivername="postgresql+psycopg"
        )
        self.engine = create_engine(
            url,
            pool_pre_ping=True,
            pool_size=settings.database_pool_size,
            max_overflow=settings.database_max_overflow,
            pool_timeout=settings.database_pool_timeout,
            connect_args={"connect_timeout": settings.database_connect_timeout},
            hide_parameters=True,
        )

        @event.listens_for(self.engine, "begin")
        def set_transaction_timeouts(connection: Connection) -> None:
            # Reapply on every transaction, including pooled connections. Local
            # settings reset on commit/rollback and do not require startup options.
            connection.execute(text(
                "SELECT set_config('statement_timeout', :statement_timeout, true), "
                "set_config('lock_timeout', :lock_timeout, true)"
            ), {
                "statement_timeout": f"{settings.database_statement_timeout_ms}ms",
                "lock_timeout": f"{settings.database_lock_timeout_ms}ms",
            }).close()

        self.sessions = sessionmaker(
            bind=self.engine, class_=Session, expire_on_commit=False, autoflush=False
        )

    def dispose(self) -> None:
        self.engine.dispose()


@lru_cache(maxsize=1)
def get_database() -> Database | None:
    settings = get_settings()
    if settings.database_url is None:
        return None
    return Database(settings)
