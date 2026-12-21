"""What a person decided survives an export and an import, profile by profile.

    POLARIS_TEST_DSN=postgresql://.../polaris_test python tests/test_curated.py
"""
import asyncio
import json

from _common import dsn, mat_matches

DSN = dsn()

from polaris import state  # noqa: E402
from polaris.cli import curated  # noqa: E402
from polaris.derivation import derive  # noqa: E402
from polaris.shared import tuning  # noqa: E402
from polaris.vocabulary import terms  # noqa: E402

OTHER = "ct-test-profile"
ONE, TWO, EMPTY = "ct-one", "ct-two", "ct-empty"


async def forget(conn):
    """Drop what a person decided about the test's works, and nothing else."""
    ct = "(SELECT id FROM concepts WHERE slug LIKE 'ct-%')"
    await conn.execute("DELETE FROM work_claims WHERE work_id IN "
                       "(SELECT id FROM works WHERE content_key LIKE 'ct-%')")
    await conn.execute(f"DELETE FROM term_map WHERE concept_id IN {ct}")
    await conn.execute("UPDATE concepts SET parent_id = NULL WHERE slug LIKE 'ct-%'")
    await conn.execute("DELETE FROM concepts WHERE slug LIKE 'ct-%'")
    await conn.execute("DELETE FROM hidden_tags WHERE tag LIKE 'ct-%'")
    await conn.execute("UPDATE works SET title = NULL WHERE content_key LIKE 'ct-%'")
    await conn.execute("DELETE FROM collections WHERE name = $1", EMPTY)


async def clean(conn):
    await mat_matches(conn)
    await forget(conn)
    await conn.execute("DELETE FROM works WHERE content_key LIKE 'ct-%'")
    await conn.execute("DELETE FROM collections WHERE name = ANY($1::text[])", [ONE, TWO])
    await conn.execute("DELETE FROM model_profiles WHERE name = $1", OTHER)


async def seed(conn):
    home = await conn.fetchval("SELECT min(id) FROM model_profiles WHERE maintained")
    other = await conn.fetchval("INSERT INTO model_profiles (name, maintained) "
                                "VALUES ($1, TRUE) RETURNING id", OTHER)
    for name, value in tuning.PROFILE_PARAMS.items():
        await tuning.set_param(conn, name, value, other)
    for name, profile in ((ONE, home), (TWO, other), (EMPTY, other)):
        await conn.execute("INSERT INTO collections (name, root, searchable, profile_id) "
                           "VALUES ($1, $2, FALSE, $3)", name, "/" + name, profile)
    works = []
    for coll, profile in ((ONE, home), (TWO, other)):
        work = await conn.fetchval("INSERT INTO works (content_key, title) VALUES ($1, $2) "
                                   "RETURNING id", f"{coll}:w", f"title {coll}")
        await conn.execute("INSERT INTO work_paths (work_id, path, collection) "
                           "VALUES ($1, $2, $3)", work, f"/{coll}/w", coll)
        series = await terms.concept(conn, profile, "series", "ct-series", display_zh=coll)
        char = await terms.concept(conn, profile, "character", "ct-char",
                                   parent_id=series, note=coll)
        artist = await terms.concept(conn, profile, "artist", "ct-artist", display_zh=coll)
        await terms.map_term(conn, "ct-alias", artist, search_only=True)
        await terms.map_term(conn, f"{coll}-alias", artist)
        lang = await terms.concept(conn, None, "language", "ct-lang")
        for field, cid, negated in (("artist", artist, False), ("character", char, True),
                                    ("language", lang, False)):
            await terms.claim(conn, work, field, cid, negated=negated)
        await conn.execute("INSERT INTO hidden_tags (profile_id, tag) VALUES "
                           "($1, 'ct-both'), ($1, $2)", profile, f"{coll}-hidden")
        works.append(work)
    await derive.derive_works(conn, works)


async def exported(conn) -> dict:
    """An export as it reads back from its file."""
    return json.loads(json.dumps(await curated.export(conn), default=str))


async def stops(conn, data, *words):
    before = await exported(conn)
    try:
        await curated.load(conn, data)
    except SystemExit as e:
        assert all(w in str(e) for w in words), e
    else:
        raise AssertionError(f"imported, expected a refusal naming {words}")
    assert await exported(conn) == before


async def main():
    await state.store.connect()
    try:
        async with state.store.acquire() as conn:
            await clean(conn)
            async with conn.transaction():
                await seed(conn)
            before = await exported(conn)
            mine = [c for c in before["concepts"] if c["slug"].startswith("ct-")]
            assert len(mine) == 7 and [c["slug"] for c in mine if c["profile"] is None] == [
                "ct-lang"], mine

            async with conn.transaction():
                await forget(conn)
            gone = await exported(conn)
            assert all(gone[k] != before[k] for k in (
                "tables", "concepts", "term_map", "claims", "titles"))
            for _ in range(2):
                async with conn.transaction():
                    await curated.load(conn, before)
                after = await exported(conn)
                for k in before:
                    assert after[k] == before[k], k
            print("  ok  an import puts back every concept, term, claim, hidden tag, title "
                  "and collection in its profile; a second changes nothing")

            lost = [{**c, "profile": "ct-nobody"} for c in before["concepts"]]
            await stops(conn, {**before, "concepts": lost}, "ct-nobody", "create it")
            old = {k: v for k, v in before.items() if k != "format"}
            await stops(conn, old, "format 1")
            print("  ok  a missing profile and an older export are refused before anything is written")
        print("all curated checks passed")
    finally:
        async with state.store.acquire() as conn:
            await clean(conn)
        await state.store.close()


asyncio.run(main())
