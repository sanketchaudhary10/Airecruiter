from sqlalchemy import text

from app.integrations.database import Database


EXPECTED_REVISIONS = {
    "jobs": "0002_jobs_owner",
    "resumes": "0002_resume_owners",
}
REVISION_QUERY = text("""
    SELECT 'jobs' AS stream, version_num FROM public.alembic_version
    UNION ALL
    SELECT 'resumes' AS stream, version_num FROM public.resume_alembic_version
""")


def database_is_ready(database: Database | None) -> bool:
    if database is None:
        return False
    # Read-only is selected before autobegin, including the engine's timeout hook.
    # The context rolls back and releases the connection on success or failure.
    with database.engine.connect() as connection:
        connection = connection.execution_options(postgresql_readonly=True)
        connection.execute(text(
            "SELECT set_config('statement_timeout', '1000ms', true), "
            "set_config('lock_timeout', '250ms', true)"
        )).close()
        revisions = connection.execute(REVISION_QUERY).all()
    # Check cardinality as well as values: a dict alone could hide extra heads.
    return len(revisions) == len(EXPECTED_REVISIONS) and dict(revisions) == EXPECTED_REVISIONS
