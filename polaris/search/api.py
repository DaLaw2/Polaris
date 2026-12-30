"""HTTP endpoints for searching and reading works."""

import asyncio
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel

from polaris import state
from polaris.catalog.api import _size
from polaris.derivation.api import _profile
from polaris.models import profiles
from polaris.search import queries
from polaris.search.engine import LEAD
from polaris.search.near import groups as near_groups
from polaris.vocabulary.api import (
    _author_display_cache,
    _series_display_cache,
    _sync_vocabulary,
)

router = APIRouter()


class WorkItem(BaseModel):
    """One work as the frontend consumes it.

    No `id`: the UI addresses a work by `folder_path` everywhere, and
    filling one cost `/api/work` a second query per drawer open.
    `/api/tags/visible` returns artist tags for the one caller that wants
    them.

    `rating`, `color_mode`, `work_type` and `collection` carry no defaults.
    `works_effective` is where a work with no evidence is decided about,
    and a `= "comic"` in a response model does not fall back to that
    decision, it overwrites it. None reaches the client as null, and the
    client shows nothing rather than a guess.
    """

    folder_path: str
    folder_name: str
    collection: str | None = None
    artist: str | None = None
    title: str | None = None
    series: str | None = None
    series_display: str | None = None
    artist_display: str | None = None
    language: str | None = None
    rating: str | None = None
    color_mode: str | None = None
    work_type: str | None = None
    total_images: int = 0
    has_video: bool = False
    duration_s: float | None = None
    user_rating: float | None = None
    general_tags: dict[str, float] = {}
    character_tags: dict[str, float] = {}
    copyright_tags: dict[str, float] = {}

    class Config:
        from_attributes = True


class SearchResultItem(BaseModel):
    work: WorkItem
    score: float = 0.0
    matched_tags: list[str] = []
    places: list[dict] | None = None


class StatsResponse(BaseModel):
    total_works: int
    by_rating: dict[str, int]
    by_color: dict[str, int]
    by_type: dict[str, int]
    top_tags: dict[str, int]
    top_series: dict[str, int]


async def _resolve_series_display(profile: int | None,
                                  series: str | None) -> str | None:
    """Resolve a series name to its Chinese display name in this profile."""
    if not series or not state.entity_mgr:
        return series
    key = (profile, series)
    if key in _series_display_cache:
        return _series_display_cache[key]
    entity = await state.entity_mgr.resolve_name(profile, series, "series")
    display = entity.get("display_zh") or series if entity else series
    _series_display_cache[key] = display
    return display


async def _resolve_author_display(profile: int | None,
                                  artist: str | None) -> str | None:
    """Resolve an author name to its Chinese display name in this profile."""
    if not artist or not state.entity_mgr:
        return artist
    key = (profile, artist)
    if key in _author_display_cache:
        return _author_display_cache[key]
    entity = await state.entity_mgr.resolve_name(profile, artist, "artist")
    display = entity.get("display_zh") or artist if entity else artist
    _author_display_cache[key] = display
    return display


LIST_TAGS = 12


def _work_to_item(w, tag_limit: int | None = LIST_TAGS) -> WorkItem:
    """Convert a WorkAnalysis to a WorkItem. None sends every tag."""
    visible_tags = w.general_tags
    if tag_limit is not None and len(visible_tags) > tag_limit:
        visible_tags = dict(list(visible_tags.items())[:tag_limit])
    return WorkItem(
        folder_path=w.folder_path,
        folder_name=w.folder_name,
        collection=getattr(w, "collection", None),
        artist=w.metadata.artist,
        title=w.metadata.title,
        series=w.metadata.series,
        language=w.metadata.language,
        rating=w.rating,
        color_mode=w.color_mode,
        work_type=w.work_type,
        total_images=getattr(w, 'total_images', 0),
        has_video=getattr(w, 'has_video', False),
        duration_s=getattr(w, 'duration_s', None),
        user_rating=getattr(w, 'user_rating', None),
        general_tags=visible_tags,
        character_tags=w.character_tags,
        copyright_tags=getattr(w, 'copyright_tags', {}),
    )


async def _work_to_item_resolved(w, profile: int | None,
                                 tag_limit: int | None = LIST_TAGS) -> WorkItem:
    """Convert with display names resolved in this profile (async)."""
    item = _work_to_item(w, tag_limit)
    item.series_display = await _resolve_series_display(profile, w.metadata.series)
    item.artist_display = await _resolve_author_display(profile, w.metadata.artist)
    return item


async def _searched(profile: int | None) -> int | None:
    """The profile a search covers: the one asked for, else the default."""
    if profile is not None:
        return profile
    async with state.store.acquire() as conn:
        return await profiles.profile_for(conn)


def _collection(name: str) -> str | None:
    """Turn the query parameter into what the engine expects.

    `all` is spelled out rather than left to an omitted parameter, so that
    searching every collection is something a caller has to mean. An
    omitted one is `LEAD`, which the engine resolves against the database.
    Several, comma separated, is ordinary: a collection narrows a search
    the way an artist does, and nobody would accept picking one artist.
    """
    name = name.strip()
    return None if name.lower() == "all" else (name or LEAD)


@router.get("/api/search", response_model=list[SearchResultItem])
async def search(
    q: str = Query(..., description="Search terms, e.g. '中文 全彩 女僕'"),
    mode: str = Query("AND", description="AND or OR"),
    limit: int = Query(50, ge=1, le=200),
    collection: str = Query(
        "",
        description="Collections to search, comma separated; omit for the "
                    "searchable ones, 'all' for every collection",
    ),
    profile: int | None = Query(None, description="Model profile whose "
                                "collections to search; omit for the default"),
):
    """Tag-based search. Supports Chinese aliases and entity resolution."""
    await _sync_vocabulary()
    profile = await _searched(profile)
    terms = q.strip().split()

    resolved_terms = []
    for term in terms:
        entity = await state.entity_mgr.resolve_name(profile, term)
        if entity:
            resolved_terms.append(entity["canonical"])
        else:
            resolved_terms.append(term)

    results = await state.engine.search_tags(
        resolved_terms, mode=mode, limit=limit,
        collection=_collection(collection), profile=profile,
    )
    items = []
    for r in results:
        item = await _work_to_item_resolved(r.work, profile)
        items.append(SearchResultItem(work=item, score=r.score, matched_tags=r.matched_tags))
    return items


@router.get("/api/search/faceted")
async def search_faceted(
    q: str = Query("", description="Free tag terms, space separated"),
    exclude: str = Query("", description="Tags that disqualify a work"),
    artist: str = Query(""),
    series: str = Query(""),
    title: str = Query(""),
    character: str = Query("", description="Comma separated character tags"),
    copyright_: str = Query("", alias="copyright"),
    rating: str = Query("", description="Comma separated"),
    color_mode: str = Query(""),
    work_type: str = Query(""),
    language: str = Query(""),
    mode: str = Query("AND"),
    sort: str = Query("newest"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    facets: bool = Query(True),
    collection: str = Query(
        "",
        description="Collection to search; omit for the lead one, "
                    "'all' for every collection",
    ),
    copies: bool = Query(False, description="Only works a second path repeats"),
    near: Annotated[float | None, Query(
        ge=0.5, le=1.0, description="With copies: also works this alike")] = None,
    profile: int | None = Query(None, description="Model profile whose "
                                "collections to search; omit for the default"),
):
    """Multi-dimensional search with facet counts.

    Every dimension is optional and they compose: artist + series + tag +
    colour + rating in one query. Returns the page of results, the total
    match count for paging, and per-dimension value counts so the UI can
    show what narrowing further would yield.
    """
    await _sync_vocabulary()
    profile = await _searched(profile)

    def _split(raw: str) -> list[str]:
        """Split a term list, keeping multi-word terms intact.

        Commas are the explicit separator — the UI joins its tag chips
        with them — so when they are present a term may contain spaces
        ("school uniform", "long hair"). Only a comma-free string is
        split on whitespace, which keeps a typed "maid nurse" working.
        """
        parts = raw.split(",") if "," in raw else raw.split()
        return [p.strip() for p in parts if p.strip()]

    groups = {}
    if copies and near is not None:
        async with state.store.acquire() as conn:
            groups = await near_groups(conn, near, profile)

    terms = _split(q)
    resolved = []
    for term in terms:
        entity = await state.entity_mgr.resolve_name(profile, term)
        resolved.append(entity["canonical"] if entity else term)

    payload = await state.engine.search_faceted(
        tags=resolved,
        exclude_tags=_split(exclude),
        category_tags={
            "character": _split(character),
            "copyright": _split(copyright_),
        },
        text={"artist": artist, "series": series, "title": title},
        enums={
            "rating": _split(rating),
            "color_mode": _split(color_mode),
            "work_type": _split(work_type),
            "language": _split(language),
        },
        mode=mode,
        sort=sort,
        limit=limit,
        offset=offset,
        with_facets=facets,
        collection=_collection(collection),
        copies=copies,
        near=list(groups),
        profile=profile,
    )

    items = []
    for r in payload["results"]:
        item = await _work_to_item_resolved(r.work, profile)
        items.append(SearchResultItem(
            work=item, score=r.score, matched_tags=r.matched_tags,
        ))

    if copies:
        await _attach_places(items, groups)
    return {
        "results": items,
        "total": payload["total"],
        "facets": payload["facets"],
        "limit": limit,
        "offset": offset,
    }


def _sim_filters(artist, series, title, rating, color_mode, work_type, language):
    text = {k: v for k, v in (("artist", artist), ("series", series),
                              ("title", title)) if v}
    enums = {}
    for k, v in [("rating", rating), ("color_mode", color_mode),
                 ("work_type", work_type), ("language", language)]:
        if v:
            enums[k] = [x.strip() for x in v.split(",") if x.strip()]
    return text or None, enums or None


@router.get("/api/similar")
async def similar(
    path: str = Query(..., description="Folder path of reference work"),
    embedding: str = Query("style", description="style or wd"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    collection: str = Query(""),
    copies: bool = Query(False),
    artist: str = Query(""),
    series: str = Query(""),
    rating: str = Query(""),
    color_mode: str = Query(""),
    work_type: str = Query(""),
    language: str = Query(""),
    title: str = Query(""),
    profile: int | None = Query(None, description="Model profile whose "
                                "collections to search; omit for the default"),
):
    """Find works with similar visual style, with filters and pagination."""
    await _sync_vocabulary()
    profile = await _searched(profile)
    text, enums = _sim_filters(artist, series, title, rating, color_mode,
                               work_type, language)
    data = await state.engine.search_similar(
        reference_path=path,
        embedding_type=embedding,
        limit=limit,
        offset=offset,
        collection=_collection(collection),
        copies=copies,
        text=text,
        enums=enums,
        profile=profile,
    )
    items = []
    for r in data["results"]:
        item = await _work_to_item_resolved(r.work, profile)
        items.append(SearchResultItem(work=item, score=r.score))
    if copies:
        await _attach_places(items)
    return {"results": items, "total": data["total"]}


@router.get("/api/hybrid")
async def hybrid(
    q: str = Query(..., description="Tag filter terms"),
    similar_to: str = Query(..., description="Folder path for similarity"),
    embedding: str = Query("style"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    collection: str = Query(""),
    copies: bool = Query(False),
    artist: str = Query(""),
    series: str = Query(""),
    rating: str = Query(""),
    color_mode: str = Query(""),
    work_type: str = Query(""),
    language: str = Query(""),
    title: str = Query(""),
    profile: int | None = Query(None, description="Model profile whose "
                                "collections to search; omit for the default"),
):
    """Filter by tags, rank by similarity, with filters and pagination."""
    await _sync_vocabulary()
    profile = await _searched(profile)
    terms = q.strip().split()
    text, enums = _sim_filters(artist, series, title, rating, color_mode,
                               work_type, language)
    data = await state.engine.search_hybrid(
        tags=terms,
        similar_to=similar_to,
        embedding_type=embedding,
        limit=limit,
        offset=offset,
        collection=_collection(collection),
        copies=copies,
        text=text,
        enums=enums,
        profile=profile,
    )
    items = []
    for r in data["results"]:
        item = await _work_to_item_resolved(r.work, profile)
        items.append(SearchResultItem(work=item, score=r.score, matched_tags=r.matched_tags))
    if copies:
        await _attach_places(items)
    return {"results": items, "total": data["total"]}


@router.get("/api/work", response_model=WorkItem | None)
async def get_work(path: str = Query(...)):
    """Get details for a single work.

    No id lookup: the overrides endpoints take a path and resolve the id
    themselves.
    """
    await _sync_vocabulary()
    async with state.store.acquire() as conn:
        w = await queries.get_work(conn, path)
        if not w:
            return None
        profile = await profiles.profile_for(conn, w.collection)
    return await _work_to_item_resolved(w, profile, tag_limit=None)


@router.get("/api/stats", response_model=StatsResponse)
async def stats(profile: int | None = None):
    """Statistics over one profile's works."""
    async with state.store.acquire() as conn:
        pid, _ = await _profile(conn, profile)
        return await queries.stats(conn, pid)


async def _places(paths: list[str],
                  near: dict[int, list[tuple[int, float]]] | None = None
                  ) -> dict[str, list[dict]]:
    """Each work's own path, every copy of it, and the works that look
    like it when `near` names them, keyed by the work's path.

    Read against the disk now -- sizes, and whether each is still there --
    so a copy deleted since the last scan says so instead of waiting for
    one.
    """
    near = near or {}
    async with state.store.acquire() as conn:
        rows = await conn.fetch(
            "SELECT p.path, p.collection, p.work_id, "
            "       array_remove(array_agg(c.path ORDER BY c.path), NULL) AS copies, "
            "       array_remove(array_agg(c.collection ORDER BY c.path), NULL) AS colls "
            "FROM work_paths p LEFT JOIN work_copies c ON c.work_id = p.work_id "
            "WHERE p.present AND p.path = ANY($1::text[]) "
            "GROUP BY p.path, p.collection, p.work_id", paths)
        members = {m for r in rows for m, _ in near.get(r["work_id"], ())}
        where = {r["work_id"]: r for r in await conn.fetch(
            "SELECT DISTINCT ON (work_id) work_id, path, collection "
            "FROM work_paths WHERE present AND work_id = ANY($1::int[]) "
            "ORDER BY work_id, last_seen DESC", list(members))}

    def place(path, collection, copy, score=None):
        size = _size(Path(path))
        return {"path": path, "collection": collection, "copy": copy,
                "exists": size is not None, "bytes": size, "score": score}

    def measure():
        return {r["path"]: [place(r["path"], r["collection"], False)]
                + [place(c, k, True) for c, k in zip(r["copies"], r["colls"])]
                + [place(where[m]["path"], where[m]["collection"], True, s)
                   for m, s in near.get(r["work_id"], ()) if m in where]
                for r in rows}

    return await asyncio.to_thread(measure)


async def _attach_places(items: list["SearchResultItem"],
                         near: dict[int, list[tuple[int, float]]] | None = None
                         ) -> None:
    """Fill `places` on a page of results, in one query."""
    found = await _places([i.work.folder_path for i in items], near)
    for i in items:
        i.places = found.get(i.work.folder_path, [])
