"""Read-only release/schema readiness for the isolated product database."""
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.engine import Engine


def expected_product_revisions() -> tuple[str, ...]:
    root = Path(__file__).resolve().parents[2]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))
    revisions = tuple(sorted(ScriptDirectory.from_config(config).get_heads()))
    if len(revisions) != 1:
        raise RuntimeError("Product release must contain one Alembic head")
    return revisions


def database_schema_ready(engine: Engine, expected: tuple[str, ...]) -> bool:
    """Inspect only; never run migrations or expose database connection details."""
    try:
        with engine.connect() as connection:
            actual = tuple(sorted(connection.execute(text("SELECT version_num FROM alembic_version")).scalars()))
    except Exception:
        return False
    return bool(expected) and actual == expected
