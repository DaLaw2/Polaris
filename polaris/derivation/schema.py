"""Derived tables, the views over them, and the SQL that fills them."""

SQL = """
CREATE TABLE IF NOT EXISTS derived.work_vectors (
    model_version_id SMALLINT NOT NULL REFERENCES model_versions(id),
    work_id          INTEGER  NOT NULL REFERENCES works(id) ON DELETE CASCADE,
    vec              vector   NOT NULL,
    PRIMARY KEY (model_version_id, work_id)
);
CREATE TABLE IF NOT EXISTS derivation_params (
    name  TEXT PRIMARY KEY,
    value NUMERIC NOT NULL
);
CREATE TABLE IF NOT EXISTS rating_order (
    name TEXT PRIMARY KEY,
    rank INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS derivation_tag_sets (
    set_name TEXT NOT NULL,
    tag      TEXT NOT NULL,
    PRIMARY KEY (set_name, tag)
);
"""


FUNCTIONS_SQL = """
CREATE OR REPLACE FUNCTION coverage_lower_bound(
    hits NUMERIC, samples NUMERIC, z NUMERIC
) RETURNS DOUBLE PRECISION LANGUAGE sql IMMUTABLE AS $fn$
    SELECT CASE
        WHEN samples <= 0 THEN 0::double precision
        WHEN z = 0 THEN (hits / samples)::double precision
        ELSE (
            (hits / samples)::double precision
            + z::double precision * z::double precision
              / (2 * samples::double precision)
            - z::double precision * sqrt(
                (hits / samples)::double precision
                * (1 - hits / samples)::double precision
                / samples::double precision
                + z::double precision * z::double precision
                  / (4 * samples::double precision * samples::double precision))
        ) / (1 + z::double precision * z::double precision
                 / samples::double precision)
    END
$fn$;
"""


TABLES_SQL = """
CREATE SCHEMA IF NOT EXISTS derived;

CREATE TABLE IF NOT EXISTS derived.work_tags (
    profile_id SMALLINT NOT NULL REFERENCES model_profiles(id) ON DELETE CASCADE,
    work_id    INTEGER  NOT NULL REFERENCES works(id) ON DELETE CASCADE,
    category   TEXT     NOT NULL,
    tag        TEXT     NOT NULL,
    freq_ratio REAL     NOT NULL,
    avg_score  REAL     NOT NULL,
    PRIMARY KEY (profile_id, work_id, category, tag)
);
CREATE INDEX IF NOT EXISTS idx_work_tags_tag ON derived.work_tags (profile_id, tag);
CREATE INDEX IF NOT EXISTS idx_work_tags_cat
    ON derived.work_tags (profile_id, category, tag);

CREATE TABLE IF NOT EXISTS derived.work_model_claims (
    profile_id SMALLINT NOT NULL REFERENCES model_profiles(id) ON DELETE CASCADE,
    work_id    INTEGER  NOT NULL REFERENCES works(id) ON DELETE CASCADE,
    field      TEXT     NOT NULL,
    concept_id INTEGER  NOT NULL,
    PRIMARY KEY (profile_id, work_id, field, concept_id),
    FOREIGN KEY (field, concept_id) REFERENCES concepts (kind, id)
        ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_work_model_claims_concept
    ON derived.work_model_claims (profile_id, field, concept_id);

CREATE TABLE IF NOT EXISTS derived.work_search (
    profile_id   SMALLINT NOT NULL REFERENCES model_profiles(id) ON DELETE CASCADE,
    id           INTEGER  NOT NULL REFERENCES works(id) ON DELETE CASCADE,
    run_id       BIGINT,
    folder_path  TEXT,
    folder_name  TEXT,
    collection   TEXT,
    title        TEXT,
    artist       TEXT,
    series       TEXT,
    language     TEXT,
    rating       TEXT,
    color_mode   TEXT,
    work_type    TEXT,
    total_images INTEGER,
    has_video    BOOLEAN,
    duration_s   NUMERIC,
    analyzed_at  TIMESTAMPTZ,
    PRIMARY KEY (profile_id, id)
);
CREATE INDEX IF NOT EXISTS idx_work_search_collection
    ON derived.work_search (collection, profile_id);

CREATE TABLE IF NOT EXISTS derived.effective_tags (
    work_id    INTEGER NOT NULL,
    category   TEXT    NOT NULL,
    tag        TEXT    NOT NULL,
    confidence REAL    NOT NULL,
    freq_ratio REAL    NOT NULL,
    avg_score  REAL    NOT NULL,
    profile_id SMALLINT,
    PRIMARY KEY (work_id, category, tag)
);
CREATE INDEX IF NOT EXISTS idx_effective_tags_tag
    ON derived.effective_tags (tag, work_id)
    INCLUDE (category, confidence, profile_id);

CREATE UNLOGGED TABLE IF NOT EXISTS derived.effective_tags_queue (
    xid     xid8    NOT NULL DEFAULT pg_current_xact_id(),
    work_id INTEGER NOT NULL,
    PRIMARY KEY (xid, work_id)
);
CREATE UNLOGGED TABLE IF NOT EXISTS derived.change_marks (
    xid xid8 PRIMARY KEY DEFAULT pg_current_xact_id()
);

CREATE TABLE IF NOT EXISTS data_version (
    id BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (id),
    n  BIGINT  NOT NULL DEFAULT 0
);
INSERT INTO data_version DEFAULT VALUES ON CONFLICT DO NOTHING;
"""


VIEWS_SQL = """
CREATE OR REPLACE VIEW work_tags AS
SELECT t.work_id, t.category, t.tag, t.freq_ratio, t.avg_score, t.profile_id
FROM derived.work_tags t
JOIN derived.work_search ws ON ws.profile_id = t.profile_id AND ws.id = t.work_id
JOIN collections c ON c.name = ws.collection AND c.profile_id = ws.profile_id;

CREATE OR REPLACE VIEW work_model_claims AS
SELECT m.work_id, m.field, m.concept_id
FROM derived.work_model_claims m
JOIN derived.work_search ws ON ws.profile_id = m.profile_id AND ws.id = m.work_id
JOIN collections c ON c.name = ws.collection AND c.profile_id = ws.profile_id;

CREATE OR REPLACE VIEW work_search AS
SELECT ws.id, ws.run_id, ws.folder_path, ws.folder_name, ws.collection,
       ws.title, ws.artist, ws.series, ws.language, ws.rating, ws.color_mode,
       ws.work_type, ws.total_images, ws.has_video, ws.duration_s,
       ws.analyzed_at, ws.profile_id
FROM derived.work_search ws
JOIN collections c ON c.name = ws.collection AND c.profile_id = ws.profile_id;

CREATE OR REPLACE VIEW work_all_claims AS
SELECT c.work_id, c.field, c.concept_id, c.negated, 2 AS priority,
       c.created_at, c.id AS claim_id
FROM work_claims c
UNION ALL
SELECT m.work_id, m.field, m.concept_id, FALSE, 1, NULL::timestamptz,
       NULL::bigint
FROM work_model_claims m;

CREATE OR REPLACE VIEW work_claims_ranked AS
SELECT a.work_id, a.field, a.concept_id, co.slug AS value, a.priority,
       a.created_at, a.claim_id, f.multi
FROM work_all_claims a
JOIN concepts co ON co.id = a.concept_id
JOIN claim_fields f ON f.field = a.field
WHERE NOT a.negated
  AND NOT EXISTS (SELECT 1 FROM work_claims n
                  WHERE n.negated AND n.work_id = a.work_id
                    AND n.field = a.field AND n.concept_id = a.concept_id);

CREATE OR REPLACE VIEW work_claims_current AS
SELECT DISTINCT ON (r.work_id, r.field)
       r.work_id, r.field, r.concept_id, r.value, r.priority, r.created_at
FROM work_claims_ranked r
ORDER BY r.work_id, r.field, r.priority DESC, r.created_at DESC NULLS LAST,
         r.claim_id DESC NULLS LAST, r.value;

CREATE OR REPLACE VIEW work_claims_multi AS
SELECT DISTINCT r.work_id, r.field, r.concept_id, r.value
FROM work_claims_ranked r
WHERE r.multi;

CREATE OR REPLACE VIEW effective_tags AS
SELECT m.work_id, m.category, m.tag, m.confidence, m.freq_ratio, m.avg_score,
       h.tag IS NULL AS visible
FROM derived.effective_tags m
LEFT JOIN hidden_tags h ON h.profile_id = m.profile_id AND h.tag = m.tag;

CREATE OR REPLACE VIEW work_identity AS
SELECT w.id,
       pp.path       AS folder_path,
       pp.collection AS collection,
       reverse(split_part(reverse(replace(pp.path, '/', '\\')), '\\', 1))
           AS folder_name
FROM works w
LEFT JOIN LATERAL (
    SELECT path, collection
    FROM work_paths
    WHERE work_id = w.id
    ORDER BY present DESC, last_seen DESC, id DESC
    LIMIT 1
) pp ON TRUE;

CREATE OR REPLACE VIEW works_effective AS
SELECT w.id, s.folder_path, s.folder_name, s.collection, s.analyzed_at,
       s.title, s.artist, s.series, s.language, s.rating, s.color_mode,
       s.work_type, s.total_images, s.has_video, s.duration_s,
       w.user_rating
FROM works w
LEFT JOIN work_search s ON s.id = w.id;
"""


DROP_VIEWS_SQL = """
DROP VIEW IF EXISTS works_effective     CASCADE;
DROP VIEW IF EXISTS work_identity       CASCADE;
DROP VIEW IF EXISTS effective_tags      CASCADE;
DROP VIEW IF EXISTS work_claims_multi   CASCADE;
DROP VIEW IF EXISTS work_claims_current CASCADE;
DROP VIEW IF EXISTS work_claims_ranked  CASCADE;
DROP VIEW IF EXISTS work_all_claims     CASCADE;
DROP VIEW IF EXISTS work_search         CASCADE;
DROP VIEW IF EXISTS work_model_claims   CASCADE;
DROP VIEW IF EXISTS work_tags           CASCADE;
"""


_CURRENT_CTES = """
    cur AS (
        SELECT id AS work_id, run_id FROM derived.work_search
        WHERE profile_id = p_profile AND id = ANY(p_ids) AND run_id IS NOT NULL
    ),
    stats AS (
        SELECT s.work_id,
               COUNT(*) FILTER (WHERE s.analyzed)::int AS analyzed_samples,
               bool_or(s.medium = 'video') AS has_video,
               bool_or(s.medium = 'image') AS has_image
        FROM cur
        JOIN work_samples s
          ON s.work_id = cur.work_id AND s.run_id = cur.run_id
        GROUP BY s.work_id
    ),
    measures AS (
        SELECT m.work_id,
               MAX((m.value #>> '{}')::numeric)
                   FILTER (WHERE m.kind = 'duration_s') AS duration_s,
               MAX((m.value ->> 'files')::int)
                   FILTER (WHERE m.kind = 'page_census') AS page_files,
               (COUNT(*) FILTER (
                    WHERE m.kind = 'color_ratio'
                      AND (m.value #>> '{}')::numeric
                          > (SELECT derivation_param(p_profile, 'color:page_ratio')))
               )::numeric
               / NULLIF(COUNT(*) FILTER (WHERE m.kind = 'color_ratio'), 0)
                   AS color_page_ratio,
               (array_agg(m.value) FILTER (WHERE m.kind = 'cg_features'))[1]
                   AS cg_features,
               (array_agg(m.value) FILTER (WHERE m.kind = 'video_probe'))[1]
                   AS video_probe
        FROM cur
        JOIN measurements m
          ON m.work_id = cur.work_id AND m.run_id = cur.run_id
        GROUP BY m.work_id
    )"""


_CUTOFFS = """cutoffs AS MATERIALIZED (
        SELECT r.model_version_id, r.role AS category, r.yields,
               COALESCE(r.score_cutoff,
                        (SELECT value FROM model_profile_params
                         WHERE profile_id = p_profile
                           AND name = 'score:' || r.role),
                        (SELECT derivation_param(p_profile, 'score:default')))
                   AS cutoff,
               CASE WHEN r.score_cutoff IS NOT NULL THEN 'member'
                    WHEN EXISTS (SELECT 1 FROM model_profile_params
                                 WHERE profile_id = p_profile
                                   AND name = 'score:' || r.role)
                    THEN 'score:' || r.role
                    ELSE 'score:default' END AS cutoff_source
        FROM model_profile_roles r
        WHERE r.profile_id = p_profile AND r.role <> 'embedding'
    )"""

_GATE_FROM = """
        JOIN cutoffs k
          ON k.model_version_id = f.model_version_id AND k.category = f.category
        LEFT JOIN derived.tag_thresholds tt
               ON tt.model_version_id = f.model_version_id
              AND tt.category = f.category AND tt.tag = f.tag"""

_GATE_THRESHOLD = "COALESCE(tt.threshold, k.cutoff)"

_YIELDS_TO = """
                  SELECT o.model_version_id FROM model_profile_roles o
                  JOIN derived.tag_thresholds ot
                    ON ot.model_version_id = o.model_version_id
                   AND ot.category = o.role AND ot.tag = f.tag
                  WHERE o.profile_id = p_profile
                    AND o.role = f.category
                    AND o.model_version_id <> f.model_version_id"""

_GATE_OPEN = "(NOT k.yields OR NOT EXISTS (" + _YIELDS_TO + "))"

_FREQ_FROM = """
    LEFT JOIN model_profile_params pf
           ON pf.profile_id = p_profile AND pf.name = 'freq:' || a.category
    LEFT JOIN model_profile_params pz
           ON pz.profile_id = p_profile AND pz.name = 'freqz:' || a.category"""

_FREQ_MIN = "COALESCE(pf.value, (SELECT derivation_param(p_profile, 'freq:default')))"

_FREQ_Z = "COALESCE(pz.value, (SELECT derivation_param(p_profile, 'freqz:default')))"


DERIVE_SQL = """
DROP FUNCTION IF EXISTS derive_work_tags(INTEGER[]);
DROP FUNCTION IF EXISTS derive_works(INTEGER[]);
DROP FUNCTION IF EXISTS derive_profile(SMALLINT, INTEGER[]);
DROP FUNCTION IF EXISTS derivation_param(TEXT);
DROP FUNCTION IF EXISTS derivation_param(TEXT, TEXT);

CREATE OR REPLACE FUNCTION derive_work_tags(p_profile SMALLINT, p_ids INTEGER[])
RETURNS VOID LANGUAGE plpgsql SET enable_nestloop = off AS $fn$
BEGIN
    DELETE FROM derived.work_tags
    WHERE profile_id = p_profile AND work_id = ANY(p_ids);

    INSERT INTO derived.work_tags
        (profile_id, work_id, category, tag, freq_ratio, avg_score)
    WITH pages AS MATERIALIZED (
        SELECT s.id AS sample_id, s.work_id,
               dense_rank() OVER (PARTITION BY s.work_id
                                  ORDER BY s.medium, s.source_relpath,
                                           s.position) AS page
        FROM work_samples s
        WHERE s.work_id = ANY(p_ids) AND s.analyzed
    ),
    chosen AS MATERIALIZED (
        SELECT DISTINCT ON (p.work_id, v.backend) p.work_id, ss.model_version_id
        FROM pages p
        JOIN sample_scores ss ON ss.sample_id = p.sample_id
        JOIN model_profile_members m
          ON m.profile_id = p_profile AND m.model_version_id = ss.model_version_id
        JOIN model_versions v ON v.id = m.model_version_id
        ORDER BY p.work_id, v.backend, m.rank
    ),
    seen AS MATERIALIZED (
        SELECT c.work_id, c.model_version_id, p.page, ss.tag_ids, ss.scores
        FROM chosen c
        JOIN pages p ON p.work_id = c.work_id
        JOIN sample_scores ss
          ON ss.sample_id = p.sample_id AND ss.model_version_id = c.model_version_id
    ),
    units AS MATERIALIZED (
        SELECT x.work_id, x.page, x.model_version_id, u.tag_id, u.score
        FROM seen x
        CROSS JOIN LATERAL unnest(x.tag_ids, x.scores) AS u(tag_id, score)
    ),
    flat AS MATERIALIZED (
        SELECT x.work_id, x.page, x.model_version_id, mt.category,
               mt.name AS tag, x.score
        FROM units x
        JOIN model_tags mt ON mt.id = x.tag_id
        JOIN model_profile_roles r
          ON r.profile_id = p_profile AND r.model_version_id = x.model_version_id
         AND r.role = mt.category
    ),
    contributors AS (
        SELECT c.work_id, r.role AS category, c.model_version_id
        FROM chosen c
        JOIN model_profile_roles r
          ON r.profile_id = p_profile AND r.model_version_id = c.model_version_id
        WHERE r.role <> 'embedding'
    ),
    """ + _CUTOFFS + """,
    denom AS (
        SELECT cb.work_id, cb.category, COUNT(DISTINCT sn.page)::numeric AS samples
        FROM contributors cb
        JOIN seen sn
          ON sn.work_id = cb.work_id AND sn.model_version_id = cb.model_version_id
        GROUP BY cb.work_id, cb.category
    ),
    scored AS (
        SELECT f.work_id, f.page, f.category, f.tag, f.score
        FROM flat f""" + _GATE_FROM + """
        WHERE f.score >= """ + _GATE_THRESHOLD + """
          AND """ + _GATE_OPEN + """
    ),
    agg AS (
        SELECT work_id, category, tag,
               COUNT(DISTINCT page)::numeric AS hits,
               AVG(score)::real AS avg_score
        FROM scored
        GROUP BY work_id, category, tag
    )
    SELECT p_profile, a.work_id, a.category, a.tag,
           (a.hits / d.samples)::real, a.avg_score
    FROM agg a
    JOIN denom d ON d.work_id = a.work_id AND d.category = a.category
""" + _FREQ_FROM + """
    WHERE coverage_lower_bound(a.hits, d.samples, """ + _FREQ_Z + """)
          >= """ + _FREQ_MIN + """;
END
$fn$;

CREATE OR REPLACE FUNCTION concept_in_profile(p_concept INTEGER,
                                              p_profile SMALLINT)
RETURNS INTEGER LANGUAGE plpgsql AS $fn$
DECLARE src concepts%ROWTYPE; v_id INTEGER; v_parent INTEGER;
BEGIN
    SELECT * INTO src FROM concepts WHERE id = p_concept;
    IF src.profile_id IS NULL OR src.profile_id = p_profile THEN
        RETURN p_concept;
    END IF;

    SELECT c.id INTO v_id FROM concepts c
    WHERE c.profile_id = p_profile AND c.kind = src.kind
      AND (lower(c.slug) = lower(src.slug)
           OR EXISTS (SELECT 1 FROM term_map t
                      WHERE t.concept_id = c.id
                        AND lower(t.term) = lower(src.slug)))
    ORDER BY (c.slug = src.slug) DESC, (lower(c.slug) = lower(src.slug)) DESC,
             c.id
    LIMIT 1;
    IF v_id IS NOT NULL THEN
        RETURN v_id;
    END IF;

    INSERT INTO concepts (profile_id, kind, slug, display_zh, note)
    VALUES (p_profile, src.kind, src.slug, src.display_zh, src.note)
    ON CONFLICT (profile_id, kind, slug) DO NOTHING
    RETURNING id INTO v_id;
    IF v_id IS NULL THEN
        SELECT c.id INTO STRICT v_id FROM concepts c
        WHERE c.profile_id = p_profile AND c.kind = src.kind
          AND c.slug = src.slug;
        RETURN v_id;
    END IF;

    INSERT INTO term_map (term, search_only, concept_id)
    SELECT t.term, t.search_only, v_id FROM term_map t
    WHERE t.concept_id = p_concept ORDER BY t.id
    ON CONFLICT DO NOTHING;

    IF src.parent_id IS NOT NULL THEN
        v_parent := concept_in_profile(src.parent_id, p_profile);
        UPDATE concepts SET parent_id = v_parent WHERE id = v_id;
    END IF;
    RETURN v_id;
END
$fn$;

CREATE OR REPLACE FUNCTION rehome_claims(p_ids INTEGER[])
RETURNS VOID LANGUAGE plpgsql AS $fn$
DECLARE r RECORD; v_to INTEGER;
BEGIN
    FOR r IN
        SELECT cl.id, cl.work_id, cl.field, cl.concept_id, c.profile_id
        FROM work_claims cl
        JOIN concepts co ON co.id = cl.concept_id
        JOIN work_identity i ON i.id = cl.work_id
        JOIN collections c ON c.name = i.collection
        WHERE cl.work_id = ANY(p_ids) AND co.profile_id <> c.profile_id
        ORDER BY cl.created_at DESC, cl.id DESC
    LOOP
        v_to := concept_in_profile(r.concept_id, r.profile_id);
        IF EXISTS (SELECT 1 FROM work_claims t
                   WHERE t.work_id = r.work_id AND t.field = r.field
                     AND t.concept_id = v_to) THEN
            DELETE FROM work_claims WHERE id = r.id;
        ELSE
            UPDATE work_claims SET concept_id = v_to WHERE id = r.id;
        END IF;
    END LOOP;
END
$fn$;

CREATE OR REPLACE FUNCTION derive_profile(p_profile SMALLINT, p_ids INTEGER[],
                                          p_tags BOOLEAN DEFAULT TRUE)
RETURNS VOID LANGUAGE plpgsql AS $fn$
DECLARE v_mine INTEGER[];
BEGIN
    IF NOT EXISTS (SELECT 1 FROM model_profiles
                   WHERE id = p_profile AND maintained) THEN
        RETURN;
    END IF;
    PERFORM 1 FROM works WHERE id = ANY(p_ids) ORDER BY id FOR NO KEY UPDATE;
    PERFORM rehome_claims(p_ids);

    SELECT COALESCE(array_agg(i.id), '{}') INTO v_mine
    FROM work_identity i
    JOIN collections c ON c.name = i.collection
    WHERE i.id = ANY(p_ids) AND c.profile_id = p_profile;

    DELETE FROM derived.work_tags
    WHERE profile_id = p_profile AND work_id = ANY(p_ids)
      AND NOT work_id = ANY(v_mine);
    DELETE FROM derived.work_model_claims
    WHERE profile_id = p_profile AND work_id = ANY(p_ids)
      AND NOT work_id = ANY(v_mine);
    DELETE FROM derived.work_search
    WHERE profile_id = p_profile AND id = ANY(p_ids)
      AND NOT id = ANY(v_mine);
    p_ids := v_mine;

    INSERT INTO derived.work_search (profile_id, id, run_id)
    SELECT p_profile, w.id, ev.run_id
    FROM works w
    LEFT JOIN (
        SELECT p.work_id, MAX(p.run_id) AS run_id
        FROM (
            SELECT work_id, run_id, bool_or(analyzed) AS looked
            FROM work_samples WHERE work_id = ANY(p_ids)
            GROUP BY work_id, run_id
            UNION ALL
            SELECT m.work_id, m.run_id, FALSE
            FROM measurements m
            WHERE m.work_id = ANY(p_ids)
              AND NOT EXISTS (SELECT 1 FROM work_samples s
                              WHERE s.work_id = m.work_id
                                AND s.run_id = m.run_id)
            GROUP BY m.work_id, m.run_id
        ) p
        WHERE NOT p.looked
           OR EXISTS (SELECT 1 FROM work_samples s
                      JOIN sample_scores ss ON ss.sample_id = s.id
                      JOIN model_profile_members mb
                        ON mb.model_version_id = ss.model_version_id
                       AND mb.profile_id = p_profile
                      WHERE s.work_id = p.work_id AND s.run_id = p.run_id
                        AND s.analyzed)
        GROUP BY p.work_id
    ) ev ON ev.work_id = w.id
    WHERE w.id = ANY(p_ids)
    ON CONFLICT (profile_id, id) DO UPDATE SET run_id = EXCLUDED.run_id;

    IF p_tags THEN
        PERFORM derive_work_tags(p_profile, p_ids);
    END IF;

    DELETE FROM derived.work_model_claims
    WHERE profile_id = p_profile AND work_id = ANY(p_ids);

    INSERT INTO derived.work_model_claims (profile_id, work_id, field, concept_id)
    WITH""" + _CURRENT_CTES + """,
    rating_members AS (
        SELECT r.model_version_id, m.rank
        FROM model_profile_roles r
        JOIN model_profile_members m
          ON m.profile_id = r.profile_id AND m.model_version_id = r.model_version_id
        WHERE r.profile_id = p_profile AND r.role = 'rating'
    ),
    rating_chosen AS (
        SELECT DISTINCT ON (s.work_id) s.work_id, ss.model_version_id
        FROM work_samples s
        JOIN sample_scores ss ON ss.sample_id = s.id
        JOIN rating_members rm ON rm.model_version_id = ss.model_version_id
        WHERE s.work_id = ANY(p_ids) AND s.analyzed
        ORDER BY s.work_id, rm.rank
    ),
    top_rating AS (
        SELECT DISTINCT ON (s.id) s.work_id, s.id AS sample_id, mt.name AS tag
        FROM rating_chosen rc
        JOIN work_samples s ON s.work_id = rc.work_id AND s.analyzed
        JOIN sample_scores ss
          ON ss.sample_id = s.id AND ss.model_version_id = rc.model_version_id
        CROSS JOIN LATERAL unnest(ss.tag_ids, ss.scores) AS u(tag_id, score)
        JOIN model_tags mt ON mt.id = u.tag_id
        WHERE mt.category = 'rating'
          AND u.score >= (SELECT derivation_param(p_profile, 'rating:score'))
        ORDER BY s.id, u.score DESC, mt.name
    ),
    rating AS (
        SELECT work_id, 'rating'::text AS field, name AS value
        FROM (
            SELECT tr.work_id, ro.name, ro.rank, COUNT(*) AS pages,
                   ROW_NUMBER() OVER (PARTITION BY tr.work_id
                                      ORDER BY ro.rank DESC, ro.name) AS rn
            FROM top_rating tr
            JOIN rating_order ro ON ro.name = tr.tag
            GROUP BY tr.work_id, ro.name, ro.rank
        ) r
        WHERE pages >= (SELECT derivation_param(p_profile, 'rating:min_pages'))
          AND rn = 1
    ),
    color AS (
        SELECT work_id, 'color_mode'::text AS field,
               CASE
                 WHEN color_page_ratio
                      >= (SELECT derivation_param(p_profile, 'color:full'))
                   THEN 'full_color'
                 WHEN color_page_ratio
                      <= (SELECT derivation_param(p_profile, 'color:gray'))
                   THEN 'grayscale'
                 ELSE 'partial_color'
               END AS value
        FROM measures
        WHERE color_page_ratio IS NOT NULL
    ),
    tags AS (
        SELECT * FROM derived.work_tags
        WHERE profile_id = p_profile AND work_id = ANY(p_ids)
    ),
    comic AS (
        SELECT work_id, freq_ratio * avg_score AS score
        FROM tags WHERE category = 'general' AND tag = 'comic'
    ),
    illust AS (
        SELECT t.work_id, SUM(t.freq_ratio * t.avg_score) AS score
        FROM tags t
        JOIN derivation_tag_sets ds
          ON ds.set_name = 'illustration_signal' AND ds.tag = t.tag
        WHERE t.category = 'general'
        GROUP BY t.work_id
    ),
    observed AS (
        SELECT COALESCE(st.work_id, wm.work_id) AS work_id,
               st.has_video, st.has_image, wm.video_probe, wm.cg_features
        FROM stats st
        FULL JOIN measures wm ON wm.work_id = st.work_id
    ),
    wtype AS (
        SELECT o.work_id, 'work_type'::text AS field,
               CASE
                 WHEN COALESCE(o.has_video, o.video_probe IS NOT NULL, FALSE)
                  AND NOT COALESCE(o.has_image, FALSE)
                   THEN 'video'
                 WHEN COALESCE(c.score, 0)
                      >= (SELECT derivation_param(p_profile, 'type:comic'))
                   THEN 'comic'
                 WHEN (o.cg_features ->> 'n_images')::numeric
                        BETWEEN (SELECT derivation_param(p_profile, 'cg:min_images'))
                            AND (SELECT derivation_param(p_profile, 'cg:max_images'))
                  AND (o.cg_features ->> 'sequential_ratio')::numeric
                        >= (SELECT derivation_param(p_profile, 'cg:seq_ratio'))
                  AND (o.cg_features ->> 'aspect_std')::numeric
                        <= (SELECT derivation_param(p_profile, 'cg:aspect_std'))
                  AND (o.cg_features ->> 'avg_file_size')::numeric
                        >= (SELECT derivation_param(p_profile, 'cg:min_avg_size'))
                   THEN 'cg_set'
                 WHEN COALESCE(i.score, 0)
                      >= (SELECT derivation_param(p_profile, 'type:illust'))
                   THEN 'illustration'
               END AS value
        FROM observed o
        LEFT JOIN comic  c ON c.work_id = o.work_id
        LEFT JOIN illust i ON i.work_id = o.work_id
    ),
    named AS (
        SELECT DISTINCT t.work_id, c.kind AS field, c.id AS concept_id
        FROM tags t
        JOIN term_map tm ON lower(tm.term) = lower(t.tag) AND NOT tm.search_only
        JOIN concepts c ON c.id = tm.concept_id AND c.kind = t.category
                       AND c.profile_id = p_profile
        JOIN claim_fields f ON f.field = c.kind AND f.model_mappable
        WHERE c.kind <> 'series'
    ),
    character_signal AS (
        SELECT t.work_id, ch.id AS character_id,
               MAX(t.freq_ratio * t.avg_score) AS score, 0 AS by_user
        FROM tags t
        JOIN term_map tm ON lower(tm.term) = lower(t.tag) AND NOT tm.search_only
        JOIN concepts ch ON ch.id = tm.concept_id AND ch.kind = 'character'
                        AND ch.profile_id = p_profile
        WHERE t.category = 'character'
        GROUP BY t.work_id, ch.id
        UNION ALL
        SELECT c.work_id, c.concept_id, 1.0, 1
        FROM work_claims c
        WHERE c.work_id = ANY(p_ids) AND c.field = 'character' AND NOT c.negated
    ),
    franchise AS (
        SELECT DISTINCT ON (f.work_id) f.work_id, 'series'::text AS field,
               f.concept_id
        FROM (
            SELECT x.work_id, parent.id AS concept_id, parent.slug,
                   MAX(x.by_user) AS by_user, MAX(x.score) AS score
            FROM character_signal x
            JOIN concepts ch ON ch.id = x.character_id
            JOIN concepts parent ON parent.id = ch.parent_id
                                AND parent.kind = 'series'
            WHERE NOT EXISTS (SELECT 1 FROM work_claims n
                              WHERE n.work_id = x.work_id AND n.negated
                                AND n.field = 'character'
                                AND n.concept_id = x.character_id)
              AND NOT EXISTS (SELECT 1 FROM work_claims n
                              WHERE n.work_id = x.work_id AND n.negated
                                AND n.field = 'series'
                                AND n.concept_id = parent.id)
            GROUP BY x.work_id, parent.id, parent.slug
        ) f
        ORDER BY f.work_id, f.by_user DESC, f.score DESC, f.slug
    ),
    enums AS (
        SELECT work_id, field, value FROM rating
        UNION ALL SELECT work_id, field, value FROM color
        UNION ALL SELECT work_id, field, value FROM wtype WHERE value IS NOT NULL
    )
    SELECT p_profile, e.work_id, e.field, c.id
    FROM enums e JOIN concepts c ON c.kind = e.field AND c.slug = e.value
                                AND c.profile_id IS NULL
    UNION ALL SELECT p_profile, work_id, field, concept_id FROM franchise
    UNION ALL SELECT p_profile, work_id, field, concept_id FROM named;

    WITH""" + _CURRENT_CTES + """,
    claims AS (
        SELECT c.work_id, c.field, c.concept_id, 2 AS priority, c.created_at,
               c.id AS claim_id
        FROM work_claims c
        WHERE c.work_id = ANY(p_ids) AND NOT c.negated
        UNION ALL
        SELECT m.work_id, m.field, m.concept_id, 1, NULL::timestamptz,
               NULL::bigint
        FROM derived.work_model_claims m
        WHERE m.profile_id = p_profile AND m.work_id = ANY(p_ids)
          AND NOT EXISTS (SELECT 1 FROM work_claims n
                          WHERE n.negated AND n.work_id = m.work_id
                            AND n.field = m.field
                            AND n.concept_id = m.concept_id)
    ),
    current_claims AS (
        SELECT DISTINCT ON (x.work_id, x.field) x.work_id, x.field,
               co.slug AS value
        FROM claims x
        JOIN concepts co ON co.id = x.concept_id
        ORDER BY x.work_id, x.field, x.priority DESC,
                 x.created_at DESC NULLS LAST, x.claim_id DESC NULLS LAST,
                 co.slug
    ),
    pivot AS (
        SELECT work_id,
               MAX(value) FILTER (WHERE field = 'artist')     AS artist,
               MAX(value) FILTER (WHERE field = 'series')     AS series,
               MAX(value) FILTER (WHERE field = 'language')   AS language,
               MAX(value) FILTER (WHERE field = 'rating')     AS rating,
               MAX(value) FILTER (WHERE field = 'color_mode') AS color_mode,
               MAX(value) FILTER (WHERE field = 'work_type')  AS work_type
        FROM current_claims
        GROUP BY work_id
    ),
    last_seen AS (
        SELECT s.work_id, MAX(r.started_at) AS analyzed_at
        FROM work_samples s JOIN scan_runs r ON r.id = s.run_id
        WHERE s.work_id = ANY(p_ids)
        GROUP BY s.work_id
    ),
    ident AS (
        SELECT * FROM work_identity WHERE id = ANY(p_ids)
    )
    UPDATE derived.work_search ws SET
        folder_path  = i.folder_path,
        folder_name  = i.folder_name,
        collection   = i.collection,
        title        = COALESCE(w.title, i.folder_name),
        analyzed_at  = COALESCE(ls.analyzed_at, w.created_at),
        artist       = p.artist,
        series       = p.series,
        language     = p.language,
        rating       = p.rating,
        color_mode   = p.color_mode,
        work_type    = p.work_type,
        total_images = COALESCE(ms.page_files, st.analyzed_samples, 0)::int,
        has_video    = COALESCE(st.has_video, ms.video_probe IS NOT NULL, FALSE),
        duration_s   = ms.duration_s
    FROM works w
    LEFT JOIN ident     i  ON i.id = w.id
    LEFT JOIN pivot     p  ON p.work_id = w.id
    LEFT JOIN stats     st ON st.work_id = w.id
    LEFT JOIN measures  ms ON ms.work_id = w.id
    LEFT JOIN last_seen ls ON ls.work_id = w.id
    WHERE ws.profile_id = p_profile AND ws.id = w.id AND w.id = ANY(p_ids);
END
$fn$;

CREATE OR REPLACE FUNCTION derive_works(p_ids INTEGER[],
                                        p_tags BOOLEAN DEFAULT TRUE)
RETURNS VOID
LANGUAGE plpgsql AS $fn$
DECLARE p SMALLINT; ids INTEGER[];
BEGIN
    PERFORM 1 FROM works WHERE id = ANY(p_ids) ORDER BY id FOR NO KEY UPDATE;
    PERFORM rehome_claims(p_ids);
    FOR p, ids IN
        SELECT x.profile_id, array_agg(x.id ORDER BY x.id)
        FROM (SELECT c.profile_id, i.id
              FROM work_identity i
              JOIN collections c ON c.name = i.collection
              WHERE i.id = ANY(p_ids)
              UNION
              SELECT profile_id, id FROM derived.work_search
              WHERE id = ANY(p_ids)) x
        GROUP BY x.profile_id ORDER BY x.profile_id
    LOOP
        PERFORM derive_profile(p, ids, p_tags);
    END LOOP;
END
$fn$;

DROP FUNCTION IF EXISTS explain_tag(SMALLINT, TEXT);
CREATE FUNCTION explain_tag(p_profile SMALLINT, p_tag TEXT)
RETURNS TABLE (model_version_id SMALLINT, category TEXT, official NUMERIC,
               threshold NUMERIC, source TEXT, yields BOOLEAN,
               applies BOOLEAN, yields_to SMALLINT[], freq NUMERIC,
               freq_source TEXT, freqz NUMERIC, freqz_source TEXT)
LANGUAGE sql STABLE AS $fn$
    WITH """ + _CUTOFFS + """
    SELECT f.model_version_id, f.category, tt.threshold,
           """ + _GATE_THRESHOLD + """,
           CASE WHEN tt.threshold IS NOT NULL THEN 'official'
                ELSE k.cutoff_source END,
           k.yields,
           """ + _GATE_OPEN + """,
           ARRAY(""" + _YIELDS_TO + """
                 ORDER BY o.model_version_id),
           """ + _FREQ_MIN + """,
           COALESCE(pf.name, 'freq:default'),
           """ + _FREQ_Z + """,
           COALESCE(pz.name, 'freqz:default')
    FROM (SELECT r.model_version_id, r.role AS category, p_tag AS tag
          FROM model_profile_roles r
          WHERE r.profile_id = p_profile AND r.role <> 'embedding') f
    CROSS JOIN LATERAL (SELECT f.category) a(category)""" + _GATE_FROM + (
    _FREQ_FROM) + """
$fn$;
"""


SEED_SQL = """
INSERT INTO rating_order (name, rank) VALUES
    ('general', 1), ('sensitive', 2), ('questionable', 3), ('explicit', 4)
ON CONFLICT (name) DO NOTHING;

INSERT INTO derivation_tag_sets (set_name, tag) VALUES
    ('illustration_signal', '1girl'),
    ('illustration_signal', 'solo'),
    ('illustration_signal', 'full_body'),
    ('illustration_signal', 'standing'),
    ('illustration_signal', 'sitting')
ON CONFLICT (set_name, tag) DO NOTHING;
"""


def _queue(table: str, fn: str, ops=("insert", "update", "delete")) -> str:
    """Statement triggers that hand `table`'s transition tables to `fn`."""
    name = table.split(".")[-1]
    refs = {"insert": "NEW TABLE AS n", "delete": "OLD TABLE AS o",
            "update": "OLD TABLE AS o NEW TABLE AS n"}
    return "".join(
        f"CREATE OR REPLACE TRIGGER {name}_effective_tags_{op} "
        f"AFTER {op.upper()} ON {table} REFERENCING {refs[op]} "
        f"FOR EACH STATEMENT EXECUTE FUNCTION {fn}();\n" for op in ops)


def _mark(table: str, ops: str = "INSERT OR UPDATE OR DELETE") -> str:
    """A statement trigger that only marks the transaction as changing
    searchable data."""
    return (f"CREATE OR REPLACE TRIGGER {table.split('.')[-1]}_change_mark "
            f"AFTER {ops} ON {table} "
            f"FOR EACH STATEMENT EXECUTE FUNCTION derived.mark_change();\n")


COMPUTE_SQL = """
DROP FUNCTION IF EXISTS derived.compute_effective_tags(INTEGER[]);
CREATE FUNCTION derived.compute_effective_tags(p_ids INTEGER[])
RETURNS TABLE(work_id INTEGER, category TEXT, tag TEXT, confidence REAL,
              freq_ratio REAL, avg_score REAL, profile_id SMALLINT)
LANGUAGE sql STABLE AS $fn$
WITH home AS MATERIALIZED (
    SELECT i.id, c.profile_id
    FROM work_identity i JOIN collections c ON c.name = i.collection
    WHERE i.id = ANY(p_ids)
)
SELECT s.work_id, s.category, s.tag, s.confidence, s.freq_ratio, s.avg_score,
       h.profile_id
FROM (
SELECT t.work_id, t.category, t.tag,
       (t.freq_ratio * t.avg_score)::real AS confidence,
       t.freq_ratio, t.avg_score
FROM work_tags t
WHERE t.work_id = ANY(p_ids)
  AND t.category <> 'rating'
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
WHERE c.work_id = ANY(p_ids)
  AND NOT c.negated AND c.field IN ('tag', 'character', 'artist')
  AND NOT EXISTS (
      SELECT 1 FROM work_tags t
      WHERE t.work_id = c.work_id AND t.tag = co.slug
        AND t.category = CASE c.field WHEN 'tag' THEN 'general'
                                      ELSE c.field END)
) s
LEFT JOIN home h ON h.id = s.work_id
$fn$;
"""


REFRESH_SQL = """
CREATE OR REPLACE FUNCTION derived.refresh_effective_tags(p_ids INTEGER[])
RETURNS VOID LANGUAGE sql SET enable_nestloop = on AS $fn$
    SELECT 1 FROM works WHERE id = ANY(p_ids) ORDER BY id FOR NO KEY UPDATE;
    DELETE FROM derived.effective_tags_queue
    WHERE xid = pg_current_xact_id() AND work_id = ANY(p_ids);
    WITH fresh AS MATERIALIZED (
        SELECT * FROM derived.compute_effective_tags(p_ids)
    ), gone AS (
        DELETE FROM derived.effective_tags e
        WHERE e.work_id = ANY(p_ids)
          AND NOT EXISTS (SELECT 1 FROM fresh f
                          WHERE f.work_id = e.work_id
                            AND f.category = e.category AND f.tag = e.tag)
    )
    INSERT INTO derived.effective_tags AS e
        (work_id, category, tag, confidence, freq_ratio, avg_score, profile_id)
    SELECT work_id, category, tag, confidence, freq_ratio, avg_score, profile_id
    FROM fresh
    ON CONFLICT (work_id, category, tag) DO UPDATE
    SET confidence = EXCLUDED.confidence, freq_ratio = EXCLUDED.freq_ratio,
        avg_score = EXCLUDED.avg_score, profile_id = EXCLUDED.profile_id
    WHERE (e.confidence, e.freq_ratio, e.avg_score, e.profile_id)
          IS DISTINCT FROM (EXCLUDED.confidence, EXCLUDED.freq_ratio,
                            EXCLUDED.avg_score, EXCLUDED.profile_id);
$fn$;

CREATE OR REPLACE FUNCTION derived.flush_effective_tags() RETURNS VOID
LANGUAGE sql AS $fn$
    SELECT derived.refresh_effective_tags(ARRAY(
        SELECT work_id FROM derived.effective_tags_queue
        WHERE xid = pg_current_xact_id() ORDER BY work_id));
$fn$;

CREATE OR REPLACE FUNCTION derived.queue_works(p_ids INTEGER[]) RETURNS VOID
LANGUAGE sql AS $fn$
    INSERT INTO derived.change_marks DEFAULT VALUES ON CONFLICT DO NOTHING;
    INSERT INTO derived.effective_tags_queue (work_id)
    SELECT DISTINCT w FROM unnest(p_ids) AS s(w) WHERE w IS NOT NULL
    ON CONFLICT DO NOTHING;
$fn$;

CREATE OR REPLACE FUNCTION derived.mark_change() RETURNS trigger
LANGUAGE plpgsql AS $fn$
BEGIN
    INSERT INTO derived.change_marks DEFAULT VALUES ON CONFLICT DO NOTHING;
    RETURN NULL;
END
$fn$;

CREATE OR REPLACE FUNCTION derived.queue_work_tags() RETURNS trigger
LANGUAGE plpgsql AS $fn$
BEGIN
    IF TG_OP = 'INSERT' THEN
        PERFORM derived.queue_works(ARRAY(SELECT work_id FROM n));
    ELSIF TG_OP = 'DELETE' THEN
        PERFORM derived.queue_works(ARRAY(SELECT work_id FROM o));
    ELSE
        PERFORM derived.queue_works(ARRAY(
            SELECT work_id FROM o UNION ALL SELECT work_id FROM n));
    END IF;
    RETURN NULL;
END
$fn$;

CREATE OR REPLACE FUNCTION derived.queue_work_claims() RETURNS trigger
LANGUAGE plpgsql AS $fn$
BEGIN
    IF TG_OP = 'INSERT' THEN
        PERFORM derived.queue_works(ARRAY(SELECT work_id FROM n));
    ELSIF TG_OP = 'DELETE' THEN
        PERFORM derived.queue_works(ARRAY(SELECT work_id FROM o));
    ELSE
        PERFORM derived.queue_works(ARRAY(
            SELECT work_id FROM o UNION ALL SELECT work_id FROM n));
    END IF;
    RETURN NULL;
END
$fn$;

CREATE OR REPLACE FUNCTION derived.queue_work_search() RETURNS trigger
LANGUAGE plpgsql AS $fn$
BEGIN
    IF TG_OP = 'INSERT' THEN
        PERFORM derived.queue_works(ARRAY(SELECT id FROM n));
    ELSIF TG_OP = 'DELETE' THEN
        PERFORM derived.queue_works(ARRAY(SELECT id FROM o));
    ELSE
        PERFORM derived.queue_works(ARRAY(
            SELECT n.id FROM n JOIN o ON o.profile_id = n.profile_id
                                     AND o.id = n.id
            WHERE o.collection IS DISTINCT FROM n.collection));
    END IF;
    RETURN NULL;
END
$fn$;

CREATE OR REPLACE FUNCTION derived.queue_term_map() RETURNS trigger
LANGUAGE plpgsql AS $fn$
BEGIN
    IF TG_OP = 'INSERT' THEN
        PERFORM derived.queue_works(ARRAY(
            SELECT c.work_id FROM work_claims c
            JOIN n ON n.concept_id = c.concept_id WHERE c.negated));
    ELSIF TG_OP = 'DELETE' THEN
        PERFORM derived.queue_works(ARRAY(
            SELECT c.work_id FROM work_claims c
            JOIN o ON o.concept_id = c.concept_id WHERE c.negated));
    ELSE
        PERFORM derived.queue_works(ARRAY(
            SELECT c.work_id FROM work_claims c
            JOIN o ON o.concept_id = c.concept_id WHERE c.negated
            UNION ALL
            SELECT c.work_id FROM work_claims c
            JOIN n ON n.concept_id = c.concept_id WHERE c.negated));
    END IF;
    RETURN NULL;
END
$fn$;

CREATE OR REPLACE FUNCTION derived.queue_concepts() RETURNS trigger
LANGUAGE plpgsql AS $fn$
BEGIN
    PERFORM derived.queue_works(ARRAY(
        SELECT c.work_id FROM work_claims c
        JOIN o ON o.id = c.concept_id JOIN n ON n.id = o.id
        WHERE o.slug IS DISTINCT FROM n.slug));
    RETURN NULL;
END
$fn$;

CREATE OR REPLACE FUNCTION derived.queue_collections() RETURNS trigger
LANGUAGE plpgsql AS $fn$
BEGIN
    IF TG_OP = 'INSERT' THEN
        PERFORM derived.queue_works(ARRAY(
            SELECT ws.id FROM derived.work_search ws
            JOIN n ON n.name = ws.collection));
    ELSIF TG_OP = 'DELETE' THEN
        PERFORM derived.queue_works(ARRAY(
            SELECT ws.id FROM derived.work_search ws
            JOIN o ON o.name = ws.collection));
    ELSE
        PERFORM derived.queue_works(ARRAY(
            SELECT ws.id FROM derived.work_search ws JOIN (
                (SELECT name, profile_id FROM o
                 EXCEPT SELECT name, profile_id FROM n)
                UNION (SELECT name, profile_id FROM n
                       EXCEPT SELECT name, profile_id FROM o)) c
            ON c.name = ws.collection));
    END IF;
    RETURN NULL;
END
$fn$;

CREATE OR REPLACE FUNCTION derived.change_marks_commit() RETURNS trigger
LANGUAGE plpgsql AS $fn$
BEGIN
    PERFORM derived.flush_effective_tags();
    DELETE FROM derived.change_marks WHERE xid = NEW.xid;
    UPDATE data_version SET n = n + 1;
    RETURN NULL;
END
$fn$;

DROP TRIGGER IF EXISTS change_marks_commit ON derived.change_marks;
CREATE CONSTRAINT TRIGGER change_marks_commit
    AFTER INSERT ON derived.change_marks
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION derived.change_marks_commit();
""" + "".join(_queue(t, f) for t, f in (
    ("derived.work_tags", "derived.queue_work_tags"),
    ("work_claims", "derived.queue_work_claims"),
    ("derived.work_search", "derived.queue_work_search"),
    ("term_map", "derived.queue_term_map"),
    ("collections", "derived.queue_collections"))) + _queue(
    "concepts", "derived.queue_concepts", ("update",)) + _mark(
    "concepts", "INSERT OR DELETE") + "".join(
    _mark(t) for t in ("hidden_tags", "tag_translations", "work_paths",
                       "derived.work_vectors", "derived.work_model_claims"))
