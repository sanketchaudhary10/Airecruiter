import os
import shutil
import socket
import subprocess
import tempfile
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from psycopg import sql
from sqlalchemy.engine import URL

from app.core.config import Settings
from app.integrations.database import Database


def _postgres_bin() -> Path:
    configured = os.environ.get("PG_BIN_DIR")
    found = shutil.which("initdb")
    candidates = [Path(configured)] if configured else []
    if not configured and found:
        candidates.append(Path(found).parent)
    if not configured and os.name == "nt":
        root = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "PostgreSQL"
        if root.is_dir():
            candidates.extend(sorted(root.glob("*/bin"), reverse=True))
    suffix = ".exe" if os.name == "nt" else ""
    for candidate in candidates:
        if all((candidate / f"{name}{suffix}").is_file()
               for name in ("initdb", "pg_ctl", "postgres")):
            return candidate
    if configured:
        pytest.fail("PG_BIN_DIR must contain initdb, pg_ctl, and postgres.")
    pytest.skip("Local PostgreSQL binaries required; set PG_BIN_DIR to run integration tests.")


def _run(arguments: list[str]) -> None:
    # On Windows, a server child can inherit pipes and keep communicate() waiting.
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace") as output:
        result = subprocess.run(
            arguments,
            stdout=output,
            stderr=subprocess.STDOUT,
            timeout=90,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        if result.returncode:
            output.seek(0)
            pytest.fail(f"Local PostgreSQL command failed: {output.read()}")


@pytest.fixture(scope="session")
def postgres_cluster(tmp_path_factory: pytest.TempPathFactory) -> Iterator[URL]:
    binaries = _postgres_bin()
    suffix = ".exe" if os.name == "nt" else ""
    directory = tmp_path_factory.mktemp("job1_postgres")
    data = directory / "data"
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    _run([
        str(binaries / f"initdb{suffix}"), "-D", str(data),
        "-U", "job1_test", "--auth=trust", "--encoding=UTF8", "--locale=C",
    ])
    control = str(binaries / f"pg_ctl{suffix}")
    try:
        _run([
            control, "-D", str(data), "-l", str(directory / "server.log"),
            # All clients use TCP. Disable sockets so Linux package defaults do
            # not require write access to /var/run/postgresql (Windows-safe).
            "-w", "-t", "60", "start", "-o",
            f"-h 127.0.0.1 -p {port} -F -c unix_socket_directories=",
        ])
        yield URL.create(
            "postgresql+psycopg", username="job1_test",
            host="127.0.0.1", port=port, database="postgres",
            query={"sslmode": "disable"},
        )
    finally:
        if (data / "postmaster.pid").exists():
            _run([control, "-D", str(data), "-m", "immediate", "-w", "stop"])


@pytest.fixture
def migration_config() -> Config:
    backend = Path(__file__).resolve().parents[2]
    return Config(str(backend / "alembic.ini"))


@pytest.fixture
def job_schema_revision() -> str:
    return "head"


@pytest.fixture
def database(
    postgres_cluster: URL, migration_config: Config, job_schema_revision: str,
) -> Iterator[Database]:
    # Only this fixture's newly initialized cluster is ever a migration target.
    name = f"job1_test_{uuid4().hex}"
    admin_url = postgres_cluster.set(drivername="postgresql")
    with psycopg.connect(admin_url.render_as_string(hide_password=False), autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    instance = Database(Settings(
        database_url=postgres_cluster.set(database=name).render_as_string(hide_password=False),
        _env_file=None,
    ))
    try:
        with instance.engine.begin() as connection:
            migration_config.attributes["connection"] = connection
            command.upgrade(migration_config, job_schema_revision)
        yield instance
    finally:
        migration_config.attributes.pop("connection", None)
        instance.dispose()
        with psycopg.connect(admin_url.render_as_string(hide_password=False), autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))
