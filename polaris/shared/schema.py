"""The whole schema, in an order every foreign key can be satisfied in."""

from __future__ import annotations

import hashlib

import asyncpg

from polaris.catalog import schema as catalog
from polaris.derivation import schema as derivation
from polaris.jobs import schema as jobs
from polaris.models import schema as models
from polaris.observation import schema as observation
from polaris.shared import tuning
from polaris.shared.migrations import MIGRATIONS, require_baseline
from polaris.vocabulary import schema as vocabulary

LAYERS_SQL = (catalog.SQL + models.SQL + observation.SQL + jobs.SQL
              + observation.CHECK_SQL + vocabulary.SQL + derivation.SQL
              + models.FUNCTIONS_SQL + vocabulary.FUNCTIONS_SQL
              + derivation.FUNCTIONS_SQL + derivation.TABLES_SQL
              + vocabulary.SEED_SQL + derivation.SEED_SQL + tuning.SEED_SQL)


async def behind(conn) -> bool:
    """Whether this database predates the shape the boot DDL describes."""
    if not await conn.fetchval(
            "SELECT to_regclass('public.scan_runs') IS NOT NULL"):
        return False
    return await conn.fetchval(
        "SELECT count(*) FROM schema_migrations WHERE version = ANY($1::text[])",
        [m.version for m in MIGRATIONS]) < len(MIGRATIONS)


async def init_layers(conn) -> None:
    """Create the layers, the derived tables, their views and the functions
    that fill them. Idempotent.

    A database older than the baseline is refused; one behind a later
    migration is left alone, so that `migrations.check` can refuse it and
    `polaris.cli.migrate` can bring it forward.
    """
    await require_baseline(conn)
    if await behind(conn):
        return
    async with conn.transaction():
        await conn.execute("SET LOCAL lock_timeout = '15s'")
        await conn.execute(LAYERS_SQL)
        try:
            async with conn.transaction():
                await conn.execute(derivation.VIEWS_SQL)
        except asyncpg.PostgresError:
            await conn.execute(derivation.DROP_VIEWS_SQL)
            await conn.execute(derivation.VIEWS_SQL)
        await conn.execute(derivation.DERIVE_SQL)
        await _install_refresh(conn)


_REFRESH_SQL = derivation.COMPUTE_SQL + derivation.REFRESH_SQL
_REFRESH_SUM = hashlib.sha1(_REFRESH_SQL.encode("utf-8")).hexdigest()


async def _install_refresh(conn) -> None:
    """Lay the effective-tags triggers unless the ones in place were laid
    from this same text, so a boot takes no locks on the tables they watch."""
    if await conn.fetchval(
            "SELECT obj_description(to_regprocedure("
            "'derived.change_marks_commit()'), 'pg_proc')") == _REFRESH_SUM:
        return
    await conn.execute(_REFRESH_SQL)
    await conn.execute(
        f"COMMENT ON FUNCTION derived.change_marks_commit() IS '{_REFRESH_SUM}'")


async def init_schema(conn) -> None:
    """The works table, then everything `init_layers` creates."""
    await conn.execute(catalog.WORKS_SQL)
    await init_layers(conn)
