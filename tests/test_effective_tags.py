"""effective_tags is a table kept equal to the view it replaces, and the
data version moves with searchable data, not with worker heartbeats.

    POLARIS_TEST_DSN=postgresql://.../polaris_test python tests/test_effective_tags.py
"""
import asyncio

from _common import dsn, mat_matches, member, observed

DSN = dsn()

from polaris import state  # noqa: E402
from polaris.jobs import worker  # noqa: E402
from polaris.models.backends.base import RawScore  # noqa: E402
from polaris.observation import ingest  # noqa: E402
from polaris.search import near  # noqa: E402
from polaris.shared import schema  # noqa: E402
from polaris.shared.db import data_version  # noqa: E402
from polaris.vocabulary import api  # noqa: E402

COLL, MOVED = "et-test", "et-test-moved"
TAG = {"test": "effective-tags"}


async def clean(conn):
    await mat_matches(conn)
    await conn.execute("DELETE FROM scan_jobs WHERE path = '/et-test'")
    await conn.execute("DELETE FROM work_claims WHERE work_id IN "
                       "(SELECT id FROM works WHERE content_key LIKE 'et-test%')")
    await conn.execute("DELETE FROM works WHERE content_key LIKE 'et-test%'")
    await conn.execute("DELETE FROM scan_runs WHERE params @> $1::jsonb", '{"test": "effective-tags"}')
    await conn.execute("DELETE FROM term_map WHERE term LIKE 'et-%'")
    await conn.execute("DELETE FROM concepts WHERE slug LIKE 'et-%'")
    await conn.execute("DELETE FROM hidden_tags WHERE tag LIKE 'et-%'")
    await conn.execute("DELETE FROM model_profile_members WHERE model_version_id IN "
                       "(SELECT id FROM model_versions WHERE backend = 'fake')")
    await conn.execute("DELETE FROM collections WHERE name = ANY($1::text[])", [COLL, MOVED])
    await conn.execute("DELETE FROM model_profiles WHERE name = 'et-other'")


async def tags(conn, wid):
    return {(r["category"], r["tag"]) for r in await conn.fetch(
        "SELECT category, tag FROM effective_tags WHERE work_id = $1", wid)}


async def moves(conn, sql, *args) -> None:
    """The statement changes the data version and leaves the table equal to
    the live view."""
    before = await data_version(conn)
    await conn.execute(sql, *args)
    assert await data_version(conn) == before + 1, sql
    await mat_matches(conn)


async def main():
    await state.store.connect()
    try:
        async with state.store.acquire() as conn:
            await clean(conn)
            await conn.execute("INSERT INTO collections (name, root, searchable, profile_id) "
                               "VALUES ($1, '/et-test', TRUE, (SELECT min(id) FROM model_profiles "
                               "WHERE maintained))", COLL)
            fake = await member(conn, "fake", ["general", "character", "embedding"])
            before = await data_version(conn)
            run = await ingest.begin_run(conn, TAG)
            ids = {}
            for key, scores, vec in (
                    ("a", [RawScore("general", "et-red", 0.9),
                           RawScore("character", "et-hero", 0.9)], [1, 0, 0, 0]),
                    ("b", [RawScore("general", "et-red", 0.9),
                           RawScore("general", "et-blue", 0.9)], [1, 0.01, 0, 0])):
                obs = observed(key, scores, COLL)
                obs.scores[0]["fake"].embedding = [float(x) for x in vec]
                ids[key] = await ingest.record_observation(conn, run, obs, {"fake": fake})
            await ingest.finish_run(conn, run)
            a, b = ids["a"], ids["b"]
            assert await data_version(conn) > before
            assert await tags(conn, b) == {("general", "et-red"), ("general", "et-blue")}
            await mat_matches(conn)
            print("  ok  a derive fills the table and moves the data version")

            job = await worker.enqueue(conn, "scan", collection=COLL, path="/et-test",
                                       model_profile_id=await conn.fetchval(
                                           "SELECT profile_id FROM collections WHERE name = $1", COLL))
            await conn.execute("INSERT INTO scan_workers (id) VALUES ('et-worker')")
            before = await data_version(conn)
            await worker.beat(conn, job, done=1, total=2, current_path="/et-test/a")
            await worker.seen(conn, "et-worker")
            assert await data_version(conn) == before
            await conn.execute("DELETE FROM scan_workers WHERE id = 'et-worker'")
            print("  ok  a worker's heartbeat leaves the data version alone")

            was = await conn.fetchval("SELECT profile_id FROM collections WHERE name = $1", COLL)
            blue = await conn.fetchval("INSERT INTO concepts (profile_id, kind, slug) "
                                       "VALUES ($1, 'tag', 'et-cobalt') RETURNING id", was)
            await moves(conn, "INSERT INTO term_map (term, concept_id) VALUES ('et-blue', $1)", blue)
            await moves(conn, "INSERT INTO work_claims (work_id, field, concept_id, negated) "
                              "VALUES ($1, 'tag', $2, TRUE)", b, blue)
            assert await tags(conn, b) == {("general", "et-red")}
            await moves(conn, "DELETE FROM term_map WHERE term = 'et-blue'")
            assert ("general", "et-blue") in await tags(conn, b)
            await moves(conn, "UPDATE concepts SET slug = 'et-blue' WHERE id = $1", blue)
            assert await tags(conn, b) == {("general", "et-red")}
            star = await conn.fetchval("INSERT INTO concepts (profile_id, kind, slug) "
                                       "VALUES ($1, 'tag', 'et-star') RETURNING id", was)
            rows = ("SELECT tag, xmin::text FROM derived.effective_tags "
                    "WHERE work_id = $1 AND tag <> 'et-star' ORDER BY tag")
            kept = await conn.fetch(rows, a)
            await moves(conn, "INSERT INTO work_claims (work_id, field, concept_id) "
                              "VALUES ($1, 'tag', $2)", a, star)
            assert ("general", "et-star") in await tags(conn, a)
            assert await conn.fetch(rows, a) == kept
            await moves(conn, "UPDATE concepts SET slug = 'et-sun' WHERE id = $1", star)
            assert ("general", "et-sun") in await tags(conn, a)
            await moves(conn, "DELETE FROM work_claims WHERE work_id = $1 AND concept_id = $2",
                        a, star)
            print("  ok  claims, terms and concept renames keep the table equal to the view; "
                  "a refresh leaves unchanged rows alone")

            laid = ("SELECT array_agg(xmin::text ORDER BY tgname) FROM pg_trigger "
                    "WHERE tgname LIKE '%effective_tags%' OR tgname LIKE '%change_mark%'")
            first = await conn.fetchval(laid)
            await schema.init_schema(conn)
            assert await conn.fetchval(laid) == first
            await conn.execute("COMMENT ON FUNCTION derived.change_marks_commit() IS 'stale'")
            await schema.init_schema(conn)
            assert await conn.fetchval(laid) != first
            print("  ok  a boot lays the triggers again only when their text changed")

            other = await conn.fetchval("INSERT INTO model_profiles (name, maintained) "
                                        "VALUES ('et-other', TRUE) RETURNING id")
            stored = ("SELECT DISTINCT profile_id FROM derived.effective_tags "
                      "WHERE work_id = $1")
            await moves(conn, "INSERT INTO work_claims (work_id, field, concept_id) "
                              "VALUES ($1, 'tag', $2)", a, star)
            assert await conn.fetchval(stored, a) == was
            await moves(conn, "UPDATE collections SET profile_id = $2 WHERE name = $1", COLL, other)
            assert await tags(conn, a) == {("general", "et-sun")}
            assert await conn.fetchval(stored, a) == other
            await moves(conn, "UPDATE collections SET profile_id = $2 WHERE name = $1", COLL, was)
            await moves(conn, "DELETE FROM work_claims WHERE work_id = $1 AND concept_id = $2",
                        a, star)
            assert await tags(conn, a) == {("general", "et-red"), ("character", "et-hero")}
            async with conn.transaction():
                await conn.execute("UPDATE collections SET name = $2 WHERE name = $1", COLL, MOVED)
                await conn.execute("UPDATE derived.work_search SET collection = $2 "
                                   "WHERE collection = $1", COLL, MOVED)
            await mat_matches(conn)
            assert await tags(conn, a) == {("general", "et-red"), ("character", "et-hero")}
            async with conn.transaction():
                await conn.execute("UPDATE collections SET name = $2 WHERE name = $1", MOVED, COLL)
                await conn.execute("UPDATE derived.work_search SET collection = $2 "
                                   "WHERE collection = $1", MOVED, COLL)
            unmoved = await conn.fetch("SELECT xmin::text FROM derived.effective_tags "
                                       "WHERE work_id = $1 ORDER BY tag", a)
            await moves(conn, "UPDATE collections SET ordinal = ordinal + 1 WHERE name = $1", COLL)
            assert await conn.fetch("SELECT xmin::text FROM derived.effective_tags "
                                    "WHERE work_id = $1 ORDER BY tag", a) == unmoved
            print("  ok  rebinding or renaming a collection follows; reordering rewrites nothing")

            hide = "INSERT INTO hidden_tags (profile_id, tag) VALUES ($1, 'et-red')"
            await moves(conn, hide, other)
            assert await conn.fetchval("SELECT bool_and(visible) FROM effective_tags "
                                       "WHERE tag = 'et-red'")
            await moves(conn, hide, was)
            assert not await conn.fetchval("SELECT bool_or(visible) FROM effective_tags "
                                           "WHERE tag = 'et-red'")
            assert await conn.fetch("SELECT xmin::text FROM derived.effective_tags "
                                    "WHERE work_id = $1 ORDER BY tag", a) == unmoved
            print("  ok  hiding a tag changes visible in its own profile only, without "
                  "rewriting the table")

            first = await api.vocabulary(collection=COLL, profile=None)
            assert await api.vocabulary(collection=COLL, profile=None) is first
            groups = await near.groups(conn, 0.5)
            assert await near.groups(conn, 0.5) is groups
            await moves(conn, "DELETE FROM hidden_tags WHERE tag = 'et-red'")
            again = await api.vocabulary(collection=COLL, profile=None)
            assert again is not first and "et-red" in {r["value"] for r in again}
            assert await near.groups(conn, 0.5) is not groups
            print("  ok  the vocabulary and near-duplicate caches are kept until the "
                  "version moves")
    finally:
        async with state.store.acquire() as conn:
            await clean(conn)
        await state.store.close()
    print("all effective_tags checks passed")


if __name__ == "__main__":
    asyncio.run(main())
