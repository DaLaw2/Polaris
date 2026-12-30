"""Numbered schema changes, applied once and recorded in `schema_migrations`.

`0001` is the baseline: the schema as the boot DDL creates it. A later
change is a new `Migration` whose `settled` asks whether its end state is
already here (then it is recorded without running) and whose `counts`
asks how many rows it would touch (zero: applied on boot; otherwise the
boot refuses until `polaris-migrate --apply`). A database that predates
the baseline is not supported.

    python -m polaris.cli.migrate            # what is pending, and what it would touch
    python -m polaris.cli.migrate --apply    # do it
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass

MIGRATIONS_SQL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version    TEXT PRIMARY KEY,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    checksum   TEXT NOT NULL
);
"""




@dataclass(frozen=True)
class Migration:
    """One schema change, and the two questions that decide what to do with it."""

    version: str
    note: str
    settled: str
    counts: str
    sql: str

    @property
    def checksum(self) -> str:
        return hashlib.sha1(self.sql.encode("utf-8")).hexdigest()[:12]


MIGRATIONS: tuple[Migration, ...] = (
    Migration(
        version="0001",
        note="Baseline: the schema as the boot DDL creates it.",
        settled="SELECT TRUE",
        counts="SELECT 0",
        sql="",
    ),
    Migration(
        version="0002",
        note="scan_jobs.progress_at: when a running job last moved, apart "
             "from the lease its heartbeat renews.",
        settled="SELECT EXISTS (SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = 'scan_jobs' "
                "AND column_name = 'progress_at')",
        counts="SELECT 0",
        sql="ALTER TABLE scan_jobs ADD COLUMN IF NOT EXISTS "
            "progress_at TIMESTAMPTZ",
    ),
    Migration(
        version="0003",
        note="Each collection is bound to a model profile, the active one "
             "until changed; derived rows of any other profile are dropped, "
             "and the single active profile goes.",
        settled="SELECT NOT EXISTS (SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = 'public' "
                "AND table_name = 'model_profiles' AND column_name = 'active')",
        counts="""
SELECT (SELECT count(*) FROM collections)
     + (SELECT count(*) FROM derived.work_search ws
        WHERE NOT EXISTS (SELECT 1 FROM model_profiles p
                          JOIN collections c ON c.name = ws.collection
                          WHERE p.active AND p.id = ws.profile_id))
""",
        sql="""
ALTER TABLE collections ADD COLUMN IF NOT EXISTS
    profile_id SMALLINT REFERENCES model_profiles(id);
UPDATE collections
SET profile_id = (SELECT id FROM model_profiles WHERE active)
WHERE profile_id IS NULL;
ALTER TABLE collections ALTER COLUMN profile_id SET NOT NULL;

DELETE FROM derived.work_search ws
WHERE NOT EXISTS (SELECT 1 FROM collections c
                  WHERE c.name = ws.collection AND c.profile_id = ws.profile_id);
DELETE FROM derived.work_tags t
WHERE NOT EXISTS (SELECT 1 FROM derived.work_search ws
                  WHERE ws.profile_id = t.profile_id AND ws.id = t.work_id);
DELETE FROM derived.work_model_claims m
WHERE NOT EXISTS (SELECT 1 FROM derived.work_search ws
                  WHERE ws.profile_id = m.profile_id AND ws.id = m.work_id);

DROP VIEW IF EXISTS work_tags, work_model_claims, work_search CASCADE;
DROP FUNCTION IF EXISTS active_profile_id();
DROP INDEX IF EXISTS idx_model_profiles_active;
ALTER TABLE model_profiles
    DROP CONSTRAINT IF EXISTS model_profiles_active_maintained,
    DROP COLUMN IF EXISTS active;
""",
    ),
    Migration(
        version="0004",
        note="effective_tags is read from a table kept up to date at the end "
             "of every transaction that changes it, instead of being "
             "worked out on each read.",
        settled="SELECT to_regclass('derived.effective_tags') IS NOT NULL",
        counts="SELECT count(*) FROM effective_tags",
        sql="""
CREATE TABLE derived.effective_tags (
    work_id    INTEGER NOT NULL,
    category   TEXT    NOT NULL,
    tag        TEXT    NOT NULL,
    confidence REAL    NOT NULL,
    freq_ratio REAL    NOT NULL,
    avg_score  REAL    NOT NULL
);
INSERT INTO derived.effective_tags
    (work_id, category, tag, confidence, freq_ratio, avg_score)
SELECT work_id, category, tag, confidence, freq_ratio, avg_score FROM (
SELECT t.work_id, t.category, t.tag,
       (t.freq_ratio * t.avg_score)::real AS confidence,
       t.freq_ratio, t.avg_score
FROM work_tags t
WHERE t.category <> 'rating'
  AND NOT EXISTS (
      SELECT 1 FROM work_claims n
      JOIN concepts c ON c.id = n.concept_id
      WHERE n.work_id = t.work_id
        AND n.field = CASE t.category WHEN 'general' THEN 'tag'
                                      WHEN 'copyright' THEN 'series'
                                      ELSE t.category END
        AND n.negated
        AND (lower(c.slug) = lower(t.tag)
             OR EXISTS (SELECT 1 FROM term_map tm
                        WHERE tm.concept_id = c.id AND NOT tm.search_only
                          AND lower(tm.term) = lower(t.tag))))
UNION ALL
SELECT c.work_id,
       CASE c.field WHEN 'tag' THEN 'general' ELSE c.field END,
       co.slug, 1.0::real, 1.0::real, 1.0::real
FROM work_claims c
JOIN concepts co ON co.id = c.concept_id
WHERE NOT c.negated AND c.field IN ('tag', 'character', 'artist')
  AND NOT EXISTS (
      SELECT 1 FROM work_tags t
      WHERE t.work_id = c.work_id AND t.tag = co.slug
        AND t.category = CASE c.field WHEN 'tag' THEN 'general'
                                      ELSE c.field END)
) s
ORDER BY tag, work_id;
ALTER TABLE derived.effective_tags
    ADD PRIMARY KEY (work_id, category, tag);
CREATE INDEX idx_effective_tags_tag
    ON derived.effective_tags (tag, work_id) INCLUDE (category, confidence);
ANALYZE derived.effective_tags;
""",
    ),
    Migration(
        version="0005",
        note="Concepts and hidden tags belong to one model profile, the "
             "fixed choices to none. What exists goes to the first profile "
             "with a collection; another profile gets its own copy of what "
             "its works use.",
        settled="SELECT EXISTS (SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = 'concepts' "
                "AND column_name = 'profile_id')",
        counts="""
SELECT (SELECT count(*) FROM concepts
        WHERE kind NOT IN ('rating', 'color_mode', 'work_type', 'language'))
     + (SELECT count(*) FROM hidden_tags)
     + (SELECT count(*) FROM effective_tags)
""",
        sql="""
CREATE TEMP TABLE vocab_home ON COMMIT DROP AS
SELECT COALESCE((SELECT min(profile_id) FROM collections),
                (SELECT min(id) FROM model_profiles WHERE maintained)) AS id;
CREATE TEMP TABLE vocab_moved ON COMMIT DROP AS
SELECT i.id AS work_id, c.profile_id
FROM work_identity i
JOIN collections c ON c.name = i.collection
WHERE c.profile_id <> (SELECT id FROM vocab_home);

ALTER TABLE concepts
    ADD COLUMN profile_id SMALLINT CONSTRAINT concepts_profile_id_fkey
        REFERENCES model_profiles(id),
    DROP CONSTRAINT concepts_parent_id_fkey,
    DROP CONSTRAINT concepts_kind_slug_key;
UPDATE concepts SET profile_id = (SELECT id FROM vocab_home)
WHERE kind NOT IN ('rating', 'color_mode', 'work_type', 'language');
ALTER TABLE concepts
    ADD CONSTRAINT concepts_profile_kind_check
        CHECK ((kind IN ('rating', 'color_mode', 'work_type', 'language'))
               = (profile_id IS NULL)),
    ADD CONSTRAINT concepts_profile_kind_slug_key
        UNIQUE NULLS NOT DISTINCT (profile_id, kind, slug),
    ADD CONSTRAINT concepts_profile_id_key UNIQUE (profile_id, id);
ALTER TABLE concepts
    ADD CONSTRAINT concepts_parent_fkey FOREIGN KEY (profile_id, parent_id)
        REFERENCES concepts (profile_id, id) ON DELETE RESTRICT;

CREATE TEMP TABLE vocab_copy ON COMMIT DROP AS
WITH RECURSIVE need(profile_id, old_id) AS (
    (SELECT w.profile_id, cl.concept_id
     FROM work_claims cl
     JOIN vocab_moved w ON w.work_id = cl.work_id
     JOIN concepts c ON c.id = cl.concept_id AND c.profile_id IS NOT NULL
     UNION
     SELECT w.profile_id, m.concept_id
     FROM derived.work_model_claims m
     JOIN vocab_moved w ON w.work_id = m.work_id
                       AND w.profile_id = m.profile_id
     JOIN concepts c ON c.id = m.concept_id AND c.profile_id IS NOT NULL)
    UNION
    SELECT n.profile_id, c.parent_id
    FROM need n JOIN concepts c ON c.id = n.old_id
    WHERE c.parent_id IS NOT NULL
)
SELECT profile_id, old_id,
       nextval(pg_get_serial_sequence('concepts', 'id'))::integer AS new_id
FROM need;

INSERT INTO concepts
    (id, profile_id, kind, slug, display_zh, note, parent_id)
SELECT n.new_id, n.profile_id, c.kind, c.slug, c.display_zh, c.note, p.new_id
FROM vocab_copy n
JOIN concepts c ON c.id = n.old_id
LEFT JOIN vocab_copy p ON p.profile_id = n.profile_id
                      AND p.old_id = c.parent_id;
INSERT INTO term_map (term, search_only, concept_id)
SELECT t.term, t.search_only, n.new_id
FROM vocab_copy n JOIN term_map t ON t.concept_id = n.old_id
ORDER BY n.new_id, t.id;
UPDATE work_claims cl SET concept_id = n.new_id
FROM vocab_moved w JOIN vocab_copy n ON n.profile_id = w.profile_id
WHERE cl.work_id = w.work_id AND cl.concept_id = n.old_id;
UPDATE derived.work_model_claims m SET concept_id = n.new_id
FROM vocab_moved w JOIN vocab_copy n ON n.profile_id = w.profile_id
WHERE m.work_id = w.work_id AND m.profile_id = w.profile_id
  AND m.concept_id = n.old_id;

ALTER TABLE hidden_tags
    ADD COLUMN profile_id SMALLINT CONSTRAINT hidden_tags_profile_id_fkey
        REFERENCES model_profiles(id),
    DROP CONSTRAINT hidden_tags_pkey;
UPDATE hidden_tags SET profile_id = (SELECT id FROM vocab_home);
ALTER TABLE hidden_tags ADD PRIMARY KEY (profile_id, tag);

DO $do$
BEGIN
    EXECUTE format('ALTER TABLE derived.effective_tags '
                   'ADD COLUMN profile_id SMALLINT DEFAULT %L',
                   (SELECT id FROM vocab_home));
END
$do$;
ALTER TABLE derived.effective_tags ALTER COLUMN profile_id DROP DEFAULT;
UPDATE derived.effective_tags e SET profile_id = c.profile_id
FROM work_identity i LEFT JOIN collections c ON c.name = i.collection
WHERE i.id = e.work_id
  AND c.profile_id IS DISTINCT FROM (SELECT id FROM vocab_home);
DROP INDEX derived.idx_effective_tags_tag;
CREATE INDEX idx_effective_tags_tag
    ON derived.effective_tags (tag, work_id)
    INCLUDE (category, confidence, profile_id);
ANALYZE derived.effective_tags;
""",
    ),
    Migration(
        version="0006",
        note="User rating on works, and a view-history table for browsing "
             "analytics.",
        settled="SELECT EXISTS (SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = 'works' "
                "AND column_name = 'user_rating')",
        counts="SELECT 0",
        sql="""
ALTER TABLE works ADD COLUMN IF NOT EXISTS
    user_rating NUMERIC(2,1) CHECK (user_rating >= 0 AND user_rating <= 5);
CREATE TABLE IF NOT EXISTS work_views (
    id         BIGSERIAL PRIMARY KEY,
    work_id    INTEGER NOT NULL REFERENCES works(id) ON DELETE CASCADE,
    viewed_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_work_views_work ON work_views (work_id);
CREATE INDEX IF NOT EXISTS idx_work_views_time ON work_views (viewed_at DESC);
""",
    ),
    Migration(
        version="0007",
        note="Search history table for tracking frequent queries.",
        settled="SELECT to_regclass('public.search_history') IS NOT NULL",
        counts="SELECT 0",
        sql="""
CREATE TABLE IF NOT EXISTS search_history (
    id          BIGSERIAL PRIMARY KEY,
    terms       TEXT NOT NULL,
    searched_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_search_history_time
    ON search_history (searched_at DESC);
""",
    ),
)


class Behind(RuntimeError):
    """The database has repairs pending that would touch rows."""


class Unsupported(RuntimeError):
    """The database predates the baseline and has no upgrade path."""


async def require_baseline(conn) -> None:
    """Raise `Unsupported` for a populated database this build cannot adopt."""
    if not await conn.fetchval(
            "SELECT COALESCE(to_regclass('public.scan_runs'), "
            "to_regclass('public.tag_scores')) IS NOT NULL"):
        return
    if not await conn.fetchval(
            "SELECT to_regclass('public.schema_migrations') IS NOT NULL"):
        unknown = ["no schema_migrations"]
    else:
        known = [m.version for m in MIGRATIONS]
        unknown = [r["version"] for r in await conn.fetch(
            "SELECT version FROM schema_migrations "
            "WHERE version <> ALL($1::text[]) ORDER BY version", known)]
    if unknown:
        raise Unsupported(
            "this database predates schema baseline 0001 and cannot be "
            f"upgraded (found: {', '.join(unknown)}). Start from an empty "
            "database.")


async def applied(conn) -> dict[str, str]:
    """Every recorded version, and the checksum it was recorded with."""
    return {r["version"]: r["checksum"] for r in await conn.fetch(
        "SELECT version, checksum FROM schema_migrations")}


async def _ask(conn, sql: str):
    """One scalar, or None if the query cannot run against this database."""
    import asyncpg

    try:
        return await conn.fetchval(sql)
    except asyncpg.PostgresError:
        return None


@dataclass
class Plan:
    """What `check` worked out, so a caller can print it or act on it."""

    adopt: list[Migration]
    free: list[tuple[Migration, int]]
    blocked: list[tuple[Migration, int]]
    drifted: list[Migration]


async def plan(conn) -> Plan:
    """Sort the unrecorded migrations into adopt / free / blocked; writes
    nothing. `drifted` is one whose text changed after it was recorded."""
    await require_baseline(conn)
    done = await applied(conn)
    out = Plan([], [], [], [])
    for m in MIGRATIONS:
        if m.version in done:
            if done[m.version] != m.checksum:
                out.drifted.append(m)
            continue
        if await _ask(conn, m.settled):
            out.adopt.append(m)
            continue
        n = await _ask(conn, m.counts)
        (out.free if not n else out.blocked).append((m, n or 0))
    return out


async def _record(conn, m: Migration) -> None:
    await conn.execute(
        "INSERT INTO schema_migrations (version, checksum) "
        "VALUES ($1, $2) ON CONFLICT (version) DO NOTHING",
        m.version, m.checksum)


async def apply(conn, m: Migration) -> None:
    """Run one migration and record it, both or neither."""
    async with conn.transaction():
        await conn.execute(m.sql)
        await _record(conn, m)


async def check(conn) -> Plan:
    """Record what is settled, apply what touches no rows, and raise
    `Behind` if a migration would touch rows. Called on every boot."""
    await conn.execute(MIGRATIONS_SQL)
    p = await plan(conn)

    for m in p.adopt:
        await _record(conn, m)
    for m, _ in p.free:
        await apply(conn, m)

    if p.blocked:
        raise Behind(
            "the database is behind and the repairs would touch rows:\n" +
            "\n".join(f"  {m.version}  {n} rows  {m.note.split('.')[0]}."
                      for m, n in p.blocked) +
            "\n\nNothing has been changed. To see what each would do:\n"
            "  python -m polaris.cli.migrate\n"
            "and to let them run:\n"
            "  python -m polaris.cli.migrate --apply")
    return p
