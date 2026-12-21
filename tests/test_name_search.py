"""Tags and names are searched apart: a tag term never matches a title, a
name never matches a tag, and a name is taken literally.

    POLARIS_TEST_DSN=postgresql://.../polaris_test python tests/test_name_search.py
"""
import asyncio
import inspect
import re

from _common import dsn, mat_matches, member, observed

DSN = dsn()

from polaris import state  # noqa: E402
from polaris.models.backends.base import RawScore  # noqa: E402
from polaris.observation import ingest  # noqa: E402
from polaris.search import api  # noqa: E402
from polaris.search.engine import SearchEngine, name_pattern  # noqa: E402
from polaris.vocabulary.service import EntityManager  # noqa: E402

COLL = "nst-test"
OTHER = "nst-other"
TAG = {"test": "name-search"}
HOME = "(SELECT min(id) FROM model_profiles WHERE maintained)"

TITLES = {
    "k01": "Sensei Notes",
    "k02": "Suihei Sen",
    "k03": "水平線 50%_off",
    "k04": "Ganyu-sama (C++) [v1.2]",
    "k05": "Ojisan's  Wet 2",
    "k06": "Pokémon Sen",
    "k07": "原神Sen作品",
    "k08": "a.b*c?d",
    "k09": "SENKO",
    "k10": "sen_ko",
    "k11": "Senté",
    "k12": "aXb",
    "k13": "nst-red stuff",
    "k14": "back\\slash ^caret$ |pipe| {2} [a-z]",
}
TAGGED = {"k01": "nst-red", "k02": "nst-red", "k03": "nst-blue",
          "k05": "nst-blue", "k12": "NST-Mixed"}
ARTISTS = {"k02": "abc", "k03": "a_c", "k04": "100%", "k05": "nst-artist"}
RATED = {"k02": "general", "k06": "explicit"}


def call(fn, **kw):
    """Call an endpoint directly, its Query defaults filled in."""
    return fn(**{n: getattr(p.default, "default", p.default)
                 for n, p in inspect.signature(fn).parameters.items()
                 if n not in kw}, **kw)


def keys(results):
    return sorted(r.work.folder_name for r in results)


async def clean(conn):
    await mat_matches(conn)
    await conn.execute("DELETE FROM work_claims WHERE work_id IN "
                       "(SELECT id FROM works WHERE content_key LIKE 'nst-%')")
    await conn.execute("DELETE FROM works WHERE content_key LIKE 'nst-%'")
    await conn.execute("DELETE FROM scan_runs WHERE params @> $1::jsonb", '{"test": "name-search"}')
    await conn.execute("DELETE FROM term_map WHERE term IN ('NstAlias', 'nst-artist', 'Nst Series')")
    await conn.execute("DELETE FROM concepts WHERE slug IN ('nst-artist', 'nst_series')")
    await conn.execute("DELETE FROM tag_translations WHERE tag = 'nst_long_hair'")
    await conn.execute(
        "DELETE FROM model_profile_members WHERE model_version_id IN "
        "(SELECT id FROM model_versions WHERE backend = 'fake')")
    await conn.execute("DELETE FROM collections WHERE name = ANY($1::text[])", [COLL, OTHER])


async def seed(conn):
    for name in (COLL, OTHER):
        await conn.execute("INSERT INTO collections (name, root, searchable, profile_id) "
                           "VALUES ($1, $2, TRUE, (SELECT min(id) FROM model_profiles WHERE maintained))", name, f"/{name}")
    fake = await member(conn, "fake", ["general", "embedding"])
    run = await ingest.begin_run(conn, TAG)
    for i, key in enumerate(TITLES):
        scores = [RawScore("general", TAGGED[key], 0.9)] if key in TAGGED else []
        obs = observed(key, scores or [RawScore("general", "nst-none", 0.9)], COLL)
        vec = [0.0] * 4
        vec[i % 4] = 1.0
        obs.scores[0]["fake"].embedding = vec
        await ingest.record_observation(conn, run, obs, {"fake": fake})
    other = observed("o01", [RawScore("general", "nst-red", 0.9)], OTHER)
    other.scores[0]["fake"].embedding = [1.0, 0, 0, 0]
    await ingest.record_observation(conn, run, other, {"fake": fake})
    await ingest.finish_run(conn, run)
    for key, title in TITLES.items():
        await conn.execute(
            "UPDATE derived.work_search SET title = $2, artist = $3, rating = $4 "
            "WHERE folder_path = $1", f"/{COLL}/{key}", title,
            ARTISTS.get(key), RATED.get(key))
    await conn.execute(
        "UPDATE derived.work_search SET title = 'Suihei Sen' WHERE folder_path = $1",
        f"/{OTHER}/o01")
    cid = await conn.fetchval(f"INSERT INTO concepts (profile_id, kind, slug) VALUES ({HOME}, 'artist', 'nst-artist') "
                              "RETURNING id")
    await conn.execute("INSERT INTO term_map (term, concept_id) VALUES ('NstAlias', $1)", cid)
    await conn.execute(
        "INSERT INTO work_claims (work_id, field, concept_id) "
        "SELECT id, 'artist', $1 FROM work_search WHERE folder_path = $2", cid, f"/{COLL}/k06")
    sid = await conn.fetchval(f"INSERT INTO concepts (profile_id, kind, slug) VALUES ({HOME}, 'series', 'nst_series') "
                              "RETURNING id")
    await conn.execute("INSERT INTO term_map (term, concept_id) VALUES ('Nst Series', $1)", sid)
    await conn.execute("UPDATE derived.work_search SET series = 'nst_series' "
                       "WHERE folder_path = $1", f"/{COLL}/k07")
    await conn.execute("INSERT INTO tag_translations (tag, display_zh) "
                       "VALUES ('nst_long_hair', '測試長髮')")
    await state.entity_mgr.refresh_cache()


def patterns():
    for value, want in (("sen", r"(^|[^0-9A-Za-zÀ-ɏ])sen($|[^0-9A-Za-zÀ-ɏ])"),
                        ("水平", "水平"),
                        ("  Suihei   Sen ", r"(^|[^0-9A-Za-zÀ-ɏ])Suihei\s+Sen($|[^0-9A-Za-zÀ-ɏ])"),
                        ("(C++)", r"\(C\+\+\)"),
                        ("é", r"(^|[^0-9A-Za-zÀ-ɏ])é($|[^0-9A-Za-zÀ-ɏ])")):
        assert name_pattern(value) == want, (value, name_pattern(value))
    for value in (".", "*", "+", "?", "(", ")", "[", "]", "{", "}", "|", "^", "$",
                  "\\", "/", "'", '"', "%", "-", "#", "\t", "a\nb", "x" * 600):
        re.compile(name_pattern(value).replace("[^0-9A-Za-zÀ-ɏ]", "[^0-9A-Za-z]"))
    print("  ok  patterns escape every metacharacter and bound only Latin edges")


async def names():
    cases = (
        ("sen", ["k02", "k06", "k07", "k10"]),
        ("SEN", ["k02", "k06", "k07", "k10"]),
        ("Sen", ["k02", "k06", "k07", "k10"]),
        ("sensei", ["k01"]),
        ("sensei notes", ["k01"]),
        ("Sensei   Notes", ["k01"]),
        ("  sensei  ", ["k01"]),
        ("sensei\nnotes", ["k01"]),
        ("sensei\tnotes", ["k01"]),
        ("ei No", []),
        ("Notes", ["k01"]),
        ("Note", []),
        ("senko", ["k09"]),
        ("ko", ["k10"]),
        ("水平", ["k03"]),
        ("平線", ["k03"]),
        ("線 50", ["k03"]),
        ("50%_off", ["k03"]),
        ("50", ["k03"]),
        ("5", []),
        ("%", ["k03"]),
        ("_", ["k03", "k10"]),
        ("%_", ["k03"]),
        ("原神", ["k07"]),
        ("作品", ["k07"]),
        ("Ganyu", ["k04"]),
        ("ganyu-sama", ["k04"]),
        ("sama", ["k04"]),
        ("(C++)", ["k04"]),
        ("C++", ["k04"]),
        ("C+", ["k04"]),
        ("[v1.2]", ["k04"]),
        ("v1.2", ["k04"]),
        ("v1", ["k04"]),
        ("1.2", []),
        ("Ojisan's Wet", ["k05"]),
        ("Ojisan's", ["k05"]),
        ("'", ["k05"]),
        ("Wet 2", ["k05"]),
        ("a.b*c?d", ["k08"]),
        ("a.b", ["k08"]),
        ("b*c", ["k08"]),
        ("c?d", ["k08"]),
        ("Pokémon", ["k06"]),
        ("pokémon", ["k06"]),
        ("POKÉMON", ["k06"]),
        ("Pok", []),
        ("é", []),
        ("Senté", ["k11"]),
        ("back\\slash", ["k14"]),
        ("\\", ["k14"]),
        ("^caret$", ["k14"]),
        ("^", ["k14"]),
        ("$", ["k14"]),
        ("|pipe|", ["k14"]),
        ("{2}", ["k14"]),
        ("[a-z]", ["k14"]),
        (".*", []),
        (".+", []),
        ("[", ["k04", "k14"]),
        ("(", ["k04"]),
        ("x" * 600, []),
        ("Ｓｅｎ", []),
        ("nst-red", ["k13"]),
    )
    for title, want in cases:
        out = await call(api.search_faceted, title=title, collection=COLL)
        assert keys(out["results"]) == want, (title, keys(out["results"]))
        assert out["total"] == len(want), (title, out["total"])
    every = (await call(api.search_faceted, collection=COLL))["total"]
    assert every == len(TITLES), every
    for blank in ("", " ", "   ", "\t\n"):
        out = await call(api.search_faceted, title=blank, collection=COLL)
        assert out["total"] == every, (repr(blank), out["total"])
    print(f"  ok  {len(cases)} names match literally, Latin by whole word, CJK anywhere; "
          "a blank name filters nothing")


async def tags_stay_tags():
    for q, want in (("nst-red", ["k01", "k02"]),
                    ("nst-blue", ["k03", "k05"]),
                    ("nst-red nst-blue", []),
                    ("NST-Mixed", ["k12"]),
                    ("sen", []), ("Sensei", []), ("Notes", []), ("Ganyu", []),
                    ("水平", []), ("stuff", []), ("%", []), ("_", []), ("a.b", [])):
        out = await call(api.search_faceted, q=q, collection=COLL)
        assert keys(out["results"]) == want, (q, keys(out["results"]))
    out = await call(api.search_faceted, q="nst-red,nst-blue", mode="OR", collection=COLL)
    assert keys(out["results"]) == ["k01", "k02", "k03", "k05"], keys(out["results"])
    out = await call(api.search_faceted, q="nst-red,Sensei", mode="OR", collection=COLL)
    assert keys(out["results"]) == ["k01", "k02"], keys(out["results"])
    out = await call(api.search_faceted, exclude="nst-red", title="sen", collection=COLL)
    assert keys(out["results"]) == ["k06", "k07", "k10"], keys(out["results"])
    out = await call(api.search_faceted, exclude="Sensei", collection=COLL)
    assert out["total"] == len(TITLES), out["total"]
    print("  ok  tag terms, AND, OR and exclusions never reach titles")


async def combined():
    for kw, want in (
            ({"q": "nst-red", "title": "sen"}, ["k02"]),
            ({"q": "nst-red", "title": "sensei"}, ["k01"]),
            ({"q": "nst-blue", "title": "sen"}, []),
            ({"title": "sen", "rating": "explicit"}, ["k06"]),
            ({"title": "sen", "rating": "general,explicit"}, ["k02", "k06"]),
            ({"title": "sen", "artist": "abc"}, ["k02"]),
            ({"artist": "%"}, []),
            ({"artist": "a_c"}, ["k03"]),
            ({"artist": "_"}, []),
            ({"artist": "b"}, []),
            ({"artist": "ab"}, []),
            ({"artist": "ABC"}, ["k02"]),
            ({"artist": " abc "}, ["k02"]),
            ({"artist": "100%"}, ["k04"]),
            ({"artist": "nst-artist"}, ["k05", "k06"]),
            ({"artist": "NstAlias"}, ["k05", "k06"]),
            ({"artist": "nstalias"}, ["k05", "k06"]),
            ({"artist": "Nst"}, []),
            ({"artist": "NstAlias", "title": "sen"}, ["k06"]),
            ({"series": "nst_series"}, ["k07"]),
            ({"series": "nst series"}, ["k07"]),
            ({"series": "nst"}, []),
            ({"title": "sen", "sort": "relevance"}, ["k02", "k06", "k07", "k10"]),
            ({"title": "sen", "sort": "title"}, ["k02", "k06", "k07", "k10"]),
            ({"title": "sen", "copies": True}, [])):
        out = await call(api.search_faceted, collection=COLL, **kw)
        assert keys(out["results"]) == want, (kw, keys(out["results"]))
        assert out["total"] == len(want), (kw, out["total"])
    out = await call(api.search_faceted, title="sen", collection=COLL)
    general = {f["value"]: f["count"] for f in out["facets"]["general"]}
    assert general == {"nst-red": 1, "nst-none": 3}, general
    page = await call(api.search_faceted, title="sen", collection=COLL, limit=1, offset=3)
    assert page["total"] == 4 and len(page["results"]) == 1, page["total"]
    both = await call(api.search_faceted, title="Suihei Sen", collection="all")
    assert sorted(r.work.folder_path for r in both["results"]) == [
        f"/{OTHER}/o01", f"/{COLL}/k02"], both["results"]
    one = await call(api.search_faceted, title="Suihei Sen", collection=OTHER)
    assert keys(one["results"]) == ["o01"], keys(one["results"])
    print("  ok  a name composes with tags, exclusions, enums, artist, sorting, "
          "paging, facets and collections; artist and series match whole identities, "
          "their aliases and co-artists")


async def similar_and_hybrid():
    ref = f"/{COLL}/k01"
    out = await call(api.similar, path=ref, title="sen", collection=COLL)
    assert keys(out["results"]) == ["k02", "k06", "k07", "k10"], keys(out["results"])
    assert out["total"] == 4, out["total"]
    out = await call(api.similar, path=ref, title="%", collection=COLL)
    assert keys(out["results"]) == ["k03"], keys(out["results"])
    out = await call(api.similar, path=ref, title="  ", collection=COLL)
    assert out["total"] == len(TITLES), out["total"]
    out = await call(api.hybrid, q="nst-red", similar_to=ref, title="sen", collection=COLL)
    assert keys(out["results"]) == ["k02"], keys(out["results"])
    out = await call(api.hybrid, q="Sensei", similar_to=ref, collection=COLL)
    assert out["total"] == 0, keys(out["results"])
    print("  ok  similar and hybrid apply the name filter; hybrid tags stay tags")


async def main():
    await state.store.connect()
    state.entity_mgr = EntityManager(state.store)
    await state.entity_mgr.init_schema()
    state.engine = SearchEngine(state.store, vocabulary=state.entity_mgr)
    try:
        async with state.store.acquire() as conn:
            await clean(conn)
            await seed(conn)
        patterns()
        await names()
        await tags_stay_tags()
        await combined()
        await similar_and_hybrid()
    finally:
        async with state.store.acquire() as conn:
            await clean(conn)
            await state.entity_mgr.refresh_cache()
        await state.store.close()


asyncio.run(main())
