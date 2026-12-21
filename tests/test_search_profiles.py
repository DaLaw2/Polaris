"""Search scoped to a model profile: two collections bound to two profiles.

    POLARIS_TEST_DSN=postgresql://.../polaris_test python tests/test_search_profiles.py
"""
import asyncio
import inspect

from _common import dsn, mat_matches, observed, refused, run_derives

DSN = dsn()

from polaris import state  # noqa: E402
from polaris.jobs import api as jobs_api  # noqa: E402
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
    await conn.execute("DELETE FROM work_claims WHERE work_id IN "
                       "(SELECT id FROM works WHERE content_key LIKE 'sp-%')")
    await conn.execute("DELETE FROM works WHERE content_key LIKE 'sp-%'")
    await conn.execute("DELETE FROM scan_runs WHERE params @> $1::jsonb",
                       '{"test": "search-profiles"}')
    await conn.execute("DELETE FROM collections WHERE name = ANY($1::text[])", [C1, C2])
    for t in ("model_profile_roles", "model_profile_members"):
        await conn.execute(
            f"DELETE FROM {t} WHERE model_version_id IN "
            "(SELECT id FROM model_versions WHERE backend = ANY($1::text[]))", [B1, B2])
    await conn.execute("DELETE FROM scan_jobs WHERE kind = 'derive'")
    sp = "(SELECT id FROM concepts WHERE slug LIKE 'sp-%')"
    await conn.execute(f"DELETE FROM term_map WHERE concept_id IN {sp}")
    await conn.execute(f"DELETE FROM derived.work_model_claims WHERE concept_id IN {sp}")
    await conn.execute("DELETE FROM concepts WHERE slug LIKE 'sp-%'")
    await conn.execute("DELETE FROM hidden_tags WHERE tag LIKE 'sp-%'")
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


async def make(profile, kind, slug, *terms, search_only=True, zh=None):
    made = await vocab_api.create_concept(vocab_api.ConceptRequest(
        kind=kind, slug=slug, display_zh=zh, terms=list(terms),
        search_only=search_only), profile)
    return made["id"]


async def found(profile, **kw):
    out = await call(api.search_faceted, profile=profile, **kw)
    return sorted(names(out["results"]))


async def artists(ids):
    async with state.store.acquire() as conn:
        return [await conn.fetchval("SELECT artist FROM work_search WHERE id = $1", ids[k])
                for k in ("a", "x")]


async def same_artist(ids, p1, p2):
    mine = await make(p1, "artist", "sp-artist", zh="甲")
    theirs = await make(p2, "artist", "sp-artist", zh="乙")
    assert mine != theirs
    claim = vocab_api.ClaimRequest
    for key in ("a", "x"):
        await vocab_api.add_work_claim(ids[key], claim(field="artist", value="SP-Artist"))
    for p, coll, key, zh in ((p1, C1, "a", "甲"), (p2, C2, "x", "乙")):
        out = (await call(api.search_faceted, artist="sp-artist", profile=p))["results"]
        assert [(r.work.folder_name, r.work.artist_display) for r in out] == [(key, zh)], out
        assert (await api.get_work(path=f"/{coll}/{key}")).artist_display == zh
        listed = {c["slug"]: c["display"] for c in await vocab_api.list_concepts("artist", p)}
        assert listed["sp-artist"] == zh, listed
    print("  ok  one artist name is two concepts, each shown under its own profile")

    await make(p2, "artist", "sp-artist", "sp-alias")
    assert await found(p2, artist="sp-alias") == ["x"]
    assert await found(p1, artist="sp-alias") == []
    assert names(await state.engine.search_tags(["sp-alias"], profile=p2)) == ["x"]
    assert await state.engine.search_tags(["sp-alias"], profile=p1) == []
    mgr = state.entity_mgr
    assert mgr.resolve_filter(p2, "SP-Alias") == ("artist", "sp-artist")
    assert mgr.resolve_filter(p1, "sp-alias") is mgr.resolve_filter(32000, "sp-alias") is None
    assert (await vocab_api.lookup_term("sp-alias", None, p1))["mappings"] == []
    assert await vocab_api.resolve_name("sp-alias", None, p1) == {"error": "not found"}
    lang = await make(p2, "language", "sp-lang", "sp-lang-alias")
    for p in (p1, p2):
        assert mgr.resolve_filter(p, "sp-lang-alias") == ("language", "sp-lang")
        assert lang in {c["id"] for c in await vocab_api.list_concepts("language", p)}
    print("  ok  an alias widens one profile's search only; a language is everyone's")

    await run_derives()
    third = await make(p1, "artist", "sp-third")
    out = await vocab_api.edit_concept(theirs, vocab_api.ConceptEdit(slug="sp-third"))
    assert out["works"] == 1, out
    assert set(await run_derives()) == {p2}
    assert await artists(ids) == ["sp-artist", "sp-third"]
    await refused(vocab_api.edit_concept(mine, vocab_api.ConceptEdit(slug="SP-Third")),
                  409, "concept_exists")
    series = await make(p2, "series", "sp-series")
    target = await make(p2, "artist", "sp-target")
    for bad in (vocab_api.merge_concept(mine, vocab_api.MergeRequest(into=target)),
                vocab_api.edit_concept(mine, vocab_api.ConceptEdit(parent_id=series)),
                vocab_api.add_work_claim(ids["a"], claim(field="artist", concept_id=theirs))):
        await refused(bad, 409, "concept_profile_mismatch")
    await vocab_api.merge_concept(theirs, vocab_api.MergeRequest(into=target))
    assert set(await run_derives()) == {p2}
    assert await artists(ids) == ["sp-artist", "sp-target"]
    assert await found(p2, artist="sp-third") == ["x"]
    assert await found(p1, artist="sp-third") == []
    kept = {c["id"] for c in await vocab_api.list_concepts("artist", p1)}
    assert {mine, third} <= kept and not {theirs, target} & kept, kept
    print("  ok  renames and merges stay in their profile; crossing over is refused")


async def own_tags(ids, p1, p2):
    def general(facets):
        return {f["value"]: f["count"] for f in facets["general"] if f["value"].startswith("sp-")}

    await run_derives()
    await make(p1, "tag", "sp-colour", "sp-red", "sp-green", search_only=False)
    assert set(await run_derives()) == {p1}
    mgr = state.entity_mgr
    assert set(mgr.expand_synonyms(p1, "sp-red")) == {"sp-red", "sp-colour", "sp-green"}
    assert mgr.expand_synonyms(p2, "sp-red") == ["sp-red"]
    assert await found(p1, q="sp-green") == ["a", "b"]
    assert await found(p2, q="sp-green") == ["x", "y", "z"]
    assert await found(p2, q="sp-red") == []
    assert general((await call(api.search_faceted, profile=p1))["facets"]) == {"sp-colour": 2}
    assert general((await call(api.search_faceted, profile=p2))["facets"]) == {"sp-green": 3}
    suggested = {p: {r["value"] for r in await call(vocab_api.vocabulary, profile=p)}
                 for p in (p1, p2)}
    assert "sp-colour" in suggested[p1] and "sp-green" not in suggested[p1]
    assert "sp-green" in suggested[p2] and "sp-colour" not in suggested[p2]
    print("  ok  synonyms, the general facet and suggestions follow the profile's own tags")

    def unplaced(p):
        return call(vocab_api.unplaced_terms, category="general", kind="tag", profile=p)
    assert [t["tag"] for t in (await unplaced(p2))["tags"]] == ["sp-green"]
    assert not any(t["tag"].startswith("sp-") for t in (await unplaced(p1))["tags"])
    before = await jobs_api.overview(p1)
    placed = await vocab_api.place_unplaced(category="general", kind="tag", profile=p2)
    assert placed["placed"] == 1 and placed["works"] == 3, placed
    assert set(await run_derives()) == {p2}
    assert (await unplaced(p2))["total"] == 0
    for kind, slug in (("character", "sp-hero"), ("artist", "sp-clash-artist")):
        await make(p2, kind, slug, "sp-clash", search_only=False)
    assert [c["term"] for c in await vocab_api.term_conflicts(p2)] == ["sp-clash"]
    assert "sp-clash" not in {c["term"] for c in await vocab_api.term_conflicts(p1)}
    after = await jobs_api.overview(p2)
    assert (after["conflicts"], after["characters_without_series"], after["unplaced"],
            after["untyped_works"]) == (1, 1, 0, 3), after
    mine = await jobs_api.overview(p1)
    assert {k: v for k, v in mine.items() if k != "jobs"} == {
        k: v for k, v in before.items() if k != "jobs"}, (before, mine)
    print("  ok  unplaced words, conflicts and the overview count one profile")

    theirs = await api.stats(p2)
    assert theirs["total_works"] == 3 and theirs["top_tags"] == {"sp-green": 3}, theirs
    assert "sp-green" not in (await api.stats(p1))["top_tags"]
    assert (await call(vocab_api.list_works, profile=p2))["total"] == 3
    assert (await call(vocab_api.list_works, profile=p1, q="/sp-"))["total"] == 2

    for tag in ("sp-red", "sp-green"):
        await vocab_api.hide_tag(tag, p2)
    assert await vocab_api.list_hidden_tags(p2) == [{"tag": "sp-green"}, {"tag": "sp-red"}]
    assert not {"sp-red", "sp-green"} & {t["tag"] for t in await vocab_api.list_hidden_tags(p1)}
    assert "sp-red" in (await vocab_api.get_visible_tags(path=f"/{C1}/a"))["general"]
    assert (await vocab_api.get_visible_tags(path=f"/{C2}/x"))["general"] == {}
    for p, tag, shown in ((p1, "sp-red", True), (p2, "sp-green", False)):
        rows = {t["tag"]: t for t in await call(vocab_api.all_tags, limit=20000, profile=p)}
        assert rows[tag]["visible"] is shown, rows[tag]
        assert len({"sp-red", "sp-green"} & rows.keys()) == 1, rows
        model = next(f for f in (await vocab_api.work_claims(ids["a" if shown else "x"]))["fields"]
                     if f["field"] == "tag")["model"]
        assert [(v["slug"], v["visible"]) for v in model] == [(tag, shown)], model
    assert (await api.stats(p2))["top_tags"] == {}
    print("  ok  stats, the work list and hidden tags are per profile")

    for call_ in (vocab_api.list_concepts("artist", 99999), jobs_api.overview(99999),
                  api.stats(99999), vocab_api.hide_tag("sp-red", 99999)):
        await refused(call_, 404, "profile_not_found")
    print("  ok  an unknown profile is refused")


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

        await same_artist(ids, p1, p2)
        await own_tags(ids, p1, p2)
        print("all search profile checks passed")
    finally:
        async with state.store.acquire() as conn:
            await clean(conn)
        await state.store.close()


asyncio.run(main())
