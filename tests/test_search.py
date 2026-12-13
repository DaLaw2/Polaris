"""Search: tags, facets, similar, hybrid, one work and stats; rows only.

    POLARIS_TEST_DSN=postgresql://.../polaris_test python tests/test_search.py
"""
import asyncio
import inspect

from _common import dsn, member, observed

DSN = dsn()

from polaris import state  # noqa: E402
from polaris.models.backends.base import RawScore  # noqa: E402
from polaris.observation import ingest  # noqa: E402
from polaris.search import api  # noqa: E402
from polaris.search.engine import SearchEngine  # noqa: E402
from polaris.vocabulary.service import EntityManager  # noqa: E402

COLL = "st-test"
TAG = {"test": "search"}


def call(fn, **kw):
    """Call an endpoint directly, its Query defaults filled in."""
    return fn(**{n: getattr(p.default, "default", p.default)
                 for n, p in inspect.signature(fn).parameters.items()
                 if n not in kw}, **kw)


async def clean(conn):
    await conn.execute("DELETE FROM works WHERE content_key LIKE 'st-test:%'")
    await conn.execute("DELETE FROM scan_runs WHERE params @> $1::jsonb", '{"test": "search"}')
    await conn.execute(
        "DELETE FROM model_profile_members WHERE model_version_id IN "
        "(SELECT id FROM model_versions WHERE backend = 'fake')")
    await conn.execute("DELETE FROM collections WHERE name = $1", COLL)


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
        print("  ok  similar ranks by vector with the reference first; hybrid filters then ranks")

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
