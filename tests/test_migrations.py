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
        cid = await conn.fetchval("INSERT INTO concepts (profile_id, kind, slug) "
                                  "VALUES ($1, 'character', 'mig-test') RETURNING id", a)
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
    m4, m5 = (m for m in migrations.MIGRATIONS if m.version in ("0004", "0005"))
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
        await conn.execute(BEFORE_0005)
        await conn.execute(BEFORE_0004)
        n = await conn.fetchval("SELECT count(*) FROM effective_tags")
        blocked = {m.version: c for m, c in (await migrations.plan(conn)).blocked}
        assert n >= 1 and set(blocked) == {"0004", "0005"} and blocked["0004"] == n, blocked
        try:
            await migrations.check(conn)
            raise AssertionError("0004 with rows at stake was let through")
        except migrations.Behind:
            pass
        await migrations.apply(conn, m4)
        await migrations.apply(conn, m5)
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


BEFORE_0005 = """
ALTER TABLE derived.effective_tags DROP COLUMN profile_id CASCADE;
CREATE INDEX idx_effective_tags_tag
    ON derived.effective_tags (tag, work_id) INCLUDE (category, confidence);
ALTER TABLE hidden_tags DROP COLUMN profile_id CASCADE;
ALTER TABLE hidden_tags ADD PRIMARY KEY (tag);
ALTER TABLE concepts DROP COLUMN profile_id CASCADE;
ALTER TABLE concepts
    ADD CONSTRAINT concepts_kind_slug_key UNIQUE (kind, slug),
    ADD CONSTRAINT concepts_parent_id_fkey FOREIGN KEY (parent_id)
        REFERENCES concepts (id) ON DELETE RESTRICT;
CREATE VIEW effective_tags AS
SELECT m.*, h.tag IS NULL AS visible
FROM derived.effective_tags m LEFT JOIN hidden_tags h ON h.tag = m.tag;
DELETE FROM schema_migrations WHERE version = '0005';
"""


async def upgrade_0005(conn) -> None:
    """A database from before 0005 is refused on boot; --apply gives its
    concepts and hidden tags to the first profile and copies what another
    profile's works use. Rolled back."""
    m5 = next(m for m in migrations.MIGRATIONS if m.version == "0005")
    tr = conn.transaction()
    await tr.start()
    try:
        a = await conn.fetchval("SELECT min(id) FROM model_profiles WHERE maintained")
        b = await conn.fetchval("INSERT INTO model_profiles (name, maintained) "
                                "VALUES ('mig5-b', TRUE) RETURNING id")
        await conn.execute(BEFORE_0005)
        await conn.execute("INSERT INTO collections (name, root, profile_id) VALUES "
                           "('mig5-a', '/mig5-a', $1), ('mig5-b', '/mig5-b', $2)", a, b)
        works = []
        for coll in ("mig5-a", "mig5-b"):
            works.append(await conn.fetchval(
                "INSERT INTO works (content_key) VALUES ($1) RETURNING id", coll))
            await conn.execute("INSERT INTO work_paths (work_id, path, collection) "
                               "VALUES ($1, $2, $3)", works[-1], f"/{coll}/w", coll)
        w1, w2 = works
        ids = {}
        for kind, slug, zh, note, parent in (
                ("series", "mig5-series", None, None, None),
                ("artist", "mig5-both", "zh", "kept", None),
                ("artist", "mig5-home", None, None, None),
                ("character", "mig5-char", None, None, "mig5-series"),
                ("character", "mig5-model", None, None, "mig5-series"),
                ("language", "mig5-lang", None, None, None)):
            ids[slug] = await conn.fetchval(
                "INSERT INTO concepts (kind, slug, display_zh, note, parent_id) "
                "VALUES ($1, $2, $3, $4, $5) RETURNING id", kind, slug, zh, note, ids.get(parent))
        await conn.execute("INSERT INTO term_map (term, search_only, concept_id) VALUES "
                           "('mig5-alias', TRUE, $1), ('mig5-name', FALSE, $1), "
                           "('mig5-series-alias', FALSE, $2)", ids["mig5-both"], ids["mig5-series"])
        for wid, field, slug, negated in (
                (w1, "artist", "mig5-both", False), (w1, "artist", "mig5-home", False),
                (w2, "artist", "mig5-both", False), (w2, "character", "mig5-char", True),
                (w2, "language", "mig5-lang", False)):
            await conn.execute("INSERT INTO work_claims (work_id, field, concept_id, negated, "
                               "created_at) VALUES ($1, $2, $3, $4, '2020-01-01')",
                               wid, field, ids[slug], negated)
        await conn.execute("INSERT INTO derived.work_model_claims "
                           "VALUES ($1, $2, 'character', $3)", b, w2, ids["mig5-model"])
        await conn.execute("INSERT INTO hidden_tags (tag) VALUES ('mig5-hidden')")
        await conn.execute("INSERT INTO derived.effective_tags VALUES "
                           "($1, 'artist', 'mig5-both', 1, 1, 1), "
                           "($1, 'artist', 'mig5-home', 1, 1, 1), "
                           "($2, 'artist', 'mig5-both', 1, 1, 1)", w1, w2)
        claims = ("SELECT id, work_id, field, negated, created_at FROM work_claims "
                  "WHERE work_id = ANY($1::int[]) ORDER BY id")
        before = await conn.fetch(claims, works)

        blocked = {m.version: n for m, n in (await migrations.plan(conn)).blocked}
        assert set(blocked) == {"0005"} and blocked["0005"] >= 9, blocked
        try:
            await migrations.check(conn)
            raise AssertionError("0005 with rows at stake was let through")
        except migrations.Behind as e:
            assert "0005" in str(e)
        await migrations.apply(conn, m5)

        assert await conn.fetch(claims, works) == before
        for slug, cid in ids.items():
            assert await conn.fetchval("SELECT profile_id FROM concepts WHERE id = $1", cid) == (
                None if slug == "mig5-lang" else a), slug
        copies = {r["slug"]: r for r in await conn.fetch(
            "SELECT * FROM concepts WHERE profile_id = $1", b)}
        assert set(copies) == {"mig5-series", "mig5-both", "mig5-char", "mig5-model"}, copies
        assert (copies["mig5-both"]["display_zh"], copies["mig5-both"]["note"]) == ("zh", "kept")
        for slug in ("mig5-char", "mig5-model"):
            assert copies[slug]["parent_id"] == copies["mig5-series"]["id"], slug
        terms = ("SELECT term, search_only FROM term_map WHERE concept_id = $1 ORDER BY term")
        for slug, n in (("mig5-both", 2), ("mig5-series", 1)):
            copied = await conn.fetch(terms, copies[slug]["id"])
            assert len(copied) == n and copied == await conn.fetch(terms, ids[slug]), slug
        held = "SELECT concept_id FROM work_claims WHERE work_id = $1 ORDER BY id"
        assert [r["concept_id"] for r in await conn.fetch(held, w1)] == [
            ids["mig5-both"], ids["mig5-home"]]
        assert [r["concept_id"] for r in await conn.fetch(held, w2)] == [
            copies["mig5-both"]["id"], copies["mig5-char"]["id"], ids["mig5-lang"]]
        assert await conn.fetchval("SELECT concept_id FROM derived.work_model_claims "
                                   "WHERE work_id = $1", w2) == copies["mig5-model"]["id"]
        assert await conn.fetchval("SELECT profile_id FROM hidden_tags "
                                   "WHERE tag = 'mig5-hidden'") == a
        assert {tuple(r) for r in await conn.fetch(
            "SELECT work_id, profile_id FROM derived.effective_tags "
            "WHERE work_id = ANY($1::int[])", works)} == {(w1, a), (w2, b)}

        await schema.init_schema(conn)
        await mat_matches(conn)
        await conn.execute("SET CONSTRAINTS ALL IMMEDIATE")
        await mat_matches(conn)
        kept = await conn.fetch("SELECT * FROM work_claims WHERE work_id = $1 ORDER BY id", w2)
        await conn.execute("SELECT derive_works($1::int[])", works)
        assert await conn.fetch("SELECT * FROM work_claims WHERE work_id = $1 ORDER BY id",
                                w2) == kept
        for sql in ("INSERT INTO concepts (kind, slug) VALUES ('artist', 'mig5-none')",
                    f"INSERT INTO concepts (profile_id, kind, slug) VALUES ({a}, 'rating', 'mig5-own')",
                    f"UPDATE concepts SET parent_id = {ids['mig5-series']} "
                    f"WHERE id = {copies['mig5-char']['id']}",
                    f"DELETE FROM model_profiles WHERE id = {b}"):
            try:
                async with conn.transaction():
                    await conn.execute(sql)
                raise AssertionError(f"accepted: {sql}")
            except asyncpg.IntegrityConstraintViolationError:
                pass
        plan = await migrations.plan(conn)
        assert not (plan.adopt or plan.free or plan.blocked or plan.drifted), plan
    finally:
        await tr.rollback()
    print("  ok  0005 refuses the boot, gives the vocabulary to the first profile and "
          "copies what another profile's works use, terms and parents included")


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
            await conn.execute("INSERT INTO concepts (profile_id, kind, slug) SELECT min(id), "
                               "'character', 'probe' FROM model_profiles WHERE maintained")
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
        await upgrade_0005(conn)
    finally:
        await conn.close()
    print("all migration checks passed")


asyncio.run(main())
