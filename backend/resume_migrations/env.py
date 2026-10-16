"""Independent candidate/resume migrations. Never create or modify the jobs table."""
from alembic import context
from app.core.config import get_settings
from app.integrations.database import Database
from app.features.resumes.tables import metadata

config = context.config


def configure(connection=None):
    context.configure(
        connection=connection, dialect_name='postgresql', target_metadata=metadata,
        version_table='resume_alembic_version', compare_type=True,
        compare_server_default=True,
        include_object=lambda obj, name, type_, reflected, compare_to:
            type_ != 'table' or name in metadata.tables,
    )
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    configure()
elif config.attributes.get('connection') is not None:
    configure(config.attributes['connection'])
else:
    settings = get_settings()
    if settings.database_url is None:
        raise RuntimeError('Set DATABASE_URL in backend/.env before migrating resume tables.')
    database = Database(settings)
    try:
        with database.engine.connect() as connection:
            configure(connection)
    finally:
        database.dispose()
