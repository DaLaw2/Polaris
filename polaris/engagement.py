"""User engagement: ratings and view history."""

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from polaris import state
from polaris.models import profiles
from polaris.search.api import _work_to_item_resolved, WorkItem
from polaris.search.queries import row_to_work, tags_by_work

router = APIRouter()


async def _default_profile() -> int | None:
    async with state.store.acquire() as conn:
        return await profiles.profile_for(conn)


async def _work_id(conn, path: str) -> int:
    wid = await conn.fetchval(
        "SELECT work_id FROM work_paths WHERE path = $1 "
        "ORDER BY present DESC, last_seen DESC LIMIT 1", path)
    if not wid:
        raise HTTPException(404, "work not found")
    return wid


class RatingBody(BaseModel):
    rating: float | None = None


@router.put("/api/work/rating")
async def set_rating(path: str = Query(...), body: RatingBody = ...):
    if body.rating is not None and not (0 <= body.rating <= 5):
        raise HTTPException(400, "rating must be 0–5")
    async with state.store.acquire() as conn:
        wid = await _work_id(conn, path)
        await conn.execute(
            "UPDATE works SET user_rating = $1 WHERE id = $2",
            body.rating, wid)
    return {"ok": True}


@router.post("/api/work/view")
async def record_view(path: str = Query(...)):
    async with state.store.acquire() as conn:
        wid = await _work_id(conn, path)
        await conn.execute(
            "INSERT INTO work_views (work_id) VALUES ($1)", wid)
    return {"ok": True}


class HistoryEntry(BaseModel):
    work: WorkItem
    viewed_at: str
    view_count: int


@router.get("/api/history")
async def history(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    profile: int | None = Query(None),
):
    if profile is None:
        profile = await _default_profile()
    async with state.store.acquire() as conn:
        total = await conn.fetchval(
            "SELECT COUNT(DISTINCT v.work_id) FROM work_views v "
            "JOIN work_identity i ON i.id = v.work_id "
            "JOIN collections c ON c.name = i.collection "
            "  AND c.profile_id = $1", profile)
        rows = await conn.fetch(
            "SELECT w.*, g.last_viewed, g.view_count "
            "FROM ("
            "  SELECT v.work_id, MAX(v.viewed_at) AS last_viewed, "
            "         COUNT(*)::int AS view_count "
            "  FROM work_views v "
            "  JOIN work_identity i ON i.id = v.work_id "
            "  JOIN collections c ON c.name = i.collection "
            "    AND c.profile_id = $1 "
            "  GROUP BY v.work_id "
            "  ORDER BY last_viewed DESC "
            "  LIMIT $2 OFFSET $3"
            ") g JOIN works_effective w ON w.id = g.work_id",
            profile, limit, offset)
        by_work = await tags_by_work(conn, [r["id"] for r in rows])

    items = []
    for r in rows:
        work = row_to_work(r, by_work[r["id"]])
        item = await _work_to_item_resolved(work, profile)
        items.append(HistoryEntry(
            work=item, viewed_at=str(r["last_viewed"]),
            view_count=r["view_count"]))
    return {"results": items, "total": total or 0}


@router.get("/api/frequent")
async def frequent(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    profile: int | None = Query(None),
):
    if profile is None:
        profile = await _default_profile()
    async with state.store.acquire() as conn:
        total = await conn.fetchval(
            "SELECT COUNT(DISTINCT v.work_id) FROM work_views v "
            "JOIN work_identity i ON i.id = v.work_id "
            "JOIN collections c ON c.name = i.collection "
            "  AND c.profile_id = $1", profile)
        rows = await conn.fetch(
            "SELECT w.*, g.last_viewed, g.view_count "
            "FROM ("
            "  SELECT v.work_id, MAX(v.viewed_at) AS last_viewed, "
            "         COUNT(*)::int AS view_count "
            "  FROM work_views v "
            "  JOIN work_identity i ON i.id = v.work_id "
            "  JOIN collections c ON c.name = i.collection "
            "    AND c.profile_id = $1 "
            "  GROUP BY v.work_id "
            "  ORDER BY view_count DESC, last_viewed DESC "
            "  LIMIT $2 OFFSET $3"
            ") g JOIN works_effective w ON w.id = g.work_id",
            profile, limit, offset)
        by_work = await tags_by_work(conn, [r["id"] for r in rows])

    items = []
    for r in rows:
        work = row_to_work(r, by_work[r["id"]])
        item = await _work_to_item_resolved(work, profile)
        items.append(HistoryEntry(
            work=item,
            viewed_at=str(r["last_viewed"]),
            view_count=r["view_count"]))
    return {"results": items, "total": total or 0}


class SearchBody(BaseModel):
    terms: str


@router.post("/api/search/record")
async def record_search(body: SearchBody):
    terms = body.terms.strip()
    if not terms:
        return {"ok": True}
    async with state.store.acquire() as conn:
        await conn.execute(
            "INSERT INTO search_history (terms) VALUES ($1)", terms)
    return {"ok": True}


class SearchEntry(BaseModel):
    terms: str
    count: int
    last_searched: str


@router.get("/api/searches")
async def searches(
    limit: int = Query(20, ge=1, le=100),
    mode: str = Query("popular"),
):
    async with state.store.acquire() as conn:
        if mode == "recent":
            rows = await conn.fetch(
                "SELECT DISTINCT ON (terms) terms, searched_at "
                "FROM search_history ORDER BY terms, searched_at DESC")
            sorted_rows = sorted(rows, key=lambda r: r["searched_at"],
                                 reverse=True)[:limit]
            return [SearchEntry(terms=r["terms"], count=1,
                                last_searched=str(r["searched_at"]))
                    for r in sorted_rows]
        rows = await conn.fetch(
            "SELECT terms, COUNT(*)::int AS count, "
            "       MAX(searched_at) AS last_searched "
            "FROM search_history GROUP BY terms "
            "ORDER BY count DESC, last_searched DESC "
            "LIMIT $1", limit)
        return [SearchEntry(terms=r["terms"], count=r["count"],
                            last_searched=str(r["last_searched"]))
                for r in rows]
