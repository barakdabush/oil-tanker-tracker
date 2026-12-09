"""Pre-merge guard tests for Alembic migrations.

Prevents production `migrate` container crashes by verifying:
1. All migration scripts load cleanly with a single linear head (no branching heads).
2. Every revision ID is <= 32 characters (Postgres `alembic_version.version_num` is VARCHAR(32)).
"""

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory

ALEMBIC_VERSION_MAX_LEN = 32


def _load_script_directory() -> ScriptDirectory:
    backend_dir = Path(__file__).resolve().parents[2]
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "migrations"))
    return ScriptDirectory.from_config(cfg)


def test_alembic_has_single_head():
    sd = _load_script_directory()
    heads = sd.get_heads()
    assert len(heads) == 1, f"Expected exactly 1 Alembic head, found {len(heads)}: {heads}"


def test_alembic_revision_ids_fit_varchar_32():
    sd = _load_script_directory()
    too_long = [
        (rev.revision, len(rev.revision))
        for rev in sd.walk_revisions()
        if len(rev.revision) > ALEMBIC_VERSION_MAX_LEN
    ]
    assert not too_long, (
        f"Alembic revision ID(s) exceed VARCHAR({ALEMBIC_VERSION_MAX_LEN}) limit "
        f"of alembic_version.version_num: {too_long}"
    )
