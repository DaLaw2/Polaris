"""A repair runs once, is recorded, and never runs over rows unasked.

    POLARIS_TEST_DSN=postgresql://.../polaris_test python tests/test_migrations.py
"""
import asyncio

from _common import dsn, mat_matches

DSN = dsn()

import asyncpg  # noqa: E402

from polaris.shared import migrations, schema, tuning  # noqa: E402

PROBE = migrations.Migration(
    version="9999", note="Probe. Deletes the probe concept.",
    settled="SELECT NOT EXISTS (SELECT 1 FROM concepts WHERE slug = 'probe')",
    counts="SELECT count(*) FROM concepts WHERE slug = 'probe'",
    sql="DELETE FROM concepts WHERE slug = 'probe'")
PROBES = "SELECT count(*) FROM concepts WHERE slug = 'probe'"

BEFORE_0003 = """
DROP VIEW IF EXISTS work_tags, work_model_claims, work_search CASCADE;
DROP TRIGGER model_profiles_bound_maintained ON model_profiles;
ALTER TABLE collections DROP COLUMN profile_id CASCADE;
ALTER TABLE model_profiles ADD COLUMN active BOOLEAN NOT NULL DEFAULT FALSE,
    ADD CONSTRAINT model_profiles_active_maintained CHECK (NOT active OR maintained);
CREATE UNIQUE INDEX idx_model_profiles_active ON model_profiles ((TRUE)) WHERE active;
CREATE FUNCTION active_profile_id() RETURNS SMALLINT LANGUAGE sql STABLE
    AS 'SELECT id FROM model_profiles WHERE active';
CREATE VIEW work_tags AS SELECT work_id, category, tag, freq_ratio, avg_score
FROM derived.work_tags WHERE profile_id = (SELECT active_profile_id());
CREATE VIEW work_model_claims AS SELECT work_id, field, concept_id
FROM derived.work_model_claims WHERE profile_id = (SELECT active_profile_id());
CREATE VIEW work_search AS SELECT id, collection
FROM derived.work_search WHERE profile_id = (SELECT active_profile_id());
DELETE FROM schema_migrations WHERE version = '0003';
"""


async def upgrade_0003(conn) -> None:
    """A database from before 0003, with rows, is refused on boot and
    brought forward by --apply; everything happens in a rolled-back
    transaction."""
    m3 = next(m for m in migrations.MIGRATIONS if m.version == "0003")
    tr = conn.transaction()
    await tr.start()
    try:
        a = await conn.fetchval("SELECT min(id) FROM model_profiles WHERE maintained")
        b = await conn.fetchval("INSERT INTO model_profiles (name, maintained) "
                                "VALUES ('mig-test-b', TRUE) RETURNING id")
        await conn.execute(BEFORE_0003)
        await conn.execute("UPDATE model_profiles SET active = TRUE WHERE id = $1", a)
        await conn.execute("INSERT INTO collections (name, root) VALUES ('mig-test', '/mig-test')")
        w1, w2 = [await conn.fetchval("INSERT INTO works (content_key) VALUES ($1) "
                                      "RETURNING id", k) for k in ("mig-test:1", "mig-test:2")]
        await conn.execute("INSERT INTO work_paths (work_id, path, collection) "
                           "VALUES ($1, '/mig-test/1', 'mig-test')", w1)
        cid = await conn.fetchval("INSERT INTO concepts (kind, slug) "
                                  "VALUES ('character', 'mig-test') RETURNING id")
        for pid, wid, coll, tag in ((a, w1, "mig-test", "keep"), (b, w1, "mig-test", "drop"),
                                    (a, w2, None, "gone")):
            await conn.execute("INSERT INTO derived.work_search (profile_id, id, collection) "
                               "VALUES ($1, $2, $3)", pid, wid, coll)
            await conn.execute("INSERT INTO derived.work_tags VALUES ($1, $2, 'general', $3, 1, 1)",
                               pid, wid, tag)
            await conn.execute("INSERT INTO derived.work_model_claims "
                               "VALUES ($1, $2, 'character', $3)", pid, wid, cid)

        colls = await conn.fetchval("SELECT count(*) FROM collections")
        blocked = {m.version: n for m, n in (await migrations.plan(conn)).blocked}
        assert blocked == {"0003": colls + 2}, blocked
        try:
            await migrations.check(conn)
            raise AssertionError("0003 with rows at stake was let through")
        except migrations.Behind as e:
            assert "0003" in str(e)
        await schema.init_schema(conn)
        assert await conn.fetchval("SELECT to_regprocedure('active_profile_id()') IS NOT NULL")

        await migrations.apply(conn, m3)
        await schema.init_schema(conn)
        assert await conn.fetchval("SELECT count(*) FROM collections WHERE profile_id = $1",
                                   a) == colls
        for table, key in (("derived.work_search", "id"), ("derived.work_tags", "work_id"),
                           ("derived.work_model_claims", "work_id")):
            rows = await conn.fetch(f"SELECT profile_id, {key} FROM {table} "
                                    f"WHERE {key} = ANY($1::int[])", [w1, w2])
            assert [tuple(r) for r in rows] == [(a, w1)], (table, rows)
        assert [r["tag"] for r in await conn.fetch(
            "SELECT tag FROM work_tags WHERE work_id = ANY($1::int[])", [w1, w2])] == ["keep"]
        assert await conn.fetchval("SELECT collection FROM works_effective WHERE id = $1",
                                   w1) == "mig-test"
        assert not await conn.fetchval(
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_name = 'model_profiles' AND column_name = 'active'")
        assert await conn.fetchval("SELECT to_regprocedure('active_profile_id()') IS NULL")
        plan = await migrations.plan(conn)
        assert not (plan.adopt or plan.free or plan.blocked or plan.drifted), plan
        try:
            async with conn.transaction():
                await conn.execute("UPDATE model_profiles SET maintained = FALSE "
                                   "WHERE id = $1", a)
            raise AssertionError("a bound profile was unmaintained after 0003")
        except asyncpg.CheckViolationError:
            pass
    finally:
        await tr.rollback()
    print("  ok  0003 refuses the boot, binds collections to the active profile, drops "
          "the other profile's rows and the active flag")


BEFORE_0004 = """
DROP TABLE derived.effective_tags CASCADE;
CREATE VIEW effective_tags AS
SELECT c.*, h.tag IS NULL AS visible
FROM derived.compute_effective_tags(ARRAY(SELECT id FROM works)) c
LEFT JOIN hidden_tags h ON h.tag = c.tag;
DELETE FROM schema_migrations WHERE version = '0004';
"""


async def upgrade_0004(conn) -> None:
    """A database from before 0004 with tags is refused on boot; --apply
    fills the table from the view it replaces. Rolled back."""
    m4 = next(m for m in migrations.MIGRATIONS if m.version == "0004")
    tr = conn.transaction()
    await tr.start()
    try:
        pid = await conn.fetchval("SELECT min(id) FROM model_profiles WHERE maintained")
        await conn.execute("INSERT INTO collections (name, root, profile_id) "
                           "VALUES ('mig4-test', '/mig4-test', $1)", pid)
        w = await conn.fetchval("INSERT INTO works (content_key) VALUES ('mig4-test:1') "
                                "RETURNING id")
        await conn.execute("INSERT INTO derived.work_search (profile_id, id, collection) "
                           "VALUES ($1, $2, 'mig4-test')", pid, w)
        await conn.execute("INSERT INTO derived.work_tags "
                           "VALUES ($1, $2, 'general', 'mig4-tag', 1, 0.5)", pid, w)
        await conn.execute(BEFORE_0004)
        n = await conn.fetchval("SELECT count(*) FROM effective_tags")
        assert n >= 1 and {m.version: c for m, c in (
            await migrations.plan(conn)).blocked} == {"0004": n}
        try:
            await migrations.check(conn)
            raise AssertionError("0004 with rows at stake was let through")
        except migrations.Behind:
            pass
        await migrations.apply(conn, m4)
        await schema.init_schema(conn)
        await mat_matches(conn)
        assert [tuple(r) for r in await conn.fetch(
            "SELECT category, tag, confidence FROM derived.effective_tags "
            "WHERE work_id = $1", w)] == [("general", "mig4-tag", 0.5)]
        plan = await migrations.plan(conn)
        assert not (plan.adopt or plan.free or plan.blocked or plan.drifted), plan
    finally:
        await tr.rollback()
    print("  ok  0004 refuses the boot and fills the stored effective tags from the view")


async def main() -> None:
    conn = await asyncpg.connect(DSN)
    try:
        plan = await migrations.plan(conn)
        assert not (plan.adopt or plan.free or plan.blocked or plan.drifted), plan
        assert set(await migrations.applied(conn)) == {m.version for m in migrations.MIGRATIONS}
        before = await conn.fetchval("SELECT max(applied_at) FROM schema_migrations")
        await migrations.check(conn)
        assert await conn.fetchval("SELECT max(applied_at) FROM schema_migrations") == before
        print("  ok  a booted database records every migration; a second check writes nothing")

        original = migrations.MIGRATIONS
        migrations.MIGRATIONS = (*original, PROBE)
        try:
            await conn.execute("INSERT INTO concepts (kind, slug) VALUES ('character', 'probe')")
            assert {m.version: n for m, n in (await migrations.plan(conn)).blocked} == {"9999": 1}
            try:
                await migrations.check(conn)
                raise AssertionError("a repair with rows at stake was allowed through")
            except migrations.Behind as e:
                assert "9999" in str(e) and "1 rows" in str(e)
            assert await conn.fetchval(PROBES) == 1
            await migrations.apply(conn, PROBE)
            assert await conn.fetchval(PROBES) == 0
            assert not (await migrations.plan(conn)).blocked
            print("  ok  rows at stake refuse the boot; applying runs and records it")
        finally:
            migrations.MIGRATIONS = original
            await conn.execute("DELETE FROM concepts WHERE slug = 'probe'")
            await conn.execute("DELETE FROM schema_migrations WHERE version = '9999'")

        first = migrations.MIGRATIONS[0].version
        checksum = await conn.fetchval(
            "SELECT checksum FROM schema_migrations WHERE version = $1", first)
        await conn.execute("UPDATE schema_migrations SET checksum = 'nonsense' "
                           "WHERE version = $1", first)
        try:
            plan = await migrations.plan(conn)
            assert [m.version for m in plan.drifted] == [first] and not plan.blocked
        finally:
            await conn.execute("UPDATE schema_migrations SET checksum = $2 "
                               "WHERE version = $1", first, checksum)
        print("  ok  a migration edited after the fact is reported, not replayed")

        await conn.execute("INSERT INTO schema_migrations (version, checksum) "
                           "VALUES ('0020', 'old')")
        try:
            for call in (migrations.plan, schema.init_layers):
                try:
                    await call(conn)
                    raise AssertionError(f"{call.__name__} took a pre-baseline database")
                except migrations.Unsupported as e:
                    assert "0020" in str(e), e
        finally:
            await conn.execute("DELETE FROM schema_migrations WHERE version = '0020'")
        print("  ok  a version this build does not know is refused, not adopted")

        edits = {"score:default": 0.99, "sample:floor": 3}
        base = await conn.fetchval("SELECT min(id) FROM model_profiles WHERE maintained")
        for name, value in edits.items():
            await tuning.set_param(conn, name, value, base)
        try:
            await schema.init_layers(conn)
            await migrations.check(conn)
            got = {"score:default": await conn.fetchval(
                       "SELECT value FROM model_profile_params WHERE profile_id = $1 "
                       "AND name = 'score:default'", base),
                   "sample:floor": await conn.fetchval(
                       "SELECT value FROM derivation_params WHERE name = 'sample:floor'")}
            assert {k: float(v) for k, v in got.items()} == edits, got
        finally:
            for name in edits:
                await tuning.set_param(conn, name, tuning.param_default(name), base)
        print("  ok  a boot leaves an edited number alone")

        await upgrade_0003(conn)
        await upgrade_0004(conn)
    finally:
        await conn.close()
    print("all migration checks passed")


asyncio.run(main())
