from alembic import context
from sqlalchemy.engine import Connection

from app.core.config import get_settings
from app.features.jobs.table import metadata
from app.integrations.database import Database


config = context.config


def run_with_connection(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=metadata,
        compare_type=True,
        compare_server_default=True,
    )
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    context.configure(
        dialect_name="postgresql",
        target_metadata=metadata,
        literal_binds=True,
    )
    with context.begin_transaction():
        context.run_migrations()
elif config.attributes.get("connection") is not None:
    run_with_connection(config.attributes["connection"])
else:
    settings = get_settings()
    if settings.database_url is None:
        raise RuntimeError("Set DATABASE_URL before running Alembic migrations.")
    database = Database(settings)
    try:
        with database.engine.connect() as connection:
            run_with_connection(connection)
    finally:
        database.dispose()
