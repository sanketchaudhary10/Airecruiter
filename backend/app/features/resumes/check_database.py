"""Read-only connection check: python -m app.features.resumes.check_database."""
from sqlalchemy import inspect, text
from sqlalchemy.exc import SQLAlchemyError
from pydantic import ValidationError
from app.core.config import get_settings
from app.integrations.database import Database


def main():
    try:
        settings = get_settings()
    except ValidationError:
        print('Invalid backend configuration. Check backend/.env; credentials are not printed.')
        return 1
    if settings.database_url is None:
        print('DATABASE_URL is not configured. Add the PostgreSQL connection string to backend/.env.')
        return 1
    database = Database(settings)
    try:
        with database.engine.connect() as connection:
            connection.execute(text('SELECT 1'))
            print('PostgreSQL connection succeeded.')
            names = set(inspect(connection).get_table_names())
            missing = {'candidates', 'resumes', 'resume_alembic_version'} - names
            if missing:
                print('Missing resume tables: ' + ', '.join(sorted(missing)))
                print('Run: python -m alembic -c resume-alembic.ini upgrade head')
                return 2
            revision = connection.scalar(text('SELECT version_num FROM resume_alembic_version'))
            print('Resume migration version: ' + str(revision))
            if revision != '0001_candidate_resumes':
                print('Unexpected migration version; review before changing the schema.')
                return 2
            return 0
    except SQLAlchemyError:
        print('Connection failed. Check the database password, host, SSL and network access. No credentials were printed.')
        return 1
    finally:
        database.dispose()


if __name__ == '__main__':
    raise SystemExit(main())
