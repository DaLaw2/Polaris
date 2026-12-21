"""Search: tags, facets, similar, hybrid, one work and stats; rows only.

    POLARIS_TEST_DSN=postgresql://.../polaris_test python tests/test_search.py
"""
import asyncio
import inspect
import math

import asyncpg
from pgvector.asyncpg import register_vector

from _common import dsn, mat_matches, member, observed

DSN = dsn()

from polaris import state  # noqa: E402
from polaris.models.backends.base import RawScore  # noqa: E402
from polaris.observation import ingest  # noqa: E402
from polaris.search import api  # noqa: E402
from polaris.search.engine import SearchEngine  # noqa: E402
from polaris.shared.db import Store  # noqa: E402
from polaris.vocabulary.service import EntityManager  # noqa: E402

COLL = "st-test"
TAG = {"test": "search"}


def call(fn, **kw):
    """Call an endpoint directly, its Query defaults filled in."""
    return fn(**{n: getattr(p.default, "default", p.default)
                 for n, p in inspect.signature(fn).parameters.items()
                 if n not in kw}, **kw)


async def clean(conn):
    await mat_matches(conn)
    await conn.execute("DELETE FROM works WHERE content_key LIKE 'st-test:%'")
    await conn.execute("DELETE FROM scan_runs WHERE params @> $1::jsonb", '{"test": "search"}')
    await conn.execute(
        "DELETE FROM model_profile_members WHERE model_version_id IN "
        "(SELECT id FROM model_versions WHERE backend = 'fake')")
    await conn.execute("DELETE FROM collections WHERE name = $1", COLL)
    await conn.execute("DELETE FROM hidden_tags WHERE tag = 'st-red'")


def names(results):
    return [r.work.folder_name for r in results]


async def main():
    await state.store.connect()
    state.entity_mgr = EntityManager(state.store)
    await state.entity_mgr.init_schema()
    state.engine = SearchEngine(state.store, vocabulary=state.entity_mgr)
    try:
        async with state.store.acquire() as conn:
            await clean(conn)
            before = (await api.stats())["total_works"]
            await conn.execute("INSERT INTO collections (name, root, searchable, profile_id) "
                               "VALUES ($1, '/st-test', TRUE, (SELECT min(id) FROM model_profiles WHERE maintained))", COLL)
            fake = await member(conn, "fake", ["general", "character", "embedding"])
            run = await ingest.begin_run(conn, TAG)
            for key, scores, vec in (
                    ("a", [RawScore("general", "st-red", 0.9),
                           RawScore("character", "st-hero", 0.9)], [1, 0, 0, 0]),
                    ("b", [RawScore("general", "st-red", 0.9),
                           RawScore("general", "st-blue", 0.9)], [0.9, 0.1, 0, 0]),
                    ("c", [RawScore("general", "st-blue", 0.9)], [0, 1, 0, 0])):
                obs = observed(key, scores, COLL)
                obs.scores[0]["fake"].embedding = [float(x) for x in vec]
                await ingest.record_observation(conn, run, obs, {"fake": fake})
            await ingest.finish_run(conn, run)
        a = f"/{COLL}/a"

        for q, mode, want in (("st-red", "AND", {"a", "b"}),
                              ("st-red st-blue", "AND", {"b"}),
                              ("st-red st-blue", "OR", {"a", "b", "c"})):
            got = await call(api.search, q=q, mode=mode, limit=50, collection=COLL)
            assert set(names(got)) == want, (q, mode, names(got))
        print("  ok  tag search ANDs and ORs")

        q = ["st-red", "st-red", "st-blue"]
        async with state.store.acquire() as conn:
            n = await conn.fetchval("SELECT count(*) FROM work_search WHERE collection = $1", COLL)
            conf = {(r["folder_name"], r["tag"]): r["confidence"] for r in await conn.fetch(
                "SELECT w.folder_name, et.tag, et.confidence FROM effective_tags et "
                "JOIN works_effective w ON w.id = et.work_id WHERE w.collection = $1", COLL)}
        df = {t: sum(1 for (_, tag) in conf if tag == t) for t in q}
        w = [math.log(1 + n / (1 + df[t])) for t in q]
        w = [x / sum(w) for x in w]
        got = await state.engine.search_tags(q, mode="OR", collection=COLL)
        for r in got:
            want = sum(x * conf.get((r.work.folder_name, t), 0) for t, x in zip(q, w))
            assert math.isclose(r.score, want, rel_tol=1e-6), (r.work.folder_name, r.score, want)
        print("  ok  a tag named twice weighs twice, as the score formula sums it")

        small = Store(DSN)
        small._pool = await asyncpg.create_pool(DSN, min_size=1, max_size=2,
                                                init=register_vector)
        try:
            engine = SearchEngine(small, vocabulary=state.entity_mgr)
            await asyncio.wait_for(asyncio.gather(*(
                engine.search_tags(["st-red"], collection=COLL) if i % 2 else
                engine.search_faceted(tags=["st-red"], collection=COLL)
                for i in range(10))), 30)
        finally:
            await small.close()
        print("  ok  ten searches finish on a pool of two connections")

        out = await call(api.search_faceted, q="st-red", exclude="st-blue",
                         collection=COLL)
        assert names(out["results"]) == ["a"] and out["total"] == 1, out
        out = await call(api.search_faceted, character="st-hero", collection=COLL)
        assert names(out["results"]) == ["a"], out
        out = await call(api.search_faceted, collection=COLL)
        general = {f["value"]: f["count"] for f in out["facets"]["general"]}
        assert general == {"st-red": 2, "st-blue": 2}, general
        assert out["facets"]["collection"] == [{"value": COLL, "count": 3}]
        assert {f["value"] for f in out["facets"]["character"]} == {"st-hero"}
        print("  ok  faceted search filters, excludes and counts facets")

        paged = await call(api.search_faceted, collection=COLL, offset=1)
        assert paged["facets"] is out["facets"] and names(paged["results"]) == names(out["results"])[1:]
        async with state.store.acquire() as conn:
            await conn.execute("INSERT INTO hidden_tags (profile_id, tag) SELECT profile_id, "
                               "'st-red' FROM collections WHERE name = $1", COLL)
        after = await call(api.search_faceted, collection=COLL)
        assert {f["value"] for f in after["facets"]["general"]} == {"st-blue"}, after["facets"]
        async with state.store.acquire() as conn:
            await conn.execute("DELETE FROM hidden_tags WHERE tag = 'st-red'")
        print("  ok  paging reuses the facets; a write counts them again")

        async with state.store.acquire() as conn:
            for key, title in (("a", "Sensei Notes"), ("b", "Suihei Sen"),
                               ("c", "水平線 50%_off")):
                await conn.execute(
                    "UPDATE derived.work_search SET title = $2 "
                    "WHERE folder_path = $1", f"/{COLL}/{key}", title)
        for q in ("sensei", "sen", "Notes"):
            out = await call(api.search_faceted, q=q, collection=COLL)
            assert out["total"] == 0, (q, names(out["results"]))
        for title, want in (("sen", ["b"]), ("SENSEI", ["a"]), ("水平", ["c"]),
                            ("50%_off", ["c"]), ("%", ["c"]), ("_", ["c"]),
                            ("sensei notes", ["a"]), ("ei No", []), ("ns", [])):
            out = await call(api.search_faceted, title=title, collection=COLL)
            assert sorted(names(out["results"])) == want, (title, names(out["results"]))
        print("  ok  tag terms never match names; names match whole Latin words, "
              "CJK substrings and literal wildcards")

        out = await call(api.similar, path=a, collection=COLL)
        near = out["results"]
        assert names(near) == ["a", "b", "c"] and near[1].score > near[2].score, near
        assert out["total"] == 3, out["total"]
        assert await call(api.similar, path="/nowhere", collection=COLL) == {
            "results": [], "total": 0}
        out = await call(api.hybrid, q="st-blue", similar_to=a, collection=COLL)
        assert names(out["results"]) == ["b", "c"] and out["total"] == 2, out
        out = await state.engine.search_similar(
            reference_embedding=[1.0, 0, 0, 0], collection=COLL)
        assert names(out["results"]) == ["a", "b", "c"] and out["total"] == 3, out
        assert await state.engine.search_similar(
            reference_embedding=[1.0, 0, 0], collection=COLL) == {"results": [], "total": 0}
        print("  ok  similar ranks by vector with the reference first; hybrid filters then ranks; "
              "a vector of another size finds nothing")

        work = await api.get_work(path=a)
        assert work.folder_name == "a" and work.collection == COLL, work
        assert set(work.general_tags) == {"st-red"} and set(work.character_tags) == {"st-hero"}
        assert await api.get_work(path="/nowhere") is None
        assert (await api.stats())["total_works"] == before + 3
        print("  ok  one work reads whole, a missing one is null, stats count it")
        print("all search checks passed")
    finally:
        async with state.store.acquire() as conn:
            await clean(conn)
        await state.store.close()


asyncio.run(main())
