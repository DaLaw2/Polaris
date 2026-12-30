"""Search engine: tag queries, similarity search, and hybrid queries.

Supports three query modes:
1. Tag search: filter by exact tags (AND/OR)
2. Similarity search: find works similar to a reference by embedding distance
3. Hybrid: filter by tags, rank by similarity
"""

import asyncio
import math
import re
from collections import Counter
from typing import Protocol

import numpy as np

from polaris.models import profiles
from polaris.shared.db import Store, data_version

from .domain import SearchResult
from .queries import row_to_work, tags_by_work

LEAD = ""


async def scope(conn, collection: str | None,
                profile: int | None) -> tuple[int | None, list[str], list[str]]:
    """The profile searched, the collections a search covers, and every
    collection bound to that profile.

    No profile is the default one. LEAD is the profile's searchable
    collections, or all of them when none is; None is all of them. Names
    outside the profile drop out, so naming only those finds nothing.
    """
    if profile is None:
        profile = await profiles.profile_for(conn)
    rows = await conn.fetch(
        "SELECT name, searchable FROM collections WHERE profile_id = $1 "
        "ORDER BY ordinal, name", profile)
    own = [r["name"] for r in rows]
    if collection == LEAD:
        return profile, [r["name"] for r in rows if r["searchable"]] or own, own
    names = {n.strip() for n in (collection or "").split(",") if n.strip()}
    return profile, [n for n in own if n in names] if names else own, own


class TagVocabulary(Protocol):
    """What the engine needs to turn query terms into tag names.

    Structural typing, like TaggerBackend: EntityManager satisfies this
    without importing anything from here, and tests can pass a stub.
    """

    def resolve_tag(self, term: str) -> str | None:
        """Map a term in any language onto a Danbooru tag, or None."""
        ...

    def expand_synonyms(self, profile: int | None, tag: str) -> list[str]:
        """Return the tag plus any tags the profile declared synonymous to it."""
        ...

    def resolve_filter(self, profile: int | None,
                       term: str) -> tuple[str, str] | None:
        """Map a term onto a (field, value) filter by the profile's concepts,
        or None if it is a tag."""
        ...

FILTER_KINDS = ("language", "rating", "color_mode", "work_type",
                "artist", "series")


LATIN = "0-9A-Za-z\u00c0-\u024f"


def name_pattern(value: str) -> str:
    """A case-insensitive regex for `value` inside a name, taken literally.

    Where its edge is a Latin letter or digit, the neighbour must not be
    one, so "sen" finds "Suihei Sen" and "原神Sen" but not "Sensei"; CJK
    has no word breaks and matches anywhere. Runs of spaces match any
    whitespace.
    """
    value = " ".join(value.split())
    body = re.sub(r"([^\w\s])", r"\\\1", value).replace(" ", r"\s+")
    latin = re.compile(f"[{LATIN}]")
    head = f"(^|[^{LATIN}])" if latin.match(value[:1]) else ""
    tail = f"($|[^{LATIN}])" if latin.match(value[-1:]) else ""
    return head + body + tail


HAS_COPIES = "EXISTS (SELECT 1 FROM work_copies c WHERE c.work_id = w.id)"


class SearchEngine:
    """Multi-mode search engine backed by PostgreSQL + pgvector."""

    EFFECTIVE_CTE = ""

    PAGING_TIEBREAK = ", w.id DESC"

    @staticmethod
    def _with(cte: str) -> str:
        """`WITH …` when there is a CTE, nothing when there is not."""
        return f"WITH {cte}" if cte.strip() else ""

    def __init__(self, store: Store, vocabulary: TagVocabulary | None = None):
        self.store = store
        self.vocabulary = vocabulary
        self._facet_version = None
        self._facet_cache: dict[tuple, dict] = {}

    def _expand(self, profile: int | None, tag: str) -> list[str]:
        """Query tag plus the synonyms the profile declared (just the tag if
        none)."""
        if self.vocabulary is None:
            return [tag]
        return self.vocabulary.expand_synonyms(profile, tag)

    def _resolve(self, terms: list[str]) -> list[str]:
        """Map query terms in any language onto Danbooru tag names."""
        if self.vocabulary is None:
            return terms
        return [self.vocabulary.resolve_tag(t) or t for t in terms]

    OVERLAY_FIELDS = ("artist", "series", "language")

    @staticmethod
    def _filter_condition(field_name: str, value: str, bind) -> str:
        """One field filter from a typed query term.

        Rating is the one field where asking for a value does not mean
        asking for exactly that value. This was written out twice, in
        `search_tags` and in `search_hybrid`, as the literal
        `w.rating IN ('questionable', 'explicit')` guarded by
        `value == 'explicit'` — a rule about which rating outranks which,
        stated in Python, in two places, while `rating_order` sat in the
        database holding precisely that ordering and being consulted by
        nobody. Adding a fifth rating meant finding both copies.

        The rule the ranks express: a rating term means that rating and
        everything stronger. The single exception is the mildest rating,
        which is the floor of the scale — "at or above the floor" is every
        work in the library, which is not what anyone typing it means, so
        the floor matches exactly itself. A value that is not a rating at
        all matches nothing, exactly as the equality test it replaces did.
        """
        if field_name in SearchEngine.OVERLAY_FIELDS:
            return f"""
                EXISTS (
                    SELECT 1 FROM work_claims_ranked cr
                    WHERE cr.work_id = w.id
                      AND cr.field = {bind(field_name)}
                      AND cr.value = {bind(value)})
            """
        if field_name != "rating":
            return f"w.{field_name} = {bind(value)}"
        v = bind(value)
        return f"""
            w.rating IN (
                SELECT r.name
                FROM rating_order r, rating_order q
                WHERE q.name = {v}
                  AND (r.name = q.name
                       OR (r.rank >= q.rank
                           AND q.rank > (SELECT MIN(rank) FROM rating_order))))
        """

    @staticmethod
    def _claim_layer(filters: list[tuple[str, str]], bind) -> str:
        """The strongest claimant that answered a field term, per work, so
        a person's answer ranks above a model's. Empty when no overlay
        field was asked for."""
        overlay = [(f, v) for f, v in filters
                   if f in SearchEngine.OVERLAY_FIELDS]
        if not overlay:
            return ""
        fields = bind([f for f, _ in overlay])
        values = bind([v for _, v in overlay])
        return f"""
            claim_layer AS (
                SELECT DISTINCT ON (cr.work_id)
                       cr.work_id, cr.priority
                FROM work_claims_ranked cr
                JOIN unnest({fields}::text[], {values}::text[])
                     AS q(field, value)
                  ON q.field = cr.field AND q.value = cr.value
                ORDER BY cr.work_id, cr.priority DESC
            )
        """

    async def _weights(self, tags: list[str], collection: list[str]) -> list[float]:
        """Each query tag's share of the score: `idf(tag)`, normalised.

        IDF stops a tag like `blush` — present in nearly every work —
        from counting as much as a rare one. Read on a connection of its
        own, so it can run while the filter does.
        """
        if not tags:
            return []
        async with self.store.acquire() as conn:
            n_works = await conn.fetchval(
                "SELECT COUNT(*) FROM work_search "
                "WHERE collection = ANY($1::text[])",
                collection
            ) or 1
            rows = await conn.fetch(
                """SELECT et.tag, COUNT(DISTINCT et.work_id) AS df
                   FROM effective_tags et
                   JOIN work_search w ON w.id = et.work_id
                   WHERE et.tag = ANY($1::text[])
                     AND w.collection = ANY($2::text[])
                   GROUP BY et.tag""",
                tags, collection,
            )
        df = {r["tag"]: r["df"] for r in rows}
        weights = [math.log(1 + n_works / (1 + df.get(t, 0))) for t in tags]
        total_w = sum(weights) or 1.0
        return [w / total_w for w in weights]

    @staticmethod
    def _relevance(tags: list[str], weights: list[float], bind,
                   ids: str = "") -> tuple[str, str]:
        """Build the relevance CTE and ORDER BY for a tag query.

        Score is the sum over matched tags of `weight × confidence`;
        confidence separates a work that scored 0.95 on a tag from one
        that scored 0.41, which is the only signal left in AND mode where
        every result matches every tag.

        Computing this in SQL is the point: the score has to exist before
        ORDER BY and LIMIT run, or the page returns the newest matches
        rather than the best ones.

        Args:
            tags: Query tags to weight by.
            weights: From `_weights`, one per tag.
            bind: Callable that appends a parameter and returns its
                placeholder, so numbering stays consistent with the
                caller's WHERE clause.
            ids: Placeholder of an int[] of the result ids; scores only
                those works when given.

        Returns:
            (cte_fragment, order_by). Both empty when there are no tags —
            relevance is undefined for a pure facet browse.
        """
        if not tags:
            return "", ""

        summed: dict[str, float] = {}
        for t, w in zip(tags, weights):
            summed[t] = summed.get(t, 0.0) + w
        tag_ph = bind(list(summed))
        weight_ph = bind(list(summed.values()))
        only = f"AND et.work_id = ANY({ids}::int[])" if ids else ""
        cte = f"""
            relevance AS (
                SELECT et.work_id,
                       SUM(et.confidence * ({weight_ph}::float8[])
                           [array_position({tag_ph}::text[], et.tag)]) AS score
                FROM effective_tags et
                WHERE et.tag = ANY({tag_ph}::text[])
                {only}
                GROUP BY et.work_id
            )
        """
        return cte, "COALESCE(r.score, 0) DESC, w.id DESC"

    async def search_tags(
        self,
        tags: list[str],
        mode: str = "AND",
        limit: int = 50,
        collection: str | None = LEAD,
        profile: int | None = None,
    ) -> list[SearchResult]:
        """Search for works matching the given tags.

        Args:
            tags: List of tag names or aliases.
            mode: 'AND' (all tags required) or 'OR' (any tag matches).
            limit: Maximum results to return.
            collection: Which collection to search. `None` searches all of
                them, which is a deliberate act — the default is the main
                corpus, so a reference collection stays out of the way
                until it is asked for by name.
            profile: Whose collections to search; None for the default.

        Returns:
            List of SearchResult sorted by number of matched tags.
        """
        async with self.store.acquire() as conn:
            profile, collection, _ = await scope(conn, collection, profile)
        filters, content_tags = self._parse_query_terms(profile, tags)
        expanded = [self._expand(profile, t) for t in content_tags]
        rank_tags = [t for group in expanded for t in group]
        weights = await self._weights(rank_tags, collection)

        async with self.store.acquire() as conn:
            conditions = ["TRUE"]
            params: list = []

            def _bind(value) -> str:
                params.append(value)
                return f"${len(params)}"

            conditions.append(
                f"w.collection = ANY({_bind(collection)}::text[])")

            for field_name, value in filters:
                conditions.append(
                    self._filter_condition(field_name, value, _bind))

            if content_tags and mode == "AND":
                for group in expanded:
                    conditions.append(f"""
                        EXISTS (
                            SELECT 1 FROM effective_tags et
                            WHERE et.work_id = w.id
                              AND et.tag = ANY({_bind(group)}::text[])
                        )
                    """)
            elif content_tags and mode == "OR":
                flat = [t for group in expanded for t in group]
                conditions.append(f"""
                    EXISTS (
                        SELECT 1 FROM effective_tags et
                        WHERE et.work_id = w.id
                          AND et.tag = ANY({_bind(flat)}::text[])
                    )
                """)

            where = " AND ".join(conditions)
            rel_cte, rel_order = self._relevance(rank_tags, weights, _bind)
            claim_cte = self._claim_layer(filters, _bind)
            rel_select = "r.score" if rel_cte else "NULL::float8"
            rel_join = "LEFT JOIN relevance r ON r.work_id = w.id" if rel_cte else ""
            claim_join = ("LEFT JOIN claim_layer cl ON cl.work_id = w.id"
                          if claim_cte else "")
            claim_order = "COALESCE(cl.priority, 0) DESC, " if claim_cte else ""
            order = (claim_order + (rel_order or "w.id DESC")
                     + self.PAGING_TIEBREAK)

            rows = await conn.fetch(f"""
                {self._with(", ".join(c for c in (rel_cte, claim_cte) if c.strip()))}
                SELECT w.*, {rel_select} AS relevance,
                       (SELECT array_agg(et.tag)
                        FROM effective_tags et
                        WHERE et.work_id = w.id AND et.category = 'general')
                       AS all_tags
                FROM works_effective w
                {rel_join}
                {claim_join}
                WHERE {where}
                ORDER BY {order}
                LIMIT {_bind(limit)}
            """, *params)

            by_work = await tags_by_work(conn, (r["id"] for r in rows))
            results = []
            for row in rows:
                work = row_to_work(row, by_work[row["id"]])
                matched = [t for t in content_tags if t in (row["all_tags"] or [])]
                results.append(SearchResult(
                    work=work,
                    score=float(row["relevance"] or 0.0),
                    matched_tags=matched,
                ))

            return results

    _TEXT_FIELDS = ("artist", "series", "title")
    _ENUM_FIELDS = ("rating", "color_mode", "work_type", "language")
    _TAG_CATEGORIES = {"artist": ("artist",), "series": ("series", "copyright")}

    @staticmethod
    async def _spellings(conn, profile: int | None, kind: str,
                         value: str) -> list[str]:
        """The value and every spelling of the profile's concepts it names,
        lowercased."""
        rows = await conn.fetch(
            """WITH ids AS (
                   SELECT id FROM concepts
                   WHERE profile_id = $3 AND kind = $1 AND lower(slug) = lower($2)
                   UNION
                   SELECT t.concept_id FROM term_map t
                   JOIN concepts c ON c.id = t.concept_id
                   WHERE c.profile_id = $3 AND c.kind = $1
                     AND lower(t.term) = lower($2))
               SELECT lower(slug) AS name FROM concepts WHERE id IN (SELECT id FROM ids)
               UNION
               SELECT lower(term) FROM term_map WHERE concept_id IN (SELECT id FROM ids)""",
            kind, value, profile)
        return sorted({value.lower(), *(r["name"] for r in rows)})

    async def _text_conditions(self, conn, profile, text, _bind) -> list[str]:
        """WHERE fragments for the metadata text filters.

        An artist or series is one identity: the value matches a work whose
        own column, or any artist (series) it was tagged or claimed with, is
        the value or another spelling of the same concept. Nothing partial,
        so "SeN" never finds "Musenmai". The title is a name: a Latin word
        only matches whole, so "sen" finds "Suihei Sen" but not "Sensei";
        CJK has no word breaks and matches as a substring.
        """
        out = []
        for field, value in text.items():
            if field == "title":
                out.append(f"w.title ~* {_bind(name_pattern(value))}")
                continue
            names = _bind(await self._spellings(conn, profile, field, value))
            cats = _bind(list(self._TAG_CATEGORIES[field]))
            out.append(f"(lower(w.{field}) = ANY({names}::text[])"
                       f" OR EXISTS (SELECT 1 FROM effective_tags et"
                       f" WHERE et.work_id = w.id AND et.category = ANY({cats}::text[])"
                       f" AND lower(et.tag) = ANY({names}::text[])))")
        return out

    async def search_faceted(
        self,
        *,
        tags: list[str] | None = None,
        exclude_tags: list[str] | None = None,
        category_tags: dict[str, list[str]] | None = None,
        text: dict[str, str] | None = None,
        enums: dict[str, list[str]] | None = None,
        mode: str = "AND",
        sort: str = "relevance",
        limit: int = 50,
        offset: int = 0,
        with_facets: bool = True,
        collection: str | None = LEAD,
        copies: bool = False,
        near: list[int] | None = None,
        profile: int | None = None,
    ) -> dict:
        """Search across every dimension at once, with facet counts.

        The plain tag search can only answer "which works carry this tag".
        This answers "works by this artist, in this series, that are full
        colour, tagged X but not Y" — which is what the collection is
        actually browsed by.

        Args:
            tags: Free tag terms, matched against any category.
            exclude_tags: Terms whose presence disqualifies a work.
            category_tags: Category-scoped terms, e.g.
                {"character": [...], "copyright": [...]}.
            text: Substring filters on metadata columns (see _TEXT_FIELDS).
            enums: Exact multi-value filters (see _ENUM_FIELDS).
            mode: "AND" (every tag) or "OR" (any tag) for `tags`.
            sort: relevance | newest | oldest | title | pages.
            collection: Which collection to search; `None` for all of the
                profile's. The facet counts follow it, so browsing never
                offers a value that belongs to a collection the results
                cannot contain; the collection facet lists the profile's.
            copies: Only works a second path repeats. The facet counts
                follow it too.
            near: With `copies`, these works count too: the leaders of
                near-duplicate groups.
            profile: Whose collections to search; None for the default.

        Facets are kept per result set until the data version moves, so
        paging or repeating a search skips counting them again.

        Returns:
            {"results": [SearchResult], "total": int, "facets": {...}}
        """
        async with self.store.acquire() as conn:
            profile, collection, own = await scope(conn, collection, profile)
        tags = self._resolve([t for t in (tags or []) if t])
        exclude_tags = self._resolve([t for t in (exclude_tags or []) if t])
        category_tags = {k: [v for v in vs if v]
                         for k, vs in (category_tags or {}).items() if vs}
        text = {k: v.strip() for k, v in (text or {}).items()
                if v and v.strip() and k in self._TEXT_FIELDS}
        enums = {k: [v for v in vs if v]
                 for k, vs in (enums or {}).items() if k in self._ENUM_FIELDS and vs}

        conditions: list[str] = ["TRUE"]
        params: list = []

        def _bind(value) -> str:
            """Append a parameter and return its placeholder.

            Binding and numbering have to happen together: a helper that only
            returns the next number hands out the same one twice when a single
            f-string needs two placeholders.
            """
            params.append(value)
            return f"${len(params)}"

        collection_slot = len(params)
        conditions.append(f"w.collection = ANY({_bind(collection)}::text[])")

        if copies:
            conditions.append(
                f"({HAS_COPIES} OR w.id = ANY({_bind(near or [])}::int[]))")

        for field, values in enums.items():
            conditions.append(f"w.{field} = ANY({_bind(values)}::text[])")

        expanded = [self._expand(profile, t) for t in tags]
        if tags:
            if mode.upper() == "OR":
                flat = [t for group in expanded for t in group]
                conditions.append(f"""
                    EXISTS (SELECT 1 FROM effective_tags et
                            WHERE et.work_id = w.id AND et.tag = ANY({_bind(flat)}::text[]))
                """)
            else:
                for group in expanded:
                    conditions.append(f"""
                        EXISTS (SELECT 1 FROM effective_tags et
                                WHERE et.work_id = w.id
                                  AND et.tag = ANY({_bind(group)}::text[]))
                    """)

        for category, values in category_tags.items():
            widened = [t for v in values for t in self._expand(profile, v)]
            conditions.append(f"""
                EXISTS (SELECT 1 FROM effective_tags et
                        WHERE et.work_id = w.id
                          AND et.category = {_bind(category)}
                          AND et.tag = ANY({_bind(widened)}::text[]))
            """)

        if exclude_tags:
            excluded = [t for v in exclude_tags for t in self._expand(profile, v)]
            conditions.append(f"""
                NOT EXISTS (SELECT 1 FROM effective_tags et
                            WHERE et.work_id = w.id AND et.tag = ANY({_bind(excluded)}::text[]))
            """)

        rank_tags = [t for group in expanded for t in group]
        for values in category_tags.values():
            rank_tags.extend(t for v in values for t in self._expand(profile, v))

        pending = asyncio.create_task(self._weights(rank_tags, collection))
        try:
            async with self.store.acquire() as conn:
                conditions += await self._text_conditions(
                    conn, profile, text, _bind)
                where = " AND ".join(conditions)

                seen = await data_version(conn)
                scope_params = list(params)
                scope_params[collection_slot] = own
                found = await conn.fetch(
                    f"SELECT w.id, w.collection FROM works_effective w WHERE {where}",
                    *scope_params)
        except BaseException:
            pending.cancel()
            raise
        weights = await pending
        wanted = set(collection)
        ids = [r["id"] for r in found if r["collection"] in wanted]

        async def page() -> list[SearchResult]:
            page_params: list = [ids]

            def _page_bind(value) -> str:
                page_params.append(value)
                return f"${len(page_params)}"

            async with self.store.acquire() as conn:
                rel_cte, rel_order = self._relevance(
                    rank_tags, weights, _page_bind, "$1")
                rel_select = "r.score" if rel_cte else "NULL::float8"
                rel_join = "LEFT JOIN relevance r ON r.work_id = w.id" if rel_cte else ""
                order = {
                    "relevance": rel_order or "w.id DESC",
                    "newest": "w.id DESC",
                    "oldest": "w.id ASC",
                    "title": "COALESCE(w.title, w.folder_name) ASC",
                    "pages": "w.total_images DESC",
                    "user_rating": "w.user_rating DESC NULLS LAST",
                }.get(sort, "w.id DESC") + self.PAGING_TIEBREAK

                rows = await conn.fetch(f"""
                    {self._with(rel_cte)}
                    SELECT w.*, {rel_select} AS relevance,
                           (SELECT array_agg(et.tag) FROM effective_tags et
                            WHERE et.work_id = w.id) AS all_tags
                    FROM works_effective w
                    {rel_join}
                    WHERE w.id = ANY($1::int[])
                    ORDER BY {order}
                    LIMIT {_page_bind(limit)} OFFSET {_page_bind(offset)}
                """, *page_params)
                by_work = await tags_by_work(conn, (r["id"] for r in rows))

            return [SearchResult(
                work=row_to_work(row, by_work[row["id"]]),
                score=float(row["relevance"] or 0.0),
                matched_tags=[t for t in rank_tags
                              if t in set(row["all_tags"] or [])],
            ) for row in rows]

        async def facet_counts() -> dict:
            if not with_facets:
                return {}
            if seen != self._facet_version:
                self._facet_version, self._facet_cache = seen, {}
            key = (profile, tuple(collection),
                   tuple(sorted(r["id"] for r in found)))
            if (hit := self._facet_cache.get(key)) is not None:
                return hit
            facets = await self._facets(
                profile, "w.id = ANY($1::int[])", [ids])
            counts = Counter(r["collection"] for r in found)
            facets["collection"] = [
                {"value": v, "count": n}
                for v, n in sorted(counts.items(), key=lambda x: (-x[1], x[0]))]
            if seen == self._facet_version:
                if len(self._facet_cache) >= self.FACET_CACHE:
                    self._facet_cache.pop(next(iter(self._facet_cache)))
                self._facet_cache[key] = facets
            return facets

        results, facets = await asyncio.gather(page(), facet_counts())
        return {"results": results, "total": len(ids), "facets": facets}

    COLUMN_FACETS = ("artist", "series", "language",
                     "rating", "color_mode", "work_type")
    TAG_FACETS = ("character", "copyright", "general")
    MODEL_TAG_FACETS = ("character", "copyright")
    FACET_VALUES = 40
    FACET_CACHE = 16

    async def _facets(self, profile: int | None, where: str,
                      params: list) -> dict:
        """Value counts per dimension across the current result set.

        The three counts run at once, each on its own connection.
        """
        arms = ",\n".join(
            f"{f} AS (SELECT '{f}'::text AS field, m.{f} AS value,"
            f" COUNT(*) AS count FROM m"
            f" WHERE m.{f} IS NOT NULL AND m.{f} <> '' GROUP BY m.{f}"
            f" ORDER BY count DESC, value ASC LIMIT {self.FACET_VALUES})"
            for f in self.COLUMN_FACETS)
        cat = f"${len(params) + 1}"

        async def fetch(sql: str, *args):
            async with self.store.acquire() as conn:
                return await conn.fetch(sql, *args)

        async def general():
            async with self.store.acquire() as conn:
                return await self._general_facet(
                    conn, profile, where, params)

        columns, tags, general_rows = await asyncio.gather(
            fetch(
                f"WITH m AS MATERIALIZED ("
                f"  SELECT {', '.join('w.' + f for f in self.COLUMN_FACETS)}"
                f"  FROM works_effective w WHERE {where}),\n{arms}\n"
                + "\nUNION ALL ".join(f"SELECT * FROM {f}" for f in self.COLUMN_FACETS),
                *params),
            fetch(
                f"""
                WITH ids AS MATERIALIZED (
                    SELECT w.id FROM works_effective w WHERE {where})
                SELECT category, value, count FROM (
                    SELECT et.category, et.tag AS value, COUNT(*) AS count,
                           ROW_NUMBER() OVER (PARTITION BY et.category
                               ORDER BY COUNT(*) DESC, et.tag ASC) AS rn
                    FROM effective_tags et JOIN ids ON ids.id = et.work_id
                    WHERE et.category = ANY({cat}::text[]) AND et.visible
                    GROUP BY et.category, et.tag) x
                WHERE rn <= {self.FACET_VALUES}
                """,
                *params, list(self.MODEL_TAG_FACETS)),
            general())

        facets: dict[str, list[dict]] = {f: [] for f in self.COLUMN_FACETS}
        for r in columns:
            facets[r["field"]].append({"value": r["value"], "count": r["count"]})
        for f in self.TAG_FACETS:
            facets[f] = []
        for r in tags:
            facets[r["category"]].append(
                {"value": r["value"], "count": r["count"]})
        facets["general"] = general_rows
        return facets

    async def _general_facet(self, conn, profile: int | None, where: str,
                             params: list) -> list[dict]:
        """General tags, counted over the ones the profile curated and
        bucketed by concept. Every tag when it curated nothing.

        The tags a tagger is surest of are the ones every work carries,
        which are the ones nobody browses by.
        """
        vocab = await conn.fetch(
            """SELECT lower(t.term) AS term, c.slug
               FROM term_map t JOIN concepts c ON c.id = t.concept_id
               WHERE c.profile_id = $1 AND c.kind = 'tag'
                 AND NOT t.search_only""", profile)
        if not vocab:
            rows = await conn.fetch(
                f"""
                WITH ids AS MATERIALIZED (
                    SELECT w.id FROM works_effective w WHERE {where})
                SELECT et.tag AS value, COUNT(*) AS count
                FROM effective_tags et JOIN ids ON ids.id = et.work_id
                WHERE et.category = 'general' AND et.visible
                GROUP BY et.tag
                ORDER BY count DESC, value ASC LIMIT {self.FACET_VALUES}
                """, *params)
        else:
            terms = [r["term"] for r in vocab]
            slugs = [r["slug"] for r in vocab]
            t, s = f"${len(params) + 1}", f"${len(params) + 2}"
            rows = await conn.fetch(
                f"""
                WITH ids AS MATERIALIZED (
                    SELECT w.id FROM works_effective w WHERE {where}),
                vocab AS (SELECT * FROM unnest({t}::text[], {s}::text[])
                                        AS v(term, slug))
                SELECT v.slug AS value, COUNT(DISTINCT et.work_id) AS count
                FROM effective_tags et
                JOIN ids ON ids.id = et.work_id
                JOIN vocab v ON v.term = et.tag
                WHERE et.category = 'general' AND et.visible
                  AND et.tag = ANY({t}::text[])
                GROUP BY v.slug
                ORDER BY count DESC, value ASC LIMIT {self.FACET_VALUES}
                """, *params, terms, slugs)
        return [{"value": r["value"], "count": r["count"]} for r in rows]

    async def _sim_filter_where(self, conn, profile, text, enums, _bind):
        """Build WHERE fragments from the same text/enum filters faceted uses."""
        conditions = []
        enums = {k: [v for v in vs if v]
                 for k, vs in (enums or {}).items() if k in self._ENUM_FIELDS and vs}
        text = {k: v.strip() for k, v in (text or {}).items()
                if v and v.strip() and k in self._TEXT_FIELDS}
        for field, values in enums.items():
            conditions.append(f"w.{field} = ANY({_bind(values)}::text[])")
        conditions += await self._text_conditions(conn, profile, text, _bind)
        return conditions

    async def search_similar(
        self,
        reference_path: str | None = None,
        reference_embedding: list[float] | None = None,
        embedding_type: str = "style",
        limit: int = 10,
        offset: int = 0,
        collection: str | None = LEAD,
        copies: bool = False,
        text: dict[str, str] | None = None,
        enums: dict[str, list[str]] | None = None,
        profile: int | None = None,
    ) -> dict:
        """Find works similar to a reference work by embedding distance,
        in the profile's embedding. A reference outside the profile finds
        nothing: its vector is not comparable.

        Returns:
            {"results": [SearchResult], "total": int}
        """
        async with self.store.acquire() as conn:
            profile, collection, _ = await scope(conn, collection, profile)
            version = await profiles.embedding_version(conn, profile)
            if version is None:
                return {"results": [], "total": 0}
            if reference_embedding is not None:
                emb = np.array(reference_embedding, dtype=np.float32)
            elif reference_path:
                found = await self._reference(
                    conn, reference_path, version, profile)
                if found is None:
                    return {"results": [], "total": 0}
                _, emb = found
            else:
                return {"results": [], "total": 0}

            if await self._dims(conn, version) != len(emb):
                return {"results": [], "total": 0}

            params: list = [collection, copies, version]

            def _bind(value) -> str:
                params.append(value)
                return f"${len(params)}"

            extra = await self._sim_filter_where(
                conn, profile, text, enums, _bind)
            extra_sql = (" AND " + " AND ".join(extra)) if extra else ""

            where = (f"w.collection = ANY($1::text[])"
                     f" AND (NOT $2 OR {HAS_COPIES}){extra_sql}")

            total = await conn.fetchval(f"""
                SELECT COUNT(*) FROM works_effective w
                JOIN derived.work_vectors v ON v.work_id = w.id
                    AND v.model_version_id = $3
                WHERE {where}
            """, *params)

            emb_ph = _bind(emb)
            rows = await conn.fetch(f"""
                SELECT w.*, (v.vec <=> {emb_ph}::vector) AS distance
                FROM works_effective w
                JOIN derived.work_vectors v ON v.work_id = w.id
                    AND v.model_version_id = $3
                WHERE {where}
                ORDER BY v.vec <=> {emb_ph}::vector
                LIMIT {_bind(limit)} OFFSET {_bind(offset)}
            """, *params)

            by_work = await tags_by_work(conn, (r["id"] for r in rows))
            results = []
            for row in rows:
                work = row_to_work(row, by_work[row["id"]])
                similarity = 1.0 - float(row["distance"])
                results.append(SearchResult(work=work, score=similarity))

            return {"results": results, "total": total or 0}

    @staticmethod
    async def _dims(conn, version: int) -> int | None:
        """The dimension every vector of this model version has."""
        return await conn.fetchval(
            "SELECT vector_dims(vec) FROM derived.work_vectors "
            "WHERE model_version_id = $1 LIMIT 1", version)

    @staticmethod
    async def _reference(conn, path: str, version: int, profile: int):
        """A work's id and vector under this model version, by any path it
        has answered to; None unless its collection is bound to `profile`."""
        row = await conn.fetchrow(
            "SELECT v.work_id, v.vec FROM derived.work_vectors v "
            "JOIN work_identity i ON i.id = v.work_id "
            "JOIN collections c ON c.name = i.collection AND c.profile_id = $3 "
            "WHERE v.model_version_id = $2 AND v.work_id = ("
            "  SELECT work_id FROM work_paths WHERE path = $1 "
            "  ORDER BY present DESC, last_seen DESC LIMIT 1)",
            path, version, profile)
        if row is None:
            return None
        return row["work_id"], np.array(row["vec"].to_list(), dtype=np.float32)

    async def search_hybrid(
        self,
        tags: list[str],
        similar_to: str | None = None,
        similar_embedding: list[float] | None = None,
        embedding_type: str = "style",
        limit: int = 10,
        offset: int = 0,
        collection: str | None = LEAD,
        copies: bool = False,
        text: dict[str, str] | None = None,
        enums: dict[str, list[str]] | None = None,
        profile: int | None = None,
    ) -> dict:
        """Filter by tags + metadata, rank by similarity in the profile's
        embedding. A reference outside the profile ranks nothing, as if
        it had no vector.

        Returns:
            {"results": [SearchResult], "total": int}
        """
        async with self.store.acquire() as conn:
            profile, collection, _ = await scope(conn, collection, profile)
            filters, content_tags = self._parse_query_terms(profile, tags)

            emb = None
            version = await profiles.embedding_version(conn, profile)
            if version is not None and similar_embedding:
                emb = np.array(similar_embedding, dtype=np.float32)
            elif version is not None and similar_to:
                found = await self._reference(
                    conn, similar_to, version, profile)
                if found is not None:
                    emb = found[1]

            conditions = ["TRUE"]
            params: list = []

            def _bind(value) -> str:
                params.append(value)
                return f"${len(params)}"

            conditions.append(
                f"w.collection = ANY({_bind(collection)}::text[])")
            if copies:
                conditions.append(HAS_COPIES)

            for field_name, value in filters:
                conditions.append(
                    self._filter_condition(field_name, value, _bind))

            for tag in content_tags:
                conditions.append(f"""
                    EXISTS (
                        SELECT 1 FROM effective_tags et
                        WHERE et.work_id = w.id
                          AND et.tag = ANY({_bind(self._expand(profile, tag))}::text[])
                    )
                """)

            extra = await self._sim_filter_where(
                conn, profile, text, enums, _bind)
            conditions.extend(extra)

            where = " AND ".join(conditions)

            if emb is not None:
                if await self._dims(conn, version) != len(emb):
                    return {"results": [], "total": 0}
                ver_ph = _bind(version)
                total = await conn.fetchval(f"""
                    SELECT COUNT(*) FROM works_effective w
                    JOIN derived.work_vectors v ON v.work_id = w.id
                        AND v.model_version_id = {ver_ph}
                    WHERE {where}
                """, *params)
                emb_ph = _bind(emb)
                page_params = list(params) + [limit, offset]
                lp = len(params) + 1
                op = len(params) + 2
                rows = await conn.fetch(f"""
                    SELECT w.*, (v.vec <=> {emb_ph}::vector) AS distance
                    FROM works_effective w
                    JOIN derived.work_vectors v ON v.work_id = w.id
                        AND v.model_version_id = {ver_ph}
                    WHERE {where}
                    ORDER BY v.vec <=> {emb_ph}::vector
                    LIMIT ${lp} OFFSET ${op}
                """, *page_params)
            else:
                total = await conn.fetchval(
                    f"SELECT COUNT(*) FROM works_effective w WHERE {where}",
                    *params)
                page_params = list(params) + [limit, offset]
                lp = len(params) + 1
                op = len(params) + 2
                rows = await conn.fetch(f"""
                    SELECT w.*, 0.0 as distance
                    FROM works_effective w
                    WHERE {where}
                    ORDER BY w.id DESC{self.PAGING_TIEBREAK}
                    LIMIT ${lp} OFFSET ${op}
                """, *page_params)

            by_work = await tags_by_work(conn, (r["id"] for r in rows))
            results = []
            for row in rows:
                work = row_to_work(row, by_work[row["id"]])
                similarity = 1.0 - float(row["distance"]) if emb is not None else 0.0
                matched = [t for t in content_tags if t in work.general_tags]
                results.append(SearchResult(
                    work=work,
                    score=similarity,
                    matched_tags=matched,
                ))

            return {"results": results, "total": total or 0}

    async def search_text(
        self,
        query: str,
        top_k: int = 50,
        collection: str | None = LEAD,
        profile: int | None = None,
    ) -> list[SearchResult]:
        """Parse a natural language query and execute it.

        Supports queries like:
        - "中文 全彩 女僕 校園"
        - "maid school_uniform full_color"
        - "full_color Chinese maid"

        Args:
            query: Space-separated terms.
            collection: Which collection to search; `None` for all.
            profile: Whose collections to search; None for the default.

        Returns:
            List of matching SearchResult.
        """
        terms = query.strip().split()
        return await self.search_tags(
            terms, mode="AND", limit=top_k, collection=collection,
            profile=profile)

    def _parse_query_terms(
        self, profile: int | None, terms: list[str]
    ) -> tuple[list[tuple[str, str]], list[str]]:
        """Parse query terms into field filters and content tags, by the
        profile's vocabulary.

        Returns:
            (filters, content_tags) where filters are (field, value) pairs
            and content_tags are tag names for the work_tags table.
        """
        filters = []
        content_tags = []

        for term in terms:
            term_lower = term.lower().strip()
            if not term_lower:
                continue

            field = (self.vocabulary.resolve_filter(profile, term)
                     if self.vocabulary is not None else None)
            if field is not None:
                filters.append(field)
                continue

            resolved = (
                self.vocabulary.resolve_tag(term)
                if self.vocabulary is not None else None
            )
            content_tags.append(resolved or term_lower)

        return filters, content_tags
