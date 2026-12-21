"""Derived rows follow every write, per model profile; rows only, no models.

    POLARIS_TEST_DSN=postgresql://.../polaris_test python tests/test_derive.py
"""
import asyncio
import json
import math

from _common import dsn, mat_matches, member, observed

DSN = dsn()

import asyncpg  # noqa: E402

from polaris import state  # noqa: E402
from polaris.catalog import identity  # noqa: E402
from polaris.derivation import derive  # noqa: E402
from polaris.shared import tuning  # noqa: E402
from polaris.models.backends.base import RawScore  # noqa: E402
from polaris.observation import ingest  # noqa: E402
from polaris.observation.domain import Measurement  # noqa: E402
from polaris.vocabulary import api as vocabulary_api  # noqa: E402
from polaris.vocabulary import terms  # noqa: E402
from polaris.vocabulary.service import EntityManager  # noqa: E402

COLL = "derive-test"
COLL2, OTHER = "derive-test2", "derive-test-other"
TAG = {"test": "test_derive"}
ROLES = ("general", "character", "copyright", "artist", "rating")


def seen(key, scores=None, **kw):
    return observed(key, scores, COLL, **kw)


async def clean(conn):
    await mat_matches(conn)
    ids = [r["id"] for r in await conn.fetch(
        "SELECT id FROM works WHERE content_key LIKE 'derive-test%:%'")]
    await conn.execute("DELETE FROM work_claims WHERE work_id = ANY($1::int[])", ids)
    await conn.execute("DELETE FROM works WHERE id = ANY($1::int[])", ids)
    await conn.execute("DELETE FROM scan_runs WHERE params @> $1::jsonb", json.dumps(TAG))
    await conn.execute("DELETE FROM term_map WHERE concept_id IN "
                       "(SELECT id FROM concepts WHERE slug LIKE 'derive-test%')")
    await conn.execute("UPDATE concepts SET parent_id = NULL WHERE slug LIKE 'derive-test%'")
    await conn.execute("DELETE FROM concepts WHERE slug LIKE 'derive-test%'")
    for table in ("model_profile_members", "derived.tag_thresholds"):
        await conn.execute(
            f"DELETE FROM {table} WHERE model_version_id IN "
            "(SELECT id FROM model_versions WHERE backend IN ('fake', 'fake2'))")
    await conn.execute("DELETE FROM collections WHERE name = ANY($1::text[])", [COLL, COLL2])
    await conn.execute("DELETE FROM model_profiles WHERE name = $1", OTHER)


async def tags(conn, work_id):
    return {(r["category"], r["tag"]) for r in await conn.fetch(
        "SELECT category, tag FROM effective_tags WHERE work_id = $1", work_id)}


async def runs(conn, work_id):
    return {r["run_id"] for r in await conn.fetch(
        "SELECT DISTINCT run_id FROM work_samples WHERE work_id = $1", work_id)}


async def snapshot(conn, ids):
    return [[tuple(r) for r in await conn.fetch(sql, ids)] for sql in (
        "SELECT * FROM work_tags WHERE work_id = ANY($1::int[]) ORDER BY work_id, category, tag",
        "SELECT * FROM work_model_claims WHERE work_id = ANY($1::int[]) ORDER BY 1, 2, 3",
        "SELECT * FROM work_search WHERE id = ANY($1::int[]) ORDER BY id")]


async def move(conn, work_id, coll):
    await conn.execute("UPDATE work_paths SET present = FALSE WHERE work_id = $1", work_id)
    await identity.record_path(conn, work_id, f"/{coll}/moved", coll)
    await derive.derive_works(conn, [work_id])


async def rehome(conn, work, home, other):
    """`work` leaves a collection of `other` for one of `home`, and returns."""
    series = await terms.concept(conn, other, "series", "derive-test-mv-series")
    char = await terms.concept(conn, other, "character", "derive-test-mv-char",
                               display_zh="mv", note="kept", parent_id=series)
    await terms.map_term(conn, "derive-test-mv-alias", char, search_only=True)
    named = await terms.concept(conn, other, "artist", "derive-test-mv-artist")
    known = await terms.concept(conn, home, "artist", "derive-test-mv-known")
    await terms.map_term(conn, "Derive-Test-MV-Artist", known)
    twice = await terms.concept(conn, other, "tag", "derive-test-mv-tag")
    ours = await terms.concept(conn, home, "tag", "derive-test-mv-tag")
    assert twice != ours
    lang = await terms.concept(conn, other, "language", "derive-test-lang")
    assert lang == await terms.concept(conn, home, "language", "derive-test-lang")
    assert await terms.find_concept(conn, home, "character", "derive-test-mv-char") is None
    assert [m["concept_id"] for m in await terms.lookup(
        conn, other, "derive-test-mv-alias")] == [char]
    assert await terms.lookup(conn, home, "derive-test-mv-alias") == []
    try:
        await terms.concept(conn, None, "artist", "derive-test-nobody")
        raise AssertionError("an artist was kept under no profile")
    except terms.TermError:
        pass
    print("  ok  a name is its own concept in each profile; the fixed choices are shared")

    old = await terms.claim(conn, work, "character", char, negated=True)
    await conn.execute("UPDATE work_claims SET created_at = '2020-01-01' WHERE id = $1", old)
    await terms.claim(conn, work, "artist", named)
    await terms.claim(conn, work, "language", lang)
    await terms.claim(conn, work, "tag", twice)
    kept = await terms.claim(conn, work, "tag", ours, negated=True)

    claims = ("SELECT id, field, concept_id, negated, created_at FROM work_claims "
              "WHERE work_id = $1 ORDER BY id")
    before = {r["id"]: r for r in await conn.fetch(claims, work)}
    await move(conn, work, COLL)
    after = await conn.fetch(claims, work)
    copy = await terms.find_concept(conn, home, "character", "derive-test-mv-char")
    assert {r["field"]: r["concept_id"] for r in after} == {
        "character": copy, "artist": known, "language": lang, "tag": ours}, after
    assert [r["id"] for r in after if r["field"] == "tag"] == [kept]
    for r in after:
        assert (r["negated"], r["created_at"]) == (
            before[r["id"]]["negated"], before[r["id"]]["created_at"]), r
    row = await conn.fetchrow(
        "SELECT c.profile_id, c.display_zh, c.note, p.profile_id AS parent_profile, "
        "p.slug AS parent FROM concepts c JOIN concepts p ON p.id = c.parent_id "
        "WHERE c.id = $1", copy)
    assert tuple(row) == (home, "mv", "kept", home, "derive-test-mv-series"), row
    assert [(m["concept_id"], m["search_only"]) for m in await terms.lookup(
        conn, home, "derive-test-mv-alias")] == [(copy, True)]
    await mat_matches(conn)
    print("  ok  a moved work's claims find their concept by slug or term in the new "
          "profile, or bring a copy with its terms and parent")

    count = await conn.fetchval("SELECT count(*) FROM concepts")
    await derive.derive_works(conn, [work])
    await derive.refresh_derived(conn, other, work_ids=[work])
    assert await conn.fetch(claims, work) == after
    await move(conn, work, COLL2)
    assert {r["field"]: r["concept_id"] for r in await conn.fetch(claims, work)} == {
        "character": char, "artist": await terms.find_concept(
            conn, other, "artist", "derive-test-mv-known"),
        "language": lang, "tag": twice}
    assert await conn.fetchval("SELECT count(*) FROM concepts") == count + 1
    await mat_matches(conn)
    print("  ok  deriving again changes no claim; moving back finds the concepts left there")


async def main():
    await state.store.connect()
    mgr = EntityManager(state.store)
    try:
        async with state.store.acquire() as conn:
            await clean(conn)
            await conn.execute("INSERT INTO collections (name, root, searchable, profile_id) "
                               "VALUES ($1, '/derive-test', FALSE, (SELECT min(id) FROM model_profiles WHERE maintained))", COLL)
            home = await conn.fetchval("SELECT profile_id FROM collections WHERE name = $1", COLL)
            fake = await member(conn, "fake", ROLES)
            series = "SELECT series FROM work_search WHERE id = $1"
            current = "SELECT run_id FROM work_search WHERE id = $1"

            r1 = await ingest.begin_run(conn, TAG)
            a = await ingest.record_observation(conn, r1, seen("a", [RawScore("general", "tag-x", 0.9)]))
            assert await tags(conn, a) == {("general", "tag-x")}
            r2 = await ingest.begin_run(conn, TAG)
            await ingest.record_observation(conn, r2, seen("a", [RawScore("general", "tag-y", 0.9)]))
            assert await tags(conn, a) == {("general", "tag-y")} and await runs(conn, a) == {r2}
            print("  ok  a rescan replaces the tags and deletes the earlier run")

            r3 = await ingest.begin_run(conn, TAG)
            await ingest.record_observation(conn, r3, seen("a"))
            assert await tags(conn, a) == {("general", "tag-y")}
            assert await runs(conn, a) == {r2, r3} and await conn.fetchval(current, a) == r2
            r4 = await ingest.begin_run(conn, TAG)
            await ingest.record_observation(conn, r4, seen(
                "a", samples=0, measurements=[Measurement("page_census", {"files": 3}, None)]))
            assert await conn.fetchval(current, a) == r4 and await runs(conn, a) == {r2}
            assert await tags(conn, a) == {("general", "tag-y")}
            assert await conn.fetchval("SELECT total_images FROM work_search WHERE id = $1", a) == 3
            print("  ok  an unscored run keeps the scored one; runs nothing cites are deleted")

            b = await ingest.record_observation(conn, r4, seen("b", [
                RawScore("general", "foo", 0.9), RawScore("character", "foo", 0.8),
                RawScore("general", "foo", 0.95)]))
            assert await conn.fetchval("SELECT count(*) FROM model_tags "
                                       "WHERE backend = 'fake' AND name = 'foo'") == 2
            top = await conn.fetchval("SELECT avg_score FROM work_tags WHERE work_id = $1 "
                                      "AND category = 'general' AND tag = 'foo'", b)
            assert math.isclose(top, 0.95, rel_tol=1e-6), top
            assert await tags(conn, b) == {("general", "foo"), ("character", "foo")}
            print("  ok  one name in two categories stays two tags; a repeat keeps the stronger")

            try:
                await ingest.record_observation(conn, r4, seen("c", [RawScore("general", "logit", 1.5)]))
                raise AssertionError("a score above 1 was stored")
            except asyncpg.CheckViolationError:
                pass
            assert not await conn.fetchval("SELECT count(*) FROM works "
                                           "WHERE content_key = 'derive-test:c'")
            print("  ok  a score outside 0..1 is refused and nothing of the work is written")

        removal = await mgr.add_work_override(work_id=b, action="remove",
                                              tag_category="general", original_tag="foo")
        await mgr.add_work_override(work_id=b, action="add", tag_category="general", new_tag="bar")
        async with state.store.acquire() as conn:
            assert await tags(conn, b) == {("character", "foo"), ("general", "bar")}
            assert await conn.fetchval("SELECT confidence FROM effective_tags "
                                       "WHERE work_id = $1 AND tag = 'bar'", b) == 1.0
            assert await conn.fetchval("SELECT freq_ratio FROM work_tags WHERE work_id = $1 "
                                       "AND category = 'general' AND tag = 'foo'", b) == 1.0
        await mgr.delete_work_override(removal)
        async with state.store.acquire() as conn:
            assert ("general", "foo") in await tags(conn, b)
            print("  ok  a correction shows at once and leaves the model's numbers alone")

            cid = await terms.concept(conn, home, "character", "derive-test-char")
            await terms.map_term(conn, "foo", cid)
            await derive.derive_works(conn, await derive.works_naming(conn, ["foo"], home))
            assert await conn.fetchval("SELECT count(*) FROM work_model_claims WHERE work_id = $1 "
                                       "AND field = 'character' AND concept_id = $2", b, cid) == 1
            aid = await terms.concept(conn, home, "artist", "derive-test-artist")
            await terms.map_term(conn, "foo", aid)
            await derive.derive_works(conn, [b])
            assert not await conn.fetchval("SELECT count(*) FROM work_model_claims "
                                           "WHERE work_id = $1 AND field = 'artist'", b)
            print("  ok  a mapped term re-derives its works; a general tag names no artist")

        negation = await mgr.add_work_override(work_id=b, action="remove",
                                               tag_category="character",
                                               original_tag="derive-test-char")
        async with state.store.acquire() as conn:
            assert ("character", "foo") not in await tags(conn, b)
            assert not await conn.fetchval("SELECT count(*) FROM work_claims_multi "
                                           "WHERE work_id = $1 AND field = 'character'", b)
        await mgr.delete_work_override(negation)
        other = await mgr.add_work_override(work_id=b, action="add", tag_category="character",
                                            new_tag="derive-test-other")
        async with state.store.acquire() as conn:
            assert ("character", "foo") in await tags(conn, b)
            oid = await conn.fetchval("SELECT id FROM concepts WHERE kind = 'character' "
                                      "AND slug = 'derive-test-other'")
            assert {r["concept_id"] for r in await conn.fetch(
                "SELECT concept_id FROM work_claims_multi WHERE work_id = $1 "
                "AND field = 'character'", b)} == {cid, oid}
            print("  ok  a negated character leaves tags and claims; a person's joins the model's")

            s1 = await terms.concept(conn, home, "series", "derive-test-series")
            s2 = await terms.concept(conn, home, "series", "derive-test-series2")
            for concept, parent, want in ((cid, s1, "derive-test-series"),
                                          (oid, s2, "derive-test-series2")):
                await conn.execute("UPDATE concepts SET parent_id = $2 WHERE id = $1",
                                   concept, parent)
                await derive.derive_works(conn, [b])
                assert await conn.fetchval(series, b) == want
        no_s2 = await mgr.add_work_override(work_id=b, action="remove", tag_category="copyright",
                                            original_tag="derive-test-series2")
        async with state.store.acquire() as conn:
            assert await conn.fetchval(series, b) == "derive-test-series"
        await mgr.delete_work_override(no_s2)
        await mgr.delete_work_override(other)
        async with state.store.acquire() as conn:
            assert await conn.fetchval(series, b) == "derive-test-series"
            print("  ok  a series follows the characters, a person's first; a negated one falls back")

            fake2 = await member(conn, "fake2", ["general"], yields=True)
            await conn.execute(
                "INSERT INTO derived.tag_thresholds (model_version_id, category, tag, "
                "threshold, source) VALUES ($1, 'general', 'shared', 0.99, 'test'), "
                "($1, 'character', 'only2', 0.99, 'test')", fake)
            r5 = await ingest.begin_run(conn, TAG)
            d = await ingest.record_observation(conn, r5, seen("d", {
                "fake": [RawScore("general", "mid", 0.9)],
                "fake2": [RawScore("general", "shared", 0.9),
                          RawScore("general", "only2", 0.9)]}), {"fake": fake, "fake2": fake2})
            assert await tags(conn, d) == {("general", "mid"), ("general", "only2")}
            await conn.execute("UPDATE model_profile_roles SET yields = FALSE "
                               "WHERE model_version_id = $1", fake2)
            await derive.derive_works(conn, [d])
            assert ("general", "shared") in await tags(conn, d)
            print("  ok  a yielding member gives way only where another publishes in the category")

            for cutoff, present in ((0.95, False), (None, True)):
                await conn.execute("UPDATE model_profile_roles SET score_cutoff = $2 "
                                   "WHERE model_version_id = $1 AND role = 'general'",
                                   fake, cutoff)
                await derive.derive_works(conn, [d])
                assert (("general", "mid") in await tags(conn, d)) == present
            print("  ok  a role's score cutoff outranks the profile's")

            before = await snapshot(conn, [a, b, d])
            await derive.refresh_derived(conn)
            assert await snapshot(conn, [a, b, d]) == before
            print("  ok  deriving one work agrees with deriving them all")

            other = await conn.fetchval("INSERT INTO model_profiles (name, maintained) "
                                        "VALUES ($1, TRUE) RETURNING id", OTHER)
            for name, value in tuning.PROFILE_PARAMS.items():
                await tuning.set_param(conn, name, value, other)
            await conn.execute("INSERT INTO model_profile_members (profile_id, model_version_id, "
                               "rank) VALUES ($1, $2, 1)", other, fake)
            await conn.execute("INSERT INTO model_profile_roles (profile_id, model_version_id, "
                               "role, score_cutoff) VALUES ($1, $2, 'general', 0.95)", other, fake)
            assert await derive.refresh_derived(conn, other) == 0
            print("  ok  a maintained profile no collection is bound to derives nothing")

            await conn.execute("INSERT INTO collections (name, root, searchable, profile_id) "
                               "VALUES ($1, '/derive-test2', FALSE, $2)", COLL2, other)
            r6 = await ingest.begin_run(conn, TAG)
            e = await ingest.record_observation(conn, r6, observed(
                "e", [RawScore("general", "mid", 0.9)], COLL2))
            f = await ingest.record_observation(conn, r6, observed(
                "f", [RawScore("general", "mid", 0.99)], COLL2))
            await derive.derive_works(conn, [d, e, f])
            rows = ("SELECT profile_id, id FROM derived.work_search "
                    "WHERE id = ANY($1::int[]) ORDER BY id")
            default = home
            assert [tuple(r) for r in await conn.fetch(rows, [d, e, f])] == [
                (default, d), (other, e), (other, f)]
            stored = "SELECT count(*) FROM derived.work_tags WHERE work_id = $1 AND tag = 'mid'"
            assert await conn.fetchval(stored, e) == 0 and await tags(conn, e) == set()
            assert await conn.fetchval(stored, d) == 1 and ("general", "mid") in await tags(conn, d)
            assert ("general", "mid") in await tags(conn, f)
            assert [tuple(r) for r in await conn.fetch(
                "SELECT id, collection FROM work_search WHERE id = ANY($1::int[]) ORDER BY id",
                [d, e])] == [(d, COLL), (e, COLL2)]
            print("  ok  two collections bound to two profiles each derive only their own works")

            await conn.execute("UPDATE work_paths SET present = FALSE WHERE work_id = $1", e)
            await identity.record_path(conn, e, "/derive-test/e", COLL)
            await derive.derive_works(conn, [e])
            for table, key in (("work_search", "id"), ("work_tags", "work_id"),
                               ("work_model_claims", "work_id")):
                assert not await conn.fetchval(
                    f"SELECT count(*) FROM derived.{table} "
                    f"WHERE profile_id = $1 AND {key} = $2", other, e), table
            assert [tuple(r) for r in await conn.fetch(rows, [e])] == [(default, e)]
            assert await tags(conn, e) == {("general", "mid")}
            assert await conn.fetchval("SELECT collection FROM work_search WHERE id = $1", e) == COLL
            print("  ok  a work moved to another collection drops the old profile's rows")

            assert await derive.refresh_derived(conn, other) == 1
            assert await derive.refresh_derived(conn, other, work_ids=[d, e, f]) == 1
            print("  ok  re-deriving one profile touches only its collections' works")

            await conn.execute("INSERT INTO derived.work_tags (profile_id, work_id, category, "
                               "tag, freq_ratio, avg_score) VALUES ($1, $2, 'general', "
                               "'derive-test-stray', 1, 1)", other, d)
            assert d not in await derive.works_naming(conn, ["derive-test-stray"], other)
            assert f in await derive.works_naming(conn, ["mid"], other)
            assert d in await derive.works_naming(conn, ["mid"], home)
            assert f not in await derive.works_naming(conn, ["mid"], home)
            print("  ok  works_naming keeps to the works of the profile it is given")

            theirs = await terms.concept(conn, other, "character", "derive-test-theirs")
            await terms.map_term(conn, "foo", theirs)
            await derive.derive_works(conn, [b])
            assert [r["concept_id"] for r in await conn.fetch(
                "SELECT concept_id FROM work_model_claims WHERE work_id = $1 "
                "AND field = 'character'", b)] == [cid]
            print("  ok  a model tag names only its own profile's concepts")

            jobs = await vocabulary_api._queue_derive(conn, [d, e, f])
            try:
                queued = await conn.fetch("SELECT model_profile_id, params->'works' AS works "
                                          "FROM scan_jobs WHERE id = ANY($1::bigint[]) "
                                          "ORDER BY model_profile_id", jobs)
                assert [(r["model_profile_id"], json.loads(r["works"])) for r in queued] == [
                    (default, sorted([d, e])), (other, [f])]
            finally:
                await conn.execute("DELETE FROM scan_jobs WHERE id = ANY($1::bigint[])", jobs)
            print("  ok  a vocabulary change queues one job per profile with affected works")

            await rehome(conn, f, home, other)
        print("all derive checks passed")
    finally:
        async with state.store.acquire() as conn:
            await clean(conn)
        await state.store.close()


asyncio.run(main())
