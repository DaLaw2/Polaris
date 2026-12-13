"""Search scoped to a model profile: two collections bound to two profiles.

    POLARIS_TEST_DSN=postgresql://.../polaris_test python tests/test_search_profiles.py
"""
import asyncio
import inspect

from _common import dsn, mat_matches, observed

DSN = dsn()

from polaris import state  # noqa: E402
from polaris.models import profiles  # noqa: E402
from polaris.models.backends.base import RawScore  # noqa: E402
from polaris.observation import ingest  # noqa: E402
from polaris.search import api, near  # noqa: E402
from polaris.search.engine import SearchEngine  # noqa: E402
from polaris.shared import tuning  # noqa: E402
from polaris.vocabulary import api as vocab_api  # noqa: E402
from polaris.vocabulary.service import EntityManager  # noqa: E402

C1, C2 = "sp-one", "sp-two"
B1, B2 = "spf-one", "spf-two"
OTHER = "sp-test-profile"
TAG = {"test": "search-profiles"}


def call(fn, **kw):
    """Call an endpoint directly, its Query defaults filled in."""
    return fn(**{n: getattr(p.default, "default", p.default)
                 for n, p in inspect.signature(fn).parameters.items()
                 if n not in kw}, **kw)


async def clean(conn):
    await mat_matches(conn)
    await conn.execute("DELETE FROM works WHERE content_key LIKE 'sp-%'")
    await conn.execute("DELETE FROM scan_runs WHERE params @> $1::jsonb",
                       '{"test": "search-profiles"}')
    await conn.execute("DELETE FROM collections WHERE name = ANY($1::text[])", [C1, C2])
    for t in ("model_profile_roles", "model_profile_members"):
        await conn.execute(
            f"DELETE FROM {t} WHERE model_version_id IN "
            "(SELECT id FROM model_versions WHERE backend = ANY($1::text[]))", [B1, B2])
    await conn.execute("DELETE FROM model_profiles WHERE name = $1", OTHER)


async def bind(conn, profile, backend):
    version = await profiles.model_version(conn, backend)
    await conn.execute("INSERT INTO model_profile_members (profile_id, model_version_id, rank) "
                       "VALUES ($1, $2, 1)", profile, version)
    for role in ("general", "embedding"):
        await conn.execute("INSERT INTO model_profile_roles (profile_id, model_version_id, role) "
                           "VALUES ($1, $2, $3)", profile, version, role)
    return version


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
            p1 = await conn.fetchval("SELECT min(id) FROM model_profiles WHERE maintained")
            p2 = await conn.fetchval("INSERT INTO model_profiles (name, maintained) "
                                     "VALUES ($1, TRUE) RETURNING id", OTHER)
            for name, value in tuning.PROFILE_PARAMS.items():
                await tuning.set_param(conn, name, value, p2)
            v1, v2 = await bind(conn, p1, B1), await bind(conn, p2, B2)
            await conn.execute(
                "INSERT INTO collections (name, root, searchable, profile_id, ordinal) "
                "VALUES ($1, '/sp-one', TRUE, $2, -1000), ($3, '/sp-two', TRUE, $4, 1000)",
                C1, p1, C2, p2)
            run = await ingest.begin_run(conn, TAG)
            works = (
                (C1, "a", {B1: [1, 0, 0, 0]}), (C1, "b", {B1: [0.9, 0.1, 0, 0]}),
                (C2, "x", {B1: [1, 0, 0, 0], B2: [1, 0, 0, 0]}),
                (C2, "z", {B2: [0.9, 0.1, 0, 0]}), (C2, "y", {B2: [0, 1, 0, 0]}))
            for coll, key, vecs in works:
                tag = "sp-red" if coll == C1 else "sp-green"
                obs = observed(key, {b: [RawScore("general", tag, 0.9)] for b in vecs}, coll)
                for b, vec in vecs.items():
                    obs.scores[0][b].embedding = [float(v) for v in vec]
                await ingest.record_observation(conn, run, obs, {B1: v1, B2: v2})
            await ingest.finish_run(conn, run)
            assert await profiles.profile_for(conn) == p1
            assert await profiles.embedding_version(conn, p2) == v2

        default = await call(api.search_faceted)
        own = await call(api.search_faceted, profile=p1)
        assert sorted(names(default["results"])) == ["a", "b"] and default["total"] == 2, default
        assert (names(default["results"]), default["total"], default["facets"]) == (
            names(own["results"]), own["total"], own["facets"])
        assert default["facets"]["collection"] == [{"value": C1, "count": 2}]
        other = await call(api.search_faceted, profile=p2)
        assert sorted(names(other["results"])) == ["x", "y", "z"] and other["total"] == 3
        assert other["facets"]["collection"] == [{"value": C2, "count": 3}]
        print("  ok  a profile searches its own collections; none is the default one")

        out = await call(api.search_faceted, profile=p1, collection=C2)
        assert out["results"] == [] and out["total"] == 0, out
        assert out["facets"]["collection"] == [{"value": C1, "count": 2}], out["facets"]
        out = await call(api.search_faceted, profile=p2, collection="all")
        assert sorted(names(out["results"])) == ["x", "y", "z"], out
        print("  ok  a collection outside the profile finds nothing; 'all' is the profile's")

        out = await call(api.similar, path=f"/{C1}/a")
        assert names(out["results"]) == ["a", "b"] and out["total"] == 2, out
        out = await call(api.similar, path=f"/{C2}/x", profile=p2)
        assert names(out["results"]) == ["x", "z", "y"] and out["total"] == 3, out
        assert await call(api.similar, path=f"/{C2}/x") == {"results": [], "total": 0}
        out = await call(api.hybrid, q="sp-red", similar_to=f"/{C2}/x", profile=p1)
        assert sorted(names(out["results"])) == ["a", "b"], out
        assert all(r.score == 0 for r in out["results"]), out
        out = await call(api.hybrid, q="sp-green", similar_to=f"/{C2}/x", profile=p2)
        assert names(out["results"]) == ["x", "z", "y"], out
        print("  ok  similar uses the profile's embedding; a reference outside it ranks nothing")

        def tags(rows):
            return {r["value"]: r["works"] for r in rows if r["category"] == "general"
                    and r["value"].startswith("sp-")}
        assert tags(await call(vocab_api.vocabulary)) == {"sp-red": 2}
        assert tags(await call(vocab_api.vocabulary, profile=p1)) == {"sp-red": 2}
        assert tags(await call(vocab_api.vocabulary, profile=p2)) == {"sp-green": 3}
        assert tags(await call(vocab_api.vocabulary, profile=p1, collection=C2)) == {}
        print("  ok  the vocabulary counts only the profile's works")

        async with state.store.acquire() as conn:
            ids = {r["folder_name"]: r["id"] for r in await conn.fetch(
                "SELECT id, folder_name FROM work_search WHERE collection = ANY($1::text[])",
                [C1, C2])}
            near._cache.clear()
            mine = {k: [m for m, _ in v] for k, v in (await near.groups(conn, 0.99)).items()}
            assert mine == {ids["a"]: [ids["b"]]}, mine
            theirs = {k: [m for m, _ in v]
                      for k, v in (await near.groups(conn, 0.99, p2)).items()}
            assert theirs == {ids["x"]: [ids["z"]]}, theirs
            assert {k[0] for k in near._cache} == {p1, p2}
            first = await near.groups(conn, 0.99)
            assert await near.groups(conn, 0.99) is first
            await conn.execute("UPDATE collections SET ordinal = ordinal WHERE name = $1", C1)
            again = await near.groups(conn, 0.99)
            assert again is not first and again == first
        out = await call(api.search_faceted, copies=True, near=0.99, profile=p2)
        assert names(out["results"]) == ["x"], out
        print("  ok  near-duplicate groups and their cache are per profile; a write recounts them")
        print("all search profile checks passed")
    finally:
        async with state.store.acquire() as conn:
            await clean(conn)
        await state.store.close()


asyncio.run(main())
