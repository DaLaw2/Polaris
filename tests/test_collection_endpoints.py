"""Collection endpoints: POLARIS_TEST_DSN=postgresql://.../polaris_test python tests/test_collection_endpoints.py"""
import asyncio
import sys
import tempfile
from pathlib import Path

from _common import dsn, mat_matches, refused, run_derives

DSN = dsn()

from polaris import state  # noqa: E402
from polaris.catalog import api as catalog_api  # noqa: E402
from polaris.derivation import derive  # noqa: E402
from polaris.models import profiles  # noqa: E402
from polaris.vocabulary import terms  # noqa: E402

A, B, C = "endpoint-test-a", "endpoint-test-b", "endpoint-test-c"
KEYS = ["collection-endpoint-test:1", "collection-endpoint-test:2",
        "collection-endpoint-test:3"]


async def clean(conn) -> None:
    await mat_matches(conn)
    await conn.execute("DELETE FROM work_claims WHERE concept_id IN "
                       "(SELECT id FROM concepts WHERE slug LIKE 'rebind-%')")
    await conn.execute("DELETE FROM concepts WHERE slug LIKE 'rebind-%'")
    await conn.execute("DELETE FROM works WHERE content_key = ANY($1::text[])", KEYS)
    await conn.execute("DELETE FROM collections WHERE name = ANY($1::text[])", [A, B, C])
    await conn.execute("DELETE FROM scan_jobs")
    await conn.execute("DELETE FROM model_profiles WHERE name LIKE 'rebind-%'")


async def named(name):
    return next((r for r in await catalog_api.list_collections() if r["name"] == name),
                None)


async def q(sql: str, *args):
    async with state.store.acquire() as conn:
        return await conn.fetchval(sql, *args)


async def work(key: str, table: str, path: Path, coll: str) -> int:
    wid = await q("INSERT INTO works (content_key) VALUES ($1) RETURNING id", key)
    await q(f"INSERT INTO {table} (work_id, path, collection) VALUES ($1, $2, $3)",
            wid, str(path), coll)
    return wid


async def main(one: str, two: str) -> None:
    root = str(Path(one).resolve())
    made = await catalog_api.put_collection(A, catalog_api.CollectionRequest(root=one))
    row = await named(A)
    assert made["root"] == row["root"] == root and row["works"] == 0, row
    assert row["searchable"] is True and "note" not in row, row
    await catalog_api.put_collection(A, catalog_api.CollectionRequest(
        root=one, searchable=False))
    row = await named(A)
    assert row["searchable"] is False and row["ordinal"] == made["ordinal"], row
    for name, req, status, code in (
            (A, catalog_api.CollectionRequest(root=two), 409, "collection_root_change"),
            (A, catalog_api.CollectionRequest(root=str(Path(two) / "nope")), 400,
             "not_a_directory")):
        await refused(catalog_api.put_collection(name, req), status, code)
    assert (await named(A))["root"] == root
    created = await catalog_api.create_collection(catalog_api.CollectionCreate(name=B, root=one))
    assert created["ordinal"] > made["ordinal"], created
    await refused(catalog_api.create_collection(catalog_api.CollectionCreate(
        name=B, root=two)), 409, "collection_exists")
    assert (await named(B))["root"] == root
    print("  ok  a PUT restates flags in place but never moves a root; bad roots "
          "and a taken name are refused")

    wid = await work(KEYS[0], "work_paths", Path(one) / "a work", A)
    await q("INSERT INTO work_copies (work_id, path, collection) VALUES ($1, $2, $3)",
            wid, str(Path(two) / "a work"), B)
    await q("INSERT INTO derived.work_search (profile_id, id, folder_path, "
            "collection) VALUES ((SELECT min(id) FROM model_profiles WHERE maintained), $1, $2, $3)",
            wid, str(Path(one) / "a work"), A)
    assert ((await named(A))["works"], (await named(B))["works"]) == (1, 0)
    for name in (A, B):
        await refused(catalog_api.delete_collection(name), 409, "collection_holds_works")
    print("  ok  a work counts where it lives, and holds both collections from deletion")

    await refused(catalog_api.edit_collection(A, catalog_api.CollectionEdit(name=B)),
                  409, "collection_exists")
    out = await catalog_api.edit_collection(A, catalog_api.CollectionEdit(
        name=C, ordinal=-5, searchable=True))
    assert (out["name"], out["ordinal"], out["searchable"]) == (C, -5, True), out
    assert await q("SELECT collection FROM work_paths WHERE work_id = $1", wid) == C
    assert await q("SELECT collection FROM derived.work_search WHERE id = $1", wid) == C
    assert await named(A) is None
    print("  ok  a rename carries every path and derived row; a taken name is refused")

    ours = Path(one)
    for d in ("group/b work", "a work", "new one"):
        (ours / d).mkdir(parents=True)
    (ours / "a clip.mp4").write_bytes(b"")
    (ours / "a copy.mp4").write_bytes(b"")
    inner = await work(KEYS[1], "work_paths", ours / "group" / "b work", C)
    await q("INSERT INTO work_copies (work_id, path, collection) VALUES ($1, $2, $3)",
            inner, str(ours / "a copy.mp4"), C)
    here = await catalog_api.browse(one)
    dirs = {d["name"]: d for d in here["dirs"]}
    files = {f["name"]: f for f in here["files"]}
    assert dirs["a work"]["work"] == {"id": wid, "collection": C, "copy": False}
    assert dirs["group"]["work"] is None and dirs["group"]["holds"] == 1
    assert dirs["new one"]["work"] is None and not dirs["new one"]["holds"]
    assert files["a copy.mp4"]["work"]["copy"] is True and files["a clip.mp4"]["work"] is None
    loose = await catalog_api.browse_unregistered(one)
    assert sorted((i["name"], i["kind"]) for i in loose["items"]) == [
        ("a clip.mp4", "video"), ("new one", "dir")], loose
    if sys.platform == "win32":
        upper = await catalog_api.browse(one.upper())
        assert {d["name"]: d for d in upper["dirs"]}["a work"]["work"]
    print("  ok  browsing names each entry's work and counts those below; the "
          "unregistered listing skips both")

    fresh = Path(two) / "moved"
    for d in ("a work", "group/b work"):
        (fresh / d).mkdir(parents=True)
    assert await catalog_api.check_relocation(C, str(fresh)) == {
        "name": C, "root": str(fresh.resolve()), "found": 2, "sampled": 3}
    blocker = await work(KEYS[2], "work_copies", fresh.resolve() / "a copy.mp4", B)
    await refused(catalog_api.relocate_collection(
        C, catalog_api.RelocateRequest(root=str(fresh))), 409, "relocate_conflict")
    assert await q("SELECT path FROM work_paths WHERE work_id = $1", wid) \
        == str(ours / "a work")
    assert (await named(C))["root"] == root
    await q("DELETE FROM works WHERE id = $1", blocker)
    print("  ok  a move that would land on a recorded path changes nothing")

    if sys.platform == "win32":
        await q("UPDATE work_paths SET path = $2 WHERE work_id = $1",
                wid, str(ours / "a work").upper())
    moved = await catalog_api.relocate_collection(C, catalog_api.RelocateRequest(root=str(fresh)))
    assert moved["moved"] == {"work_paths": 2, "work_copies": 1, "work_search": 1}, moved
    new = fresh.resolve()
    async with state.store.acquire() as conn:
        paths = {r["path"] for r in await conn.fetch(
            "SELECT path FROM work_paths WHERE collection = $1 "
            "UNION ALL SELECT path FROM work_copies WHERE collection = $1", C)}
    first = "A WORK" if sys.platform == "win32" else "a work"
    assert paths == {str(new / first), str(new / "group" / "b work"),
                     str(new / "a copy.mp4")}, paths
    assert await q("SELECT folder_path FROM derived.work_search WHERE id = $1",
                   wid) == str(new / "a work")
    assert await q("SELECT path FROM work_copies WHERE collection = $1", B) \
        == str(Path(two) / "a work")
    assert (await named(C))["root"] == str(new)
    print("  ok  a move rewrites root, paths, copies (any case) and the derived "
          "folder, and nothing of another collection")

    empty = await catalog_api.create_collection(catalog_api.CollectionCreate(name=A, root=one))
    gone = await catalog_api.relocate_collection(A, catalog_api.RelocateRequest(root=two))
    assert gone["moved"] == {"work_paths": 0, "work_copies": 0, "work_search": 0}, gone
    assert (await named(A))["root"] == str(Path(two).resolve()) != empty["root"]
    await refused(catalog_api.check_relocation("no-such", two), 404)
    await q("DELETE FROM works WHERE content_key = ANY($1::text[])", KEYS)
    for name in (A, B, C):
        assert (await catalog_api.delete_collection(name))["removed"] is True
        assert await named(name) is None
    await refused(catalog_api.delete_collection(A), 404, "collection_not_found")
    print("  ok  an empty collection just points elsewhere; unheld ones go and stay gone")


async def rebind(one: str) -> None:
    """Binding a collection to another profile rescans and re-derives it."""
    await catalog_api.create_collection(catalog_api.CollectionCreate(name=A, root=one))
    was = (await named(A))["profile_id"]
    wid = await work(KEYS[0], "work_paths", Path(one) / "a work", A)
    async with state.store.acquire() as conn:
        artist = await terms.concept(conn, was, "artist", "rebind-artist")
        await terms.claim(conn, wid, "artist", artist)
        await derive.derive_works(conn, [wid])
        new = await conn.fetchval("INSERT INTO model_profiles (name, maintained) "
                                  "VALUES ('rebind-new', TRUE) RETURNING id")
        off = await conn.fetchval("INSERT INTO model_profiles (name) "
                                  "VALUES ('rebind-off') RETURNING id")
    held = "SELECT array_agg(profile_id ORDER BY profile_id) FROM derived.work_search WHERE id = $1"
    assert await q(held, wid) == [was]

    await refused(catalog_api.edit_collection(A, catalog_api.CollectionEdit(profile=off)),
                  409, "profile_not_maintained")
    await refused(catalog_api.edit_collection(A, catalog_api.CollectionEdit(profile=new)),
                  400, "profile_has_no_members")
    assert (await named(A))["profile_id"] == was and await q("SELECT count(*) FROM scan_jobs") == 0
    print("  ok  rebinding to an unmaintained or empty profile is refused and changes nothing")

    async with state.store.acquire() as conn:
        vid = await profiles.model_version(conn, "rebind-fake")
        await conn.execute("INSERT INTO model_profile_members VALUES ($1, $2, 1)", new, vid)
    out = await catalog_api.edit_collection(A, catalog_api.CollectionEdit(profile=new))
    assert out["profile_id"] == (await named(A))["profile_id"] == new, out
    async with state.store.acquire() as conn:
        await mat_matches(conn)
    async with state.store.acquire() as conn:
        jobs = [dict(r) for r in await conn.fetch(
            "SELECT kind, collection, path, params, model_profile_id FROM scan_jobs "
            "WHERE id = ANY($1::bigint[]) ORDER BY id", out["job_ids"])]
    scan, *derives = jobs
    assert (scan["kind"], scan["collection"], scan["path"], scan["model_profile_id"]) == (
        "scan", A, None, new), scan
    assert '"force": false' in scan["params"], scan
    assert sorted((d["kind"], d["model_profile_id"]) for d in derives) == [
        ("derive", was), ("derive", new)], derives
    assert all(f"[{wid}]" in d["params"] for d in derives), derives
    assert await q(held, wid) == [was]
    assert sorted(await run_derives()) == sorted([was, new])
    assert await q(held, wid) == [new]
    print("  ok  rebinding queues a scan for missing scores and re-derives under both "
          "profiles; the old profile's rows go")

    claimed = ("SELECT array_agg(ROW(cl.id, co.id, co.profile_id, co.slug)::text) "
               "FROM work_claims cl JOIN concepts co ON co.id = cl.concept_id "
               "WHERE cl.work_id = $1")
    assert await q("SELECT co.profile_id FROM work_claims cl JOIN concepts co "
                   "ON co.id = cl.concept_id WHERE cl.work_id = $1", wid) == new
    assert await q("SELECT artist FROM work_search WHERE id = $1", wid) == "rebind-artist"
    moved = await q(claimed, wid)
    async with state.store.acquire() as conn:
        await derive.derive_works(conn, [wid])
        await mat_matches(conn)
    assert await q(claimed, wid) == moved
    assert await q("SELECT count(*) FROM concepts WHERE slug = 'rebind-artist'") == 2
    print("  ok  a person's claims follow the work into the new profile, once")

    again = await catalog_api.edit_collection(A, catalog_api.CollectionEdit(profile=new))
    assert again["job_ids"] == [], again
    print("  ok  naming the profile a collection already has queues nothing")
    async with state.store.acquire() as conn:
        await conn.execute("DELETE FROM model_profile_members WHERE model_version_id = $1", vid)


async def run() -> None:
    await state.store.connect()
    try:
        async with state.store.acquire() as conn:
            await clean(conn)
        with tempfile.TemporaryDirectory() as one, tempfile.TemporaryDirectory() as two:
            await main(one, two)
        with tempfile.TemporaryDirectory() as one:
            await rebind(one)
    finally:
        async with state.store.acquire() as conn:
            await clean(conn)
        await state.store.close()
    print("all collection endpoint checks passed")


asyncio.run(run())
