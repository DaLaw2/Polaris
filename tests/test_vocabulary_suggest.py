"""The search box's vocabulary: one row per value a facet can take, with
its Chinese name, other spellings and work count; rows only.

    POLARIS_TEST_DSN=postgresql://.../polaris_test python tests/test_vocabulary_suggest.py
"""
import asyncio

from _common import dsn, mat_matches, member, observed

DSN = dsn()

from polaris import state  # noqa: E402
from polaris.models.backends.base import RawScore  # noqa: E402
from polaris.observation import ingest  # noqa: E402
from polaris.vocabulary import api  # noqa: E402
from polaris.vocabulary.service import EntityManager  # noqa: E402

COLL = "vs-test"
TAG = {"test": "vocabulary-suggest"}
HOME = "(SELECT min(id) FROM model_profiles WHERE maintained)"

WORKS = {
    "a": [("general", "vs_long_hair"), ("artist", "VS-ARTIST"), ("character", "vs_char"),
          ("copyright", "vs_world"), ("general", "vs_hidden")],
    "b": [("general", "vs_longhair"), ("general", "vs_long_hair"), ("artist", "VsAlias"),
          ("character", "vs_char")],
    "c": [("general", "vs_longhair"), ("artist", "vs-loose-artist"), ("general", "vs-plain"),
          ("character", "vs-plain")],
}
COLUMNS = {"a": ("vs-artist", "vs-series", "vs-lang", "general", "full_color", "comic"),
           "b": ("vs-artist", None, None, "general", "grayscale", "comic"),
           "c": (None, "vs-series", "vs-lang", "explicit", "full_color", None)}


async def clean(conn):
    await mat_matches(conn)
    await conn.execute("DELETE FROM works WHERE content_key LIKE 'vs-test:%'")
    await conn.execute("DELETE FROM scan_runs WHERE params @> $1::jsonb", '{"test": "vocabulary-suggest"}')
    vs = "(SELECT id FROM concepts WHERE slug LIKE 'vs-%')"
    await conn.execute(f"DELETE FROM term_map WHERE concept_id IN {vs}")
    await conn.execute("DELETE FROM concepts WHERE slug LIKE 'vs-%'")
    for table in ("tag_translations", "hidden_tags"):
        await conn.execute(f"DELETE FROM {table} WHERE tag LIKE 'vs%'")
    await conn.execute("DELETE FROM model_profile_members WHERE model_version_id IN "
                       "(SELECT id FROM model_versions WHERE backend = 'fake')")
    await conn.execute("DELETE FROM collections WHERE name = $1", COLL)


async def seed(conn):
    await conn.execute("INSERT INTO collections (name, root, searchable, profile_id) "
                       "VALUES ($1, '/vs-test', TRUE, (SELECT min(id) FROM model_profiles WHERE maintained))", COLL)
    await member(conn, "fake", ("general", "character", "copyright", "artist"))
    run = await ingest.begin_run(conn, TAG)
    for key, tags in WORKS.items():
        await ingest.record_observation(conn, run, observed(
            key, [RawScore(c, t, 0.9) for c, t in tags], COLL))
    await ingest.finish_run(conn, run)
    for key, (artist, series, language, rating, color, wtype) in COLUMNS.items():
        await conn.execute(
            "UPDATE derived.work_search SET artist = $2, series = $3, language = $4, "
            "rating = $5, color_mode = $6, work_type = $7 WHERE folder_path = $1",
            f"/{COLL}/{key}", artist, series, language, rating, color, wtype)
    artist = await conn.fetchval("INSERT INTO concepts (profile_id, kind, slug, display_zh) "
                                 f"VALUES ({HOME}, 'artist', 'vs-artist', '測試作者') RETURNING id")
    await conn.execute("INSERT INTO term_map (term, concept_id) VALUES ('VsAlias', $1)", artist)
    hair = await conn.fetchval("INSERT INTO concepts (profile_id, kind, slug, display_zh) "
                               f"VALUES ({HOME}, 'tag', 'vs-hair', '測試長髮') RETURNING id")
    for term in ("vs_long_hair", "vs_longhair"):
        await conn.execute("INSERT INTO term_map (term, concept_id, search_only) "
                           "VALUES ($1, $2, FALSE)", term, hair)
    await conn.execute("INSERT INTO tag_translations (tag, display_zh) VALUES "
                       "('vs_char', '測試角色'), ('vs-plain', '平常')")
    await conn.execute(f"INSERT INTO hidden_tags (profile_id, tag) VALUES ({HOME}, 'vs_hidden')")
    await state.entity_mgr.refresh_cache()


async def main():
    await state.store.connect()
    state.entity_mgr = EntityManager(state.store)
    await state.entity_mgr.init_schema()
    try:
        async with state.store.acquire() as conn:
            await clean(conn)
            await seed(conn)

        rows = await api.vocabulary(collection=COLL, profile=None)
        by = {(r["category"], r["value"]): r for r in rows}
        assert all(set(r) == {"category", "value", "zh", "works", "aliases"} for r in rows), rows[0]
        assert len(by) == len(rows), "a (category, value) pair appears once"

        assert by[("artist", "vs-artist")] == {
            "category": "artist", "value": "vs-artist", "zh": "測試作者", "works": 2,
            "aliases": ["VsAlias", "VS-ARTIST"]}, by[("artist", "vs-artist")]
        assert not any(r["value"] in ("VS-ARTIST", "VsAlias") for r in rows)
        assert by[("artist", "vs-loose-artist")]["works"] == 1
        print("  ok  an artist is one row under its facet value, its tags and terms folded in; "
              "a co-author is an artist row of its own")

        assert by[("series", "vs-series")]["works"] == 2
        assert by[("language", "vs-lang")] == {"category": "language", "value": "vs-lang",
                                               "zh": None, "works": 2, "aliases": []}
        assert (by[("rating", "general")]["works"], by[("rating", "explicit")]["works"]) == (2, 1)
        assert by[("rating", "general")]["zh"]
        assert by[("color_mode", "full_color")]["works"] == 2
        assert by[("color_mode", "grayscale")]["zh"]
        assert by[("work_type", "comic")]["works"] == 2
        assert by[("collection", COLL)] == {"category": "collection", "value": COLL,
                                            "zh": None, "works": 3, "aliases": []}
        assert ("work_type", "") not in by and not any(r["value"] is None for r in rows)
        print("  ok  series, language, the enums and the collection are rows with counts")

        hair = by[("general", "vs-hair")]
        assert (hair["zh"], hair["works"]) == ("測試長髮", 3), hair
        assert sorted(hair["aliases"]) == ["vs_long_hair", "vs_longhair"], hair
        assert ("general", "vs_long_hair") not in by and ("general", "vs_longhair") not in by
        print("  ok  a curated tag is one row under its slug, counting each work once")

        assert by[("character", "vs_char")] == {"category": "character", "value": "vs_char",
                                                "zh": "測試角色", "works": 2, "aliases": []}
        assert by[("copyright", "vs_world")]["works"] == 1
        assert by[("general", "vs-plain")]["zh"] == "平常"
        assert by[("character", "vs-plain")]["works"] == 1
        assert not any(r["value"] == "vs_hidden" for r in rows)
        print("  ok  characters and copyrights keep their category; a hidden tag is left out")

        works = [r["works"] for r in rows]
        assert works == sorted(works, reverse=True)
        everywhere = {(r["category"], r["value"]): r for r in await api.vocabulary(collection=None, profile=None)}
        assert everywhere[("artist", "vs-artist")]["works"] == 2
        assert ("collection", COLL) in everywhere
        assert await api.vocabulary(collection="vs-nowhere", profile=None) == []
        print("  ok  rows run most works first; a collection scopes the counts")

        assert await api.vocabulary(collection=COLL, profile=None) == rows
        async with state.store.acquire() as conn:
            await conn.execute(f"INSERT INTO hidden_tags (profile_id, tag) VALUES ({HOME}, 'vs-plain')")
        again = await api.vocabulary(collection=COLL, profile=None)
        assert not any(r["value"] == "vs-plain" for r in again)
        print("  ok  a repeat call is served again; a write shows on the next call")
    finally:
        async with state.store.acquire() as conn:
            await clean(conn)
            await state.entity_mgr.refresh_cache()
        await state.store.close()
    print("all vocabulary suggestion checks passed")


if __name__ == "__main__":
    asyncio.run(main())
